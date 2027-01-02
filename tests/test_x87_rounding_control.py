"""pcode2c --x87-rounding-control against Unicorn, which runs the original x86.

MSVC floor/ceil/modf load a control word that rounds down/up/toward zero and
then run FRNDINT. Ghidra's ROUND has no rounding mode, so the translation used
to round to nearest there (floor(38.87) = 39). fnlevel_diff could not see it:
both of its sides are translations of the same p-code. Here one side is the
machine code, executed by Unicorn with its real control word.

RealFunctionTests runs floor, ceil and modf of the four original modules when
the private game and p-code are present (RECOMP_PCODE_DIR, COD_GAME_DIR).
"""
import math
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for _p in ('tools', 'tools/recomp', 'tests'):
    sys.path.insert(0, str(ROOT / _p))
import fnlevel  # noqa: E402
import fnlevel_diff  # noqa: E402
import pcode2c  # noqa: E402
import regenerate  # noqa: E402
from test_module_flag_liveness import find_cc  # noqa: E402
from x87_virtual_stack import SLOTS  # noqa: E402

try:
    import unicorn
    from unicorn import x86_const as ux
except ImportError:
    unicorn = None

PCODE_DIR = Path(os.environ.get('RECOMP_PCODE_DIR', ROOT / 'recomp_out'))
GAME_DIR = Path(os.environ.get('COD_GAME_DIR', ROOT / '.local/private/Call of Duty Deluxe Edition'))
STACK, STACK_SIZE, OUT, RETURN = 0x100000, 0x10000, 0x108000, 0x200000
ESP0 = STACK + 0xf000
GPR = (0x0, 0x4, 0x8, 0xc, 0x10, 0x14, 0x18, 0x1c)  # EAX ECX EDX EBX ESP EBP ESI EDI

# module: (floor, ceil, modf) of the x87 path; gamex86 links no ceil
REAL = {'codsp': (0x51fa34, 0x51ebad, 0x5230b4), 'gamex86': (0x20076f24, None, 0x200768e6),
        'cgamex86': (0x30041771, 0x30041c1a, 0x300413bb), 'uix86': (0x4001a0b2, 0x4001be53, 0x40019a74)}


def f64(bits):
    return struct.unpack('<d', struct.pack('<Q', bits))[0]


def bits(value):
    return struct.unpack('<Q', struct.pack('<d', value))[0]


def values(n=400, seed=7):
    """binary64 patterns: halves, signed zero, infinities, NaNs, subnormals, large and random"""
    out = [bits(v) for v in (0.0, -0.0, 0.5, -0.5, 1.5, -1.5, 2.5, -2.5, 38.87, -38.87, 1.0, -1.0, 0.1, -0.1,
                             0.9999999999999999, -0.9999999999999999, 4503599627370495.5, -4503599627370495.5,
                             4503599627370497.0, 9007199254740993.0, 2147483647.5, -2147483648.5, 1e300, -1e300)]
    out += [0x7ff << 52, 0xfff << 52, 0x7ff8 << 48, 0xfff8 << 48, 0x7ff8000000000123, 0x7ff0000000000001,
            0xfff0000000000123, 1, 1 << 63 | 1, 0x000fffffffffffff]
    rng = random.Random(seed)
    while len(out) < n:
        out.append(rng.getrandbits(64) if rng.random() < .2 else
                   bits(rng.uniform(-1, 1) * 2 ** rng.randrange(-3, 54)))
    return out


def signalling(v):
    return v >> 52 & 0x7ff == 0x7ff and v & (1 << 52) - 1 and not v >> 51 & 1


def unicorn_runs(image, base, start, runs, patches=()):
    """[(ST0 bits, OUT bits, control word, [8 registers])] of the machine code; runs: (cw, stack words)"""
    mu = unicorn.Uc(unicorn.UC_ARCH_X86, unicorn.UC_MODE_32)
    size = (len(image) + 0xfff) & ~0xfff
    mu.mem_map(base, size)
    mu.mem_map(STACK, STACK_SIZE)
    mu.mem_map(RETURN, 0x1000)
    regs = [getattr(ux, f'UC_X86_REG_{r}') for r in ('EAX', 'ECX', 'EDX', 'EBX', 'ESP', 'EBP', 'ESI', 'EDI')]
    out = []
    mu.mem_write(base, bytes(image))
    for address, code in patches:
        mu.mem_write(address, code)
    for cw, words in runs:
        mu.mem_write(STACK, bytes(STACK_SIZE))
        mu.mem_write(ESP0, struct.pack(f'<{len(words) + 1}I', RETURN, *words))
        for i, r in enumerate(regs):
            mu.reg_write(r, ESP0 if i == 4 else 0x11110000 + i)
        mu.reg_write(ux.UC_X86_REG_FPSW, 0)
        mu.reg_write(ux.UC_X86_REG_FPTAG, 0xffff)
        mu.reg_write(ux.UC_X86_REG_FPCW, cw)
        mu.emu_start(start, RETURN, count=100000)
        assert mu.reg_read(ux.UC_X86_REG_EIP) == RETURN
        top = mu.reg_read(ux.UC_X86_REG_FPSW) >> 11 & 7
        mantissa, se = mu.reg_read(ux.UC_X86_REG_FP0 + top)
        out.append((binary64(mantissa, se), struct.unpack('<Q', mu.mem_read(OUT, 8))[0],
                    mu.reg_read(ux.UC_X86_REG_FPCW), [mu.reg_read(r) for r in regs]))
    return out


def binary64(mantissa, se):
    """a binary80 that came from a binary64 store, back to its binary64 bits"""
    sign, e = se >> 15 << 63, se & 0x7fff
    if e == 0 and mantissa == 0:
        return sign
    if e == 0x7fff:
        return sign | 0x7ff << 52 | (mantissa >> 11) & (1 << 52) - 1
    e -= 16383 - 1023
    if e <= 0:
        assert mantissa & ((1 << 12 - e) - 1) == 0
        return sign | mantissa >> 12 - e
    assert mantissa & 0x7ff == 0
    return sign | e << 52 | (mantissa >> 11) & (1 << 52) - 1


HARNESS = r'''
#include <stdio.h>
#include <stdlib.h>
uint8_t *MEM, R[0x2000], U[0x400000]; uint32_t PC; int recomp_miss, recomp_depth;
const int recomp_x87_double_slots_abi = 1;
static uint8_t image[%(size)du], stack[%(stacksize)du];
static uint8_t *at(uint32_t a) {
  if (a - %(base)du < sizeof image) return image + (a - %(base)du);
  if (a - %(stack)du < sizeof stack) return stack + (a - %(stack)du);
  printf("access %%x\n", a); exit(3);
}
int guest_thunk_call(void) { return 0; }
void guest_fatal(const char *f, ...) { puts(f); exit(5); }
void unsupported(const char *w) { puts(w); exit(4); }
u128 cpuid_ptr(void) { return 0; }
u128 rdtsc_val(void) { return 0; }
%(code)s
typedef void (*fn_t)(void);
static fn_t chunk[] = {%(chunks)s};
static const uint32_t starts[] = {%(starts)s}, ends[] = {%(ends)s};
int main(int argc, char **argv) {
  FILE *f = fopen(argv[1], "rb"); uint32_t cw, w[4]; uint64_t st, o;
  if (!f || fread(image, 1, sizeof image, f) != sizeof image) return 2;
  while (fread(&cw, 4, 1, f) == 1 && fread(w, 4, 4, f) == 4) {
    memset(stack, 0, sizeof stack); memset(R, 0, sizeof R);
    for (uint32_t i = 0; i < 8; i++) { uint32_t v = i == 4 ? %(esp)du : 0x11110000u + i; memcpy(R + 4 * i, &v, 4); }
    memcpy(R + 0x10a0, &cw, 2);
    { uint32_t ret = %(ret)du; memcpy(at(%(esp)du), &ret, 4); memcpy(at(%(esp)du + 4), w, 16); }
    PC = %(start)du;
    for (int step = 0; PC != %(ret)du; step++) {
      int c = -1;
      for (int i = 0; i < %(n)d; i++) if (PC >= starts[i] && PC < ends[i]) c = i;
      if (c < 0 || step > 10000) { printf("left at %%x\n", PC); return 6; }
      uint32_t before = PC; recomp_miss = recomp_depth = 0; chunk[c]();
      if (recomp_miss && PC == before) { printf("no entry %%x\n", PC); return 7; }
    }
    memcpy(&st, R + 0x1100, 8); memcpy(&o, at(%(out)du), 8); cw = 0; memcpy(&cw, R + 0x10a0, 2);
    printf("%%llx %%llx %%x", (unsigned long long)st, (unsigned long long)o, cw);
    for (int i = 0; i < 8; i++) { uint32_t v; memcpy(&v, R + 4 * i, 4); printf(" %%x", v); }
    puts("");
  }
  return 0;
}
'''


def translated_runs(cc, insns, userops, entries, image, base, start, runs, opt):
    """the same as unicorn_runs, from the production translation of the instructions"""
    pe = SimpleNamespace(imports=lambda: [], exports=lambda: [], image_base=base, size_of_image=len(image),
                         entry_rva=start - base)
    parts, _, unsupported = pcode2c.generate(
        insns, userops, pe, 'T.exe', 't', parts=1, x87_virtual_stack=True, x87_value_cache=True,
        fast_entry_chunks='all', function_entries=entries, fast_direct_calls=True, x87_double_slots=True,
        x87_vstack_cfg=True, x87_status_liveness=True)
    if unsupported:
        raise AssertionError(unsupported)
    chunks = [insns[i:i + pcode2c.CHUNK] for i in range(0, len(insns), pcode2c.CHUNK)]
    code = parts[0].replace(fnlevel_diff.GR_DEF, '#define GR(a) at((uint32_t)(a))').replace('G(0x', '*at(0x')
    text = HARNESS.replace('%(code)s', '@@CODE@@') % dict(
        size=len(image), stacksize=STACK_SIZE, base=base, stack=STACK, esp=ESP0, ret=RETURN, start=start, out=OUT,
        n=len(chunks), chunks=','.join(f't_chunk_{i}' for i in range(len(chunks))),
        starts=','.join(f'{c[0][0]}u' for c in chunks), ends=','.join(f'{c[-1][0] + c[-1][1]}u' for c in chunks))
    text = '#include "recomp_rt.h"\n' + text.replace('@@CODE@@', code)
    with tempfile.TemporaryDirectory() as tmp:
        src, exe, data = Path(tmp) / 't.c', Path(tmp) / 't.exe', Path(tmp) / 'in.bin'
        src.write_text(text)
        data.write_bytes(bytes(image) + b''.join(
            struct.pack('<5I', cw, *(list(words) + [0] * 4)[:4]) for cw, words in runs))
        strict = ['-ffp-model=strict'] if 'clang' in subprocess.run(
            [cc, '--version'], capture_output=True, text=True).stdout.lower() else []
        subprocess.run([cc, opt, *(strict if opt != '-O0' else ()), '-w', '-DCODRECOMP_X87_DOUBLE_SLOTS',
                        '-I' + str(ROOT / 'tools/recomp'), str(src), '-lm', *fnlevel_diff.STACK, '-o', str(exe)], check=True)
        run = subprocess.run([str(exe), str(data)], capture_output=True, text=True)
    lines = run.stdout.splitlines()
    if run.returncode or len(lines) != len(runs):
        raise AssertionError(f'translation rc={run.returncode} after {len(lines)} of {len(runs)}: {lines[-1:]}')
    out = []
    for line in lines:
        v = [int(x, 16) for x in line.split()]
        out.append((v[0], v[1], v[2], v[3:]))
    return out


def st(k):
    return ('r', SLOTS[k], 10)


class RewriteTests(unittest.TestCase):
    INSN = (0x10, 2, [('COPY', ('r', 0x10ac, 4), [('c', 0x10, 4)]), ('ROUND', st(0), [st(0)])])

    def test_only_the_listed_instruction_changes(self):
        other = (0x20, *self.INSN[1:])
        out, ops = pcode2c.rounding_control([self.INSN, other], {3: 'fsin'}, [0x10])
        self.assertEqual(ops[4], 'frndint_rc')
        self.assertEqual(out[0][2][1], ('CALLOTHER', st(0), [('c', 4, 4), st(0), ('r', 0x10a0, 2)]))
        self.assertEqual(out[1], other)

    def test_without_addresses_nothing_changes(self):
        insns, ops = [self.INSN], {}
        self.assertEqual(pcode2c.rounding_control(insns, ops, ()), (insns, ops))

    def test_fistp_keeps_its_temporary(self):
        t, i = ('u', 0x100, 10), ('u', 0x120, 4)
        fistp = (0x10, 3, [('ROUND', t, [st(0)]), ('COPY', st(0), [st(1)]), ('TRUNC', i, [t])])
        out, _ = pcode2c.rounding_control([fistp], {}, [0x10])
        self.assertEqual(out[0][2], [('CALLOTHER', t, [('c', 1, 4), st(0), ('r', 0x10a0, 2)]), *fistp[2][1:]])

    def test_refuses_anything_but_a_frndint_or_fist(self):
        with self.assertRaises(ValueError):
            pcode2c.rounding_control([self.INSN], {}, [0x11])
        other = (0x10, 2, [('ROUND', ('u', 0x100, 10), [st(0)])])  # FPREM1: not stored as an integer
        with self.assertRaises(ValueError):
            pcode2c.rounding_control([other], {}, [0x10])


@unittest.skipUnless(unicorn and find_cc(), 'needs unicorn and a C compiler')
class SyntheticTests(unittest.TestCase):
    """fldcw [esp+4]; fld qword [esp+8]; frndint; ret, for the four rounding modes"""
    BASE = 0x400000
    CODE = bytes.fromhex('d96c2404 dd442408 d9fc c3')

    def insns(self):
        esp, space = ('r', 0x10, 4), ('c', 0x1a1, 8)
        a, w, d = ('u', 0x100, 4), ('u', 0x110, 2), ('u', 0x120, 8)
        push = [('COPY', ('u', 0x200, 10), [st(7)])] + [('COPY', st(k + 1), [st(k)]) for k in range(6, -1, -1)]
        b = self.BASE
        return [(b, 4, [('INT_ADD', a, [esp, ('c', 4, 4)]), ('LOAD', w, [space, a]), ('COPY', ('r', 0x10a0, 2), [w])]),
                (b + 4, 4, [('INT_ADD', a, [esp, ('c', 8, 4)]), *push, ('LOAD', d, [space, a]),
                            ('FLOAT2FLOAT', st(0), [d])]),
                (b + 8, 2, [('ROUND', st(0), [st(0)])]),
                (b + 10, 1, [('LOAD', ('r', 0x284, 4), [space, esp]), ('INT_ADD', esp, [esp, ('c', 4, 4)]),
                             ('RETURN', None, [('r', 0x284, 4)])])]

    def compare(self, addrs, opt):
        runs = [(0x027f, (0x027f | rc << 10, v & 0xffffffff, v >> 32)) for rc in range(4) for v in values()]
        x86 = unicorn_runs(self.CODE, self.BASE, self.BASE, runs)
        insns, userops = pcode2c.rounding_control(self.insns(), {}, addrs)
        image = self.CODE + bytes(0x1000 - len(self.CODE))
        ours = translated_runs(find_cc(), insns, userops, [self.BASE], image, self.BASE, self.BASE, runs, opt)
        return [i // 400 for i, (a, b) in enumerate(zip(x86, ours)) if a != b]

    def test_every_rounding_mode_matches_x86(self):
        for opt in ('-O0', '-O2'):
            self.assertEqual(self.compare([self.BASE + 8], opt), [], opt)

    def test_fistp_matches_x86(self):
        """fldcw [esp+4]; fld qword [esp+8]; fistp dword [esp+8]; fild dword [esp+8]; ret (_ftol truncates this way)"""
        code, b = bytes.fromhex('d96c2404 dd442408 db5c2408 db442408 c3'), self.BASE
        esp, space, a = ('r', 0x10, 4), ('c', 0x1a1, 8), ('u', 0x100, 4)
        t, i, j = ('u', 0x140, 10), ('u', 0x160, 4), ('u', 0x170, 4)
        head = self.insns()
        push = [('COPY', ('u', 0x200, 10), [st(7)])] + [('COPY', st(k + 1), [st(k)]) for k in range(6, -1, -1)]
        code_insns = [*head[:2],
                      (b + 8, 4, [('INT_ADD', a, [esp, ('c', 8, 4)]), ('ROUND', t, [st(0)]),
                                  *[('COPY', st(k), [st(k + 1)]) for k in range(7)], ('TRUNC', i, [t]),
                                  ('STORE', None, [space, a, i])]),
                      (b + 12, 4, [('INT_ADD', a, [esp, ('c', 8, 4)]), *push, ('LOAD', j, [space, a]),
                                   ('INT2FLOAT', st(0), [j])]),
                      (b + 16, 1, head[3][2])]
        vals = [v for v in values() if abs(f64(v)) < 2147483646]  # out of range: 0x80000000, checked elsewhere
        runs = [(0x027f, (0x027f | rc << 10, v & 0xffffffff, v >> 32)) for rc in range(4) for v in vals]
        x86 = unicorn_runs(code, b, b, runs)
        image = code + bytes(0x1000 - len(code))
        for addrs, opt in (([b + 8], '-O0'), ([b + 8], '-O2'), ([], '-O0')):
            insns, userops = pcode2c.rounding_control(code_insns, {}, addrs)
            ours = translated_runs(find_cc(), insns, userops, [b], image, b, b, runs, opt)
            wrong = [k // len(vals) for k, (p, q) in enumerate(zip(x86, ours)) if p != q]
            if addrs:
                self.assertEqual(wrong, [], opt)
            else:
                self.assertNotIn(0, wrong)
                self.assertTrue(all(wrong.count(rc) > 50 for rc in (1, 2, 3)))

    def test_fprem_is_the_exact_remainder(self):
        """fld y; fld x; 1: fprem(1); fnstsw ax; test ah, 4; jnz 1b; fstp st(1); ret

        Against math.fmod/remainder, equal to a real x86 CPU in 2,000,000 cases each (2027-01-02); the
        FPREM of Unicorn 2.1 works in binary64 and is inexact, so it is not used here."""
        b, esp, space, a = self.BASE, ('r', 0x10, 4), ('c', 0x1a1, 8), ('u', 0x100, 4)
        push = [('COPY', ('u', 0x200, 10), [st(7)])] + [('COPY', st(k + 1), [st(k)]) for k in range(6, -1, -1)]
        d, t = ('u', 0x120, 8), ('u', 0x140, 10)

        def fld(at, k):
            return at, 4, [('INT_ADD', a, [esp, ('c', k, 4)]), *push, ('LOAD', d, [space, a]), ('FLOAT2FLOAT', st(0), [d])]
        rng = random.Random(3)
        runs = []
        for _ in range(400):
            x, y = (rng.uniform(-1, 1) * 2 ** rng.randrange(-5, top) for top in (90, 12))
            runs.append((0x027f, struct.unpack('<4I', struct.pack('<2d', x, y))))
        for name, byte, middle in (('fprem', 0xf8, 'TRUNC'), ('fprem1', 0xf5, 'ROUND')):
            code = bytes.fromhex('dd44240c dd442404 d9%02x dfe0 f6c404 75f7 ddd9 c3' % byte)
            insns = [fld(b, 12), fld(b + 4, 4),
                     (b + 8, 2, [('FLOAT_DIV', t, [st(0), st(1)]), (middle, t, [t]), ('FLOAT_MULT', t, [t, st(1)]),
                                 ('FLOAT_SUB', st(0), [st(0), t])]),
                     (b + 10, 2, [('COPY', ('r', 0, 2), [('r', 0x10a2, 2)])]),
                     (b + 12, 3, [('INT_AND', ('u', 0x180, 1), [('r', 1, 1), ('c', 4, 1)]),
                                  ('INT_EQUAL', ('r', 0x206, 1), [('u', 0x180, 1), ('c', 0, 1)])]),
                     (b + 15, 2, [('BOOL_NEGATE', ('u', 0x181, 1), [('r', 0x206, 1)]),
                                  ('CBRANCH', None, [('m', b + 8, 4), ('u', 0x181, 1)])]),
                     (b + 17, 2, [('COPY', st(k), [st(k)] if k else [st(0)]) for k in range(1)]
                      + [('COPY', st(1), [st(0)])] + [('COPY', st(k), [st(k + 1)]) for k in range(7)]),
                     (b + 19, 1, self.insns()[3][2])]
            exact = [getattr(math, {'fprem': 'fmod', 'fprem1': 'remainder'}[name])(
                *struct.unpack('<2d', struct.pack('<4I', *w))) for _, w in runs]
            fixed, userops = pcode2c.fprem(insns, {})
            self.assertEqual(list(userops.values()), [name])
            for opt in ('-O0', '-O2'):
                ours = translated_runs(find_cc(), fixed, userops, [b], code + bytes(0x1000 - len(code)), b, b, runs, opt)
                self.assertEqual([(r, f64(q[0])) for r, q in zip(exact, ours) if bits(r) != q[0]][:3], [], (name, opt))

    def test_the_check_sees_the_old_translation(self):
        wrong = self.compare([], '-O0')
        self.assertNotIn(0, wrong)  # round to nearest was right
        for rc in (1, 2, 3):
            self.assertGreater(wrong.count(rc), 100, rc)


def real_module(module):
    from pe_inspect import PEFile
    pe = PEFile(regenerate.find_binary(GAME_DIR, regenerate.MODULES[module][0]))
    insns, userops, funcs = pcode2c.parse(PCODE_DIR / f'{module}.pcode')
    image = bytearray(pe.size_of_image)
    for s in pe.sections:
        raw = pe.data[s.raw_offset:s.raw_offset + min(s.raw_size, s.virtual_size)]
        image[s.virtual_address:s.virtual_address + len(raw)] = raw
    return pe, insns, userops, funcs, image


def closure(insns, start, stop):
    """instructions reachable from `start` by direct flow and calls, without entering `stop`"""
    at = {a: (n, ops) for a, n, ops in insns}
    seen, todo = set(), [start]
    while todo:
        a = todo.pop()
        if a in seen or a in stop or a not in at:
            continue
        seen.add(a)
        n, ops = at[a]
        last = ops[-1][0] if ops else ''
        todo += [i[0][1] for m, _, i in ops if m in ('CALL', 'BRANCH', 'CBRANCH') and i[0][0] != 'c']
        if last not in ('BRANCH', 'RETURN', 'BRANCHIND'):
            todo.append(a + n)
    return seen


@unittest.skipUnless(unicorn and find_cc() and all((PCODE_DIR / f'{m}.pcode').is_file() for m in REAL)
                     and GAME_DIR.is_dir(), 'needs the private game and p-code')
class RealFunctionTests(unittest.TestCase):
    def check(self, module):
        pe, insns, userops, funcs, image = real_module(module)
        base, wrong_before = pe.image_base, {}
        # errno lives in thread data (TlsGetValue): both sides get `mov eax, OUT+16; ret` instead
        errno = errno_function(insns, funcs, REAL[module][0])
        stub_code = b'\xb8' + struct.pack('<I', OUT + 16) + b'\xc3'
        stub = [(errno, 5, [('COPY', ('r', 0, 4), [('c', OUT + 16, 4)])]),
                (errno + 5, 1, [('LOAD', ('r', 0x284, 4), [('c', 0x1a1, 8), ('r', 0x10, 4)]),
                                ('INT_ADD', ('r', 0x10, 4), [('r', 0x10, 4), ('c', 4, 4)]),
                                ('RETURN', None, [('r', 0x284, 4)])])]
        frndint = pcode2c.parse_addresses(regenerate.CRT_ROUNDING[module])
        for name, start in zip(('floor', 'ceil', 'modf'), REAL[module]):
            if start is None:
                continue
            keep = closure(insns, start, {errno})
            self.assertTrue(set(frndint) <= keep)
            # FLD m64 quiets a signalling NaN on a real CPU (and in the translation); Unicorn 2.1.4
            # leaves it signalling, so the functions take another error path there (same ST0)
            runs = [(cw, (v & 0xffffffff, v >> 32, OUT)) for cw in (0x027f, 0x037f)
                    for v in values() if not signalling(v)]
            x86 = unicorn_runs(image, base, start, runs, [(errno, stub_code)])
            code = sorted([x for x in insns if x[0] in keep] + stub)
            present = {x[0] for x in code}
            entries = [f for f in funcs if f in present] + [start, errno]
            for fixed in (True, False):
                ci, uo = pcode2c.rounding_control(code, userops, frndint if fixed else ())
                for opt in ('-O0', '-O2') if fixed else ('-O2',):
                    ours = translated_runs(find_cc(), ci, uo, entries, image, base, start, runs, opt)
                    diff = [i for i, (a, b) in enumerate(zip(x86, ours)) if a != b]
                    if fixed:
                        self.assertEqual(diff, [], (module, name, opt, [(hex(runs[i][1][1]), x86[i], ours[i])
                                                                       for i in diff[:3]]))
                    else:
                        wrong_before[name] = len(diff)
        for name, n in wrong_before.items():
            self.assertGreater(n, 200, (module, name))  # of 796: the old translation fails this test
        print(module, 'wrong of 796 without the option:', wrong_before)

    def test_codsp(self):
        self.check('codsp')

    def test_gamex86(self):
        self.check('gamex86')

    def test_cgamex86(self):
        self.check('cgamex86')

    def test_uix86(self):
        self.check('uix86')


def errno_function(insns, funcs, floor):
    """__errno: the callee of __handle_qnan1 right before it stores EDOM (mov dword [eax], 0x21)"""
    order = [a for a, _, _ in insns]
    index = {a: i for i, a in enumerate(order)}
    reach = sorted(closure(insns, floor, ()))
    for a in reach:
        ops = insns[index[a]][2]
        if any(m == 'STORE' and i[-1][0] == 'u' for m, _, i in ops) and any(
                m == 'COPY' and i[0] == ('c', 0x21, 4) for m, _, i in ops):
            prev = insns[index[a] - 1][2]
            for m, _, i in prev:
                if m == 'CALL' and i[0][0] != 'c':
                    return i[0][1]
    raise AssertionError('__errno not found')


if __name__ == '__main__':
    unittest.main()
