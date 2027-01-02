#!/usr/bin/env python3
"""Function-level, typed translation of hot guest functions (fnlevel backend).

One guest function becomes one C function whose guest state is typed C
locals instead of bytes behind `guest_regs`:

* every non-x87 register group the function touches (EAX with AL/AH/AX,
  each flag byte, EIP, FPU words, single XMM lanes ...) that spans at most
  8 bytes is a uint32_t/uint64_t local; sub-register reads and writes are
  shifts and masks;
* p-code temporaries of at most 8 bytes are typed locals, not `T[]` bytes;
* integer p-code operations on operands of at most 8 bytes use 32/64-bit
  C arithmetic; everything else (floats, division, wider values, the x87
  stack, its binary64 value cache) is emitted by pcode2c's own `Gen` and
  `emit_virtual_stack_chunk`, so its semantics are pcode2c's by construction;
* registers are loaded at an entry only when live there, stored at an exit
  only when possibly written since the last synchronisation, flushed before
  and reloaded (only the live ones) after a direct call to other guest code;
* flag writes that no read or exit can observe inside the function are not
  emitted. `abi_flags=True` (opt-in) also treats CF/PF/ZF/SF/OF as dead at
  CALL/CALLIND/RETURN, an MSVC calling-convention assumption.

The unit is entered from the function's fast chunk at each of its dispatcher
entries (function start, call return sites ...): `patch_fast_chunk` replaces
those `case` lines. Any other PC keeps using the chunk translation.

With --unit-calls a CALL to another unit's start calls its C function; with
--indirect-unit-calls also CALLIND, BRANCHIND and jumps out of the unit reach
other units (a per-module hash of unit starts, unit_table) or, for direct
jumps, the target's chunk, instead of returning to the dispatcher; with
--thunk-calls those CALLIND/BRANCHIND also run host thunks (imports) in place
through the runtime's guest_thunk_call and continue in the unit.

A switch (`jmp [reg*4 + table]`, its table read from the PE) whose cases are
entries of the unit writes back its dirty registers and jumps straight to the
case's entry label, without the entry dispatch's reload of every register
live at some entry: the cases are liveness successors of the BRANCHIND. Any
other target leaves as before (--no-switch-dispatch: always leave).

With --self-calls a CALL to an entry of the unit itself (recursion, or a second
function inside the same Ghidra range) is a C call of the unit like any other
unit call (self_call_sites). Without it that CALL is a jump inside the C
function, so the callee's RET leaves the unit with PC at the inner return site:
no C caller expects that PC, every one of them returns, and the dispatcher
resumes the whole guest call chain one return site at a time.

Units listed in the HLE registry (tools/recomp/hle/<ident>.py) get hand-written
C for their verified entries in front of the translated body (hle.apply);
`--no-hle` patches the plain translation.

The generated C is derived from proprietary code: never commit it.
"""
from __future__ import annotations

import argparse
import bisect
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pcode2c  # noqa: E402
import hle  # noqa: E402
from pcode2c import Gen, rel, emit_virtual_stack_chunk, DIRECT_CALL_DEPTH  # noqa: E402
from flag_liveness import FLAGS, PURE  # noqa: E402
from x87_virtual_stack import touches_stack  # noqa: E402

CT = {32: 'uint32_t', 64: 'uint64_t', 128: 'u128'}
EXIT_KIND = {'BRANCHIND': 'jump', 'CALLIND': 'call', 'RETURN': 'ret'}
TYPED_OPS = frozenset('''COPY LOAD STORE INT_ADD INT_SUB INT_MULT INT_AND INT_OR INT_XOR
INT_EQUAL INT_NOTEQUAL INT_LESS INT_LESSEQUAL INT_SLESS INT_SLESSEQUAL INT_CARRY INT_SCARRY
INT_SBORROW INT_ZEXT INT_SEXT INT_NEGATE INT_2COMP BOOL_NEGATE BOOL_AND BOOL_OR BOOL_XOR
PIECE SUBPIECE POPCOUNT INT_LEFT INT_RIGHT INT_SRIGHT BRANCH CALL CBRANCH BRANCHIND CALLIND
RETURN'''.split())


def bits_of(n):
    return 32 if n <= 4 else 64 if n <= 8 else 128


def lit(value, n):
    return f'0x{value:x}u' if n <= 4 else f'0x{value:x}ull'


def mlit(n):
    return lit((1 << 8 * n) - 1, n)


def msk(e, n, bits):
    """Canonical (zero-extended) n-byte value of expression e of C type `bits`."""
    return e if 8 * n == bits else f'(({e})&{mlit(n)})'


def cast(e, frm, to):
    return e if frm == to else f'(({CT[to]})({e}))'


def sext(e, n):
    """int64_t sign extension of a canonical n-byte value (n <= 8)."""
    if n in (1, 2, 4, 8):
        return f'((int64_t)(int{8 * n}_t)({e}))'
    s = 64 - 8 * n
    return f'(((int64_t)((uint64_t)({e})<<{s}))>>{s})'


class Cell:
    __slots__ = ('name', 'base', 'span', 'bits', 'flag')

    def __init__(self, name, base, span, flag=False):
        self.name, self.base, self.span, self.bits, self.flag = name, base, span, bits_of(span), flag

    def covers(self, v):
        return v[1] == self.base and v[2] == self.span


def _overlaps(cell, byte_set):
    return any(b in byte_set for b in range(cell.base, cell.base + cell.span))


def _groups(ranges):
    """Merge overlapping [lo, hi) byte ranges (adjacent ranges stay apart)."""
    out = []
    for lo, hi in sorted(ranges):
        if out and lo < out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return [tuple(g) for g in out]


def _flag_bytes(v):
    return {b for b in range(v[1], v[1] + v[2]) if b in FLAGS} if v and v[0] == 'r' else set()


# CALLOTHERs that only read their inputs and write their output (x87 math,
# lock-prefix markers): pcode2c emits them as pure helper calls, so they are
# ordinary dataflow ops here. Any other CALLOTHER may observe R and is refused.
# Set by --x87-double-slots: units use pcode2c's binary64 ST slots, matching
# parts translated with pcode2c --x87-double-slots.
DSLOTS = False
PURE_CALLOTHER = frozenset({'fsin', 'fcos', 'fptan', 'fpatan', 'fscale', 'fsqrt', 'f2xm1',
                            'fyl2x', 'frndint', 'fprem', 'fprem1', pcode2c.FRNDINT_RC, 'log2', 'LOCK', 'UNLOCK'})


def unit_callother(name):
    """CALLOTHERs a unit may contain: pcode2c emits them as helper calls that
    never touch guest_regs (x87 math, lock markers; rdtsc_val() and
    cpuid_ptr() read host state only), so the typed locals stay coherent.
    swi (INT n) is pcode2c's unsupported("swi"): guest_fatal, the game ends
    there in either translation (its register dump may show stale values)."""
    return name in PURE_CALLOTHER or name in ('rdtsc', 'swi') or name.startswith('cpuid')


class Analysis:
    """Op-level CFG of one function plus flag and register-cell dataflow."""

    def __init__(self, body, chunk_of, abi_flags=False, pure_ops=frozenset(), names=None,
                 unit_calls=None, hle_resume=frozenset(), branch_targets=None, strict_exits=frozenset()):
        self.body = body
        # exit nodes where abi_flags does not apply (the RETURN of an inlined
        # callee translated without ABI flags: inline_callees)
        self.strict = strict_exits
        self.index = {a: j for j, (a, _, _) in enumerate(body)}
        self.end_of = {a + n: j for j, (a, n, _) in enumerate(body)}
        self.abi = abi_flags
        self.nodes, self.succ, self.exit_kind, self.sync = [], {}, {}, {}
        self.call_target = {}
        self.icall_ret = {}   # CALLIND node -> return site (an instruction of the unit)
        self.jump_target = {}  # exit node of a BRANCH/CBRANCH/CALL with a known target -> target
        # BRANCHIND node of a switch -> case targets that are unit entries
        # (build_unit: jump_tables). The node writes back its dirty cells
        # (flush_set) and then jumps to the case's entry label without
        # reloading: each case is a successor for liveness (a cell live at the
        # case is live here, so its local holds the current value) but
        # carries nothing dirty (_dirty), exactly the state the entry
        # dispatch would give it. Any other target leaves as before.
        self.branch_targets = {}
        index = self.index
        for j, (addr, length, ops) in enumerate(body):
            nxt = addr + length
            for i in range(len(ops) + 1):
                node = (j, i)
                self.nodes.append(node)
                s = []
                if i == len(ops):
                    if j + 1 < len(body) and body[j + 1][0] == nxt:
                        s.append((j + 1, 0))
                    else:
                        self.exit_kind[node] = 'jump'
                else:
                    mn, _, ins = ops[i]
                    if mn in ('BRANCH', 'CBRANCH', 'CALL'):
                        kind = 'call' if mn == 'CALL' else 'jump'
                        tgt = ins[0]
                        if tgt[0] == 'c':
                            t = i + rel(tgt[1])
                            if t < 0:
                                raise ValueError(f'backward relative branch before op 0 at {addr:x}')
                            if t < len(ops):
                                s.append((j, t))
                            elif nxt in index:
                                s.append((index[nxt], 0))
                            else:
                                self.exit_kind[node] = kind
                                if kind == 'jump':
                                    self.jump_target[node] = nxt
                        else:
                            t = tgt[1]
                            if t in index:
                                s.append((index[t], 0))
                            else:
                                self.exit_kind[node] = kind
                                self.jump_target[node] = t
                                if mn == 'CALL' and t in chunk_of and nxt in index:
                                    self.sync[node] = (index[nxt], 0)
                                    self.call_target[node] = (t, nxt)
                        if mn == 'CBRANCH':
                            s.append((j, i + 1))
                    elif mn in EXIT_KIND:
                        self.exit_kind[node] = EXIT_KIND[mn]
                        if mn == 'CALLIND' and nxt in index:
                            self.icall_ret[node] = nxt
                        if mn == 'BRANCHIND' and (branch_targets or {}).get(addr):
                            targets = tuple(branch_targets[addr])
                            self.branch_targets[node] = targets
                            s.extend((index[t], 0) for t in targets)
                    else:
                        if mn == 'CALLOTHER' and ins[0][1] not in pure_ops:
                            name = (names or {}).get(ins[0][1], f'op{ins[0][1]}')
                            raise ValueError(f'unsupported CALLOTHER {name} at {addr:x}')
                        s.append((j, i + 1))
                self.succ[node] = s
        self.order = list(reversed(self.nodes))
        self.removed = self._dead_flags()
        self._cells()
        self._pass_through(unit_calls or {}, hle_resume)
        self._dirty()
        self._live()

    def _pass_through(self, unit_calls, hle_resume):
        """Register cells a unit call does not have to flush before / reload after.

        unit_calls: {target: summary}; summary is (read bytes, written bytes)
        of everything the callee can run before it returns (unit_summary),
        or None. For a direct call to such a target, `pass_info[node]` =
        (touched, written) cells: a cell the callee never touches keeps its
        value in the local across the call (flushed only if the call falls
        back to the dispatcher), a cell it only reads is flushed but not
        reloaded. Return sites in hle_resume (the unit's own HLE entries,
        which need every register in guest_regs) keep the full flush.
        """
        self.pass_info = {}
        for node, (t, ret) in self.call_target.items():
            summary = unit_calls.get(t)
            if summary is None or ret in hle_resume:
                continue
            reads, writes = summary
            touched = {c for c in self.cells if _overlaps(c, reads) or _overlaps(c, writes)}
            written = {c for c in self.cells if _overlaps(c, writes)}
            self.pass_info[node] = (touched, written)

    def flushed_before(self, n):
        """Cells written back before the call at node n (all of flush_set without pass_info)."""
        fs = self.flush_set(n)
        return fs & self.pass_info[n][0] if n in self.pass_info else fs

    def carried(self, n, cells):
        """The dirty cells of `cells` still dirty after the call at pass node n
        (neither flushed before it nor reloaded after it)."""
        touched, written = self.pass_info[n]
        abi = self.abi
        return {c for c in cells if c not in written and (c not in touched or (abi and c.flag))}

    def op(self, node):
        j, i = node
        ops = self.body[j][2]
        return ops[i] if i < len(ops) else None

    def observed_flags(self, kind, node=None):
        return set() if self.abi and kind in ('call', 'ret') and node not in self.strict else set(FLAGS)

    def _backward(self, gen, kill):
        live = {n: set() for n in self.nodes}
        changed = True
        while changed:
            changed = False
            for n in self.order:
                out = set()
                for s in self.succ[n]:
                    out |= live[s]
                new = gen(n) | (out - kill(n))
                if new != live[n]:
                    live[n] = new
                    changed = True
        return live

    def _dead_flags(self):
        removed = set()
        while True:
            def gen(n, removed=removed):
                op = self.op(n)
                g = set()
                if op is not None and n not in removed:
                    for v in op[2]:
                        g |= _flag_bytes(v)
                if n in self.exit_kind:
                    g |= self.observed_flags(self.exit_kind[n], n)
                return g

            def kill(n, removed=removed):
                op = self.op(n)
                return _flag_bytes(op[1]) if op is not None and n not in removed else set()
            live = self._backward(gen, kill)
            new = set()
            for n in self.nodes:
                op = self.op(n)
                if op is None or n in removed or n in self.exit_kind:
                    continue
                mn, out, _ = op
                fb = _flag_bytes(out)
                if not fb or mn not in PURE or len(fb) != out[2]:
                    continue
                if not fb & set().union(*(live[s] for s in self.succ[n])):
                    new.add(n)
            if not new:
                return removed
            removed |= new

    @staticmethod
    def _layout(ranges, prefix, make):
        """Map each [lo, hi) access to the locals that hold it.

        A group of overlapping accesses spanning at most 8 bytes is one
        local; a wider group whose accesses are all whole 4-byte lanes
        (SSE: movss/movsd/movups) is one uint32_t per lane; anything else
        stays in its original byte storage. Returns {(off, size): [Cell]}.
        """
        mapping = {}
        for lo, hi in _groups(ranges):
            inside = [(a, b) for a, b in ranges if lo <= a and b <= hi]
            if hi - lo <= 8:
                cell = make(f'{prefix}_{lo:x}', lo, hi - lo)
                for a, b in inside:
                    mapping[(a, b - a)] = [cell]
            elif all((a - lo) % 4 == 0 and (b - a) % 4 == 0 for a, b in inside):
                lanes = {o: make(f'{prefix}_{o:x}', o, 4) for o in range(lo, hi, 4)}
                for a, b in inside:
                    mapping[(a, b - a)] = [lanes[o] for o in range(a, b, 4)]
        return mapping

    def _cells(self):
        ranges = set()
        for _, _, ops in self.body:
            for _, out, ins in ops:
                for v in (out, *ins):
                    if v and v[0] == 'r' and not touches_stack(v):
                        ranges.add((v[1], v[1] + v[2]))
        made = {}

        def reg(name, base, span):
            return made.setdefault(name, Cell(name, base, span,
                                              flag=set(range(base, base + span)) <= FLAGS))
        self.reg_cells = self._layout(ranges, 'rc', reg)   # (off, size) -> [Cell]
        self.cells = list(made.values())
        # typed temporaries per instruction; values never cross instructions
        self.tmp_cells = {}  # (j, off, size) -> [Cell]
        self.tmp_decl = {}

        def tmp(name, base, span):
            name = f'{name}_{span}'
            return self.tmp_decl.setdefault(name, Cell(name, base, span))
        for j, (_, _, ops) in enumerate(self.body):
            rs = {(v[1], v[1] + v[2]) for _, out, ins in ops for v in (out, *ins) if v and v[0] == 'u'}
            for (a, n), cells in self._layout(rs, 'ut', tmp).items():
                self.tmp_cells[(j, a, n)] = cells

    def reg_cell(self, v):
        return self.reg_cells.get((v[1], v[2])) if v and v[0] == 'r' else None

    def _rw(self, n):
        """(reads, writes, kills) of promoted register cells at node n."""
        op = self.op(n)
        if op is None or n in self.removed:
            return set(), set(), set()
        _, out, ins = op
        reads = {c for v in ins for c in (self.reg_cell(v) or ())}
        writes, kills = set(), set()
        cells = self.reg_cell(out)
        if cells:
            writes |= set(cells)
            if len(cells) > 1 or cells[0].covers(out):
                kills |= set(cells)
            else:
                reads |= set(cells)
        return reads, writes, kills

    def _dirty(self):
        rw = {n: self._rw(n) for n in self.nodes}
        self.rw = rw
        dirty = {n: set() for n in self.nodes}
        changed = True
        while changed:
            changed = False
            for n in self.nodes:
                out = dirty[n] | rw[n][1]
                if n in self.branch_targets:
                    out = set()  # a switch writes back before it jumps to a case
                for s in self.succ[n]:
                    if not out <= dirty[s]:
                        dirty[s] |= out
                        changed = True
                if n in self.pass_info:  # dirty cells the call neither flushes nor reloads
                    s, keep = self.sync[n], self.carried(n, out)
                    if not keep <= dirty[s]:
                        dirty[s] |= keep
                        changed = True
        self.dirty = dirty

    def flush_set(self, n):
        kind = self.exit_kind.get(n)
        if kind is None:
            return set()
        if self.abi and kind in ('call', 'ret') and n not in self.strict:
            return {c for c in self.dirty[n] if not c.flag}
        return set(self.dirty[n])

    def _live(self):
        if not self.pass_info:
            self.live = self._backward(lambda n: self.rw[n][0] | self.flush_set(n),
                                       lambda n: self.rw[n][2])
            return
        # A pass node also reads the cells whose value it carries to the return site.
        live = {n: set() for n in self.nodes}
        changed = True
        while changed:
            changed = False
            for n in self.order:
                out = set()
                for s in self.succ[n]:
                    out |= live[s]
                new = self.rw[n][0] | self.flush_set(n) | (out - self.rw[n][2])
                if n in self.pass_info:  # not reloaded: the local value is used after the call
                    new |= live[self.sync[n]] - self.pass_info[n][1]
                if new != live[n]:
                    live[n] = new
                    changed = True
        self.live = live


def _sorted(cells):
    return sorted(cells, key=lambda c: c.base)


class FnGen(Gen):
    """pcode2c.Gen with typed locals for promoted registers and temporaries."""

    def __init__(self, userops, an: Analysis, ident):
        super().__init__(userops)
        self.an = an
        self.ident = ident
        self.cur = None
        self.node_of = {}
        for j, (_, _, ops) in enumerate(an.body):
            for i, (_, _, ins) in enumerate(ops):
                self.node_of[id(ins)] = (j, i)
        self.typed = self.fallback = 0

    # ---- storage ----
    def cell_of(self, v):
        if v is None:
            return None
        if v[0] == 'r':
            return self.an.reg_cell(v)
        if v[0] == 'u' and self.cur is not None:
            return self.an.tmp_cells.get((self.cur[0], v[1], v[2]))
        return None

    def trd(self, v):
        """(C expression, bits) of the canonical value of varnode v."""
        n = v[2]
        b = bits_of(n)
        if v[0] == 'c':
            if n > 8:
                return None
            return lit(v[1] & ((1 << 8 * min(n, 8)) - 1), n), b
        cells = self.cell_of(v)
        if not cells:
            if n > 8:
                return None
            return f'(({CT[b]}){super().rd(v)})', b
        if len(cells) > 1:  # whole 4-byte lanes, low lane first
            parts = [f'(({CT[b]}){c.name}<<{32 * k})' if k else f'(({CT[b]}){c.name})'
                     for k, c in enumerate(cells)]
            return '(' + '|'.join(parts) + ')', b
        c = cells[0]
        if c.covers(v):
            return c.name, c.bits
        sh = 8 * (v[1] - c.base)
        e = f'({c.name}>>{sh})' if sh else c.name
        return cast(msk(e, n, c.bits), c.bits, b), b

    def twr(self, v, e, eb):
        """Statement storing canonical typed expression e (bits eb) to varnode v."""
        n = v[2]
        cells = self.cell_of(v)
        if not cells:
            return super().wr(v, f'(u128)({e})')
        if len(cells) > 1:
            lanes = ' '.join(f'{c.name}=(uint32_t)(fnl_w>>{32 * k});' if k else f'{c.name}=(uint32_t)fnl_w;'
                             for k, c in enumerate(cells))
            return f'{{ {CT[eb]} fnl_w=({e}); {lanes} }}'
        c = cells[0]
        if c.covers(v):
            return f'{c.name}={cast(e, eb, c.bits)};'
        sh = 8 * (v[1] - c.base)
        m = (1 << 8 * n) - 1
        keep = ((1 << 8 * c.span) - 1) & ~(m << sh)
        val = cast(msk(e, n, eb), eb, c.bits)
        return f'{c.name}=({c.name}&{lit(keep, c.span)})|({val}<<{sh});'

    def rd(self, v):
        if self.cell_of(v):
            e, b = self.trd(v)
            return e if b == 128 else f'((u128)({e}))'
        return super().rd(v)

    def wr(self, v, expr):
        cells = self.cell_of(v)
        if cells:
            if len(cells) > 1:
                return self.twr(v, f'((u128)({expr}))', 128)
            b = bits_of(v[2])
            return self.twr(v, msk(f'(({CT[b]})({expr}))', v[2], b), b)
        return super().wr(v, expr)

    # ---- operations ----
    def _typed_ok(self, mnem, out, ins):
        if mnem not in TYPED_OPS:
            return False
        for v in (out, *ins):
            if v is not None and (v[2] > 8 or touches_stack(v)):
                return False
        return True

    def _lanes_mem(self, mnem, out, ins):
        """LOAD/STORE of a lane group as per-lane accesses from one host pointer.

        Byte-identical to the single wide memcpy (same pointer, same bytes);
        separate lane accesses let clang's SLP vectorizer see SSE code.
        """
        v = out if mnem == 'LOAD' else ins[2]
        cells = self.cell_of(v)
        if not cells or len(cells) < 2 or touches_stack(ins[1]) or ins[1][2] > 8:
            return None
        a, _ = self.trd(ins[1])
        if mnem == 'LOAD':
            body = ' '.join(f'{c.name}=(uint32_t)rd(fnl_p+{4 * k},4);' for k, c in enumerate(cells))
            return f'{{ const uint8_t *fnl_p=G((uint32_t){a}); {body} }}'
        body = ' '.join(f'wr(fnl_p+{4 * k},4,(u128){c.name});' for k, c in enumerate(cells))
        return f'{{ uint8_t *fnl_p=G((uint32_t){a}); {body} }}'

    def _op(self, mnem, out, ins, jump, rel_label):
        if mnem in ('LOAD', 'STORE'):
            text = self._lanes_mem(mnem, out, ins)
            if text is not None:
                self.typed += 1
                return text
        if self._typed_ok(mnem, out, ins):
            text = self._typed(mnem, out, ins, jump)
            if text is not None:
                self.typed += 1
                return text
        self.fallback += 1
        return super()._op(mnem, out, ins, jump, rel_label)

    def _typed(self, mnem, out, ins, jump):
        n = out[2] if out else 0
        C = bits_of(n) if out else 32
        A = self.trd
        if mnem == 'COPY':
            e, b = A(ins[0])
            return self.twr(out, cast(e, b, C), C)
        if mnem == 'LOAD':
            a, _ = A(ins[1])
            return self.twr(out, f'(({CT[C]})rd(G((uint32_t){a}),{n}))', C)
        if mnem == 'STORE':
            a, _ = A(ins[1])
            e, _ = A(ins[2])
            return f'wr(G((uint32_t){a}),{ins[2][2]},(u128)({e}));'
        if mnem in ('BRANCH', 'CALL'):
            return jump(ins[0])
        if mnem == 'CBRANCH':
            b, _ = A(ins[1])
            return f'if ({b}) {{ {jump(ins[0])} }}'
        if mnem in EXIT_KIND:
            a, _ = A(ins[0])
            return f'PC=(uint32_t){a}; goto dyn;'
        a, ab = A(ins[0])
        isz = ins[0][2]
        if len(ins) > 1:
            b, bb = A(ins[1])
            W = max(ab, bb, C)
            a2, b2 = cast(a, ab, W), cast(b, bb, W)
        binop = {'INT_ADD': '+', 'INT_SUB': '-', 'INT_MULT': '*', 'INT_AND': '&', 'INT_OR': '|',
                 'INT_XOR': '^'}
        cmp = {'INT_EQUAL': '==', 'INT_NOTEQUAL': '!=', 'INT_LESS': '<', 'INT_LESSEQUAL': '<='}
        scmp = {'INT_SLESS': '<', 'INT_SLESSEQUAL': '<='}
        if mnem in binop:
            return self.twr(out, cast(msk(f'({a2}{binop[mnem]}{b2})', n, W), W, C), C)
        if mnem in cmp:
            return self.twr(out, f'((uint32_t)({a2}{cmp[mnem]}{b2}))', 32)
        if mnem in scmp:
            return self.twr(out, f'((uint32_t)({sext(a, isz)}{scmp[mnem]}{sext(b, ins[1][2])}))', 32)
        if mnem == 'INT_CARRY':
            return self.twr(out, f'((uint32_t)({msk(f"{a2}+{b2}", isz, W)}<{a2}))', 32)
        if mnem in ('INT_SCARRY', 'INT_SBORROW'):
            fn = 'scarry' if mnem == 'INT_SCARRY' else 'sborrow'
            return self.twr(out, f'((uint32_t){fn}({a},{b},{isz}))', 32)
        if mnem == 'INT_ZEXT':
            return self.twr(out, cast(a, ab, C), C)
        if mnem == 'INT_SEXT':
            return self.twr(out, msk(f'(({CT[C]}){sext(a, isz)})', n, C), C)
        if mnem == 'INT_NEGATE':
            return self.twr(out, msk(f'(~{cast(a, ab, C)})', n, C), C)
        if mnem == 'INT_2COMP':
            return self.twr(out, msk(f'(-{cast(a, ab, C)})', n, C), C)
        if mnem == 'BOOL_NEGATE':
            return self.twr(out, f'((uint32_t)!({a}))', 32)
        if mnem in ('BOOL_AND', 'BOOL_OR', 'BOOL_XOR'):
            o = {'BOOL_AND': '&', 'BOOL_OR': '|', 'BOOL_XOR': '^'}[mnem]
            return self.twr(out, cast(f'(({a2}{o}{b2})&1u)', W, 32), 32)
        if mnem == 'PIECE':
            e = f'(({cast(a, ab, C)}<<{8 * ins[1][2]})|{cast(b, bb, C)})'
            return self.twr(out, msk(e, n, C), C)
        if mnem == 'SUBPIECE':
            k = 8 * ins[1][1]
            if k >= ab:
                return None
            e = f'({a}>>{k})' if k else a
            return self.twr(out, cast(msk(e, n, ab), ab, C), C)
        if mnem == 'POPCOUNT':
            return self.twr(out, msk(f'((uint32_t)__builtin_popcountll({a}))', n, 32), 32) if C == 32 \
                else None
        if mnem == 'INT_LEFT':
            W2 = max(ab, C)
            e = msk(f'({cast(a, ab, W2)}<<({b}))', n, W2)
            return self.twr(out, f'(({b})>={8 * n}u ? ({CT[C]})0 : {cast(e, W2, C)})', C)
        if mnem == 'INT_RIGHT':
            e = msk(f'({a}>>({b}))', n, ab)
            return self.twr(out, f'(({b})>={8 * isz}u ? ({CT[C]})0 : {cast(e, ab, C)})', C)
        if mnem == 'INT_SRIGHT':
            e = f'(({CT[C]})(uint64_t)({sext(a, isz)}>>(({b})>63u ? 63u : (unsigned)({b}))))'
            return self.twr(out, msk(e, n, C), C)
        return None

    def op(self, mnem, out, ins, jump, rel_label):
        node = self.node_of[id(ins)]
        self.cur = node
        text = super().op(mnem, out, ins, jump, rel_label)
        an = self.an
        if node not in an.exit_kind:
            if 'return;' in text or 'goto dyn;' in text:
                raise AssertionError(f'unexpected exit in {node}: {text}')
            return text
        flush = flush_code(an.flush_set(node))
        if node in an.branch_targets:
            converted = self._switch_exit(node, text, flush)
            if converted is not None:
                return converted
        if node in an.sync:
            t, ret = an.call_target[node]
            exit_text = f'PC=0x{t:x}u; return;'
            if not text.endswith(exit_text):
                raise AssertionError(f'direct call shape at {node}: {text}')
            uc = self.unit_calls.get(t)
            if uc is not None:
                return text[:-len(exit_text)] + self._unit_call(node, t, ret, uc)
            callee = f'{self.ident}_chunk_{self.chunk_of[t]}'
            reload = load_code(an.live[an.sync[node]])
            call = (f'PC=0x{t:x}u; {flush}{{ extern void {callee}(void); '
                    f'FNL_ESCAPE(guest_regs, guest_mem); '
                    f'if (fnl_call({callee}) && PC == 0x{self.pc_of(ret):x}u) {{ {reload}goto L_{ret:x}; }} }} '
                    f'return/*fnl*/;')
            self.direct_calls += 1
            return text[:-len(exit_text)] + call
        if self.indirect:
            converted = self._indirect_exit(node, text, flush)
            if converted is not None:
                return converted
        text = text.replace('goto dyn;', flush + 'return/*fnl*/;')
        return text.replace('return;', flush + 'return/*fnl*/;')

    def pc_of(self, addr):
        """The guest PC of instruction `addr` (an inlined copy's original address, inline_callees)."""
        return self.orig.get(addr, addr)

    def _switch_exit(self, node, text, flush):
        """A switch's BRANCHIND whose cases are entries of this unit, or None.

        PC is set to the loaded target and the dirty cells are written back
        as for any exit; a case target then goes to its entry label (the one
        the entry dispatch uses) directly, without the entry dispatch's
        reload: the cases are liveness successors of this node (Analysis), so
        every cell live there already holds its current value, and nothing
        is dirty, as after the entry dispatch. Any other target leaves
        exactly as the plain BRANCHIND does (re-entering the unit's entry
        dispatch with --indirect-unit-calls, else returning to the
        dispatcher). Measured alternatives: keeping the cells dirty across
        the switch spreads them over every handler's exits (slower), and a
        per-case reload of the live cells grows the code (slower).
        """
        if text.count('goto dyn;') != 1:
            return None
        if self.indirect:
            self.stats['indirect_jumps'] += 1
            leave = 'goto fnl_entry;'
        else:
            leave = 'return/*fnl*/;'
        k = self.entry_number
        targets = self.an.branch_targets[node]
        cases = ' '.join(f'case {k[t]}: FNL_SWITCH_HIT(); goto L_{t:x};' for t in targets)
        self.switch_cases += len(targets)
        return text.replace('goto dyn;', f'{flush}switch ({self.entry_index}) {{ {cases} default: {leave} }}')

    def icall_code(self):
        """(declarations, call expression) of a call through the module's unit table.

        With thunk calls (unit_table's `thunks`) a target PC in the host thunk
        range runs the thunk in place (fnl_tcall) instead; both return 0 with
        nothing done when the PC is neither a unit start nor a thunk."""
        ind = self.indirect
        call = f'{ind["call"]}(guest_regs, guest_mem)'
        if ind.get('thunks'):
            self.stats['thunk_sites'] += 1
            call = f'(PC >= GUEST_THUNK_BASE ? fnl_tcall(guest_regs, guest_mem) : {call})'
        return (f'extern FNL_HIDDEN int {ind["call"]}(uint8_t *restrict, uint8_t *restrict); ', call)

    def tail_code(self, t):
        """Statements that run the unit starting at t (if any) before the unit returns, or ''."""
        uc = self.unit_calls.get(t)
        if uc is None:
            if t not in self.chunk_of:
                return ''
            self.stats['chunk_tail_calls'] += 1  # guest code of this module outside the units
            callee = f'{self.ident}_chunk_{self.chunk_of[t]}'
            return (f'{{ extern void {callee}(void); FNL_ESCAPE(guest_regs, guest_mem); '
                    f'(void)fnl_call({callee}); }} ')
        self.stats['tail_calls'] += 1
        name = uc['name']
        return (f'{{ extern FNL_UNIT void {name}(uint8_t *restrict, uint8_t *restrict); '
                f'(void)fnl_ucall({name}, guest_regs, guest_mem); }} ')

    def _indirect_exit(self, node, text, flush):
        """--indirect-unit-calls at an exit node, or None (plain exit).

        Everything the plain exit writes back is written back first, so the
        dispatcher would enter the target with this very state. CALLIND with
        its return site in the unit: the unit starting at the target (unit
        table) is called; PC == return site afterwards continues there with
        every live register reloaded (the callee is unknown: nothing passes
        through), anything else returns as the plain exit does. CALLIND
        without a return site in the unit, and jumps to a known unit start:
        tail call, then return with whatever PC the callee left; a jump to
        other code of the module calls its chunk (fnl_call) the same way, so a
        unit caller still finds PC at its return site afterwards. BRANCHIND:
        re-enter this unit's own entry dispatch (a target that is not one of
        its entries reaches `default:`, which tries the unit table).
        """
        an = self.an
        mn = an.op(node)[0]
        if mn in ('CALLIND', 'BRANCHIND'):
            if text.count('goto dyn;') != 1:
                return None
            if mn == 'BRANCHIND':
                self.stats['indirect_jumps'] += 1
                return text.replace('goto dyn;', flush + 'goto fnl_entry;')
            decl, call = self.icall_code()
            ret = an.icall_ret.get(node)
            if ret is None:
                self.stats['indirect_tail_calls'] += 1
                return text.replace('goto dyn;', f'{flush}{{ {decl}(void){call}; }} return/*fnl*/;')
            self.stats['indirect_calls'] += 1
            reload = load_code(an.live[(an.index[ret], 0)])
            return text.replace('goto dyn;', f'{flush}{{ {decl}if ({call} && PC == 0x{self.pc_of(ret):x}u) '
                                             f'{{ {reload}goto L_{ret:x}; }} }} return/*fnl*/;')
        t = an.jump_target.get(node)
        if t is None or not (t in self.unit_calls or (an.exit_kind[node] == 'jump' and t in self.chunk_of)):
            return None
        if text.count('return;') != 1 or f'PC=0x{t:x}u; return;' not in text:
            return None
        return text.replace('return;', flush + self.tail_code(t) + 'return/*fnl*/;')

    def _unit_call(self, node, t, ret, uc):
        """A CALL to the start of another unit (or its inlined HLE body), or to an entry
        of this one (t is then its self_call_sites alias).

        The callee is entered as the chunk wrapper would enter it (PC at the
        target, every register it can observe in guest_regs). PC == ret
        afterwards: continue at the return site with the cells the callee may
        have written reloaded. Anything else (callee left through another
        path, depth bound): flush what was deferred and return, as the chunk
        call does.
        """
        an = self.an
        before = an.flushed_before(node)
        later = an.flush_set(node) - before
        live = an.live[an.sync[node]]
        reload = live & an.pass_info[node][1] if node in an.pass_info else live
        inline = uc.get('inline')
        if inline:
            call, decl = f'{inline[0]}(guest_regs, guest_mem)', ''
            self.stats['inlined_calls'] += 1
        else:
            call = f'fnl_ucall({uc["name"]}, guest_regs, guest_mem)'
            decl = f'extern FNL_UNIT void {uc["name"]}(uint8_t *restrict, uint8_t *restrict); '
        self.stats['unit_calls'] += 1
        self.stats['flushes_deferred'] += len(later)
        self.stats['reloads_skipped'] += len(live) - len(reload)
        return (f'PC=0x{self.pc_of(t):x}u; {flush_code(before)}{{ {decl}if ({call} && PC == 0x{self.pc_of(ret):x}u) '
                f'{{ {load_code(reload)}goto L_{ret:x}; }} }} {flush_code(later)}return/*fnl*/;')


def flush_code(cells):
    return ''.join(f'wr(R+0x{c.base:x},{c.span},(u128){c.name}); ' for c in _sorted(cells))


def load_code(cells):
    return ''.join(f'{c.name}=({CT[c.bits]})rd(R+0x{c.base:x},{c.span}); ' for c in _sorted(cells))


RAW_EXIT = re.compile(r'PC=0x([0-9a-f]+)u; return;')
CONV = re.compile(r'\b(f2d|d2f)\(')


def build_unit(fn_insns, entries, chunk_of, ident, userops, *, values=True, abi_flags=False,
               name=None, static=True, direct_calls=True, unit_calls=None, hle_resume=frozenset(),
               rep_fast=False, indirect=None, jump_tables=None, entry_hooks=None, self_calls=False):
    """C lines of one function unit plus statistics.

    fn_insns: the function's instructions (address order); entries: the
    module's dispatcher entries (only those inside the function are used);
    chunk_of: module address -> chunk index (direct call targets).

    unit_calls ({target: callee}, see unit_callees): CALLs to these targets
    call the callee unit's function (or its inlined HLE body) directly; the
    unit itself is then FNL_UNIT (extern, hidden) so other parts can call it.
    hle_resume: this unit's HLE entries (no register pass-through at calls
    that return there). rep_fast: pcode2c --rep-string-fast.
    indirect (unit_table's, with unit_calls):
    --indirect-unit-calls (FnGen._indirect_exit).
    jump_tables ({switch `jmp` address: case targets}, pcode2c.jump_tables):
    a switch BRANCHIND of the function goes straight to the entry labels of
    the cases that are unit entries (FnGen._switch_exit).
    entry_hooks ({guest address: C function}, pcode2c --entry-hook): a hook at
    the function start runs whenever the unit is entered there (fnl_entry with
    PC at the start: the dispatcher, unit calls, tail calls, indirect jumps),
    with every register in guest_regs, as the chunk runs it at its label. A
    hook anywhere else, or a direct jump back to a hooked start, is refused
    (ValueError). Hooked starts are never copied into callers (unit_callees).
    self_calls (with unit_calls): --self-calls, CALLs to this unit's own
    entries call it again instead of jumping inside it (self_call_sites).
    """
    body = [(a, n, [(mn, o, list(ins)) for mn, o, ins in ops]) for a, n, ops in fn_insns]
    if not body:
        raise ValueError('empty function')
    lo = body[0][0]
    hook = (entry_hooks or {}).get(lo)
    if entry_hooks:
        inside = {a for a, _, _ in body}
        stray = sorted(a for a in entry_hooks if a in inside and a != lo)
        if stray:
            raise ValueError(f'function {lo:x}: entry hook inside the body at {stray[0]:x}')
        if hook and any(mn in ('BRANCH', 'CBRANCH') and ins and ins[0][0] == 'm' and ins[0][1] == lo
                        for _, _, ops in body for mn, _, ins in ops):
            raise ValueError(f'function {lo:x}: a direct jump back to its hooked start')
    pure = frozenset(k for k, v in userops.items() if unit_callother(v))
    unit_linkage = unit_calls is not None
    unit_calls = (unit_calls or {}) if direct_calls else {}
    if not (unit_linkage and direct_calls):
        indirect = None
    # direct_calls=False: every CALL leaves the unit through the dispatcher (modules
    # translated without --fast-direct-calls: uix86)
    if body[-1][0] + body[-1][1] > INLINE_BASE:
        raise ValueError(f'function {lo:x} reaches the inline copy addresses')
    strict, orig, copy_sites = [], {}, 0
    if any(uc.get('copy') for uc in unit_calls.values()):
        body, strict, orig, copy_sites = inline_callees(body, unit_calls, frozenset(hle_resume), abi_flags)
    addrs = {a for a, _, _ in body}
    unit_entries = sorted({lo} | (set(entries) & addrs))
    entry_set = set(unit_entries)
    aliases, self_sites = {}, 0
    if self_calls and unit_linkage and direct_calls:
        body, aliases, self_sites = self_call_sites(body, lo, entry_set)
        if aliases:
            own = {'name': name or f'{ident}_fnl_{lo:x}'}
            unit_calls = {**unit_calls, **{s: {'name': unit_calls.get(t, own)['name'], 'summary': None}
                                           for s, t in aliases.items()}}
            chunk_of = {**chunk_of, **{s: chunk_of[t] for s, t in aliases.items()}}
    branch_targets = {}
    for a, _, ops in body:
        cases = (jump_tables or {}).get(a)
        if cases and ops and ops[-1][0] == 'BRANCHIND':
            known = sorted(set(cases) & entry_set)
            if known:
                branch_targets[a] = known
    index = {a: j for j, (a, _, _) in enumerate(body)}
    an = Analysis(body, chunk_of if direct_calls else {}, abi_flags, pure, userops,
                  unit_calls={t: uc.get('summary') for t, uc in unit_calls.items()},
                  hle_resume=frozenset(hle_resume), branch_targets=branch_targets,
                  strict_exits=frozenset((index[a], i) for a, i in strict))
    g = FnGen(userops, an, ident)
    g.orig = {**orig, **aliases}
    g.dslots = DSLOTS
    g.rep_fast = rep_fast
    g.chunk_of = chunk_of
    g.direct_calls = 0
    g.unit_calls = unit_calls
    g.stats = dict.fromkeys(('unit_calls', 'inlined_calls', 'flushes_deferred', 'reloads_skipped'), 0)
    g.indirect = indirect
    # Entry dispatch through a dense byte/halfword index (a jump table)
    # instead of a compare tree over sparse 32-bit PCs; switch BRANCHINDs
    # (_switch_exit) use the same index.
    span = unit_entries[-1] - lo + 1
    g.entry_number = {e: k + 1 for k, e in enumerate(unit_entries)}
    g.entry_index = f'PC - 0x{lo:x}u < {span}u ? fnl_idx[PC - 0x{lo:x}u] : 0'
    g.switch_cases = 0
    if indirect:
        g.stats.update(dict.fromkeys(('indirect_calls', 'indirect_tail_calls', 'indirect_jumps', 'tail_calls',
                                      'chunk_tail_calls', 'thunk_sites'), 0))
    assert addrs == set(an.index)
    out = [' goto fnl_entry;']
    emit_virtual_stack_chunk(g, body, addrs, out, an.removed, set(), set(), True, values)
    lines = []
    copy_rows = {j for j, (a, _, _) in enumerate(body) if a in orig}
    for line in out:
        if 'return;' in line:
            def sub(m):
                nxt = int(m[1], 16)
                j = an.end_of[nxt]
                node = (j, len(body[j][2]))
                if j in copy_rows:  # after a copied RETURN: unreachable (inline_body), dropped
                    if not body[j][2] or body[j][2][-1][0] not in UNCONDITIONAL:
                        raise AssertionError(f'fallthrough out of an inlined copy: {line}')
                    return ''
                if an.exit_kind.get(node) != 'jump':
                    raise AssertionError(f'raw exit without end node: {line}')
                tail = g.tail_code(nxt) if indirect and nxt not in an.index else ''
                return f'PC=0x{nxt:x}u; {flush_code(an.flush_set(node))}{tail}return/*fnl*/;'
            line = RAW_EXIT.sub(sub, line)
            if 'return;' in line:
                raise AssertionError(f'unhandled return: {line}')
        lines.append(line.replace('return/*fnl*/;', 'return;'))
    # One shared load of every register live at some entry: loading a cell
    # that is not live is harmless (it equals guest_regs and is not dirty).
    live_at_entry = set().union(*(an.live[(an.index[e], 0)] for e in unit_entries))
    ctype = 'uint8_t' if len(unit_entries) < 255 else 'uint16_t'
    index = [0] * span
    for k, e in enumerate(unit_entries):
        index[e - lo] = k + 1
    table = ','.join(map(str, index))
    dispatch = [' {', f'  switch ({g.entry_index}) {{']
    cases = [f'  case {k + 1}: goto L_{e:x};' for k, e in enumerate(unit_entries)]
    fn = name or f'{ident}_fnl_{lo:x}'
    default = '  default: return;'
    if indirect and g.stats['indirect_jumps']:  # BRANCHIND to a PC that is not an entry of this unit
        decl, call = g.icall_code()
        default = f'  default: {{ {decl}(void){call}; }} return;'
    decls = [f' {CT[c.bits]} {c.name} = 0;' for c in _sorted(an.cells)]
    decls += [f' {CT[c.bits]} {c.name} = 0;' for c in sorted(an.tmp_decl.values(), key=lambda c: c.name)]
    head = UNIT_ATTR if unit_linkage and static else FAST_BODY_ATTR if static else 'void'
    text = ([f'{head} {fn}(uint8_t *restrict guest_regs, '
             'uint8_t *restrict guest_mem) {', '#define GR(a) (guest_mem + (uint32_t)(a))']
            + decls + [f' static const {ctype} fnl_idx[{span}] = {{{table}}};'] + lines
            + ['fnl_entry:', *([f' if (PC == 0x{lo:x}u) {{ extern void {hook}(uint8_t *, uint8_t *); '
                                 'FNL_ESCAPE(guest_regs, guest_mem); '
                                 f'{hook}(guest_regs, guest_mem); FNL_ESCAPE(guest_regs, guest_mem); }}']
                               if hook else []),
               ' ' + load_code(live_at_entry), *dispatch, *cases,
                               default, ' } }', '}',
                               '#undef GR', ''])
    text = [CONV.sub(r'fnl_\1(', l.replace('R+', 'guest_regs+').replace('G(', 'GR('))
            if not l.startswith('#') else l for l in text]
    # inlined HLE bodies of callees (guarded: one copy per translation unit)
    used = sorted({uc['inline'][0] for uc in unit_calls.values() if uc.get('inline')})
    copies = {uc['inline'][0]: uc['inline'][1] for uc in unit_calls.values() if uc.get('inline')}
    for cs in used:
        if any(f'{cs}(guest_regs' in l for l in lines):
            text[0:0] = copies[cs]
    text.insert(0, '#include "fnlevel_rt.h"')
    flags_written = sum(1 for _, _, ops in body for _, o, _ in ops if _flag_bytes(o))
    info = {'function': f'{lo:x}', 'instructions': len(body), 'entries': len(unit_entries),
            'direct_calls': g.direct_calls, 'typed_ops': g.typed, 'fallback_ops': g.fallback,
            'register_cells': len(an.cells), 'flag_writes': flags_written,
            'flag_writes_removed': len(an.removed),
            'chunk_level_flag_writes_removed': len(pcode2c.dead_flag_writes(body)),
            'abi_flags': abi_flags}
    if unit_calls:
        info.update(g.stats)
    if self_sites:
        info['self_calls'] = self_sites
    if copy_sites:
        info['copied_calls'] = copy_sites
        info['copied_insns'] = len(orig)
    if copy_sites or aliases:
        copied = set(orig) | set(aliases)
        stray = [v for v in re.findall(r'PC ?==? ?0x([0-9a-f]+)u', ' '.join(lines)) if int(v, 16) in copied]
        if stray:  # a copy address or alias used as a PC (labels carry no 0x): never expected
            where = next(l for l in lines if f'0x{stray[0]}u' in l)
            raise AssertionError(f'{lo:x}: inline copy address 0x{stray[0]} in the generated code: {where[:300]}')
    if indirect:
        info.update(g.stats)
    if rep_fast:
        info['rep_fast'] = g.rep_fast_sites
    if branch_targets:
        info['switch_sites'] = len(branch_targets)
        info['switch_cases'] = g.switch_cases
    return text, unit_entries, info


_starts = (None, 0, [])  # (funcs, its length, sorted entries) of the last call: one list serves a whole module


def function_ranges(insns, funcs, los):
    global _starts
    if _starts[0] is not funcs or _starts[1] != len(funcs):
        _starts = (funcs, len(funcs), sorted(set(funcs)))
    starts = _starts[2]
    out = []
    for lo in los:
        k = bisect.bisect_right(starts, lo)
        hi = starts[k] if k < len(starts) else lo + 0x10000
        out.append((lo, hi))
    return out


def parse_bodies(pcode):
    """{function entry: [(lo, hi)]} from the `B <entry> <min> <max>` lines of the p-code export."""
    bodies = {}
    with open(pcode, encoding='utf-8', errors='replace') as stream:
        for line in stream:
            if line.startswith('B '):
                _, e, a, b = line.split()
                bodies.setdefault(int(e), []).append((int(a), int(b)))
    return bodies


# Guest PCs the runtime hooks in guest_run (cgamex86 Android compass/objective
# helpers, tools/recomp/runtime/guest.c): never part of a unit.
HOOKED_PCS = frozenset((0x30012260, 0x30012200))
MAX_SPAN = 0x10000  # a unit never reaches further than this above its entry (dispatch table size)


def function_insns(insns, funcs, lo, bodies=None):
    """The instructions of the guest function entered at `lo`, in address order.

    The base is [lo, next p-code function entry): the export lists extra
    entries (callbacks, verified code entries) and orphan blocks that Ghidra
    leaves outside every function body (switch cases), so the range stays as
    it always was. On top of it come the instructions of the function's own
    Ghidra body ranges that lie beyond the next entry (a body that wraps around
    another entry, e.g. CoDSP 0x4cc050) and not further than MAX_SPAN from lo;
    body ranges below lo are left to the chunk translation. Any branch out of
    the selected instructions is an exit of the unit.
    """
    (lo, hi), = function_ranges(insns, funcs, [lo])
    fn = insns[bisect.bisect_left(insns, (lo,)):bisect.bisect_left(insns, (hi,))]
    if not fn or fn[0][0] != lo:
        raise ValueError(f'no instruction at {lo:x}')
    for a, b in sorted((bodies or {}).get(lo, ())):
        a = max(a, hi)
        b = min(b, lo + MAX_SPAN - 1)
        if a > b:
            continue
        i, j = bisect.bisect_left(insns, (a,)), bisect.bisect_right(insns, (b, 1 << 30))
        fn.extend(insns[i:j])
    hooked = sorted(a for a, _, _ in fn if a in HOOKED_PCS)
    if hooked:
        raise ValueError(f'function {lo:x} contains runtime-hooked PC {hooked[0]:x}')
    return fn


UNCONDITIONAL = frozenset(('BRANCH', 'RETURN', 'BRANCHIND', 'CALLIND', 'CALL'))


def unit_summary(fn_insns, entry, resolve):
    """(read bytes, written bytes) of the guest registers that code entered at
    `entry` can touch until it returns, or None when it may run anything else.

    Walks every instruction of fn_insns reachable from entry (all p-code ops
    of a reached instruction count, an over-approximation). A direct CALL
    adds resolve(target) (the callee's own summary; None: unknown) and
    continues at the return site. Any other way out of fn_insns (a branch or
    fallthrough outside it, BRANCHIND, CALLIND) gives None. RETURN ends a
    path: if it then does not return to the caller's return site, the caller
    abandons its fast path and falls back with what it deferred, and what ran
    until then is covered by the summary.
    """
    index = {a: j for j, (a, _, _) in enumerate(fn_insns)}
    if entry not in index:
        return None
    reads, writes = set(), set()
    seen, todo = set(), [index[entry]]
    while todo:
        j = todo.pop()
        if j in seen:
            continue
        seen.add(j)
        addr, length, ops = fn_insns[j]
        nxt = addr + length
        succ = []
        for i, (mn, out, ins) in enumerate(ops):
            for v in ins:
                if v is not None and v[0] == 'r':
                    reads.update(range(v[1], v[1] + v[2]))
            if out is not None and out[0] == 'r':
                writes.update(range(out[1], out[1] + out[2]))
            if mn in ('BRANCHIND', 'CALLIND'):
                return None
            if mn in ('BRANCH', 'CBRANCH', 'CALL'):
                tgt = ins[0]
                if tgt[0] == 'c':
                    if mn == 'CALL':
                        return None
                    if i + rel(tgt[1]) >= len(ops):
                        succ.append(nxt)
                elif mn == 'CALL':
                    s = resolve(tgt[1])
                    if s is None:
                        return None
                    reads |= s[0]
                    writes |= s[1]
                    succ.append(nxt)
                else:
                    succ.append(tgt[1])
        if not ops or ops[-1][0] not in UNCONDITIONAL:
            succ.append(nxt)
        for a in succ:
            if a not in index:
                return None
            todo.append(index[a])
    return frozenset(reads), frozenset(writes)


# Callee inlining (--inline-callees N): a CALL from a unit to the start of a
# small unit runs a copy of the callee's p-code inside the caller. The
# copy's instructions are relocated to synthetic addresses, one
# INLINE_STRIDE window per copy; those addresses are only labels (no copied
# instruction is a dispatcher entry and every PC the code compares or sets
# is an original address: FnGen.orig).
INLINE_BASE, INLINE_STRIDE, INLINE_END = 0xE7F00000, 0x10000, 0xF7F00000
INLINE_TMP = 0xFFFFF000   # unique-space offset of an inlined RET's comparison
INLINE_BUDGET = 1024      # copied instructions per caller unit, at most
INLINE_DEPTH = 2          # copies inside copies, at most this deep
INLINE_CALLEES = 0        # default size limit of unit_callees (0: off)


def inline_body(fn_insns, entry, limit, pure_ops=None):
    """The instructions of a unit reachable from `entry` when it can be copied into callers, or None.

    Every reachable path stays inside fn_insns (a CALL or CALLIND continues
    at its return site, which must be inside) and ends in RETURN; no
    BRANCHIND, call through a relative target, or CALLOTHER outside pure_ops
    (None: any CALLOTHER refuses); at most `limit` instructions are
    reachable. The result keeps address order.
    """
    index = {a: j for j, (a, _, _) in enumerate(fn_insns)}
    if entry not in index or limit <= 0:
        return None
    seen, todo = set(), [index[entry]]
    while todo:
        j = todo.pop()
        if j in seen:
            continue
        seen.add(j)
        if len(seen) > limit:
            return None
        addr, length, ops = fn_insns[j]
        nxt = addr + length
        succ = []
        for i, (mn, out, ins) in enumerate(ops):
            if mn == 'BRANCHIND':
                return None
            if mn == 'CALLOTHER' and (pure_ops is None or ins[0][1] not in pure_ops):
                return None
            if mn == 'CALLIND':
                succ.append(nxt)
            if mn in ('BRANCH', 'CBRANCH', 'CALL'):
                tgt = ins[0]
                if tgt[0] == 'c':
                    if mn == 'CALL':
                        return None
                    if i + rel(tgt[1]) >= len(ops):
                        succ.append(nxt)
                elif mn == 'CALL':
                    succ.append(nxt)
                else:
                    succ.append(tgt[1])
        if not ops or ops[-1][0] not in UNCONDITIONAL:
            succ.append(nxt)
        for a in succ:
            if a not in index:
                return None
            todo.append(index[a])
    body = [fn_insns[j] for j in sorted(seen)]
    if body[-1][0] + body[-1][1] - entry > INLINE_STRIDE // 2:
        return None
    return body


def is_leaf(fn_insns):
    return not any(mn in ('CALL', 'CALLIND') for _, _, ops in fn_insns for mn, _, _ in ops)


def loop_free(fn_insns):
    """True when the control flow of fn_insns has no cycle (a relative branch backwards inside an
    instruction, REP for instance, counts as one)."""
    index = {a: j for j, (a, _, _) in enumerate(fn_insns)}
    succ = []
    for a, n, ops in fn_insns:
        out = []
        for i, (mn, _, ins) in enumerate(ops):
            if mn in ('BRANCH', 'CBRANCH'):
                tgt = ins[0]
                if tgt[0] == 'c':
                    if rel(tgt[1]) <= 0:
                        return False
                    if i + rel(tgt[1]) >= len(ops) and a + n in index:
                        out.append(index[a + n])
                elif tgt[1] in index:
                    out.append(index[tgt[1]])
        if (not ops or ops[-1][0] not in UNCONDITIONAL or ops[-1][0] in ('CALL', 'CALLIND')) and a + n in index:
            out.append(index[a + n])
        succ.append(out)
    state = [0] * len(fn_insns)  # 0 new, 1 on the path, 2 done
    for root in range(len(fn_insns)):
        if state[root]:
            continue
        stack = [(root, iter(succ[root]))]
        state[root] = 1
        while stack:
            v, it = stack[-1]
            w = next(it, None)
            if w is None:
                state[v] = 2
                stack.pop()
            elif state[w] == 1:
                return False
            elif state[w] == 0:
                state[w] = 1
                stack.append((w, iter(succ[w])))
    return True


def inline_callees(body, unit_calls, hle_resume=frozenset(), abi_flags=False, budget=INLINE_BUDGET):
    """(body, strict exit positions, original addresses, sites): `body` with CALLs to small units
    replaced by copies of the callee.

    A CALL (last op of its instruction: the return address is already
    pushed) whose target starts a unit with a 'copy' body (unit_callees),
    lies outside this body, and returns to an instruction of this body that
    is no HLE resume site becomes a BRANCH to the copy. Each RETURN of the
    copy becomes `if (target == return address) goto return site; RETURN
    target`: the caller continues where the unit call would have continued
    (PC == return address), any other return address leaves the unit with
    that PC and every dirty register written back, as the unit call's
    fallback does. Nothing else changes: the pushed return address, the
    callee's loads, stores, register writes and its own calls run as they
    are; a call inside a copy compares PC with the original return address
    (FnGen.orig) and, when it falls back, leaves the caller with the real
    return addresses on the guest stack, so the dispatcher resumes the
    callee's own unit exactly there. Calls inside copies are copied in turn
    up to INLINE_DEPTH.

    The copies get no entries and no call depth: they run in the caller's C
    function. Under the caller's ABI-flags assumption the flags at a copy's
    CALL, CALLIND and RETURN stay observable unless the callee is an
    ABI-flags unit too ('abi' of its unit_calls entry): those exits come back
    as (copy instruction address, op index) in the strict list.
    orig: {copy instruction address: original address}.
    """
    addrs = {a for a, _, _ in body}
    out, strict, orig, sites = list(body), [], {}, 0
    base = INLINE_BASE
    work = [(j, 0) for j in range(len(body))]
    while work:
        j, depth = work.pop(0)
        a, n, ops = out[j]
        if not ops or ops[-1][0] != 'CALL' or depth >= INLINE_DEPTH:
            continue
        tgt = ops[-1][2][0]
        if tgt[0] == 'c' or tgt[1] in addrs:
            continue
        uc = unit_calls.get(tgt[1])
        copy = uc.get('copy') if uc else None
        ret = a + n
        if not copy or ret not in addrs or ret in hle_resume or len(copy) > budget:
            continue
        if base + INLINE_STRIDE > INLINE_END:
            break
        budget -= len(copy)
        off = base - tgt[1]
        keep_abi = abi_flags and uc.get('abi', False)
        ret_value = orig.get(ret, ret)
        for ca, cn, cops in copy:
            nops = []
            for mn, o, ins in cops:
                if mn in ('BRANCH', 'CBRANCH') and ins[0][0] != 'c':
                    ins = [(ins[0][0], ins[0][1] + off, ins[0][2]), *ins[1:]]
                if mn == 'RETURN':
                    v, u = ins[0], ('u', INLINE_TMP, 1)
                    nops += [('INT_EQUAL', u, [v, ('c', ret_value, v[2])]), ('CBRANCH', None, [('m', ret, 4), u])]
                if mn in ('RETURN', 'CALL', 'CALLIND') and not keep_abi:
                    strict.append((ca + off, len(nops)))
                nops.append((mn, o, list(ins)))
            out.append((ca + off, cn, nops))
            addrs.add(ca + off)
            orig[ca + off] = ca
            work.append((len(out) - 1, depth + 1))
        out[j] = (a, n, ops[:-1] + [('BRANCH', None, [(tgt[0], base, tgt[2])])])
        base += INLINE_STRIDE
        sites += 1
    return out, strict, orig, sites


SELF_BASE = 0xE7EE0000  # aliases of a unit's own entries as CALL targets (below INLINE_BASE)


def self_call_sites(body, lo, entries):
    """(body, {alias: entry}, sites): CALLs of `body` to the unit's own entries, retargeted.

    Such a CALL (recursion, a function that Ghidra left inside the range of
    another one, or a copied callee that calls its caller) targets an
    instruction of the same C function. The alias, an address outside the
    body, makes every later pass (CFG, liveness, virtual x87 stack) see an
    ordinary call of another function, and build_unit maps it to the unit
    itself: PC = entry, registers written back, fnl_ucall, and the return
    site is reached only if the callee returned there (FnGen._unit_call).
    At the depth bound the unit leaves with PC at the entry, as any unit
    call does. A CALL that is not the last op of its instruction, or whose
    return site is outside the body, stays as it was.
    """
    addrs = {a for a, _, _ in body}
    out, aliases, sites = list(body), {}, 0
    for j, (a, n, ops) in enumerate(body):
        if not ops or ops[-1][0] != 'CALL' or a + n not in addrs:
            continue
        tgt = ops[-1][2][0]
        if tgt[0] == 'c' or tgt[1] not in entries:
            continue
        alias = SELF_BASE + tgt[1] - lo
        if not SELF_BASE <= alias < INLINE_BASE or alias in addrs:
            raise ValueError(f'function {lo:x}: call to its own entry {tgt[1]:x} out of alias range')
        aliases[alias] = tgt[1]
        out[j] = (a, n, ops[:-1] + [('CALL', ops[-1][1], [(tgt[0], alias, tgt[2]), *ops[-1][2][1:]])])
        sites += 1
    return out, aliases, sites


class CallSummaries:
    """unit_summary of unit starts, memoized; callees outside `units` are unknown.

    fn_of(t): the instructions of the unit starting at t (function_insns)."""

    def __init__(self, fn_of, units):
        self.fn_of, self.units = fn_of, set(units)
        self.memo, self.active = {}, set()

    def __call__(self, t):
        if t not in self.units or t in self.active:
            return None  # a cycle is cut conservatively (None propagates, never a wrong summary)
        if t not in self.memo:
            self.active.add(t)
            try:
                self.memo[t] = unit_summary(self.fn_of(t), t, self)
            except ValueError:
                self.memo[t] = None
            finally:
                self.active.discard(t)
        return self.memo[t]


def unit_callees(ident, units, summaries=None, registry=None, inline_hle=True, copies=None,
                 pure_ops=None, no_abi=frozenset(), hooked=frozenset()):
    """{target: callee} for build_unit(unit_calls=...): every unit start in `units`.

    callee: {'name': C function, 'summary': CallSummaries result or None,
    'inline': (name, lines) of the call-site copy of the callee's HLE body
    for the entry at its start, or None, 'copy': inline_body of the unit (at
    most `copies` instructions for a leaf, copies // 2 for a unit with calls;
    needs summaries) or None, 'abi': False for
    the units of no_abi (translated without ABI flags)}. Units starting at an
    entry hook (hooked) are never copied: the hook runs at the unit's entry.
    A unit with an HLE body at its start keeps its call-site copy unless it
    is a loop-free leaf (is_leaf, loop_free): straight-line code inlined as p-code
    keeps the caller's registers and x87 stack in place, which the call-site
    copy cannot (__ftol in 0x4826e0: 130 ARM64 instructions per call with the
    copy, 101 with the p-code; the HLE bodies that pay are loops: crc32, memcpy).
    """
    copies = INLINE_CALLEES if copies is None else copies
    out = {}
    for t in sorted(set(units)):
        inline = copy = None
        unit = (registry or {}).get(t)
        if inline_hle and unit is not None:
            f = next((f for f in unit.functions if f.entry == t), None)
            if f is not None:
                inline = hle.callsite_copy(ident, unit, f)
        if copies and summaries is not None and (unit is None or inline is not None) and t not in hooked:
            try:
                copy = inline_body(summaries.fn_of(t), t, copies, pure_ops)
            except ValueError:
                copy = None
            if copy is not None and not is_leaf(copy) and len(copy) > copies // 2:
                copy = None  # callees that call others: half the size (code growth)
            if unit is not None:
                if copy is not None and is_leaf(copy) and loop_free(copy):
                    inline = None
                else:
                    copy = None
        out[t] = {'name': f'{ident}_fnl_{t:x}', 'summary': summaries(t) if summaries else None,
                  'inline': inline, 'copy': copy, 'abi': t not in no_abi}
    return out


UTAB_BEGIN, UTAB_END = '/*fnl-unit-table*/', '/*fnl-unit-table-end*/'


def unit_hash(pc, bits):
    """FNL_UHASH of fnlevel_rt.h."""
    return ((pc * 0x9E3779B1) & 0xffffffff) >> (32 - bits)


def unit_table(ident, units, thunks=False, chunks=False, direct=None, modules=()):
    """(C lines, build_unit `indirect`) of the module's unit table (fnl_ufind)
    and of `<ident>_fnl_icall`, the call through it that unit sites use.
    thunks: --thunk-calls, the sites also run host thunks in place (fnl_tcall).
    chunks: --chunk-calls, a PC that starts no unit of the module runs its
    chunk nested (fnl_icall_chunk: guest_chunk_call) instead of returning 0.
    direct ({guest address: C function}): --direct-target, units of another
    module (the engine's DLL syscall trampoline); a PC equal to one of them
    calls that unit before the table lookup.
    modules ((lo, hi, C function) ...): --module-call, a PC of another
    translated module goes to the `<ident>_fnl_icall` of that module, which
    runs its unit, or its chunk nested as this module's own miss would.

    Open addressing with linear probing, at most half full; slot order is
    deterministic (units inserted in address order)."""
    units = sorted(set(units))
    if not units or units[0] == 0:
        raise ValueError('a unit table needs unit starts other than 0')
    bits = max(4, (2 * len(units) - 1).bit_length())
    size = 1 << bits
    keys, fns = [0] * size, [None] * size
    for t in units:
        h = unit_hash(t, bits)
        while keys[h]:
            h = (h + 1) & (size - 1)
        keys[h], fns[h] = t, f'{ident}_fnl_{t:x}'
    ind = {'keys': f'{ident}_fnl_ukeys', 'fns': f'{ident}_fnl_ufns', 'bits': bits, 'call': f'{ident}_fnl_icall',
           'thunks': bool(thunks), 'chunks': bool(chunks)}
    lines = [UTAB_BEGIN, '#include "fnlevel_rt.h"']
    lines += [f'extern FNL_UNIT void {f}(uint8_t *restrict, uint8_t *restrict);'
              for f in [*(f for f in fns if f), *(direct or {}).values()]]
    lines += [f'FNL_HIDDEN int {f}(uint8_t *restrict, uint8_t *restrict);' for _, _, f in modules]
    lines.append(f'static const uint32_t {ind["keys"]}[{size}] = {{')
    lines += [','.join(f'0x{k:x}u' if k else '0' for k in keys[i:i + 16]) + ',' for i in range(0, size, 16)]
    lines += ['};', f'static const fnl_unit_fn {ind["fns"]}[{size}] = {{']
    lines += [f' [{h}] = {f},' for h, f in enumerate(fns) if f]
    lines += ['};',
              '/* one out-of-line lookup and call for every site of the module */',
              f'FNL_HIDDEN __attribute__((noinline)) int {ind["call"]}(uint8_t *restrict guest_regs, '
              'uint8_t *restrict guest_mem) {',
              *[f' if (PC == 0x{t:x}u) return fnl_ucall({f}, guest_regs, guest_mem);'
                for t, f in sorted((direct or {}).items())],
              *[f' if (PC - 0x{a:x}u < 0x{b - a:x}u) return {f}(guest_regs, guest_mem);' for a, b, f in modules],
              f' return {"fnl_icall_chunk" if chunks else "fnl_icall"}({ind["keys"]}, {ind["fns"]}, {bits}u, '
              'guest_regs, guest_mem);', '}', UTAB_END]
    return lines, ind


def module_calls(specs, ident):
    """[(lo, hi, C function)] of the --module-call options LO-HI=C_FUNCTION."""
    out = []
    for s in specs:
        m = re.fullmatch(r'(?:0x)?([0-9a-fA-F]+)-(?:0x)?([0-9a-fA-F]+)=([A-Za-z_]\w*)', s)
        if not m or int(m[1], 16) >= int(m[2], 16):
            raise SystemExit(f'--module-call: LO-HI=C_FUNCTION expected, not {s}')
        if m[3] == f'{ident}_fnl_icall':
            raise SystemExit(f'--module-call: {s} is the module itself')
        out.append((int(m[1], 16), int(m[2], 16), m[3]))
    return out


def put_unit_table(lines, table):
    """lines with the unit table block (unit_table) replaced or appended."""
    if UTAB_BEGIN in lines:
        a = lines.index(UTAB_BEGIN)
        b = lines.index(UTAB_END, a)
        return lines[:a] + table + lines[b + 1:]
    if lines and lines[-1] == '':
        return lines[:-1] + table + ['']
    return lines + table


FAST_BODY_ATTR = 'static __attribute__((noinline)) void'
UNIT_ATTR = 'FNL_UNIT void'  # --unit-calls: units called from other parts (fnlevel_rt.h)
WRAP_MARK = '/*fnl-cases*/'


def patch_fast_chunk(lines, ident, ci, unit, unit_entries, lo, name=None, chunk_range=None):
    """Insert the unit before chunk ci's fast translation and enter it at its entries.

    The chunk's fast function is huge (hundreds of x87 locals) and every entry
    pays its prologue and the `switch (PC)` behind it, units inlined or not.
    The first unit of a chunk therefore renames that function `<name>_body` and
    puts a small wrapper under the old name that enters the units directly:

        for (;;) switch (PC) { case <unit entry>: unit(); <PC left the chunk: miss>; continue;
                               default: body(); return; }

    A PC outside `chunk_range` = (first address, end) cannot match any case of
    the chunk, so the body would only reach its slow translation's `default:
    recomp_miss = 1; return;`; the wrapper does that without entering it.
    The unit functions are noinline so the body's frame stays what it was.
    """
    patched, hits = patch_chunk_units(lines, ident, ci, [(unit, unit_entries, lo, name)], chunk_range)
    return patched, hits[lo]


CASE_LINE = re.compile(r'^  case 0x([0-9a-f]+)u: goto L_([0-9a-f]+);$')
GOTO = re.compile(r'goto L_([0-9a-f]+);')


def patch_chunk_units(lines, ident, ci, units, chunk_range=None, secondary=()):
    """patch_fast_chunk for several units of one chunk in a single pass.

    units: [(unit lines, unit entries, lo, name or None)]. An entry claimed by
    several units (overlapping body ranges) goes to the unit that starts
    there, else to the lowest unit containing it. Returns (lines, {lo: hit}).

    secondary: [(unit entries, lo, name or None)] of extern units (UNIT_ATTR,
    --unit-calls) that start in another chunk but have entries in this one (a
    function cut by a chunk boundary, secondary_units): those entries enter
    the unit too, after the entries of `units`, instead of the chunk's
    translation of the rest of the function. Their hits are in the result.
    """
    fast = f'{ident}_chunk_{ci}_fast_spaces'
    body = f'{ident}_chunk_{ci}_fast_body'
    head = f'static void {fast}('
    bhead = f'{FAST_BODY_ATTR} {body}('
    s = next((i for i, l in enumerate(lines) if l.startswith(bhead)), None)
    wrapped = s is not None
    if s is None:
        s = next((i for i, l in enumerate(lines) if l.startswith(head)), None)
    if s is None:
        raise ValueError(f'chunk {ci} has no fast translation (add it to --fast-entry-chunks)')
    end = next(i for i in range(s, len(lines)) if lines[i] == '#undef GR')
    units = sorted(units, key=lambda u: u[2])
    fn_of = {lo: name or f'{ident}_fnl_{lo:x}' for _, _, lo, name in units}
    owner = {}
    for _, unit_entries, lo, _ in units:
        for e in unit_entries:
            owner.setdefault(e, lo)
    owner.update({lo: lo for lo in fn_of})
    secondary = sorted((u for u in secondary if u[1] not in fn_of), key=lambda u: u[1])
    for unit_entries, lo, name in secondary:
        fn_of[lo] = name or f'{ident}_fnl_{lo:x}'
        for e in unit_entries:
            owner.setdefault(e, lo)
    primary = {u[2] for u in units}
    hits = {lo: [] for lo in fn_of}

    def enter(m):
        e = int(m[1], 16)
        if e not in primary:
            return m[0]
        return f'{{ PC=0x{e:x}u; {fn_of[e]}(guest_regs, guest_mem); goto dyn; }}'
    patched = lines[:s + 1]
    for i in range(s + 1, end):
        l = lines[i]
        m = CASE_LINE.match(l)
        if m and m[1] == m[2] and int(m[1], 16) in owner:
            e = int(m[1], 16)
            hits[owner[e]].append(e)
            l = f'  case 0x{e:x}u: {fn_of[owner[e]]}(guest_regs, guest_mem); goto dyn;'
        elif 'goto L_' in l:
            l = GOTO.sub(enter, l)
        patched.append(l)
    patched += lines[end:]
    for lo, hit in hits.items():
        if lo in primary and lo not in hit:
            raise ValueError(f'function {lo:x} is not a dispatch entry of chunk {ci}')
    exit_check = ''
    if chunk_range:
        a0, a1 = chunk_range
        exit_check = f' if (PC - 0x{a0:x}u >= 0x{a1 - a0:x}u) {{ recomp_miss = 1; return; }}'
    cases = [f'  case 0x{e:x}u: {fn_of[lo]}(guest_regs, guest_mem);{exit_check} continue;'
             for lo in fn_of for e in sorted(hits[lo])]
    unit_text = [l for u in units for l in u[0]]
    if not units and not any(hits.values()):
        return lines, {}
    externs = [f'extern {UNIT_ATTR} {fn_of[lo]}(uint8_t *restrict, uint8_t *restrict);'
               for _, lo, _ in secondary if hits[lo]]
    if externs:  # FNL_UNIT: a part may hold no unit of its own before this chunk
        unit_text += ['#include "fnlevel_rt.h"', *externs]
    hits = {lo: sorted(h) for lo, h in hits.items()}
    if wrapped:
        w = next(i for i in range(end, len(patched)) if patched[i].startswith(head))
        k = next(i for i in range(w, len(patched)) if patched[i] == f'  {WRAP_MARK}')
        patched[k:k] = cases
        return patched[:s] + unit_text + patched[s:], hits
    patched[s] = bhead + patched[s][len(head):]
    wrapper = [head + 'uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {',
               ' for (;;) switch (PC) {', *cases, f'  {WRAP_MARK}',
               f'  default: {body}(guest_regs, guest_mem); return;', ' }', '}', '']
    patched[end + 1:end + 1] = wrapper
    return patched[:s] + unit_text + patched[s:], hits


def secondary_units(units, chunk_of, starts=frozenset()):
    """{chunk: [(unit entries, lo, name)]} for patch_chunk_units(secondary=...).

    units: [(unit entries, lo, name or None)]. A function cut by a chunk
    boundary is one unit (function_insns), entered at all its entries, but
    only the chunk of its start used to dispatch to it: a return to a call
    site beyond the boundary (after the stack was unwound to the dispatcher,
    e.g. by a call that left the unit) ran the rest of the function as chunk
    code. Every other chunk holding entries of the unit gets them here.
    starts: unit starts of the module; never claimed as secondary entries
    (a unit starting there owns them, whichever batch patches it)."""
    out = {}
    for unit_entries, lo, name in units:
        ci = chunk_of[lo]
        mine = [e for e in unit_entries if e in chunk_of and chunk_of[e] != ci and e not in starts]
        for cj in sorted({chunk_of[e] for e in mine}):
            out.setdefault(cj, []).append(([e for e in mine if chunk_of[e] == cj], lo, name))
    return out


def chunk_range(insns, ci):
    """(first address, end) of the instructions of chunk ci."""
    c = insns[ci * pcode2c.CHUNK:(ci + 1) * pcode2c.CHUNK]
    return c[0][0], c[-1][0] + c[-1][1]


def load_module(pcode, pe_path, rounding=(), fprem=False):
    """rounding: FRNDINT addresses of pcode2c --x87-rounding-control; fprem: its --x87-fprem"""
    insns, userops, funcs = pcode2c.parse(Path(pcode))
    insns, userops = pcode2c.rounding_control(insns, userops, rounding)
    if fprem:
        insns, userops = pcode2c.fprem(insns, userops)
    from pe_inspect import PEFile
    pe = PEFile(Path(pe_path))
    entries = pcode2c.entry_points(insns, funcs, [pe.image_base + pe.entry_rva] +
                                   [e['va'] for e in pe.exports()], pe=pe)
    chunk_of = {a: i // pcode2c.CHUNK for i, (a, _, _) in enumerate(insns)}
    return insns, userops, funcs, entries, chunk_of


def with_hle(units, ident, registry, calls=()):
    """units_for(...) with the units of `registry` ({lo: hle.HleUnit}) passed through hle.apply.

    calls: units a hand-written body may call directly (--unit-calls).
    A unit that holds an HLE entry registered only for another unit would run the
    plain translation there without a word (0x507b80, when it became a unit of its
    own next to 0x5070e0), so it is refused."""
    entries = {f.entry for u in registry.values() for f in u.functions}
    for lo, (unit, unit_entries, info) in units:
        lost = entries & set(unit_entries) - set(registry[lo].entries() if lo in registry else ())
        if lost:
            raise SystemExit(f'{lo:x}: holds HLE entries registered for other units only: '
                             f'{", ".join(f"{e:x}" for e in sorted(lost))} (add a HleUnit to tools/recomp/hle/{ident}.py)')
        if lo in registry:
            unit, wired = hle.apply(unit, unit_entries, ident, registry[lo], calls)
            info = dict(info, hle_entries=[f'{e:x}' for e in wired])
        yield lo, (unit, unit_entries, info)


def units_for(insns, userops, funcs, entries, chunk_of, ident, los, bodies=None, jobs=1, resume=None, **kw):
    """(lo, build_unit(...)) for each function, in order; jobs > 1 builds in worker processes.

    resume: {lo: HLE entries of that unit} (build_unit hle_resume)."""
    resume = resume or {}
    if jobs <= 1 or len(los) < 2 * jobs:
        for lo in los:
            yield lo, build_unit(function_insns(insns, funcs, lo, bodies), entries, chunk_of, ident, userops,
                                 hle_resume=frozenset(resume.get(lo, ())), **kw)
        return
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(jobs, initializer=_unit_worker_init,
                             initargs=(DSLOTS, pcode2c.Gen.x87_cfg_default, entries, chunk_of, ident, userops,
                                       kw)) as pool:
        tasks = ((lo, function_insns(insns, funcs, lo, bodies), frozenset(resume.get(lo, ()))) for lo in los)
        yield from zip(los, pool.map(_unit_worker, tasks, chunksize=8))


_UW = {}


def _unit_worker_init(dslots, x87_cfg, entries, chunk_of, ident, userops, kw):
    global DSLOTS
    DSLOTS = dslots
    pcode2c.Gen.x87_cfg_default = x87_cfg  # spawned workers do not inherit it
    _UW.update(entries=entries, chunk_of=chunk_of, ident=ident, userops=userops, kw=kw)


def _unit_worker(task):
    lo, fn, resume = task
    return build_unit(fn, _UW['entries'], _UW['chunk_of'], _UW['ident'], _UW['userops'],
                      hle_resume=resume, **_UW['kw'])


def count_arm64(obj, symbols, objdump):
    """{symbol: (instructions, loads, stores)} from llvm-objdump -d."""
    text = subprocess.run([objdump, '-d', '--no-show-raw-insn', str(obj)], capture_output=True,
                          text=True, check=True).stdout
    res, cur = {}, None
    for line in text.splitlines():
        m = re.match(r'^[0-9a-f]+ <(.+)>:$', line)
        if m:
            cur = m[1] if m[1] in symbols else None
            if cur:
                res[cur] = [0, 0, 0]
            continue
        m = re.match(r'^\s+[0-9a-f]+:\s+(\S+)', line)
        if cur and m:
            mn = m[1]
            res[cur][0] += 1
            if mn.startswith('ld'):
                res[cur][1] += 1
            elif mn.startswith('st'):
                res[cur][2] += 1
    return {k: tuple(v) for k, v in res.items()}


def read_functions(spec):
    """Hex addresses from 'a,b,c' or '@file' (comma or whitespace separated, # comments)."""
    if spec.startswith('@'):
        text = Path(spec[1:]).read_text(encoding='utf-8')
        spec = ' '.join(l.split('#', 1)[0] for l in text.splitlines())
    return [x for x in re.split(r'[,\s]+', spec) if x]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    for cmd in ('emit', 'patch'):
        p = sub.add_parser(cmd)
        p.add_argument('--pcode', type=Path, required=True)
        p.add_argument('--pe', type=Path, required=True)
        p.add_argument('--functions', required=True,
                       help='comma-separated hex addresses, or @FILE holding them (comma/whitespace separated)')
        p.add_argument('--abi-flags', action='store_true',
                       help='OPT-IN: CF/PF/ZF/SF/OF dead at CALL/CALLIND/RET (MSVC ABI assumption)')
        p.add_argument('--x87-double-slots', action='store_true',
                       help='match parts translated with pcode2c --x87-double-slots')
        p.add_argument('--x87-vstack-cfg', action='store_true',
                       help='match parts translated with pcode2c --x87-vstack-cfg: the units keep the '
                            'virtual x87 stack across direct control flow too (pcode2c.Gen.x87_cfg_default)')
        p.add_argument('--no-direct-calls', action='store_true',
                       help='calls leave the unit through the dispatcher (module without --fast-direct-calls)')
        p.add_argument('--no-value-cache', action='store_true',
                       help='x87 virtual stack without the binary64 value cache')
        p.add_argument('--no-hle', action='store_true',
                       help='no hand-written C (tools/recomp/hle/<ident>.py): translated units only')
        p.add_argument('--unit-calls', metavar='@FILE|ADDRS',
                       help='every unit of the module (all batches): a CALL to the start of one of them '
                            'calls its C function directly (no chunk wrapper, no dispatcher), registers '
                            'it cannot touch stay in locals, HLE bodies at its start are inlined; units '
                            'become FNL_UNIT (extern, hidden). Every batch of a module needs the same list')
        p.add_argument('--indirect-unit-calls', action='store_true',
                       help='with --unit-calls: CALLIND/BRANCHIND/jumps whose target starts a unit call it '
                            'through a unit table (put in the first part) instead of leaving to the dispatcher')
        p.add_argument('--thunk-calls', action='store_true',
                       help='with --indirect-unit-calls: a CALLIND/BRANCHIND to a host thunk (imports) runs it '
                            'in place (guest_thunk_call) and the unit continues at the return address')
        p.add_argument('--chunk-calls', action='store_true',
                       help='with --indirect-unit-calls: a CALLIND/BRANCHIND/jump whose target starts no unit of '
                            'the module (another module, library code) runs the chunk guest_run would run for it, '
                            'nested (runtime guest_chunk_call), and the unit continues at the return address')
        p.add_argument('--direct-target', action='append', default=[], metavar='ADDR=C_FUNCTION',
                       help='with --indirect-unit-calls: a CALLIND/BRANCHIND whose target is ADDR calls C_FUNCTION, '
                            'the unit starting there in another module (the engine), without guest_chunk_call and '
                            "that module's chunk wrapper")
        p.add_argument('--module-call', action='append', default=[], metavar='LO-HI=C_FUNCTION',
                       help='with --chunk-calls: a CALLIND/BRANCHIND whose target lies in the guest range LO-HI '
                            '(hex, HI excluded) of another translated module goes to its <ident>_fnl_icall')
        p.add_argument('--self-calls', action='store_true',
                       help='with --unit-calls: a CALL to an entry of the unit itself (recursion) calls the unit '
                            'again (self_call_sites) instead of jumping inside it, so its RET returns to the '
                            'caller and the C call chain is kept')
        p.add_argument('--entry-hook', action='append', default=[], metavar='ADDR=C_FUNCTION',
                       help='the entry hooks of the module translation (pcode2c --entry-hook): a unit starting '
                            'at ADDR calls C_FUNCTION(guest_regs, guest_mem) when entered there')
        p.add_argument('--x87-rounding-control', default='', metavar='ADDR[,ADDR]',
                       help='the FRNDINT list of the module translation (pcode2c --x87-rounding-control)')
        p.add_argument('--x87-fprem', action='store_true', help='as pcode2c --x87-fprem in the module translation')
        p.add_argument('--inline-callees', type=int, default=0, metavar='N',
                       help='with --unit-calls: a CALL to a unit of at most N reachable instructions '
                            '(half that with calls; no indirect jumps, every path ends in RET) runs a copy of its p-code in the '
                            'caller (inline_callees); 0 = off')
        p.add_argument('--abi-exclude', metavar='@FILE|ADDRS',
                       help='with --inline-callees: units translated without --abi-flags (their inlined RETURNs '
                            'keep every flag); without it a copy keeps them unless caller and '
                            'callee are of this batch with --abi-flags')
        p.add_argument('--no-inline-hle', action='store_true',
                       help='with --unit-calls: call HLE units instead of inlining their body')
        p.add_argument('--rep-string-fast', action='store_true',
                       help='match parts translated with pcode2c --rep-string-fast')
        p.add_argument('--no-switch-dispatch', action='store_true',
                       help='a switch BRANCHIND (jump table read from the PE) leaves like any other indirect '
                            'jump instead of going straight to the case entries of the unit')
    sub.choices['emit'].add_argument('-o', '--out', type=Path, required=True,
                                     help='C file with the units as extern functions (measurement)')
    pp = sub.choices['patch']
    pp.add_argument('--c-dir', type=Path, required=True,
                    help='directory with pcode2c output <ident>_recomp_p*.c (fast entry chunks on)')
    pp.add_argument('--out-dir', type=Path, help='write patched parts here (default: in place)')
    pp.add_argument('--jobs', type=int, default=os.cpu_count() or 1,
                    help='worker processes that build the units (output is identical for any value)')
    args = ap.parse_args()
    global DSLOTS
    DSLOTS = args.x87_double_slots
    pcode2c.Gen.x87_cfg_default = args.x87_vstack_cfg
    los = [int(x, 16) for x in read_functions(args.functions)]
    insns, userops, funcs, entries, chunk_of = load_module(
        args.pcode, args.pe, pcode2c.parse_addresses(args.x87_rounding_control), args.x87_fprem)
    bodies = parse_bodies(args.pcode)
    ident = ''.join(c if c.isalnum() else '_' for c in args.pe.stem.lower())
    kw = dict(values=not args.no_value_cache, abi_flags=args.abi_flags, direct_calls=not args.no_direct_calls)
    table = None
    registry = {} if args.no_hle else hle.registry(ident)
    if args.rep_string_fast:
        kw['rep_fast'] = True
    if not args.no_switch_dispatch:
        from pe_inspect import PEFile
        kw['jump_tables'] = {a: t for a, t in pcode2c.jump_tables(insns, PEFile(args.pe)).items() if t}
    hooks = pcode2c.parse_entry_hooks(args.entry_hook)
    if hooks:
        kw['entry_hooks'] = hooks
    if args.unit_calls:
        all_units = [int(x, 16) for x in read_functions(args.unit_calls)]
        missing = sorted(set(los) - set(all_units))
        if missing:
            raise SystemExit(f'--unit-calls must list every unit; missing {missing[0]:x}')
        summaries = CallSummaries(lambda t: function_insns(insns, funcs, t, bodies), all_units)
        if args.abi_exclude is not None:
            no_abi = frozenset(int(x, 16) for x in read_functions(args.abi_exclude))
        else:  # unknown: only this batch's units are known to share its ABI setting
            no_abi = frozenset(all_units) - (frozenset(los) if args.abi_flags else frozenset())
        kw['unit_calls'] = unit_callees(ident, all_units, summaries, registry, inline_hle=not args.no_inline_hle,
                                        copies=args.inline_callees,
                                        pure_ops=frozenset(k for k, v in userops.items() if unit_callother(v)),
                                        no_abi=no_abi, hooked=frozenset(hooks))
        kw['resume'] = {lo: u.entries() for lo, u in registry.items()}
        if args.indirect_unit_calls and not args.no_direct_calls:
            table, kw['indirect'] = unit_table(ident, all_units, thunks=args.thunk_calls, chunks=args.chunk_calls,
                                               direct=pcode2c.parse_entry_hooks(args.direct_target),
                                               modules=module_calls(args.module_call, ident))
        kw['self_calls'] = args.self_calls
    elif args.indirect_unit_calls:
        raise SystemExit('--indirect-unit-calls needs --unit-calls')
    elif args.self_calls:
        raise SystemExit('--self-calls needs --unit-calls')
    if args.thunk_calls and not args.indirect_unit_calls:
        raise SystemExit('--thunk-calls needs --indirect-unit-calls')
    if args.direct_target and not args.indirect_unit_calls:
        raise SystemExit('--direct-target needs --indirect-unit-calls')
    if args.module_call and not (args.chunk_calls and args.indirect_unit_calls):
        raise SystemExit('--module-call needs --chunk-calls and --indirect-unit-calls')
    if args.chunk_calls and not args.indirect_unit_calls:
        raise SystemExit('--chunk-calls needs --indirect-unit-calls')
    table = table if kw.get('indirect') else None
    if args.cmd == 'emit':
        out = ['// Generated by tools/recomp/fnlevel.py. Do not commit.', '#include "recomp_rt.h"', '']
        if table:
            out += table
        for lo, (unit, _, info) in with_hle(units_for(insns, userops, funcs, entries, chunk_of, ident, los,
                                                     bodies, static=False, **kw), ident, registry, kw.get('unit_calls') or ()):
            out += unit
            print(info)
        args.out.write_text('\n'.join(out) + '\n')
        return 0
    parts = sorted(args.c_dir.glob(f'{ident}_recomp_p*.c'),
                   key=lambda p: int(re.search(r'_p(\d+)\.c$', p.name)[1]))
    if not parts:
        parts = [args.c_dir / f'{ident}_recomp.c']
    texts = {p: p.read_text().split('\n') for p in parts}
    head_re = re.compile(rf'^(?:static void|{re.escape(FAST_BODY_ATTR)}) {ident}_chunk_(\d+)_fast_(?:spaces|body)\(')
    unit_re = re.compile(rf'^(?:{re.escape(FAST_BODY_ATTR)}|{re.escape(UNIT_ATTR)}) {ident}_fnl_([0-9a-f]+)\(')
    part_of, present = {}, set()
    for p, t in texts.items():
        for l in t:
            if l.startswith(('static', UNIT_ATTR)):
                m = head_re.match(l)
                if m:
                    part_of[int(m[1])] = p
                m = unit_re.match(l)
                if m:
                    present.add(int(m[1], 16))
    by_chunk, infos = {}, {}
    for lo, (unit, unit_entries, info) in with_hle(units_for(insns, userops, funcs, entries, chunk_of, ident,
                                                            los, bodies, jobs=args.jobs, **kw), ident, registry,
                                             kw.get('unit_calls') or ()):
        ci = chunk_of[lo]
        if ci not in part_of:
            raise SystemExit(f'{lo:x}: chunk {ci} has no fast translation; regenerate with '
                             f'--fast-entry-chunks including {ci}')
        if lo in present:
            raise SystemExit(f'{part_of[ci]} already contains the unit for {lo:x}')
        by_chunk.setdefault(ci, []).append((unit, unit_entries, lo, None))
        infos[lo] = info
    # extern units only: the wrapper of another part must reach the unit
    second = (secondary_units([(e, lo, None) for units in by_chunk.values() for _, e, lo, _ in units], chunk_of,
                              frozenset(all_units)) if args.unit_calls else {})
    for ci in sorted(set(by_chunk) | set(second)):
        units = by_chunk.get(ci, [])
        if ci not in part_of:
            raise SystemExit(f'chunk {ci} has no fast translation; regenerate with --fast-entry-chunks including {ci}')
        p = part_of[ci]
        texts[p], hits = patch_chunk_units(texts[p], ident, ci, units, chunk_range=chunk_range(insns, ci),
                                           secondary=second.get(ci, ()))
        for lo, hit in hits.items():
            if chunk_of[lo] != ci:
                infos[lo]['secondary_entries'] = infos[lo].get('secondary_entries', 0) + len(hit)
                continue
            infos[lo].update(chunk=ci, part=p.name, patched_entries=len(hit))
    for lo in sorted(infos):
        print(infos[lo])
    if table:  # every batch writes the same table (same --unit-calls list) into the first part
        texts[parts[0]] = put_unit_table(texts[parts[0]], table)
    out_dir = args.out_dir or args.c_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    for p, t in texts.items():
        target = out_dir / p.name
        new = '\n'.join(t)
        if not target.exists() or target.read_text() != new:
            target.write_text(new)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
