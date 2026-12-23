"""pcode2c --x87-vstack-cfg: the renamed x87 stack across direct control flow.

Unit tests interpret VirtualStack.transfer_code over symbolic slot values.
The compiled differential runs random x87 programs with counted loops,
forward branches, calls, exits and ineligible instructions: the reference is
the plain translation (no virtual stack), the candidate keeps the renamed
stack across jumps. Both use the same slot format (binary80, or binary64 with
--x87-double-slots) and are compared bit for bit at every exit (-O0;
-O2 -ffp-model=strict modulo NaN payloads where both sides hold a NaN).
"""
import os
import random
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/recomp"))
sys.path.insert(0, str(ROOT / "tests"))
import pcode2c  # noqa: E402
from x87_virtual_stack import SLOTS, VirtualStack, IDENTITY, feasible  # noqa: E402
import test_x87_double_slots as T  # noqa: E402
from test_module_flag_liveness import find_cc  # noqa: E402

PE = SimpleNamespace(imports=lambda: [], exports=lambda: [], image_base=0x400000,
                     size_of_image=0x400000, entry_rva=0)


# ---- transfer_code over symbolic values ------------------------------------

def run_transfer(src, dst, width):
    """Execute transfer_code(src, dst) on symbolic contents; return dst's logical values."""
    vs = VirtualStack(values=True, width=width)
    code = vs.transfer_code(src, dst)
    mem = {SLOTS[p]: f'm{p}' for p in range(8)}
    env = {rec[0]: f'v_{rec[0]}' for rec in src[1].values()}
    for p, rec in dst[1].items():
        env.setdefault(rec[0], 'garbage')
    w = width

    def value(e):
        m = re.fullmatch(rf'rd\(R\+0x([0-9a-f]+),{w}\)', e)
        if m:
            return mem[int(m[1], 16)]
        m = re.fullmatch(r'f2d\(rd\(R\+0x([0-9a-f]+),8\),8\)', e)
        if m:
            return mem[int(m[1], 16)]
        m = re.fullmatch(rf'd2f\((\w+),{w}\)', e)
        if m:
            return env[m[1]]
        m = re.fullmatch(r'x87_q\((\w+)\)', e)
        if m:
            return env[m[1]]
        assert re.fullmatch(r'\w+', e), e
        return env[e]
    for stmt in filter(None, (s.strip() for s in code.strip('{} ').split(';'))):
        m = re.fullmatch(r'(?:double|u128) (\w+)=(.+)', stmt)
        if m:
            env[m[1]] = value(m[2])
            continue
        m = re.fullmatch(rf'wr\(R\+0x([0-9a-f]+),{w},(.+)\)', stmt)
        if m:
            mem[int(m[1], 16)] = value(m[2])
            continue
        m = re.fullmatch(r'(\w+)=(\w+)', stmt)
        assert m, stmt
        env[m[1]] = env[m[2]]
    out = []
    for k in range(8):
        q = dst[0][k]
        out.append(env[dst[1][q][0]] if q in dst[1] else mem[SLOTS[q]])
    return out, code


def logical(state):
    loc, cache = state
    return [f'v_{cache[p][0]}' if p in cache else f'm{p}' for p in loc]


def random_state(rng, tag, cached):
    loc = tuple(rng.randrange(8) for _ in range(8)) if rng.random() < 0.6 else tuple(rng.sample(range(8), 8))
    cache = {}
    if cached:
        for p in set(loc):
            if rng.random() < 0.4:
                cache[p] = (f'{tag}{p}', rng.random() < 0.7, True)
    return loc, cache


class TransferTests(unittest.TestCase):
    def test_random_feasible_transfers_preserve_every_logical_slot(self):
        rng = random.Random(11)
        done = 0
        for trial in range(20000):
            width = 8 if trial % 2 else 10
            src = random_state(rng, 's', True)
            dst = random_state(rng, 'd', width == 8)
            if rng.random() < 0.3:  # derive dst from src: aliases agree, phi everywhere
                dst = (src[0], {p: (f'd{p}', True, True) for p in set(src[0])} if width == 8 else {})
            if not feasible(src[0], dst[0]):
                continue
            done += 1
            got, code = run_transfer(src, dst, width)
            self.assertEqual(got, logical(src), (src, dst, code))
        self.assertGreater(done, 3000)

    def test_identity_target_equals_flush(self):
        rng = random.Random(5)
        for _ in range(3000):
            src = random_state(rng, 's', True)
            got, _ = run_transfer(src, IDENTITY, 10)
            self.assertEqual(got, logical(src))

    def test_feasibility_requires_equal_aliases(self):
        self.assertTrue(feasible((0, 0, 1, 2, 3, 4, 5, 6), tuple(range(8))))
        self.assertFalse(feasible(tuple(range(8)), (0, 0, 1, 2, 3, 4, 5, 6)))
        self.assertTrue(feasible((3, 3, 1, 2, 0, 4, 5, 6), (0, 0, 1, 2, 3, 4, 5, 6)))


# ---- generation --------------------------------------------------------------

def st(k):
    return T.st(k)


def latch(head, counter):
    """dec byte counter; loop while non-zero (terminates within 256 rounds)."""
    r = ('r', counter, 1)
    return [('INT_SUB', r, [r, ('c', 1, 1)]),
            ('INT_NOTEQUAL', ('u', 0x500, 1), [r, ('c', 0, 1)]),
            ('CBRANCH', None, [('m', head, 4), ('u', 0x500, 1)])]


POOL = None


def pool():
    """Non-branching instruction shapes of test_x87_double_slots (x87 heavy)."""
    global POOL
    if POOL is None:
        rng = random.Random(77)
        exits = ('BRANCH', 'CALL', 'BRANCHIND', 'RETURN')
        POOL = []
        for seed in range(30):
            for _, _, ops in T.build_program(random.Random(seed), count=60):
                if any(mn in exits or (mn == 'CBRANCH' and ins[0][0] != 'c') for mn, _, ins in ops):
                    continue
                POOL.append(ops)
        rng.shuffle(POOL)
    return POOL


def fcom(k=1, fip=0x4f6299):
    """FCOM ST(k) as Ghidra emits it: C1=0, C2=unordered, C0, C3, then the status word."""
    u = lambda off, n=1: ('u', 0x600 + off, n)  # noqa: E731
    r = lambda off, n=1: ('r', off, n)  # noqa: E731
    ops = [('COPY', r(0x10ac, 4), [('c', fip, 4)]),
           ('COPY', r(0x1091), [('c', 0, 1)]),
           ('FLOAT_NAN', u(0), [st(0)]), ('FLOAT_NAN', u(1), [st(k)]),
           ('BOOL_OR', r(0x1092), [u(0), u(1)]),
           ('FLOAT_LESS', u(2), [st(0), st(k)]), ('INT_OR', r(0x1090), [r(0x1092), u(2)]),
           ('FLOAT_EQUAL', u(3), [st(0), st(k)]), ('INT_OR', r(0x1093), [r(0x1092), u(3)])]
    word = None
    for bit, flag in ((8, 0x1090), (9, 0x1091), (10, 0x1092), (14, 0x1093)):
        z, s = u(0x10 + 4 * bit, 2), u(0x12 + 4 * bit, 2)
        ops += [('INT_ZEXT', z, [r(flag)]), ('INT_LEFT', s, [z, ('c', bit, 4)])]
        if word is None:
            word = s
        else:
            w = u(0x80 + bit, 2)
            ops.append(('INT_OR', w, [word, s]))
            word = w
    ops.append(('COPY', r(0x10a2, 2), [word]))
    return ops


FNSTSW = [('COPY', ('r', 0x0, 2), [('r', 0x10a2, 2)])]


def build_cfg_program(rng, count=40, binary80=False, status=False):
    """x87 blocks, counted loops (non-nested, fall-through entry or a forward
    jump into the body), forward branches/calls, exits."""
    base = 0x1000
    loops = []
    k = 1
    while k < count - 3:
        if rng.random() < 0.3:
            n = rng.randrange(1, 9)
            loops.append((k, min(count - 2, k + n)))
            k += n + 1
        else:
            k += 1
    latch_at = {l: h for h, l in loops}
    shapes = pool()
    insns = []
    for k in range(count):
        def target():
            r = rng.random()
            if k + 1 < count and r < 0.85:
                return base + rng.randrange(k + 1, count)
            return 0x7000
        roll = rng.random()
        if k in latch_at:
            ops = rng.choice(shapes) + latch(base + latch_at[k], 0x2c + k % 4) if rng.random() < 0.5 \
                else latch(base + latch_at[k], 0x2c + k % 4)
        elif status and roll < 0.18:  # FCOM (+ FNSTSW AX) / FNSTSW alone
            ops = fcom(rng.randrange(1, 8), 0x1000 + k) + (FNSTSW if rng.random() < 0.6 else [])
            if rng.random() < 0.3:
                ops = list(FNSTSW)
        elif roll < 0.70:
            ops = list(rng.choice(shapes))
            if status:  # x87 instructions record their address
                ops = [('COPY', ('r', 0x10ac, 4), [('c', 0x1000 + k, 4)])] + ops
        elif roll < 0.80:
            ops = [('CBRANCH', None, [('m', target(), 4), ('r', 0x70 + rng.randrange(4), 1)])]
        elif roll < 0.85:
            ops = [('BRANCH', None, [('m', target(), 4)])]
        elif roll < 0.89:
            ops = [('CALL', None, [('m', target(), 4)])]
        elif roll < 0.92:
            ops = [('COPY', ('r', 0x40, 4), [('c', target(), 4)]), ('BRANCHIND', None, [('r', 0x40, 4)])]
        elif roll < 0.94:
            ops = [('RETURN', None, [('r', 0x44, 4)])]
        else:
            ops = T.fxch(rng.randrange(1, 8)) + [('FLOAT_ADD', st(1), [st(1), st(0)])] + T.POP
        insns.append((base + k, 1, ops))
    return insns


def loop_kernel():
    """FLD/FMUL/FADDP accumulation loop whose body pops (aliases at the back edge)."""
    head = 0x1001
    insns = [(0x1000, 1, T.PUSH + [('INT2FLOAT', st(0), [('r', 0x10, 4)])])]
    body = [T.PUSH + [('LOAD', ('u', 0x300, 4), [T.SPACE, ('c', 0x100, 4)]),
                      ('FLOAT2FLOAT', st(0), [('u', 0x300, 4)])],
            T.PUSH + [('LOAD', ('u', 0x300, 4), [T.SPACE, ('c', 0x104, 4)]),
                      ('FLOAT2FLOAT', st(0), [('u', 0x300, 4)])],
            [('FLOAT_MULT', st(1), [st(1), st(0)])] + T.POP,
            [('FLOAT_ADD', st(1), [st(1), st(0)])] + T.POP]
    for k, ops in enumerate(body):
        insns.append((head + k, 1, ops))
    insns.append((head + len(body), 1, latch(head, 0x2c)))
    insns.append((head + len(body) + 1, 1, [('RETURN', None, [('r', 0x44, 4)])]))
    return insns


def translate(insns, ident, kwargs, double, function_entries=()):
    parts, _, unsupported = pcode2c.generate(insns, T.USEROPS, PE, 'T.exe', ident, parts=1,
                                             function_entries=function_entries,
                                             x87_double_slots=double, **kwargs)
    if unsupported:
        raise AssertionError(f'unsupported {unsupported}')
    return parts[0]


CFG = dict(x87_virtual_stack=True, x87_value_cache=True, x87_vstack_cfg=True)
VARIANTS = (
    ('cfg', CFG),
    ('cfg-novcache', dict(x87_virtual_stack=True, x87_vstack_cfg=True)),
    ('cfg-production', dict(CFG, fast_entry_chunks='all', fast_direct_calls=True, rep_string_fast=True)),
    ('cfg-status', dict(CFG, x87_status_liveness=True)),
)


class GenerationTests(unittest.TestCase):
    def test_off_is_byte_identical(self):
        insns = build_cfg_program(random.Random(3))
        for double in (False, True):
            for kw in (dict(x87_virtual_stack=True), dict(x87_virtual_stack=True, x87_value_cache=True)):
                a = translate(insns, 't', kw, double, [0x1000])
                b = translate(insns, 't', dict(kw, x87_vstack_cfg=False), double, [0x1000])
                self.assertEqual(a, b)
                self.assertNotIn('LF_', a)

    def test_status_liveness_drops_overwritten_status_writes(self):
        insns = [(0x1000, 1, fcom(1, 0x1000)), (0x1001, 1, fcom(2, 0x1001) + FNSTSW),
                 (0x1002, 1, [('COPY', ('r', 0x10ac, 4), [('c', 0x1002, 4)])] + T.POP),
                 (0x1003, 1, [('RETURN', None, [('r', 0x44, 4)])])]
        off = translate(insns, 't', {}, True, [0x1000])
        on = translate(insns, 't', dict(x87_status_liveness=True), True, [0x1000])
        stores = lambda s: len(re.findall(r'wr\(guest_regs\+0x10(9[0-3]|a2|ac),', s))  # noqa: E731
        # off: 2 x (FIP, C0..C3, SW) + FIP. on: the first FCOM's status word and
        # both overwritten FIPs go; C0..C3 stay (the status word computation reads
        # them, and reads of removed writes are kept, as for EFLAGS)
        self.assertEqual(stores(off), 13)
        self.assertEqual(stores(on), 10)
        with self.assertRaises(ValueError):
            translate(insns, 't', dict(x87_status_liveness=True, module_flag_liveness=True), True)

    def test_requires_virtual_stack(self):
        with self.assertRaises(ValueError):
            translate(loop_kernel(), 't', dict(x87_vstack_cfg=True), True)

    def test_loop_back_edge_stays_renamed(self):
        insns = loop_kernel()
        for double in (False, True):
            old = translate(insns, 't', dict(x87_virtual_stack=True, x87_value_cache=True), double, [0x1000])
            new = translate(insns, 't', CFG, double, [0x1000])
            # old: the back edge flushes and lands in the slow lane (L_1001 is a
            # canonical copy); new: it enters the fast lane of the header.
            self.assertIn('goto L_1001;', old)
            self.assertRegex(new, r'goto LF_1001;')
            fast = new.split('canonical slow lane')[0]
            back = [l for l in fast.splitlines() if 'goto LF_1001;' in l]
            self.assertEqual(len(back), 1, fast)
            edge = back[0].split(') { ', 1)[1]
            if double:  # loop-carried doubles: no slot store on the back edge
                self.assertNotIn('wr(', edge)


# ---- compiled differential ---------------------------------------------------

def harness(double):
    h = T.SYNTH_HARNESS
    edits = [('memcpy(R, init, sizeof R); if (which) to_double_slots(R);',
              'memcpy(R, init, sizeof R); if (%d) to_double_slots(R);' % double),
             ('normalize(na, a, 0); normalize(nb, R, 1);',
              'memcpy(na, a, 0x2000); memcpy(nb, R, 0x2000);')]
    for old, new in edits:
        assert h.count(old) == 1, old
        h = h.replace(old, new)
    return h


def program_text(insns, kwargs, double, trials, seed):
    count = len(insns)
    n = (count + pcode2c.CHUNK - 1) // pcode2c.CHUNK
    srcs = [translate(insns, ident, kw, double, function_entries=[insns[0][0]])
            for ident, kw in (('bas', {}), ('can', kwargs))]
    chunks = [insns[k * pcode2c.CHUNK:(k + 1) * pcode2c.CHUNK] for k in range(n)]
    return '\n'.join(srcs) + harness(int(double)) % dict(
        seed=seed, decls=''.join(f'void {i}_chunk_{k}(void);' for i in ('bas', 'can') for k in range(n)),
        n=n, count=count, first=insns[0][0], trials=trials,
        base=','.join(f'bas_chunk_{k}' for k in range(n)), cand=','.join(f'can_chunk_{k}' for k in range(n)),
        starts=','.join(f'{ch[0][0]}u' for ch in chunks), ends=','.join(f'{ch[-1][0] + 1}u' for ch in chunks))


class CompiledDifferentialTests(unittest.TestCase):
    def run_programs(self, double):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        saved = pcode2c.CHUNK
        seeds = int(os.environ.get('X87_CFG_SEEDS', 12))
        try:
            with tempfile.TemporaryDirectory() as directory:
                for seed in range(seeds):
                    pcode2c.CHUNK = 64 if seed % 3 else 16
                    name, kwargs = VARIANTS[seed % len(VARIANTS)]
                    insns = loop_kernel() if seed == 0 else build_cfg_program(
                        random.Random(500 + seed), status=name == 'cfg-status')
                    text = program_text(insns, kwargs, double, trials=500, seed=0x1357 + seed)
                    old = None
                    for opt, rc, out in T.compile_run(cc, directory, f'c{seed}', text):
                        if rc and opt.startswith('-O2'):
                            # -O2 leaves NaN payloads to the compiler; a raw-bit view
                            # (SUBPIECE of a slot) can expose that. Accept only exactly
                            # what the virtual stack without --x87-vstack-cfg shows.
                            if old is None:
                                base = {k: v for k, v in kwargs.items()
                                        if k not in ('x87_vstack_cfg', 'x87_status_liveness')}
                                old = dict((o, (r, x)) for o, r, x in T.compile_run(
                                    cc, directory, f'o{seed}',
                                    program_text(insns, base, double, trials=500, seed=0x1357 + seed)))
                            self.assertEqual((rc, out), old[opt], f'seed {seed} {name} {opt}: {out}')
                            continue
                        self.assertEqual(rc, 0, f'seed {seed} {name} chunk {pcode2c.CHUNK} {opt}: {out}')
        finally:
            pcode2c.CHUNK = saved

    def test_double_slots(self):
        self.run_programs(True)

    def test_binary80_slots(self):
        self.run_programs(False)


if __name__ == "__main__":
    unittest.main()
