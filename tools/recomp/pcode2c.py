#!/usr/bin/env python3
"""Static recompiler prototype: Ghidra raw p-code (ExportPcode.java) -> portable C.

Every guest instruction becomes a labelled block of C statements operating on
the register (R), unique (U) and guest RAM spaces. Control flow is a whole-
program state machine: direct branches inside a chunk are gotos, anything else
sets PC and returns to the dispatcher in recomp_rt.c. CALL/RETURN are plain
jumps because the p-code already pushes/pops the guest return address.

The generated C is derived from proprietary code: write it under recomp_out/.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pe_inspect import PEFile  # noqa: E402
from flag_liveness import dead_flag_writes, dead_flag_writes_module, X87_STATUS
from temp_liveness import dead_unique_writes
from register_liveness import dead_arch_register_writes
from x87_virtual_stack import (VirtualStack, eligible as x87_eligible,
                               slot_index as x87_slot, touches_stack as x87_touches,
                               uses_stack as x87_uses, IDENTITY as X87_IDENTITY,
                               is_identity as x87_is_identity, feasible as x87_feasible)
from function_map import build_function_map, write_function_map, scan_pcode_provenance

CHUNK = 1500

# Two disjoint original-body intervals within CoDSP p0. The adjacent p1
# hot body has private x87/FCOM patches, so it is intentionally excluded.
HOT_CODSP_DEAD_REGISTER_RANGES = (
    (0x004196F0, 0x00419779),
    (0x00419780, 0x00419ED6),
)
HOT_CODSP_PCODE_SHA256 = (
    '8b2c13b97303d180308cd6944ea96b3fa0863807ed4c4c8a4ec1edf93c2f2c53'
)


def rel(off: int) -> int:
    """Signed relative p-code branch offset (Ghidra prints it as unsigned 64-bit)."""
    return off - (1 << 64) if off >= 1 << 63 else off


def parse(path: Path):
    insns, userops, funcs = [], {}, []
    cur = None
    for line in path.read_text().splitlines():
        tag = line[:1]
        if tag == 'I':
            _, a, n = line.split()
            cur = (int(a), int(n), [])
            insns.append(cur)
        elif tag == 'P':
            parts = line.split()
            vns = [None if v == '-' else (lambda s: (s[0], int(s[1], 16), int(s[2])))(v.split(':'))
                   for v in parts[2:]]
            cur[2].append((parts[1], vns[0], vns[1:]))
        elif tag == 'U':
            _, i, name = line.split(maxsplit=2)
            userops[int(i)] = name
        elif tag == 'F':
            funcs.append(int(line.split()[1]))
    insns.sort()
    return insns, userops, funcs


X87_CW = ('r', 0x10a0, 2)  # FPUControlWord in Ghidra's register space
X87_SW = ('r', 0x10a2, 2)  # FPUStatusWord
FRNDINT_RC = 'frndint_rc'  # userop added by rounding_control


def parse_addresses(spec):
    """'0x525207,0x525300' -> [0x525207, 0x525300]"""
    return [int(v, 16) for v in re.split(r'[,\s]+', spec or '') if v]


def rounding_control(insns, userops, addrs):
    """(insns, userops) with the FRNDINT or FIST(P) at each address rounding as the control word says.

    Ghidra's ROUND has no rounding mode, so both are always translated as
    round-to-nearest. That is what the game code runs with, but the MSVC
    floor/ceil/modf load a control word with another RC first. Only the FRNDINT
    they run needs this; every other one keeps ROUND. The FISTP case is _ftol of
    msvcr70.dll, which truncates by loading RC = 3 (it gave 3 for 2.7), and D3DX.
    """
    addrs = set(addrs)
    if not addrs:
        return insns, userops
    op = max(userops, default=0) + 1
    out, done = [], set()
    for addr, length, ops in insns:
        if addr in addrs:
            rounds = [i for i, (mn, _, _) in enumerate(ops) if mn == 'ROUND']
            _, dst, src = ops[rounds[0]] if len(rounds) == 1 else (None, None, [None])
            fist = dst and dst[0] == 'u' and any(mn == 'TRUNC' and ins[0] == dst for mn, _, ins in ops[rounds[0]:])
            if src[0] is None or src[0][:2] != ('r', 0x1100) or not (src[0] == dst or fist):
                raise ValueError(f'{addr:x} is not a FRNDINT or FIST')
            ops = [*ops[:rounds[0]], ('CALLOTHER', dst, [('c', op, 4), src[0], X87_CW]), *ops[rounds[0] + 1:]]
            done.add(addr)
        out.append((addr, length, ops))
    if done != addrs:
        raise ValueError('no instruction at ' + ', '.join(f'{a:x}' for a in sorted(addrs - done)))
    return out, {**userops, op: FRNDINT_RC}


def fprem(insns, userops):
    """(insns, userops) with every FPREM and FPREM1 computing the remainder and clearing C2.

    Ghidra writes FPREM as DIV, TRUNC, MULT, SUB, where TRUNC leaves an integer in
    the temporary that MULT reads as a float, and FPREM1 the same with ROUND (loses
    every bit for a large quotient). Neither touches C2, so the `fprem; fnstsw ax;
    sahf; jp` loop of the C library never ended. The quotient bits in C0, C3 and C1
    are left at 0 (no CRT reads them).
    """
    op, out, used = max(userops, default=0) + 1, [], set()
    a, b = ('r', 0x1100, 10), ('r', 0x1110, 10)
    for addr, length, ops in insns:
        for i in range(len(ops) - 3):
            (m0, t, in0), (m1, t1, in1), (m2, t2, in2), (m3, dst, in3) = ops[i:i + 4]
            if ((m0, m2, m3) == ('FLOAT_DIV', 'FLOAT_MULT', 'FLOAT_SUB') and m1 in ('TRUNC', 'ROUND')
                    and t == t1 == t2 and [*in0] == [a, b] and [*in1] == [t] and [*in2] == [t, b]
                    and [*in3] == [a, t] and dst == a):
                k = m1 == 'ROUND'
                used.add(k)
                ops = [*ops[:i], ('CALLOTHER', a, [('c', op + k, 4), a, b]),
                       *(('COPY', ('r', c, 1), [('c', 0, 1)]) for c in range(0x1090, 0x1094)),
                       ('INT_AND', X87_SW, [X87_SW, ('c', 0xb8ff, 2)]), *ops[i + 4:]]
                break
        out.append((addr, length, ops))
    return out, {**userops, **{op + k: ('fprem', 'fprem1')[k] for k in used}}


def temporary_layout(ops):
    """Compact byte aliases, only when each read is defined on every entry path.

    Relative p-code branches can bypass writes or loop inside an instruction.
    Unproven inputs require the module's original global unique space.
    """
    count = len(ops)
    reads, writes, successors = [], [], []
    for i, (mn, out, inputs) in enumerate(ops):
        reads.append({b for v in inputs if v and v[0] == 'u'
                      for b in range(v[1], v[1] + v[2])})
        writes.append(set(range(out[1], out[1] + out[2]))
                      if out and out[0] == 'u' else set())
        edges = [i + 1] if i + 1 < count else []
        if mn in ('BRANCH', 'CALL', 'CBRANCH'):
            target = i + rel(inputs[0][1]) if inputs[0][0] == 'c' else -1
            branch = [target] if 0 <= target < count else []
            edges = edges + branch if mn == 'CBRANCH' else branch
        elif mn in ('BRANCHIND', 'CALLIND', 'RETURN'):
            edges = []
        successors.append(edges)
    universe = set().union(*reads, *writes)
    if not universe:
        return {}
    reachable, pending = set(), [0]
    while pending:
        i = pending.pop()
        if i in reachable or i >= count:
            continue
        reachable.add(i)
        pending.extend(successors[i])
    predecessors = [[] for _ in ops]
    for i in reachable:
        for target in successors[i]:
            predecessors[target].append(i)
    defined = [set(universe) for _ in ops]
    defined[0] = set()
    changed = True
    while changed:
        changed = False
        for i in sorted(reachable):
            before = (set.intersection(*(defined[p] | writes[p] for p in predecessors[i]))
                      if i and predecessors[i] else set())
            if before != defined[i]:
                defined[i] = before
                changed = True
    if any(not reads[i] <= defined[i] for i in reachable):
        return None
    return {byte: i for i, byte in enumerate(sorted(universe))}


# Only this profiled CoDSP 1.5 geometry body is eligible.
# Other modules, instructions, control-flow and overlapping register views
# retain the original store/load sequence exactly.
HOT_CODSP_REGISTER_CACHE_RANGES = (
    # This body is in original CoDSP p0, which has no unrelated private
    # source-level hot patches. Do not rewrite p1's FCOM/NaN experiments.
    (0x004196F0, 0x00419ED6),
)
# Only instructions whose side effects are completely modelled by Gen.op.
# Unknown CALLOTHER/unsupported operations can inspect R or abort.
CACHE_SAFE_OPS = frozenset({
    'COPY', 'LOAD', 'STORE',
    'INT_ADD', 'INT_SUB', 'INT_MULT', 'INT_AND', 'INT_OR', 'INT_XOR',
    'INT_LEFT',
    'INT_RIGHT', 'INT_SRIGHT', 'INT_EQUAL', 'INT_NOTEQUAL',
    'INT_LESS', 'INT_LESSEQUAL', 'INT_SLESS', 'INT_SLESSEQUAL',
    'INT_CARRY', 'INT_SCARRY', 'INT_SBORROW', 'INT_ZEXT',
    'INT_SEXT', 'INT_NEGATE', 'INT_2COMP', 'BOOL_NEGATE',
    'BOOL_AND', 'BOOL_OR', 'BOOL_XOR', 'PIECE', 'SUBPIECE',
    'POPCOUNT', 'FLOAT_ADD', 'FLOAT_SUB', 'FLOAT_MULT',
    'FLOAT_DIV', 'FLOAT_EQUAL', 'FLOAT_NOTEQUAL', 'FLOAT_LESS',
    'FLOAT_LESSEQUAL', 'FLOAT_NAN', 'FLOAT_NEG', 'FLOAT_ABS',
    'FLOAT_SQRT', 'FLOAT_CEIL', 'FLOAT_FLOOR', 'ROUND',
    'FLOAT2FLOAT', 'INT2FLOAT', 'TRUNC'
})


def instruction_register_cache(ops, removed=frozenset()):
    """Select whole, disjoint register varnodes in one linear p-code instruction.

    Avoid all internal control flow and CALLOTHER (may observe the live R
    array). Overlapping architectural views are never cached. The cache is
    flushed at *each instruction boundary*, including chunk exit/fallthrough.
    Return: selected varnodes -> (needs_input_load, needs_final_store).
    """
    if not ops or any(mn not in CACHE_SAFE_OPS
                      for mn, _, _ in ops):
        return {}
    used = {}
    for i, (_, out, inputs) in enumerate(ops):
        if i in removed:
            continue
        # Inputs are consumed before the corresponding p-code output.
        for v in inputs:
            if v is not None and v[0] == 'r':
                rec = used.setdefault(v, [0, False, False])
                rec[0] += 1
                if not rec[2]:
                    rec[1] = True
        if out is not None and out[0] == 'r':
            rec = used.setdefault(out, [0, False, False])
            rec[0] += 1
            rec[2] = True
    chosen = {}
    for reg, (occurrences, needs_load, wrote) in used.items():
        if not (1 <= reg[2] <= 16 and occurrences >= 2):
            continue
        if any(reg != other and
               reg[1] < other[1] + other[2] and
               other[1] < reg[1] + reg[2] for other in used):
            continue
        chosen[reg] = (needs_load, wrote)
    return chosen


class Gen:
    def __init__(self, userops):
        self.userops = userops
        self.unsupported = {}
        self.temp_offsets = None
        self.reg_cache = {}
        self.x87 = None  # VirtualStack while emitting a renamed-stack instruction
        self.pre = []    # statements that must precede the current op (materialization)
        self.f_safe = False
        self.dslots = False  # --x87-double-slots: x87 values are binary64 (see _xv)
        self.rep_fast = False  # --rep-string-fast (see rep_prefix)
        self.rep_fast_sites = set()  # addresses that got a rep_prefix
        # --x87-vstack-cfg: the renamed x87 stack follows direct control flow
        # (emit_virtual_stack_cfg); x87_canonical: addresses kept canonical.
        self.x87_cfg = Gen.x87_cfg_default
        self.x87_canonical = Gen.x87_canonical_default

    # Defaults for generators made elsewhere (fnlevel units build their own
    # Gen): x87_cfg_default = True turns --x87-vstack-cfg on for them too.
    x87_cfg_default = False
    x87_canonical_default = frozenset()

    def rep_prefix(self, addr, length, ops):
        """C block run on entry to a REP MOVS/STOS instruction (--rep-string-fast), or None.

        With ECX*size >= REP_MIN_BYTES, DF == 0 and contiguous guest ranges it does all
        iterations at once: memmove of ECX*size bytes (only when the
        destination starts at or below the source or past its end, where the
        p-code's forward element-by-element copy reads no byte it already
        wrote) or a fill with the element, then ESI/EDI advanced by
        ECX*size and ECX = 0, exactly as the loop leaves them. The
        instruction's own p-code follows unchanged: it sees ECX == 0 and
        continues at the next instruction, or runs the element loop when the
        block did nothing (DF set, overlap, a range that wraps, a short count).
        The element loop's back edge skips the block (rep_label).
        """
        shape = rep_string_shape(addr, length, ops)
        if shape is None:
            return None
        kind, size, value = shape
        self.rep_fast_sites.add(addr)
        R = lambda off, n=4: self.rd(('r', off, n))  # noqa: E731
        head = (f'{{ uint32_t rep_n=(uint32_t){R(0x4)}; uint64_t rep_b=(uint64_t)rep_n*{size}u; '
                f'if (rep_b>={REP_MIN_BYTES}u && !(uint32_t){R(0x20a, 1)}) {{ uint32_t rep_d=(uint32_t){R(0x1c)}; ')
        done = (self.wr(('r', 0x1c, 4), '(u128)(uint32_t)(rep_d+(uint32_t)rep_b)') + ' '
                + self.wr(('r', 0x4, 4), '(u128)0'))
        if kind == 'movs':
            done = self.wr(('r', 0x18, 4), '(u128)(uint32_t)(rep_s+(uint32_t)rep_b)') + ' ' + done
            return (head + f'uint32_t rep_s=(uint32_t){R(0x18)}; '
                    'if (REP_SPAN(rep_d,rep_b) && REP_SPAN(rep_s,rep_b)) { '
                    'uint8_t *rep_pd=G(rep_d); const uint8_t *rep_ps=G(rep_s); '
                    'if ((uintptr_t)rep_pd<=(uintptr_t)rep_ps || (uintptr_t)rep_pd-(uintptr_t)rep_ps>=rep_b) { '
                    f'memmove(rep_pd,rep_ps,(size_t)rep_b); {done} }} }} }} }}')
        t = f'uint{8 * size}_t'
        if size == 1:
            fill = 'memset(rep_pd,(int)rep_v,(size_t)rep_b);'
        else:
            splat = '0x' + '01' * size + ('u' if size <= 4 else 'ull')
            fill = (f'if (rep_v==({t})((rep_v&0xffu)*{splat})) memset(rep_pd,(int)(rep_v&0xffu),(size_t)rep_b); '
                    f'else for (uint32_t rep_i=0; rep_i<rep_n; rep_i++) memcpy(rep_pd+(size_t)rep_i*{size}u,&rep_v,{size});')
        return (head + 'if (REP_SPAN(rep_d,rep_b)) { '
                f'uint8_t *rep_pd=G(rep_d); {t} rep_v=({t}){self.rd(value)}; {fill} {done} }} }} }}')

    def _xv(self, v):
        """Double-slots x87 value: an ST slot or a 10-byte unique temporary.

        Stored as a binary64 in its first 8 bytes and never a signalling NaN,
        so it always equals f2d(<binary80 the default translation holds>,10).
        Other 10-byte varnodes (guest memory: FLD/FSTP m80, FSAVE/FRSTOR)
        keep raw binary80 bits and are converted at the copy.
        """
        return (self.dslots and v is not None and v[2] == 10
                and (v[0] == 'u' or x87_slot(v) is not None))

    def _dbase(self, v):
        if self.x87 is not None and (k := x87_slot(v)) is not None:
            return f'R+0x{self.x87.phys(k):x}'
        return self._raw(v)

    def _xcache(self, v):
        """Cache record for a renamed slot or 10-byte temporary, else None."""
        x = self.x87
        if x is None or not x.values:
            return None
        if (k := x87_slot(v)) is not None:
            return x.cache.get(x.loc[k])
        if v[0] == 'u' and v[2] == 10:
            return x.tcache.get(v)
        return None

    def _raw(self, v):
        sp, off, sz = v
        unique = f'T+{self.temp_offsets[off]}' if sp == 'u' and self.temp_offsets is not None else f'U+0x{off:x}'
        return {'r': f'R+0x{off:x}', 'u': unique, 'm': f'G(0x{off:x}u)'}[sp]

    def fval(self, v):
        """binary64 value of a float varnode, as f2d(rd(v),size) would return."""
        rec = self._xcache(v)
        if rec is not None:
            return rec[0] if rec[2] else f'x87_q({rec[0]})'
        if self._xv(v):
            return f'f2d(rd({self._dbase(v)},8),8)'
        return f'f2d({self.rd(v)},{v[2]})'

    def rd(self, v):
        if v[0] == 'r' and v in self.reg_cache:
            return self.reg_cache[v]
        if self._xv(v):
            # Bit-level view of a double-slots value: the binary80 the
            # default translation stores for it (cached values are quiet).
            return f'd2f({self.fval(v)},10)'
        rec = self._xcache(v)
        if rec is not None and rec[1]:
            # Bit-level read: store the exact binary80 the original would hold.
            base = (f'R+0x{self.x87.phys(x87_slot(v)):x}' if x87_slot(v) is not None
                    else self._raw(v))
            self.pre.append(f'wr({base},10,d2f({rec[0]},10));')
            rec[1] = False
        if self.x87 is not None and (k := x87_slot(v)) is not None:
            return f'rd(R+0x{self.x87.phys(k):x},10)'
        sp, off, sz = v
        if sp == 'c':
            return f'(u128)0x{off & ((1 << (8 * min(sz, 8))) - 1):x}ULL'
        unique = f'T+{self.temp_offsets[off]}' if sp == 'u' and self.temp_offsets is not None else f'U+0x{off:x}'
        base = {'r': f'R+0x{off:x}', 'u': unique, 'm': f'G(0x{off:x}u)'}[sp]
        return f'rd({base},{sz})'

    def wr(self, v, expr):
        if v[0] == 'r' and v in self.reg_cache:
            return f'{self.reg_cache[v]}=mask({expr},{v[2]});'
        if self._xv(v):
            return self._wr_xv(v, expr)
        x = self.x87
        if x is not None and x.values and (x87_slot(v) is not None or (v[0] == 'u' and v[2] == 10)) \
                and expr.startswith('d2f(') and expr.endswith(',10)'):
            var = x.new_var()
            rec = [var, True, self.f_safe]
            if (k := x87_slot(v)) is not None:
                p = x.dest(k)
                x.cache[(p - 0x1100) // 16] = rec
            else:
                x.tcache[v] = rec
            return f'{var}={expr[4:-4]};'
        if x is not None and v[0] == 'u' and v[2] == 10:
            x.tcache.pop(v, None)
        if x is not None and (k := x87_slot(v)) is not None:
            return f'wr(R+0x{x.dest(k):x},10,{expr});'
        sp, off, sz = v
        unique = f'T+{self.temp_offsets[off]}' if sp == 'u' and self.temp_offsets is not None else f'U+0x{off:x}'
        base = {'r': f'R+0x{off:x}', 'u': unique, 'm': f'G(0x{off:x}u)'}[sp]
        return f'wr({base},{sz},{expr});'

    def _wr_xv(self, v, expr):
        """Store to a double-slots x87 value: a double, quieted when needed."""
        if expr.startswith('d2f(') and expr.endswith(',10)'):
            e = expr[4:-4] if self.f_safe else f'x87_q({expr[4:-4]})'
        else:
            e = f'f2d({expr},10)'  # raw binary80 bits (FLD m80, FRSTOR, integer ops)
        x = self.x87
        if x is not None and x.values:
            var = x.new_var()
            rec = [var, True, True]
            if (k := x87_slot(v)) is not None:
                x.cache[(x.dest(k) - 0x1100) // 16] = rec
            else:
                x.tcache[v] = rec
            return f'{var}={e};'
        if x is not None and (k := x87_slot(v)) is not None:
            return f'wr(R+0x{x.dest(k):x},8,d2f({e},8));'
        return f'wr({self._raw(v)},8,d2f({e},8));'

    FLOAT_ONLY = frozenset({'FLOAT_ADD', 'FLOAT_SUB', 'FLOAT_MULT', 'FLOAT_DIV', 'FLOAT_EQUAL',
                            'FLOAT_NOTEQUAL', 'FLOAT_LESS', 'FLOAT_LESSEQUAL', 'FLOAT_NAN',
                            'FLOAT_NEG', 'FLOAT_ABS', 'FLOAT_SQRT', 'FLOAT_CEIL', 'FLOAT_FLOOR',
                            'ROUND', 'FLOAT2FLOAT', 'TRUNC'})
    # Results of these are never signalling NaNs (binary64 hardware arithmetic,
    # integer conversion, binary32->binary64 widening quiets).
    QUIET_RESULT = frozenset({'FLOAT_ADD', 'FLOAT_SUB', 'FLOAT_MULT', 'FLOAT_DIV', 'FLOAT_SQRT',
                              'FLOAT_CEIL', 'FLOAT_FLOOR', 'ROUND', 'INT2FLOAT'})

    def op(self, mnem, out, ins, jump, rel_label):
        self.pre = []
        body = self._op(mnem, out, ins, jump, rel_label)
        pre, self.pre = self.pre, []
        return ' '.join(pre + [body]) if pre else body

    def _op(self, mnem, out, ins, jump, rel_label):
        x = self.x87
        if x is not None and mnem == 'COPY' and x87_slot(out) is not None \
                and x87_slot(ins[0]) is not None:
            x.alias(x87_slot(out), x87_slot(ins[0]))  # no read: nothing to materialize
            return ';'
        if x is not None and x.values and mnem == 'COPY' and out is not None:
            src = self._xcache(ins[0])
            if src is not None and (x87_slot(ins[0]) is None or x87_slot(out) is None):
                # slot<->temp copy of a cached value: share the double, write nothing.
                if (k := x87_slot(out)) is not None:
                    p = x.dest(k)
                    x.cache[(p - 0x1100) // 16] = [src[0], True, src[2]]
                    return ';'
                if out[0] == 'u' and out[2] == 10:
                    x.tcache[out] = [src[0], True, src[2]]
                    return ';'
        self.f_safe = mnem in self.QUIET_RESULT or (
            mnem == 'FLOAT2FLOAT' and ins and ins[0][2] == 4)
        if self.dslots and not self.f_safe:
            # Double-slots values are never signalling NaNs; only a binary64
            # operand from elsewhere (FLD m64) can bring one in.
            args = ins[1:] if mnem == 'CALLOTHER' else ins
            self.f_safe = not any(v is not None and v[0] != 'c' and v[2] == 8
                                  and not self._xv(v) for v in args)
        lazy = x is not None and mnem in self.FLOAT_ONLY
        a = self.rd(ins[0]) if ins and ins[0] and not lazy else None
        b = self.rd(ins[1]) if len(ins) > 1 and not lazy else None
        osz = out[2] if out else 0
        isz = ins[0][2] if ins else 0
        m = lambda e: f'mask({e},{osz})'  # noqa: E731
        sa = lambda x, n: f'sx({x},{n})'  # noqa: E731
        bin_ops = {'INT_ADD': '+', 'INT_SUB': '-', 'INT_MULT': '*', 'INT_AND': '&',
                   'INT_OR': '|', 'INT_XOR': '^'}
        cmp_ops = {'INT_EQUAL': '==', 'INT_NOTEQUAL': '!=', 'INT_LESS': '<', 'INT_LESSEQUAL': '<='}
        scmp = {'INT_SLESS': '<', 'INT_SLESSEQUAL': '<='}
        fbin = {'FLOAT_ADD': '+', 'FLOAT_SUB': '-', 'FLOAT_MULT': '*', 'FLOAT_DIV': '/'}
        fcmp = {'FLOAT_EQUAL': '==', 'FLOAT_NOTEQUAL': '!=', 'FLOAT_LESS': '<', 'FLOAT_LESSEQUAL': '<='}
        fa = lambda i: (self.fval(ins[i]) if x is not None or self.dslots  # noqa: E731
                        else f'f2d({self.rd(ins[i])},{ins[i][2]})')

        if mnem == 'COPY':
            if self.x87 is not None and x87_slot(out) is not None and x87_slot(ins[0]) is not None:
                self.x87.alias(x87_slot(out), x87_slot(ins[0]))
                return ';'
            return self.wr(out, a)
        if mnem == 'LOAD':
            return self.wr(out, f'rd(G((uint32_t){b}),{osz})')
        if mnem == 'STORE':
            return f'wr(G((uint32_t){b}),{ins[2][2]},{self.rd(ins[2])});'
        if mnem in bin_ops:
            return self.wr(out, m(f'({a}{bin_ops[mnem]}{b})'))
        if mnem in ('INT_DIV', 'INT_REM'):
            return self.wr(out, m(f'({a}{"/" if mnem == "INT_DIV" else "%"}{b})'))
        if mnem in ('INT_SDIV', 'INT_SREM'):
            o = '/' if mnem == 'INT_SDIV' else '%'
            if isz <= 8 and ins[1][2] <= 8:
                left = f'(int64_t){sa(a, isz)}'
                right = f'(int64_t){sa(b, ins[1][2])}'
                expr = f'(u128)({left}{o}{right})'
                # The wide reference can represent MIN/-1. Native signed
                # division cannot, even when the eventual output is narrowed.
                if isz == 8:
                    overflow = '(u128)0' if o == '%' else '((u128)1<<63)'
                    expr = f'(({left}==INT64_MIN && {right}==-1) ? {overflow} : {expr})'
                return self.wr(out, m(expr))
            return self.wr(out, m(f'(u128)({sa(a, isz)}{o}{sa(b, ins[1][2])})'))
        if mnem == 'INT_LEFT':
            return self.wr(out, m(f'shl({a},{b})'))
        if mnem == 'INT_RIGHT':
            return self.wr(out, m(f'shr({a},{b})'))
        if mnem == 'INT_SRIGHT':
            return self.wr(out, m(f'sar({a},{b},{isz})'))
        if mnem in cmp_ops:
            return self.wr(out, f'(u128)({a}{cmp_ops[mnem]}{b})')
        if mnem in scmp:
            return self.wr(out, f'(u128)({sa(a, isz)}{scmp[mnem]}{sa(b, isz)})')
        if mnem == 'INT_CARRY':
            return self.wr(out, f'(u128)(mask({a}+{b},{isz})<{a})')
        if mnem == 'INT_SCARRY':
            return self.wr(out, f'scarry({a},{b},{isz})')
        if mnem == 'INT_SBORROW':
            return self.wr(out, f'sborrow({a},{b},{isz})')
        if mnem == 'INT_ZEXT':
            return self.wr(out, a)
        if mnem == 'INT_SEXT':
            return self.wr(out, m(f'(u128){sa(a, isz)}'))
        if mnem == 'INT_NEGATE':
            return self.wr(out, m(f'(~{a})'))
        if mnem == 'INT_2COMP':
            return self.wr(out, m(f'(-{a})'))
        if mnem == 'BOOL_NEGATE':
            return self.wr(out, f'(u128)!{a}')
        if mnem in ('BOOL_AND', 'BOOL_OR', 'BOOL_XOR'):
            o = {'BOOL_AND': '&', 'BOOL_OR': '|', 'BOOL_XOR': '^'}[mnem]
            return self.wr(out, f'(({a}{o}{b})&1)')
        if mnem == 'PIECE':
            return self.wr(out, m(f'(({a}<<{8 * ins[1][2]})|{b})'))
        if mnem == 'SUBPIECE':
            return self.wr(out, m(f'({a}>>{8 * ins[1][1]})'))
        if mnem == 'POPCOUNT':
            return self.wr(out, f'popc({a})')
        if mnem in fbin:
            return self.wr(out, f'd2f({fa(0)}{fbin[mnem]}{fa(1)},{osz})')
        if mnem in fcmp:
            return self.wr(out, f'(u128)({fa(0)}{fcmp[mnem]}{fa(1)})')
        if mnem == 'FLOAT_NAN':
            return self.wr(out, f'(u128)isnan({fa(0)})')
        if mnem in ('FLOAT_NEG', 'FLOAT_ABS', 'FLOAT_SQRT', 'FLOAT_CEIL', 'FLOAT_FLOOR', 'ROUND',
                    'FLOAT2FLOAT'):
            fn = {'FLOAT_NEG': '-', 'FLOAT_ABS': 'fabs', 'FLOAT_SQRT': 'sqrt', 'FLOAT_CEIL': 'ceil',
                  'FLOAT_FLOOR': 'floor', 'ROUND': 'nearbyint', 'FLOAT2FLOAT': ''}[mnem]
            return self.wr(out, f'd2f({fn}({fa(0)}),{osz})')
        if mnem == 'INT2FLOAT':
            return self.wr(out, f'd2f((double){sa(a, isz)},{osz})')
        if mnem == 'TRUNC':
            return self.wr(out, m(f'(u128)(__int128)ftrunc({fa(0)})'))
        if mnem == 'CALLOTHER':
            name = self.userops.get(ins[0][1], f'op{ins[0][1]}')
            if name == FRNDINT_RC:
                return self.wr(out, f'd2f(x87_{name}({fa(1)},(unsigned){self.rd(ins[2])}),{osz})')
            args = ', '.join(self.fval(v) if self.dslots else f'f2d({self.rd(v)},{v[2]})'
                             for v in ins[1:])
            if name in ('LOCK', 'UNLOCK'):
                return ';'  # lock-prefix markers: single guest thread, nothing to do
            if name == 'rdtsc':
                return self.wr(out, 'rdtsc_val()')
            if name in ('fsin', 'fcos', 'fptan', 'fpatan', 'fscale', 'fsqrt', 'f2xm1', 'fyl2x', 'frndint',
                        'fprem', 'fprem1', 'log2'):
                return self.wr(out, f'd2f(x87_{name}({args}),{osz})') if out else ';'
            if name.startswith('cpuid'):
                return self.wr(out, f'cpuid_ptr()') if out else ';'
            self.unsupported[name] = self.unsupported.get(name, 0) + 1
            return f'unsupported("{name}");'
        if mnem in ('BRANCH', 'CALL'):
            return jump(ins[0])
        if mnem == 'CBRANCH':
            return f'if ({b}) {{ {jump(ins[0])} }}'
        if mnem in ('BRANCHIND', 'CALLIND', 'RETURN'):
            return f'PC=(uint32_t){a}; goto dyn;'
        self.unsupported[mnem] = self.unsupported.get(mnem, 0) + 1
        return f'unsupported("{mnem}");'


EXIT_OPS = frozenset({'BRANCH', 'CALL', 'BRANCHIND', 'CALLIND', 'RETURN'})
# --rep-string-fast: below this many bytes the element loop is cheaper than the
# checks and the memmove call (A55: ~6 instructions per dword in the loop).
REP_MIN_BYTES = 32


def rep_label(lines, addr, lane, pre):
    """Insert rep_prefix text `pre` into one instruction's emitted lines.

    The p-code loops with `goto addr`: when that jump is a plain goto (no x87
    flush in front of it) it is retargeted to a label after the block, so the
    block runs once per entry, not once per element. Otherwise the block is
    re-checked every element (still exact: ECX is 0 after it ran).
    """
    back, label = f' goto L_{addr:x};', f'L_{addr:x}{lane}_rep'
    k = len(lines) - 1 - lines[::-1].index(back) if back in lines else None
    out = [' ' + pre]
    if k is not None:
        lines = lines[:k] + [f' goto {label};'] + lines[k + 1:]
        out.append(f' {label}:;')
    return out, lines

REP_SPAN_DEFAULT = (
    '#ifndef REP_SPAN',
    '#define REP_SPAN(a, n) ((uint64_t)(uint32_t)(a) + (uint64_t)(n) <= UINT64_C(0x100000000))',
    '#endif')


def _rep_pointer_step(ops, reg, size):
    """Ghidra's `old = reg; reg = reg + size - 2*size*DF` (5 ops); returns the old-value temporary."""
    if len(ops) != 5:
        return None
    (m0, o0, i0), (m1, o1, i1), (m2, o2, i2), (m3, o3, i3), (m4, o4, i4) = ops
    r, df = ('r', reg, 4), ('r', 0x20a, 1)
    if not (m0 == 'COPY' and o0 and o0[0] == 'u' and o0[2] == 4 and i0 == [r]
            and m1 == 'INT_ADD' and o1 and o1[0] == 'u' and o1[2] == 4 and i1 == [r, ('c', size, 4)]
            and m2 == 'INT_ZEXT' and o2 and o2[0] == 'u' and o2[2] == 4 and i2 == [df]
            and m3 == 'INT_MULT' and o3 and o3[0] == 'u' and o3[2] == 4 and i3 == [('c', 2 * size, 4), o2]
            and m4 == 'INT_SUB' and o4 == r and i4 == [o1, o3]
            and len({o0[1], o1[1], o2[1], o3[1]}) == 4):
        return None
    return o0


def rep_string_shape(addr, length, ops):
    """('movs'|'stos', element size, stored register or None) for Ghidra's
    REP MOVS/STOS p-code (32-bit addressing, ECX count), else None:

        z = ECX == 0; if (z) goto next; ECX = ECX - 1;
        d = EDI; EDI = EDI + size - 2*size*DF;
        [s = ESI; ESI = ESI + size - 2*size*DF; v = LOAD s; v2 = v]   (movs)
        [v2 = EAX/AX/AL]                                              (stos)
        STORE d, v2; goto addr
    """
    ops = [(mn, o, list(ins)) for mn, o, ins in ops]
    if len(ops) not in (11, 17):
        return None
    temps = sorted((o[1], o[1] + o[2]) for _, o, _ in ops if o is not None and o[0] == 'u')
    if any(a[1] > b[0] for a, b in zip(temps, temps[1:])):
        return None  # every temporary its own bytes: no value is clobbered behind the shape
    m0, o0, i0 = ops[0]
    if not (m0 == 'INT_EQUAL' and o0 and o0[0] == 'u' and o0[2] == 1 and i0 == [('r', 0x4, 4), ('c', 0, 4)]):
        return None
    m1, _, i1 = ops[1]
    if not (m1 == 'CBRANCH' and len(i1) == 2 and i1[0][:2] == ('m', addr + length) and i1[1] == o0):
        return None
    if ops[2] != ('INT_SUB', ('r', 0x4, 4), [('r', 0x4, 4), ('c', 1, 4)]):
        return None
    mb, _, ib = ops[-1]
    if not (mb == 'BRANCH' and len(ib) == 1 and ib[0][:2] == ('m', addr)):
        return None
    ms, os_, is_ = ops[-2]
    if not (ms == 'STORE' and os_ is None and len(is_) == 3 and is_[0][0] == 'c'):
        return None
    size = is_[2][2]
    if size not in (1, 2, 4) or is_[2][0] != 'u':
        return None
    d = _rep_pointer_step(ops[3:8], 0x1c, size)
    if d is None or is_[1] != d:
        return None
    if len(ops) == 11:
        mv, ov, iv = ops[8]
        if mv == 'COPY' and ov == is_[2] and iv == [('r', 0x0, size)]:
            return 'stos', size, ('r', 0x0, size)
        return None
    s = _rep_pointer_step(ops[8:13], 0x18, size)
    if s is None:
        return None
    (ml, ol, il), (mc, oc, ic) = ops[13], ops[14]
    if (ml == 'LOAD' and ol and ol[0] == 'u' and ol[2] == size and len(il) == 2 and il[0][0] == 'c'
            and il[1] == s and mc == 'COPY' and oc == is_[2] and ic == [ol]
            and len({d[1], s[1], ol[1], oc[1]}) == 4):
        return 'movs', size, None
    return None


JUMP_TABLE_REACH = 0x10000   # a case target lies this close to its `jmp`
JUMP_TABLE_MAX = 4096


def jump_table_address(ops):
    """Table address of an MSVC switch `jmp dword ptr [reg*4 + table]`, else None.

    Its p-code is exactly INT_MULT(reg, 4), INT_ADD(table, product),
    LOAD(product sum), BRANCHIND(loaded value).
    """
    if len(ops) != 4 or [mn for mn, _, _ in ops] != ['INT_MULT', 'INT_ADD', 'LOAD', 'BRANCHIND']:
        return None
    (_, mul, mul_in), (_, add, add_in), (_, load, load_in), (_, _, jump_in) = ops
    if (mul is None or add is None or load is None or len(mul_in) != 2 or mul_in[1] != ('c', 4, 4)
            or len(add_in) != 2 or len(load_in) != 2 or load_in[1] != add or jump_in[:1] != [load]):
        return None
    const = [v for v in add_in if v[0] == 'c']
    if len(const) != 1 or mul not in add_in:
        return None
    return const[0][1]


def jump_tables(insns, pe):
    """{address of the switch `jmp`: [case targets]} read from the binary.

    pcode2c sees a switch only as a BRANCHIND; its cases are dwords at the
    table address of the image (preferred base, as the p-code addresses). A
    table ends at the first dword that is not an instruction within
    JUMP_TABLE_REACH of its `jmp`, at the start of another table (MSVC puts a
    function's tables back to back) or at disassembled code. No bound check is
    parsed: a dword read past the real table that still names an instruction
    of the same code only adds an entry, which is never an error. Returns {}
    for a PE without image bytes (the synthetic PE of the test harnesses).
    """
    data = getattr(pe, 'data', None)
    if not data:
        return {}
    import struct
    index = {addr for addr, _, _ in insns}
    sites = {}
    for addr, _, ops in insns:
        table = jump_table_address(ops)
        if table is not None:
            sites[addr] = table
    starts = set(sites.values())
    out = {}
    for addr, table in sites.items():
        targets, p = [], table
        while len(targets) < JUMP_TABLE_MAX and p not in index and (p == table or p not in starts):
            try:
                off = pe.rva_to_offset((p - pe.image_base) & 0xffffffff)
            except ValueError:
                break
            if off + 4 > len(data):
                break
            v = struct.unpack_from('<I', data, off)[0]
            if v not in index or abs(v - addr) > JUMP_TABLE_REACH:
                break
            targets.append(v)
            p += 4
        out[addr] = targets
    return out


def entry_points(insns, function_entries=(), extra=(), pe=None):
    """Addresses where the dispatcher can enter translated code from outside.

    Inside a chunk, direct branches are gotos; the dispatcher only enters at:
    function and export entries, return sites after CALL/CALLIND, direct
    branch targets and fallthroughs that cross a chunk boundary, and leaders
    that no direct control flow reaches (indirect targets such as jump-table
    cases or callbacks). Missing an entry is a slowdown, never an error: fast
    chunks hand any other PC to the complete translation.

    pe: the module's PEFile. Its switch tables (jump_tables) give every case
    target exactly, also the ones only reached by fallthrough (zlib
    inflate_blocks 0x499ea6), which no p-code rule finds. Without it (or for
    a BRANCHIND that is not a recognised table) every block leader of a
    function with a BRANCHIND is an entry instead.
    """
    index = {addr: i for i, (addr, _, _) in enumerate(insns)}
    entries = set(function_entries) | set(extra)
    tables = jump_tables(insns, pe) if pe is not None else {}
    for targets in tables.values():
        entries.update(targets)
    direct_targets = set()
    for i, (addr, length, ops) in enumerate(insns):
        nxt = addr + length
        chunk = i // CHUNK
        for mnem, _, ins in ops:
            if mnem in ('CALL', 'CALLIND'):
                entries.add(nxt)
            if mnem in ('BRANCH', 'CBRANCH', 'CALL') and ins and ins[0][0] != 'c':
                target = ins[0][1]
                direct_targets.add(target)
                if target in index and index[target] // CHUNK != chunk:
                    entries.add(target)
        if nxt in index and (index[nxt] != i + 1 or index[nxt] // CHUNK != chunk):
            entries.add(nxt)
    for i, (addr, _, _) in enumerate(insns):
        if addr in direct_targets:
            continue
        if i == 0:
            entries.add(addr)
            continue
        prev_addr, prev_length, prev_ops = insns[i - 1]
        falls_into = (prev_addr + prev_length == addr and
                      (not prev_ops or prev_ops[-1][0] not in EXIT_OPS))
        if not falls_into:
            entries.add(addr)
    # Jump-table cases are often also reached by fallthrough or a direct
    # branch, so the rule above misses them and every switch dispatch fell to
    # the slow chunk (CoDSP 0x4f5940: 3.3 % of the Stalingrad crossing). In a
    # function with a BRANCHIND every block leader is an entry, unless the
    # BRANCHIND is a switch whose table was read (its cases are entries above).
    # This rule still misses cases only reached by fallthrough.
    starts = sorted(set(function_entries))
    if starts:
        leaders = set(direct_targets)
        for i, (addr, length, ops) in enumerate(insns):
            if ops and ops[-1][0] in EXIT_OPS | {'CBRANCH'}:
                leaders.add(addr + length)
            if any(mnem == 'CBRANCH' for mnem, _, _ in ops):
                leaders.add(addr + length)
        ranges = set()
        for addr, _, ops in insns:
            if not tables.get(addr) and any(mnem == 'BRANCHIND' for mnem, _, _ in ops):
                k = bisect.bisect_right(starts, addr)
                if k:
                    ranges.add((starts[k - 1], starts[k] if k < len(starts) else insns[-1][0] + 1))
        for lo, hi in ranges:
            for addr, _, _ in insns:
                if lo <= addr < hi and addr in leaders and addr in index:
                    entries.add(addr)
    return entries


def fast_chunk_copy(body, ident, ci, entries):
    """Second translation of one chunk whose dispatch switch lists only real entries.

    The instruction bodies are byte-identical to the complete chunk; only the
    `case` list shrinks, so labels that no entry needs become ordinary blocks
    and clang can keep guest state in registers across them. Any other PC goes
    to the complete chunk (`default:`), so behaviour is unchanged.
    """
    slow, fast = f'{ident}_chunk_{ci}_spaces', f'{ident}_chunk_{ci}_fast_spaces'
    end = body.index('#undef GR')
    if not body[0].startswith(f'static void {slow}('):
        raise ValueError('fast entry chunks require separate register/RAM spaces')
    case = re.compile(r'  case 0x([0-9a-f]+)u: goto L_[0-9a-f]+;$')
    out = [body[0].replace(slow, fast, 1)]
    kept = 0
    for line in body[1:end]:
        m = case.match(line)
        if m and int(m[1], 16) not in entries:
            continue
        kept += bool(m)
        if line == '  default: recomp_miss = 1; return;':
            line = f'  default: {slow}(guest_regs, guest_mem); return;'
        out.append(line)
    out.append('#undef GR')
    out.append(f'void {ident}_chunk_{ci}(void) {{ {fast}(R, MEM); }}')
    return body[:end + 1] + out, kept


def call_marker(g, mnem, ins, nxt, text):
    """Tag a CALL that leaves the chunk with its target and return address."""
    if (getattr(g, 'call_markers', False) and mnem == 'CALL' and ins and ins[0][0] != 'c'
            and text.endswith('return;')):
        return text + f' /*@call 0x{ins[0][1]:x} 0x{nxt:x}*/'
    return text


CALL_EXIT = re.compile(r'PC=0x([0-9a-f]+)u; return; /\*@call 0x([0-9a-f]+) 0x([0-9a-f]+)\*/')
DIRECT_CALL_DEPTH = 200
# A direct call reaches guest state through the globals R/MEM, not through the
# caller's restrict pointers; escaping both with a memory clobber makes the
# caller store pending writes before the call and reload after it.
BARRIER = '__asm__ __volatile__("" : : "r"(guest_regs), "r"(guest_mem) : "memory");'


def insert_entry_hooks(lines, hooks, spaces):
    """Call a runtime C function every time execution enters label L_<addr>.

    hooks: {guest address: C function name}. The call sits right after the
    label, so it runs on every path into that instruction: dispatcher, direct
    chunk calls, intra-chunk gotos and fnlevel calls into the chunk. It is
    written like a direct call: registers kept in locals are flushed before
    (/*@flush*/) and reloaded after (/*@reload*/), and the barrier makes the
    compiler store pending guest writes and reload guest RAM. The hook gets
    the global spaces (R, MEM), so the restrict-pointer accounting of
    promote_fast_locals/function_unit (uses of guest_regs) is unchanged.
    """
    if not hooks:
        return lines
    out = []
    for line in lines:
        out.append(line)
        m = LABEL.match(line)
        fn = hooks.get(int(m[1], 16)) if m else None
        if fn is None:
            continue
        decl = f'extern void {fn}(uint8_t *, uint8_t *);'
        if spaces:
            out.append(f' {{ {decl} /*@flush*/ {BARRIER} {fn}(R, MEM); {BARRIER} /*@reload*/ }}')
        else:
            out.append(f' {{ {decl} {fn}(R, MEM); }}')
    return out


def parse_entry_hooks(specs):
    """['0x4cd300=guest_fn', ...] -> {0x4cd300: 'guest_fn'}."""
    hooks = {}
    for spec in specs or ():
        addr, sep, fn = spec.partition('=')
        if not sep or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', fn):
            raise ValueError(f'--entry-hook expects ADDR=c_function, got {spec!r}')
        a = int(addr, 16)
        if a in hooks and hooks[a] != fn:
            raise ValueError(f'--entry-hook: two functions for 0x{a:x}')
        hooks[a] = fn
    return hooks


def direct_calls(lines, ident, ci, chunk_of):
    """Call the target chunk directly and continue at the return address (step 3).

    If the callee comes back with PC at the expected return address the
    caller continues with a goto. The callee's RET normally leaves recomp_miss
    set (the return address is outside its chunk), so it is cleared: the flag
    only belongs to the chunk the dispatcher called. Any other PC goes back to
    the dispatcher, which re-resolves it and still reports genuinely missing
    code. Depth is bounded.
    """
    made = 0

    def sub(m):
        nonlocal made
        target, ret = int(m[2], 16), int(m[3], 16)
        if int(m[1], 16) != target or target not in chunk_of or chunk_of.get(ret) != ci:
            return m[0]
        made += 1
        callee = f'{ident}_chunk_{chunk_of[target]}'
        return (f'PC=0x{target:x}u; if (recomp_depth < {DIRECT_CALL_DEPTH}) '
                f'{{ extern void {callee}(void); recomp_depth++; recomp_miss = 0; /*@flush*/ {BARRIER} {callee}(); {BARRIER} /*@reload*/ '
                f'recomp_depth--; if (PC == 0x{ret:x}u) {{ recomp_miss = 0; goto L_{ret:x}; }} '
                f'recomp_miss = 0; }} return;')
    return [CALL_EXIT.sub(sub, l) for l in lines], made


GUEST_ACCESS = re.compile(r'\b(rd|wr)\(guest_regs\+0x([0-9a-f]+),(\d+)')


def byte_ranges(offsets):
    """Coalesce byte offsets into (start, length) runs."""
    runs = []
    for off in sorted(offsets):
        if runs and runs[-1][0] + runs[-1][1] == off:
            runs[-1][1] += 1
        else:
            runs.append([off, 1])
    return [tuple(r) for r in runs]


def promote_fast_locals(lines, ident, ci, max_offset=None):
    """Keep the fast chunk's guest registers in a local array (step 2 of the ROADMAP).

    Every register byte the chunk touches is copied into `Lr` once at entry;
    all exits (`return`, fall back to the complete chunk) go through one block
    that writes back the bytes the chunk may write. Internal `goto dyn` keeps
    the locals. Only constant-offset rd/wr accesses are rewritten; any other use
    of `guest_regs` leaves the chunk unchanged. Returns (lines, promoted).
    """
    slow, fast = f'{ident}_chunk_{ci}_spaces', f'{ident}_chunk_{ci}_fast_spaces'
    start = next(i for i, l in enumerate(lines) if l.startswith(f'static void {fast}('))
    end = next(i for i in range(start, len(lines)) if lines[i] == '#undef GR')
    while end > start and lines[end - 1] == '':
        end -= 1
    trailing = lines[end:]
    end = start + 1 + len(lines[start + 1:end])
    body = lines[start + 1:end]
    default = f'  default: {slow}(guest_regs, guest_mem); return;'
    accesses = [(m[1], int(m[2], 16), int(m[3])) for l in body for m in GUEST_ACCESS.finditer(l)]
    uses = sum(l.replace(BARRIER, '').count('guest_regs') for l in body)
    if not accesses or uses != len(accesses) + 1 or body.count(default) != 1:
        return lines, False
    local = (lambda off: True) if max_offset is None else (lambda off: off < max_offset)
    accesses = [a for a in accesses if local(a[1])]
    if not accesses:
        return lines, False
    touched = {o + k for _, o, n in accesses for k in range(n)}
    written = {o + k for kind, o, n in accesses if kind == 'wr' for k in range(n)}
    size = max(touched) + 1
    flush = ' '.join(f'memcpy(guest_regs+0x{o:x},Lr+0x{o:x},{n});' for o, n in byte_ranges(written))
    copy_in = ' '.join(f'memcpy(Lr+0x{o:x},guest_regs+0x{o:x},{n});' for o, n in byte_ranges(touched))
    rewritten = []
    for l in body:
        if l == default:
            rewritten.append('  default: goto L_fast_slow;')
            continue
        l = GUEST_ACCESS.sub(lambda m: (f'{m[1]}(Lr+0x{m[2]},{m[3]}' if local(int(m[2], 16))
                                        else m[0]), l)
        l = l.replace('/*@flush*/', flush).replace('/*@reload*/', copy_in)
        rewritten.append(l.replace('return;', 'goto L_fast_exit;'))
    if rewritten[-1] != '}':
        return lines, False
    header = [rewritten[0], f' uint8_t Lr[{size}];']
    header += [f' memcpy(Lr+0x{o:x},guest_regs+0x{o:x},{n});' for o, n in byte_ranges(touched)]
    tail = [f'L_fast_exit: {flush} return;',
            f'L_fast_slow: {flush} {slow}(guest_regs, guest_mem); return;', '}']
    new_body = header + rewritten[1:-1] + tail
    return lines[:start + 1] + new_body + trailing, True


LABEL = re.compile(r'^L_([0-9a-f]+):$')
GOTO = re.compile(r'goto L_([0-9a-f]+);')


def function_unit(lines, ident, ci, lo, hi, chunk, entries, chunk_of):
    """Translate guest function [lo, hi) as one C function (prototype).

    The instruction bodies are copied from the chunk's fast translation. Guest
    registers the function touches live in a local array (copied in at entry,
    written back at every exit and around calls); calls to other code become
    direct C calls that continue at the return address; any other jump out of
    the function sets PC and returns. The fast chunk enters it at `lo`.
    Returns (lines, info) or (lines, None) when the function cannot be cut.
    """
    fast = f'{ident}_chunk_{ci}_fast_spaces'
    fn = f'{ident}_fn_{lo:x}'
    s = next(i for i, l in enumerate(lines) if l.startswith(f'static void {fast}('))
    undef = next(i for i in range(s, len(lines)) if lines[i] == '#undef GR')
    go = next(i for i in range(s, undef) if lines[i] == ' goto dyn;')
    prologue = lines[s + 2:go]
    labels = [(i, int(LABEL.match(lines[i])[1], 16)) for i in range(go, undef)
              if LABEL.match(lines[i])]
    if not any(a == lo for _, a in labels):
        return lines, None
    inside = {a for a, _, _ in chunk if lo <= a < hi}
    dyn = next(i for i in range(go, undef) if lines[i] == 'dyn:')
    bounds = [i for i, _ in labels] + [dyn]
    body = []
    for k, (i, a) in enumerate(labels):
        if a not in inside:
            continue
        body.extend(lines[i:bounds[k + 1]])
        if k + 1 < len(labels) and labels[k + 1][1] not in inside:
            body.append(f' goto L_{labels[k + 1][1]:x};')  # textual fallthrough
    calls = {}
    for addr, length, ops in chunk:
        for mnem, _, ins in ops:
            if mnem == 'CALL' and ins and ins[0][0] != 'c':
                calls[addr] = (ins[0][1], addr + length)
    out, cur, made = [], None, 0
    for l in body:
        m = LABEL.match(l)
        if m:
            cur = int(m[1], 16)

        def sub(g):
            nonlocal made
            t = int(g[1], 16)
            if t in inside:
                return g[0]
            call = calls.get(cur)
            if call and call[0] == t and call[1] in inside and t in chunk_of:
                made += 1
                callee = f'{ident}_chunk_{chunk_of[t]}'
                return (f'PC=0x{t:x}u; if (recomp_depth < {DIRECT_CALL_DEPTH}) '
                        f'{{ extern void {callee}(void); recomp_depth++; recomp_miss = 0; /*@flush*/ '
                        f'{BARRIER} {callee}(); {BARRIER} /*@reload*/ recomp_depth--; if (PC == 0x{call[1]:x}u) '
                        f'{{ recomp_miss = 0; goto L_{call[1]:x}; }} recomp_miss = 0; }} return;')
            return f'{{ PC=0x{t:x}u; return; }}'
        out.append(GOTO.sub(sub, l))
    cases = [f'  case 0x{a:x}u: goto L_{a:x};' for a in sorted(inside) if a in entries or a == lo]
    text = out + ['dyn:', ' switch (PC) {', *cases, '  default: return;', ' }']
    accesses = [(m[1], int(m[2], 16), int(m[3])) for l in text for m in GUEST_ACCESS.finditer(l)]
    uses = sum(l.replace(BARRIER, '').count('guest_regs') for l in text)
    locals_ok = bool(accesses) and uses == len(accesses)
    if locals_ok:
        touched = {o + k for _, o, n in accesses for k in range(n)}
        written = {o + k for kind, o, n in accesses if kind == 'wr' for k in range(n)}
        flush = ' '.join(f'memcpy(guest_regs+0x{o:x},Lr+0x{o:x},{n});'
                         for o, n in byte_ranges(written))
        copy_in = ' '.join(f'memcpy(Lr+0x{o:x},guest_regs+0x{o:x},{n});'
                           for o, n in byte_ranges(touched))
        text = [GUEST_ACCESS.sub(lambda m: f'{m[1]}(Lr+0x{m[2]},{m[3]}', l)
                .replace('/*@flush*/', flush).replace('/*@reload*/', copy_in)
                .replace('return;', 'goto L_fn_exit;') for l in text]
        head = [f' uint8_t Lr[{max(touched) + 1}];', ' ' + copy_in]
        tail = [f'L_fn_exit: {flush} return;']
    else:
        text = [l.replace('/*@flush*/', '').replace('/*@reload*/', '') for l in text]
        head, tail = [], []
    unit = ([f'static void {fn}(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {{',
             '#define GR(a) (guest_mem + (uint32_t)(a))', *prologue, *head, ' goto dyn;']
            + text + tail + ['}', '#undef GR', ''])
    entry = f'{{ PC=0x{lo:x}u; {fn}(guest_regs, guest_mem); goto dyn; }}'
    patched = []
    for i, l in enumerate(lines):
        if s < i < undef:
            if l == f'  case 0x{lo:x}u: goto L_{lo:x};':
                l = f'  case 0x{lo:x}u: {fn}(guest_regs, guest_mem); return;'
            else:
                l = l.replace(f'goto L_{lo:x};', entry)
        patched.append(l)
    return patched[:s] + unit + patched[s:], {'calls': made, 'locals': locals_ok,
                                               'instructions': len(inside)}


def emit_virtual_stack_chunk(g, chunk, addrs, out, dead_flags, dead_registers,
                             dead_temps, local_temporaries, values=False):
    """Emit one chunk with the x87 stack renamed inside straight-line runs.

    Fast lane: instructions in order, eligible ones with a VirtualStack map.
    An instruction whose fast-lane entry map is not the identity gets no
    L_<addr> label there; its canonical copy (slow lane, after the fast lane)
    carries the label for dispatcher/branch entries and chains forward.
    """
    if getattr(g, 'x87_cfg', False):
        return emit_virtual_stack_cfg(g, chunk, addrs, out, dead_flags, dead_registers,
                                      dead_temps, local_temporaries, values)
    vs = VirtualStack(values=values, width=8 if getattr(g, 'dslots', False) else 10)
    slow = []
    decl_at = len(out) - 1  # before ' goto dyn;'

    def emit(idx, fast, lane):
        addr, length, ops = chunk[idx]
        nxt = addr + length
        rel_targets = {i + rel(v[1]) for i, (mn, _, ins) in enumerate(ops)
                       if mn in ('BRANCH', 'CBRANCH') for v in ins[:1] if v[0] == 'c'}
        removed = {i for i in range(len(ops))
                   if (idx, i) in dead_flags or (idx, i) in dead_registers
                   or (idx, i) in dead_temps}
        g.temp_offsets = temporary_layout(ops) if local_temporaries else None
        g.x87 = vs if fast else None
        cur = [0]

        def flush():
            return (vs.flush_code() + ' ') if fast else ''

        def jump(v):
            if v[0] == 'c':
                t = cur[0] + rel(v[1])
                if t < len(ops):
                    return f'goto L_{addr:x}{lane}_{t};'
                return flush() + (f'goto L_{nxt:x};' if nxt in addrs else f'PC=0x{nxt:x}u; return;')
            t = v[1]
            return flush() + (f'goto L_{t:x};' if t in addrs else f'PC=0x{t:x}u; return;')
        lines = []
        if g.temp_offsets is not None:
            lines.append(f' {{ uint8_t T[{max(1, len(g.temp_offsets))}];')
        rep = g.rep_fast and g.rep_prefix(addr, length, ops)
        first = len(lines)
        for i, (mn, o, ins) in enumerate(ops):
            cur[0] = i
            if i in rel_targets:
                lines.append(f' L_{addr:x}{lane}_{i}:;')
            if i in removed:
                lines.append(' ;')
                continue
            prefix = flush() if mn in ('BRANCHIND', 'CALLIND', 'RETURN') else ''
            lines.append(' ' + prefix + call_marker(g, mn, ins, nxt, g.op(mn, o, ins, jump, None)))
            if fast and mn in EXIT_OPS:
                vs.reset()  # following code is reachable only through labels
        if rep:
            block, body = rep_label(lines[first:], addr, lane, rep)
            lines[first:] = block + body
        if len(ops) in rel_targets:
            lines.append(f' L_{addr:x}{lane}_{len(ops)}:;')
        following = chunk[idx + 1][0] if idx + 1 < len(chunk) else None
        if following != nxt:
            lines.append(' ' + flush() + f'PC=0x{nxt:x}u; return;')
            if fast:
                vs.reset()
        elif not fast and lane:
            lines.append(f' goto L_{nxt:x};')
        if g.temp_offsets is not None:
            lines.append(' }')
        g.x87 = None
        vs.tcache.clear()  # unique temporaries die with the instruction
        return lines

    for idx, (addr, _, ops) in enumerate(chunk):
        rel_targets = {i + rel(v[1]) for i, (mn, _, ins) in enumerate(ops)
                       if mn in ('BRANCH', 'CBRANCH') for v in ins[:1] if v[0] == 'c'}
        removed = {i for i in range(len(ops))
                   if (idx, i) in dead_flags or (idx, i) in dead_registers
                   or (idx, i) in dead_temps}
        ok = x87_eligible(ops, removed, rel_targets)
        if not ok and not vs.identity():
            out.append(' ' + vs.flush_code())
            vs.reset()
        if vs.identity():
            out.append(f'L_{addr:x}:')
        else:
            slow.append(idx)
            out.append(f'/* L_{addr:x}: renamed x87 stack, canonical entry below */')
        out.extend(emit(idx, ok and (x87_uses(ops, removed) or not vs.identity()), ''))
    if slow:
        out.append('/* x87 virtual stack: canonical slow lane */')
    for idx in slow:
        out.append(f'L_{chunk[idx][0]:x}:')
        out.extend(emit(idx, False, '_s'))
    if vs.vars:
        out.insert(decl_at, ' double ' + ','.join(vs.vars) + ';')


def _counters(g):
    """Restorable copy of the generator's counters and sets: a discarded
    planning pass of emit_virtual_stack_cfg must not count twice."""
    return {k: (type(v)(v) if isinstance(v, (dict, set)) else v)
            for k, v in vars(g).items() if type(v) in (int, bool, dict, set)}


def _restore(g, saved):
    for k, v in saved.items():
        cur = getattr(g, k, None)
        if isinstance(v, (dict, set)) and type(cur) is type(v):
            cur.clear()
            cur.update(v)
        else:
            setattr(g, k, v)


X87_CFG_TOKEN = re.compile(r'@X87CFG(\d+)@')


def emit_virtual_stack_cfg(g, chunk, addrs, out, dead_flags, dead_registers, dead_temps,
                           local_temporaries, values=False):
    """emit_virtual_stack_chunk with the renamed stack kept across direct jumps.

    Every instruction gets an entry state E (stack map plus cached doubles):
    the state control falls through with, or that of an earlier direct jump
    into it, provided every predecessor known so far can be turned into it
    (x87_feasible: logical slots that share a physical slot in E share one in
    the predecessor); otherwise the canonical layout. A direct jump inside the
    chunk turns its state into the target's E (VirtualStack.transfer_code: a
    parallel move of physical slots, no round trip through the canonical
    layout) and enters the target's fast lane: LF_<addr>, or L_<addr> when E is
    canonical. A back edge whose state cannot reach E makes the target
    canonical and the chunk is planned again (bounded: the canonical set only
    grows). Cached doubles survive a join as fresh "phi" doubles only with
    double slots, where a slot holds exactly a double.

    Canonical: ineligible instructions, CALL targets, return sites after
    CALL/CALLIND (code outside the chunk text continues there with
    `goto L_<ret>`) and g.x87_canonical (function entries, entry hooks).
    Exits (indirect jumps, calls leaving the chunk, chunk ends) still flush to
    the canonical layout. L_<addr> stays the canonical entry for the
    dispatcher and outside gotos: for a renamed instruction it turns the
    canonical layout into E and enters the fast lane, or, when E has aliases
    the canonical layout cannot prove, runs a canonical copy that chains on.
    """
    width = 8 if g.dslots else 10
    phi_ok = values and width == 8
    n = len(chunk)
    index = {a: i for i, (a, _, _) in enumerate(chunk)}
    static = []
    jumped = set()
    forced = {index[a] for a in g.x87_canonical if a in index}
    for idx, (addr, length, ops) in enumerate(chunk):
        nxt = addr + length
        rel_targets = {i + rel(v[1]) for i, (mn, _, ins) in enumerate(ops)
                       if mn in ('BRANCH', 'CBRANCH') for v in ins[:1] if v[0] == 'c'}
        removed = {i for i in range(len(ops))
                   if (idx, i) in dead_flags or (idx, i) in dead_registers
                   or (idx, i) in dead_temps}
        static.append((rel_targets, removed, x87_eligible(ops, removed, rel_targets),
                       x87_uses(ops, removed)))
        for i, (mn, _, ins) in enumerate(ops):
            if mn in ('CALL', 'CALLIND') and nxt in index:
                forced.add(index[nxt])
            if mn not in ('BRANCH', 'CBRANCH', 'CALL') or not ins:
                continue
            if ins[0][0] != 'c':
                if ins[0][1] in index:
                    jumped.add(index[ins[0][1]])
                    if mn == 'CALL':
                        forced.add(index[ins[0][1]])
            elif i + rel(ins[0][1]) >= len(ops) and nxt in index:
                jumped.add(index[nxt])
    # loop headers: targets of a direct jump from the same or a later instruction
    heads = {index[ins[0][1]] for idx, (_, _, ops) in enumerate(chunk) for mn, _, ins in ops
             if mn in ('BRANCH', 'CBRANCH') and ins and ins[0][0] != 'c'
             and ins[0][1] in index and index[ins[0][1]] <= idx}

    def plan(final_forced, hints):
        """One emission of the chunk. hints: {loop header: physical slots of E
        that some incoming jump would store, move or load} from the previous
        pass; with double slots those become phi doubles too, so the back edge
        moves doubles between registers instead of storing slots. (The stack
        maps, hence feasibility, do not depend on what is cached.)"""
        vs = VirtualStack(values=values, width=width)
        E = [None] * n
        pending = {}   # target index -> [snapshots of earlier jumps into it]
        tokens = []    # (snapshot, target index): jumps whose target E was unknown
        fails = set()
        backs = {}     # loop header -> physical slots of E cached by a back edge
        lines = []

        def label(t):
            return f'L_{chunk[t][0]:x}' if x87_is_identity(E[t]) else f'LF_{chunk[t][0]:x}'

        def enter(snap, t, strict=True):
            if E[t] is None:
                pending.setdefault(t, []).append(snap)
                tokens.append((snap, t))
                return f'@X87CFG{len(tokens) - 1}@'
            if not vs.can_transfer(snap, E[t]):
                if strict:
                    fails.add(t)
                code, target = vs.transfer_code(snap, X87_IDENTITY), f'L_{chunk[t][0]:x}'
            else:
                if strict and t in heads:  # slots this edge would store, move or load
                    groups = {}
                    for k, q in enumerate(E[t][0]):
                        groups.setdefault(snap[0][k], set()).add(q)
                    hint = backs.setdefault(t, set())
                    for s, qs in groups.items():
                        if s in snap[1] or qs != {s}:
                            hint |= qs
                code, target = vs.transfer_code(snap, E[t]), label(t)
            return (code + ' ' if code else '') + f'goto {target};'

        def decide(idx, ft):
            if idx in final_forced or not static[idx][2]:
                return X87_IDENTITY
            cands = ([ft] if ft is not None else []) + pending.get(idx, [])
            # (a join's E caches only phi doubles, which double slots can always
            # load, or nothing: aliases are the only constraint)
            base = next((c for c in cands if all(x87_feasible(p[0], c[0]) for p in cands)), None)
            if base is None:
                return X87_IDENTITY
            if idx not in jumped:
                return base
            loc, cache = base
            if not phi_ok:
                return (loc, {})
            if idx in heads:  # loop header: what the entry and the back edges carry
                keep = (set(cache) | hints.get(idx, set())) & set(loc)
            else:  # forward join: doubles every predecessor already holds (no loads)
                keep = {q for q in set(loc)
                        if all(c[0][k] in c[1] for c in cands for k, p in enumerate(loc) if p == q)}
            return (loc, {p: (vs.new_var(), True, True) for p in sorted(keep)})

        def emit(idx, fast, lane):
            addr, length, ops = chunk[idx]
            nxt = addr + length
            rel_targets, removed = static[idx][0], static[idx][1]
            g.temp_offsets = temporary_layout(ops) if local_temporaries else None
            g.x87 = vs if fast else None
            cur = [0]

            def flush():
                return (vs.flush_code() + ' ') if fast else ''

            def jump(v):
                if v[0] == 'c':
                    t = cur[0] + rel(v[1])
                    if t < len(ops):
                        return f'goto L_{addr:x}{lane}_{t};'
                    t = nxt
                else:
                    t = v[1]
                if t in addrs and t in index:
                    return enter(vs.snapshot() if fast else X87_IDENTITY, index[t], strict=not lane)
                return flush() + f'PC=0x{t:x}u; return;'
            body = []
            if g.temp_offsets is not None:
                body.append(f' {{ uint8_t T[{max(1, len(g.temp_offsets))}];')
            rep = g.rep_fast and g.rep_prefix(addr, length, ops)
            first = len(body)
            live = True
            for i, (mn, o, ins) in enumerate(ops):
                cur[0] = i
                if i in rel_targets:
                    body.append(f' L_{addr:x}{lane}_{i}:;')
                    live = True
                if i in removed:
                    body.append(' ;')
                    continue
                prefix = flush() if mn in ('BRANCHIND', 'CALLIND', 'RETURN') else ''
                body.append(' ' + prefix + call_marker(g, mn, ins, nxt, g.op(mn, o, ins, jump, None)))
                if mn in EXIT_OPS:
                    live = False
                    if fast:
                        vs.reset()  # following code is reachable only through labels
            if rep:
                block, rest = rep_label(body[first:], addr, lane, rep)
                body[first:] = block + rest
            if len(ops) in rel_targets:
                body.append(f' L_{addr:x}{lane}_{len(ops)}:;')
                live = True
            following = chunk[idx + 1][0] if idx + 1 < n else None
            if following != nxt:
                body.append(' ' + flush() + f'PC=0x{nxt:x}u; return;')
                live = False
                if fast:
                    vs.reset()
            elif lane:
                body.append(' ' + enter(X87_IDENTITY, idx + 1, strict=False))
                live = False
            if g.temp_offsets is not None:
                body.append(' }')
            g.x87 = None
            vs.tcache.clear()  # unique temporaries die with the instruction
            return body, live

        ft = None  # state falling through into the next instruction (None: unreachable)
        slow = []
        for idx in range(n):
            addr = chunk[idx][0]
            e = decide(idx, ft)
            E[idx] = e
            if ft is not None and (ft[0] != e[0] or ft[1] != e[1]):
                code = vs.transfer_code(ft, e)
                if code:
                    lines.append(' ' + code)
            if x87_is_identity(e):
                lines.append(f'L_{addr:x}:')
            else:
                slow.append(idx)
                lines.append(f'/* L_{addr:x}: renamed x87 stack, canonical entry below */')
                lines.append(f'LF_{addr:x}:;')
            fast = static[idx][2] and (static[idx][3] or not x87_is_identity(e))
            vs.load(e)
            body, live = emit(idx, fast, '')
            lines.extend(body)
            ft = (vs.snapshot() if fast else X87_IDENTITY) if live else None
        if fails:
            return None, fails, None
        resolved = [enter(snap, t) for snap, t in tokens]
        assert not fails, 'forward jump planned into an unreachable state'
        lines = [X87_CFG_TOKEN.sub(lambda m: resolved[int(m[1])], l) if '@X87CFG' in l else l
                 for l in lines]
        if slow:
            lines.append('/* x87 virtual stack: canonical slow lane */')
        for idx in slow:
            lines.append(f'L_{chunk[idx][0]:x}:')
            if vs.can_transfer(X87_IDENTITY, E[idx]):  # enter the fast lane right here
                lines.append(' ' + enter(X87_IDENTITY, idx, strict=False))
                continue
            body, _ = emit(idx, False, '_s')
            lines.extend(body)
        return (lines, vs.vars), None, backs

    decl_at = len(out) - 1  # before ' goto dyn;'
    saved = _counters(g)
    hints, rounds = {}, 0
    while True:
        done, fails, backs = plan(forced, hints)
        if done is None:
            forced |= fails
        else:
            backs = {t: frozenset(s) for t, s in backs.items() if s} if phi_ok else {}
            if rounds >= 2 or backs == hints:
                break
            hints, rounds = backs, rounds + 1
        _restore(g, saved)
    lines, decls = done
    out.extend(lines)
    if decls:
        out.insert(decl_at, ' double ' + ','.join(decls) + ';')


X87_DOUBLE_SLOTS_GUARD = (
    '#ifndef CODRECOMP_X87_DOUBLE_SLOTS',
    '#error "translated with --x87-double-slots: build every module and the runtime '
    'with -DCODRECOMP_X87_DOUBLE_SLOTS"',
    '#endif')


def check_double_slots(insns):
    """--x87-double-slots changes how ST0..ST7 and 10-byte temporaries are
    stored. Refuse p-code that views their bytes other than whole (MMX
    registers alias the slots; a partial read of a 10-byte temporary would see
    double bits). The four CoD 1.5 modules have none."""
    for addr, _, ops in insns:
        tens = {(v[1], v[2]) for _, o, ins in ops for v in (o, *ins)
                if v is not None and v[0] == 'u' and v[2] == 10}
        for _, o, ins in ops:
            for v in (o, *ins):
                if v is None:
                    continue
                if x87_touches(v) and x87_slot(v) is None:
                    raise ValueError(f'--x87-double-slots: partial x87 register access at {addr:08x}')
                if v[0] == 'u' and v[2] != 10 and any(
                        v[1] < off + n and off < v[1] + v[2] for off, n in tens):
                    raise ValueError(f'--x87-double-slots: partial 10-byte temporary at {addr:08x}')


def trap_mmx(insns, userops) -> set[int]:
    """Replace every instruction that views part of an x87 slot (MMX) with a
    fatal 'mmx' userop; returns their addresses. cpuid_ptr() reports no CPU
    features, so a game that asks first never runs them."""
    found = set()
    op = max(userops, default=0) + 1
    for k, (addr, size, ops) in enumerate(insns):
        if any(v is not None and x87_touches(v) and x87_slot(v) is None
               for _, o, ins in ops for v in (o, *ins)):
            insns[k] = (addr, size, [('CALLOTHER', None, [('c', op, 4)])])
            found.add(addr)
    if found:
        userops[op] = 'mmx'
    return found


def generate(insns, userops, pe: PEFile, name: str, ident: str, parts: int = 1,
             local_temporaries: bool = True, separate_spaces: bool = True,
             eliminate_dead_flags: bool = True, eliminate_dead_temporaries: bool = False,
             dead_temp_parts: frozenset[int] | None = None,
             cache_hot_registers: bool = False,
             prune_hot_register_writes: bool = False,
             module_flag_liveness: bool = False,
             x87_virtual_stack: bool = False,
             x87_value_cache: bool = False,
             fast_entry_chunks=None,
             function_entries=(),
             stats: dict | None = None,
             fast_entry_locals: bool = False,
             fast_entry_locals_max=None,
             fast_direct_calls: bool = False,
             function_units=(),
             x87_double_slots: bool = False,
             entry_hooks=None,
             rep_string_fast: bool = False,
             x87_vstack_cfg: bool = False,
             x87_status_liveness: bool = False):
    """Return ([part sources], main source, unsupported ops).

    entry_hooks: {guest address: C function name}; see insert_entry_hooks.
    rep_string_fast: REP MOVS/STOS fast path (Gen.rep_prefix).
    x87_vstack_cfg: the virtual stack follows direct jumps (emit_virtual_stack_cfg).
    x87_status_liveness: chunk flag DCE also removes dead writes of C0..C3, the
    x87 status word and the FPU last-instruction pointer (flag_liveness.X87_STATUS).

    fast_entry_chunks: None (off), 'all', or a set of chunk indices that get an
    additional translation dispatching only real entries (see fast_chunk_copy).
    """
    if x87_value_cache and not x87_virtual_stack:
        raise ValueError('--x87-value-cache requires --x87-virtual-stack')
    if x87_virtual_stack and cache_hot_registers:
        raise ValueError('--x87-virtual-stack excludes register cache and shift outlining')
    if x87_double_slots and cache_hot_registers:
        raise ValueError('--x87-double-slots excludes --cache-hot-registers')
    if x87_vstack_cfg and not x87_virtual_stack:
        raise ValueError('--x87-vstack-cfg requires --x87-virtual-stack')
    if x87_status_liveness and (module_flag_liveness or not eliminate_dead_flags):
        raise ValueError('--x87-status-liveness works with the per-chunk flag DCE only')
    if x87_vstack_cfg and function_units:
        raise ValueError('--x87-vstack-cfg excludes the --function-units prototype')
    g = Gen(userops)
    if x87_double_slots:
        check_double_slots(insns)
        g.dslots = True
    g.rep_fast = rep_string_fast
    if x87_vstack_cfg:
        g.x87_cfg = True
        # Function entries stay canonical: entry hooks and fnlevel's unit
        # patching (patch_chunk_units) rewrite `goto L_<entry>`.
        g.x87_canonical = frozenset(function_entries) | frozenset(entry_hooks or ())
    # Silent per-module fallback could mix local writers with another module's
    # global readers. Refuse instead; diagnostic global storage must be selected
    # consistently for all linked modules when such dependencies exist.
    if local_temporaries:
        for addr, _, ops in insns:
            if temporary_layout(ops) is None:
                raise ValueError(f'unproven unique input at {addr:08x}; regenerate ALL linked '
                                 'modules with --global-temporaries')
    chunks = [insns[i:i + CHUNK] for i in range(0, len(insns), CHUNK)]
    if fast_entry_chunks is not None and not separate_spaces:
        raise ValueError('fast entry chunks require separate register/RAM spaces')
    if fast_entry_locals and fast_entry_chunks is None:
        raise ValueError('fast entry locals require fast entry chunks')
    if fast_direct_calls and fast_entry_chunks is None:
        raise ValueError('fast direct calls require fast entry chunks')
    g.call_markers = fast_direct_calls
    if entry_hooks:
        known = {addr for addr, _, _ in insns}
        missing = sorted(a for a in entry_hooks if a not in known)
        if missing:
            raise ValueError('--entry-hook address is not an instruction: '
                             + ', '.join(f'0x{a:x}' for a in missing))
    if function_units and fast_entry_chunks is None:
        raise ValueError('function units require fast entry chunks')
    chunk_of = ({addr: i // CHUNK for i, (addr, _, _) in enumerate(insns)}
                if fast_direct_calls or function_units else {})
    fast_calls = 0
    fast_promoted = 0
    entries = (entry_points(insns, function_entries,
                            [pe.image_base + pe.entry_rva] + [e['va'] for e in pe.exports()], pe=pe)
               if fast_entry_chunks is not None else set())
    fast_total = fast_kept = fast_done = 0
    header = [f'// Generated by tools/recomp/pcode2c.py from {name}. Do not commit.',
              '#include "recomp_rt.h"', *(X87_DOUBLE_SLOTS_GUARD if x87_double_slots else ()),
              *(REP_SPAN_DEFAULT if rep_string_fast else ()), '']
    bodies = [list(header) for _ in range(parts)]
    module_dead = (dead_flag_writes_module(chunks)
                   if module_flag_liveness and eliminate_dead_flags else None)
    for ci, chunk in enumerate(chunks):
        dead_flags = (module_dead[ci] if module_dead is not None else
                      dead_flag_writes(chunk, X87_STATUS if x87_status_liveness else ())
                      if eliminate_dead_flags else set())
        dead_registers = (dead_arch_register_writes(
            chunk, removed_flags=dead_flags,
            eligible_ranges=HOT_CODSP_DEAD_REGISTER_RANGES)
            if prune_hot_register_writes and separate_spaces and ident == 'codsp'
            and any(any(lo <= addr < hi for lo, hi in HOT_CODSP_DEAD_REGISTER_RANGES)
                    for addr, _, _ in chunk) else set())
        output_part = ci * parts // len(chunks)
        dead_temps = set()
        if eliminate_dead_temporaries and local_temporaries and (
                dead_temp_parts is None or output_part in dead_temp_parts):
            dead_flags_by_instruction = {}
            for j, k in dead_flags:
                dead_flags_by_instruction.setdefault(j, set()).add(k)
            for j, (_, _, ops) in enumerate(chunk):
                if temporary_layout(ops) is not None:
                    for k in dead_unique_writes(
                            ops, removed_flags=dead_flags_by_instruction.get(j, ())):
                        dead_temps.add((j, k))
        out = bodies[ci * parts // len(chunks)]
        start = len(out)
        unsupported_before = dict(g.unsupported)
        addrs = {a for a, _, _ in chunk}
        out.append(f'void {ident}_chunk_{ci}(void) {{')
        out.append(' goto dyn;')
        if x87_virtual_stack:
            emit_virtual_stack_chunk(g, chunk, addrs, out, dead_flags, dead_registers,
                                     dead_temps, local_temporaries, x87_value_cache)
        for idx, (addr, length, ops) in enumerate(chunk if not x87_virtual_stack else ()):
            nxt = addr + length
            rel_targets = {i + rel(v[1]) for i, (mn, _, ins) in enumerate(ops)
                           if mn in ('BRANCH', 'CBRANCH') for v in ins[:1] if v[0] == 'c'}

            def jump(v, i_ref=[0]):
                if v[0] == 'c':
                    t = i_ref[0] + rel(v[1])
                    return f'goto L_{addr:x}_{t};' if t < len(ops) else (
                        f'goto L_{nxt:x};' if nxt in addrs else f'PC=0x{nxt:x}u; return;')
                t = v[1]
                return f'goto L_{t:x};' if t in addrs else f'PC=0x{t:x}u; return;'
            out.append(f'L_{addr:x}:')
            g.temp_offsets = temporary_layout(ops) if local_temporaries else None
            removed = {i for i in range(len(ops))
                       if (idx, i) in dead_flags or (idx, i) in dead_registers
                       or (idx, i) in dead_temps}
            cache = instruction_register_cache(ops, removed) if (
                cache_hot_registers and separate_spaces and ident == 'codsp'
                and any(lo <= addr <= hi for lo, hi in HOT_CODSP_REGISTER_CACHE_RANGES)
            ) else {}
            g.reg_cache = {reg: f'regcache_{reg[1]:x}_{reg[2]}' for reg in cache}
            scoped = g.temp_offsets is not None or bool(cache)
            if cache:
                out.append(' {')
                if g.temp_offsets is not None:
                    out.append(f' uint8_t T[{max(1, len(g.temp_offsets))}];')
            elif g.temp_offsets is not None:
                # Preserve byte-for-byte output for unaffected instructions.
                out.append(f' {{ uint8_t T[{max(1, len(g.temp_offsets))}];')
            for reg, (load, _) in cache.items():
                name = g.reg_cache[reg]
                initializer = f'=rd(R+0x{reg[1]:x},{reg[2]})' if load else ''
                out.append(f' u128 {name}{initializer};')
            rep = g.rep_fast and g.rep_prefix(addr, length, ops)
            first = len(out)
            for i, (mn, o, ins) in enumerate(ops):
                jump.__defaults__[0][0] = i
                if i in rel_targets:
                    out.append(f' L_{addr:x}_{i}:;')
                # Keep every p-code index/label: relative branches use indices.
                if i in removed:
                    out.append(' ;')
                else:
                    out.append(' ' + call_marker(g, mn, ins, nxt, g.op(mn, o, ins, jump, None)))
            if rep:
                block, body = rep_label(out[first:], addr, '', rep)
                out[first:] = block + body
            for reg, (_, wrote) in cache.items():
                if wrote:
                    out.append(f' wr(R+0x{reg[1]:x},{reg[2]},{g.reg_cache[reg]});')
            g.reg_cache = {}
            if len(ops) in rel_targets:
                out.append(f' L_{addr:x}_{len(ops)}:;')
            following = chunk[idx + 1][0] if idx + 1 < len(chunk) else None
            if following != nxt:
                out.append(f' PC=0x{nxt:x}u; return;')
            if scoped:
                out.append(' }')
        out.append('dyn:')
        out.append(' switch (PC) {')
        out.extend(f'  case 0x{a:x}u: goto L_{a:x};' for a, _, _ in chunk)
        out.append('  default: recomp_miss = 1; return;')
        out.append(' }')
        out.append('}')
        out.append('')
        if separate_spaces and (g.unsupported == unsupported_before or fast_entry_chunks is not None):
            # guest_init reserves RAM separately from the static register array.
            # Restrict only these two spaces, not addresses within either space.
            # Fatal diagnostics read global registers: the default build retains
            # their old path. With fast entry chunks (experiment) a chunk holding
            # an unsupported op (CoDSP 29: a never-executed SWI) is wrapped too;
            # reaching that op still aborts, only its register dump may be stale.
            body = [line.replace('R+', 'guest_regs+').replace('G(', 'GR(')
                    for line in out[start:]]
            body[0] = (f'static void {ident}_chunk_{ci}_spaces('
                       'uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {')
            body[1:1] = ['#define GR(a) (guest_mem + (uint32_t)(a))']
            body.append('#undef GR')
            body.append(f'void {ident}_chunk_{ci}(void) {{ '
                        f'{ident}_chunk_{ci}_spaces(R, MEM); }}')
            out[start:] = insert_entry_hooks(body, entry_hooks, True)
            if fast_entry_chunks == 'all' or (fast_entry_chunks is not None and ci in fast_entry_chunks):
                fast, kept = fast_chunk_copy(out[start:], ident, ci, entries)
                if fast_direct_calls:
                    split = fast.index('#undef GR') + 1  # leave the complete chunk untouched
                    tail, made = direct_calls(fast[split:], ident, ci, chunk_of)
                    fast = fast[:split] + tail
                    fast_calls += made
                for lo, hi in function_units:
                    if chunk_of.get(lo) == ci:
                        fast, info = function_unit(fast, ident, ci, lo, hi, chunk, entries, chunk_of)
                        if stats is not None:
                            stats.setdefault('function_units', {})[f'{lo:x}'] = info
                if fast_entry_locals:  # after direct calls: flush/reload around them
                    fast, promoted = promote_fast_locals(fast, ident, ci, fast_entry_locals_max)
                    fast_promoted += promoted
                out[start:] = fast
                fast_done += 1
                fast_kept += kept
                fast_total += len(chunk)
        elif entry_hooks:
            out[start:] = insert_entry_hooks(out[start:], entry_hooks, False)
    out = list(header)
    out.extend(f'void {ident}_chunk_{ci}(void);' for ci in range(len(chunks)))
    out.append('static const recomp_chunk chunks[] = {')
    for ci, chunk in enumerate(chunks):
        out.append(f' {{0x{chunk[0][0]:x}u, 0x{chunk[-1][0] + chunk[-1][1]:x}u, {ident}_chunk_{ci}}},')
    out.append('};')
    imports = [(imp['dll'], f.get('name') or f'#{f["ordinal"]}', f['iat_va'])
               for imp in pe.imports() for f in imp['functions']]
    out.append('static const recomp_import imports[] = {')
    out.extend(f' {{"{d}", "{n}", 0x{va:x}u}},' for d, n, va in imports)
    out.append(' {0, 0, 0}')
    out.append('};')
    out.append('static const recomp_export exports[] = {')
    out.extend(f' {{"{e["name"]}", 0x{e["va"]:x}u}},' for e in pe.exports() if e.get('name'))
    out.append(' {0, 0}')
    out.append('};')
    out.append(f'const recomp_module recomp_module_{ident} = {{"{name}", 0x{pe.image_base:x}u, '
               f'0x{pe.size_of_image:x}u, 0x{pe.image_base + pe.entry_rva:x}u, chunks, {len(chunks)}, '
               f'imports, exports' + (', &recomp_x87_double_slots_abi' if x87_double_slots else '') + '};')
    if stats is not None:
        stats.update(fast_chunks=fast_done, fast_entries=fast_kept, fast_instructions=fast_total)
        if fast_entry_locals:
            stats['fast_locals'] = fast_promoted
        if fast_direct_calls:
            stats['direct_calls'] = fast_calls
    def join(lines):
        return '\n'.join(lines) + '\n'
    return [join(b) for b in bodies], join(out), g.unsupported


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('pcode', type=Path)
    ap.add_argument('pe', type=Path)
    ap.add_argument('-o', '--out', type=Path, required=True,
                    help='main C file; with --parts N, chunk code goes to <out>_p<k>.c')
    ap.add_argument('--parts', type=int, default=1, help='split chunk code into N files for parallel builds')
    ap.add_argument('--global-temporaries', action='store_true',
                    help='diagnostic: retain global unique space consistently for all linked modules')
    ap.add_argument('--shared-spaces', action='store_true',
                    help='diagnostic: omit disjoint RAM/register alias information')
    ap.add_argument('--keep-dead-flags', action='store_true',
                    help='diagnostic: retain flag writes even when provably unobserved')
    ap.add_argument('--prune-dead-temporaries', action='store_true',
                    help='EXPERIMENT: eliminate proven-dead integer unique calculations, OFF by default')
    ap.add_argument('--dead-temp-parts', type=str,
                    help='optional comma-separated output part numbers to constrain DCE, e.g. 1,8')
    ap.add_argument('--cache-hot-registers', action='store_true',
                    help='EXPERIMENT: cache nonoverlapping architectural registers inside '
                         'straight-line CoDSP geometry instructions only, OFF by default')
    ap.add_argument('--prune-hot-register-writes', action='store_true',
                    help='EXPERIMENT: omit provably dead architectural register writes '
                         'in the audited CoDSP p0 geometry body, OFF by default')
    ap.add_argument('--module-flag-liveness', action='store_true',
                    help='EXPERIMENT: flag DCE across chunk boundaries (static direct '
                         'edges within the module, natively hooked PCs stay live), OFF by default')
    ap.add_argument('--x87-virtual-stack', action='store_true',
                    help='EXPERIMENT: rename the x87 register stack at translation time inside '
                         'straight-line runs (exact; canonical layout at every exit); OFF')
    ap.add_argument('--x87-value-cache', action='store_true',
                    help='EXPERIMENT (needs --x87-virtual-stack): keep x87 values as binary64 '
                         'inside renamed runs; signalling NaNs re-quieted exactly; OFF')
    ap.add_argument('--x87-vstack-cfg', action='store_true',
                    help='EXPERIMENT (needs --x87-virtual-stack): keep the renamed x87 stack (and, with '
                         'double slots, cached values) across direct jumps inside a chunk; flush only at '
                         'exits and inconsistent joins; OFF')
    ap.add_argument('--x87-status-liveness', action='store_true',
                    help='EXPERIMENT: per-chunk flag DCE also drops dead writes of x87 C0..C3, the status '
                         'word and the FPU last-instruction pointer (live at every exit); OFF')
    ap.add_argument('--x87-double-slots', action='store_true',
                    help='EXPERIMENT: store ST0..ST7 and 10-byte x87 temporaries as binary64 '
                         '(binary80 only at FLD/FSTP m80 and FSAVE/FRSTOR); ALL modules and the '
                         'runtime (-DCODRECOMP_X87_DOUBLE_SLOTS) must agree; OFF')
    ap.add_argument('--mmx-trap', action='store_true',
                    help='stop with an error at MMX instructions instead of translating them, so a game '
                         'that only runs them after asking cpuid can use --x87-double-slots; OFF')
    ap.add_argument('--fast-entry-chunks', metavar='all|N,N,...',
                    help='EXPERIMENT: add a second translation of these chunks whose dispatch '
                         'switch lists only real entries (other PCs use the complete chunk); '
                         'OFF by default')
    ap.add_argument('--fast-entry-locals', action='store_true',
                    help='EXPERIMENT (needs --fast-entry-chunks): keep the fast chunks\' guest '
                         'registers in a local array, written back at every exit; OFF by default')
    ap.add_argument('--fast-entry-locals-max', type=lambda v: int(v, 0), metavar='OFFSET',
                    help='only promote guest register bytes below OFFSET (e.g. 0x300: GPRs and flags)')
    ap.add_argument('--fast-direct-calls', action='store_true',
                    help='EXPERIMENT (needs --fast-entry-chunks): fast chunks call the target chunk of a CALL '
                         'directly and continue at the return address; OFF by default')
    ap.add_argument('--function-units', metavar='ADDR[,ADDR]',
                    help='PROTOTYPE (needs --fast-entry-chunks): translate these guest functions as '
                         'whole C functions with registers in locals; each ends at the next function entry')
    ap.add_argument('--entry-hook', action='append', default=[], metavar='ADDR=c_function',
                    help='call c_function(R, MEM) whenever execution enters the instruction at '
                         'ADDR (hex), in every translation of it (repeatable); the runtime '
                         'must define the function')
    ap.add_argument('--rep-string-fast', action='store_true',
                    help='REP MOVS/STOS with ECX != 0, DF = 0 and contiguous, non-overlapping guest ranges '
                         'as one memmove/fill (registers left as the element loop leaves them); OFF')
    ap.add_argument('--x87-rounding-control', default='', metavar='ADDR[,ADDR]',
                    help='FRNDINT and FIST(P) instructions (hex addresses) that round as the x87 control word says '
                         'instead of always to nearest (rounding_control); OFF')
    ap.add_argument('--x87-fprem', action='store_true',
                    help='FPREM and FPREM1 as the exact remainder with C2 cleared, instead of the p-code of '
                         'Ghidra, which is wrong (fprem); OFF')
    ap.add_argument('--function-map-out', type=Path,
                    help='optional JSON: original Ghidra function entries to generated chunks; '
                         'store under ignored recomp_out/')
    args = ap.parse_args()
    try:
        entry_hooks = parse_entry_hooks(args.entry_hook)
    except ValueError as error:
        ap.error(str(error))
    dead_temp_parts = None
    if args.dead_temp_parts:
        if not args.prune_dead_temporaries:
            ap.error('--dead-temp-parts requires --prune-dead-temporaries')
        try:
            chosen = [int(x) for x in args.dead_temp_parts.split(',')]
        except ValueError:
            ap.error('--dead-temp-parts must be comma-separated integers')
        if not chosen or any(x < 0 or x >= args.parts for x in chosen):
            ap.error('--dead-temp-parts contains an invalid output part')
        dead_temp_parts = frozenset(chosen)
    if args.function_map_out:
        protected = {args.pcode.resolve(), args.pe.resolve(), args.out.resolve()}
        protected.update(args.out.with_name(f'{args.out.stem}_p{k}.c').resolve()
                         for k in range(args.parts))
        if args.function_map_out.resolve() in protected:
            ap.error('--function-map-out must not overwrite input or generated C files')
    if args.cache_hot_registers or args.prune_hot_register_writes:
        # Neither pass is safe to generalize to unknown game executables.
        # In particular, the full-register DCE needs disjoint R and guest RAM.
        if (args.pe.name.casefold() != 'codsp.exe' or
                hashlib.sha256(args.pcode.read_bytes()).hexdigest() != HOT_CODSP_PCODE_SHA256):
            ap.error('experimental register optimizations require verified '
                     'CoDSP.exe 1.5 p-code')
    if args.prune_hot_register_writes and (args.shared_spaces or args.global_temporaries):
        ap.error('--prune-hot-register-writes requires the disjoint register/RAM '
                 'and local temporary layout')
    if args.x87_virtual_stack and args.cache_hot_registers:
        ap.error('--x87-virtual-stack excludes --cache-hot-registers')
    if args.x87_double_slots and args.cache_hot_registers:
        ap.error('--x87-double-slots excludes --cache-hot-registers')
    if args.x87_vstack_cfg and not args.x87_virtual_stack:
        ap.error('--x87-vstack-cfg requires --x87-virtual-stack')
    if args.x87_status_liveness and (args.module_flag_liveness or args.keep_dead_flags):
        ap.error('--x87-status-liveness works with the per-chunk flag DCE only')
    if args.module_flag_liveness and args.keep_dead_flags:
        ap.error('--module-flag-liveness conflicts with --keep-dead-flags')
    insns, userops, funcs = parse(args.pcode)
    if args.mmx_trap:
        print(f'MMX instructions replaced by an error: {len(trap_mmx(insns, userops))}')
    try:
        insns, userops = rounding_control(insns, userops, parse_addresses(args.x87_rounding_control))
    except ValueError as error:
        ap.error(f'--x87-rounding-control: {error}')
    if args.x87_fprem:
        insns, userops = fprem(insns, userops)
    limits = {'r': 0x2000, 'u': 0x400000}  # must match R[] / U[] in runtime/guest.c
    for _, _, ops in insns:
        for _, o, ins in ops:
            for v in (o, *ins):
                if v and v[0] in limits and v[1] + v[2] > limits[v[0]]:
                    raise SystemExit(f'{v[0]} space offset 0x{v[1]:x} exceeds the runtime array')
    pe = PEFile(args.pe)
    ident = ''.join(c if c.isalnum() else '_' for c in args.pe.stem.lower())
    fast_entry_chunks = None
    if args.fast_entry_locals and not args.fast_entry_chunks:
        ap.error('--fast-entry-locals requires --fast-entry-chunks')
    if args.fast_entry_chunks:
        if args.shared_spaces:
            ap.error('--fast-entry-chunks requires separate register/RAM spaces')
        fast_entry_chunks = ('all' if args.fast_entry_chunks == 'all' else
                             frozenset(int(x) for x in args.fast_entry_chunks.split(',')))
    stats = {}
    units = []
    if args.function_units:
        starts = sorted(set(funcs))
        for v in args.function_units.split(','):
            lo = int(v, 16)
            later = [a for a in starts if a > lo]
            units.append((lo, later[0] if later else lo + 0x10000))
    bodies, main_src, unsupported = generate(insns, userops, pe, args.pe.name, ident, args.parts,
                                             not args.global_temporaries, not args.shared_spaces,
                                             not args.keep_dead_flags, args.prune_dead_temporaries,
                                             dead_temp_parts, args.cache_hot_registers,
                                             args.prune_hot_register_writes,
                                             args.module_flag_liveness,
                                             args.x87_virtual_stack,
                                             args.x87_value_cache,
                                             fast_entry_chunks=fast_entry_chunks,
                                             function_entries=funcs, stats=stats,
                                             fast_entry_locals=args.fast_entry_locals,
                                             fast_entry_locals_max=args.fast_entry_locals_max,
                                             fast_direct_calls=args.fast_direct_calls,
                                             function_units=units,
                                             x87_double_slots=args.x87_double_slots,
                                             entry_hooks=entry_hooks,
                                             rep_string_fast=args.rep_string_fast,
                                             x87_vstack_cfg=args.x87_vstack_cfg,
                                             x87_status_liveness=args.x87_status_liveness)
    if args.parts == 1:
        # drop the repeated header (comment, include, guard if any, blank line)
        skip = (3 + (len(X87_DOUBLE_SLOTS_GUARD) if args.x87_double_slots else 0)
                + (len(REP_SPAN_DEFAULT) if args.rep_string_fast else 0))
        args.out.write_text(bodies[0] + main_src.split('\n', skip)[skip])
        files = [args.out]
    else:
        files = [args.out.with_name(f'{args.out.stem}_p{k}.c') for k in range(args.parts)]
        for f, b in zip(files, bodies):
            f.write_text(b)
        args.out.write_text(main_src)
        files.append(args.out)
    if args.function_map_out:
        _, _, bodies = scan_pcode_provenance(args.pcode)
        mapping = build_function_map([(addr, length) for addr, length, _ in insns],
                                     funcs, args.pe.name, parts=args.parts, chunk_size=CHUNK,
                                     function_bodies=bodies)
        write_function_map(args.function_map_out, mapping)
    print(f'{len(insns)} instructions -> ' + ' '.join(str(f) for f in files))
    if stats.get('fast_chunks'):
        print(f"fast entry chunks: {stats['fast_chunks']}, dispatch cases "
              f"{stats['fast_entries']} of {stats['fast_instructions']} instructions"
              + (f", register locals in {stats['fast_locals']}" if 'fast_locals' in stats else '')
              + (f", direct calls {stats['direct_calls']}" if 'direct_calls' in stats else ''))
    if stats.get('function_units'):
        print('function units:', stats['function_units'])
    if unsupported:
        print('unsupported:', unsupported)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
