#!/usr/bin/env python3
"""Static check of the "flags dead across CALL/RET" ABI assumption (fnlevel --abi-flags).

Two scans over the p-code of each module, along straight-line code (stopping at
the first branch, call or return, at most 40 instructions):

* after every CALL/CALLIND return site: is CF/PF/ZF/SF/OF read before it is
  written?  (the caller would consume flags produced by the callee)
* at every call target / function entry: same question (the callee would
  consume flags produced by the caller).

Shifts and rotates with a constant count read the old flag only to keep it when
the count is 0 (p-code "merge" pattern: the same instruction reads and writes
the flag through INT_MULT/INT_AND/...); those reads are not dependencies.

Result 2026-12-21 (all four CoD 1.5 modules, 38,927 return sites): one real
read after a return (CoDSP CRT call 0x52f8a5 returns its result in ZF, read at
0x52e35c) and a handful of CRT entries reading flags (0x52e53d, 0x52e62d,
0x52e6ed, 0x52e79d, 0x452ff0 and their copies in the DLLs). Units built with
--abi-flags must not be, call or jump to those functions.

--carriers replaces both scans by a whole-function dataflow over every
function of the module, followed through its calls to a fixpoint
(flag_carriers): the functions that take a flag from their caller, return one
to it, or hand one from a callee to the next (indirect calls are assumed to
pass none). Exactly these must be built without --abi-flags: they are listed
in analysis/fnlevel_abi_exclude.txt, which regenerate.py applies to every
unit list. In CoDSP they are the C math functions 52e520/52e610 (sqrt)/52e6d0/
52e780 (52f8e8 returns "exponent is all ones" in ZF, the function after it
starts with a `je`) and 52e32d. Built with --abi-flags each passes the
differential check alone and together they take the NaN/infinity path for
ordinary arguments: that was the crash of the first --fnlevel-all
build when a save was loaded (2026-12-22; reproduced on the PC 2026-12-25: a
script error thrown as a C++ exception, not a std::string fault).

    python tools/recomp/abi_flags_check.py [--carriers] recomp_out/codsp.pcode [...]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pcode2c  # noqa: E402

FLAGS = {0x200: 'CF', 0x202: 'PF', 0x206: 'ZF', 0x207: 'SF', 0x20b: 'OF'}
MERGE = {'INT_MULT', 'INT_AND', 'BOOL_AND', 'INT_OR', 'BOOL_OR'}
STOP = {'BRANCH', 'CBRANCH', 'BRANCHIND', 'CALL', 'CALLIND', 'RETURN'}


def first_flag_read(insns, index, start, limit=40):
    """(address, flag, op) of the first flag read before write from `start`, or None."""
    j, written = index[start], set()
    for _ in range(limit):
        if j >= len(insns):
            return None
        addr, _, ops = insns[j]
        here = {out[1] for _, out, _ in ops if out and out[0] == 'r' and out[1] in FLAGS}
        stop = False
        for mnem, out, ins in ops:
            for v in ins:
                if v and v[0] == 'r' and v[1] in FLAGS and v[1] not in written:
                    if not (mnem in MERGE and v[1] in here):
                        return addr, FLAGS[v[1]], mnem
            if out and out[0] == 'r' and out[1] in FLAGS:
                written.add(out[1])
            stop |= mnem in STOP
        if stop or len(written) == len(FLAGS):
            return None
        j += 1
    return None


def check(path: Path):
    insns, _, funcs = pcode2c.parse(path)
    index = {a: i for i, (a, _, _) in enumerate(insns)}
    after_call, at_entry, targets = [], [], set(funcs)
    for addr, length, ops in insns:
        for mnem, _, ins in ops:
            if mnem == 'CALL' and ins and ins[0][0] != 'c':
                targets.add(ins[0][1])
        if any(m in ('CALL', 'CALLIND') for m, _, _ in ops) and addr + length in index:
            hit = first_flag_read(insns, index, addr + length)
            if hit:
                after_call.append((addr + length, *hit))
    for t in sorted(targets):
        if t in index and (hit := first_flag_read(insns, index, t)):
            at_entry.append((t, *hit))
    return after_call, at_entry


def shift_kind(ops):
    """'imm' / 'var' for a shift or rotate by a constant / by CL, else None.

    Both read every flag they write (merge pattern); a constant count is never
    0, so the old flags are dead there; with CL they may survive."""
    if not any(mn in ('INT_LEFT', 'INT_RIGHT', 'INT_SRIGHT') for mn, _, _ in ops):
        return None
    for mn, _, ins in ops:
        if mn == 'INT_AND' and ins[1][0] == 'c' and ins[1][1] == 31:
            return 'imm' if ins[0][0] == 'c' else 'var'
    return None


def flag_carriers(insns, funcs, userops, bodies=None):
    """{function: reasons} of the functions whose callers or callees see their flags (--carriers).

    PUSHFD does not count as a read: the game's only ones (0x452ff0 and its
    copies in the DLLs, CPU detection) test bit 21 (ID), never a status flag."""
    import fnlevel
    chunk_of = {a: 0 for a, _, _ in insns}
    starts = sorted(set(funcs))
    needs, gives = {}, {}  # flags a function reads from its caller / its caller reads from it
    flows, callers = {}, {}

    def analyse(f):
        body = [(a, n, [(mn, o, list(i)) for mn, o, i in ops])
                for a, n, ops in fnlevel.function_insns(insns, funcs, f, bodies)]
        an = fnlevel.Analysis(body, chunk_of, True, frozenset(userops), userops)
        targets = {n: an.call_target[n][0] for n in an.call_target}
        targets.update(an.jump_target)
        for n in an.exit_kind:  # code that runs past the end of the function into the next one
            a, length, ops = body[n[0]]
            if n[1] == len(ops) and not (ops and ops[-1][0] in fnlevel.UNCONDITIONAL) and n not in targets:
                targets[n] = an.jump_target[n] = a + length
        for t in targets.values():
            callers.setdefault(t, set()).add(f)
        pushfd = {j for j, (_, _, ops) in enumerate(body)
                  if set(FLAGS) <= {v[1] for _, _, ins in ops for v in ins if v and v[0] == 'r'}
                  and any(mn == 'STORE' for mn, _, _ in ops)}
        reads, kills = {}, {}
        for n in an.nodes:
            op, kind = an.op(n), shift_kind(body[n[0]][2])
            if op is None or n in an.removed:
                continue
            if n[0] in pushfd:  # pushes the whole EFLAGS word: see flag_carriers
                kind = 'pushfd'
            reads[n] = set().union(*(fnlevel._flag_bytes(v) for v in op[2])) & set(FLAGS) if op[2] and not kind else set()
            kills[n] = fnlevel._flag_bytes(op[1]) if kind != 'var' else set()
        return an, targets, reads, kills

    def solve(f):
        an, targets, reads, kills = flows[f]

        def gen(n):
            g = set(reads.get(n, ()))
            if n in an.exit_kind or n in an.call_target:
                g |= needs.get(targets.get(n), set())
                if an.exit_kind.get(n) == 'ret' or n in an.jump_target and n not in an.call_target:
                    g |= gives.get(f, set())
            return g
        # a call hides the flags of its return site from the code before it: the callee gives them
        succ, an.succ = an.succ, {n: [] if n in an.call_target else s for n, s in an.succ.items()}
        try:
            return an._backward(gen, lambda n: kills.get(n, set()))
        finally:
            an.succ = succ

    todo = []
    for f in starts:
        try:
            flows[f] = analyse(f)
        except ValueError:
            continue
        todo.append(f)
    reasons = {}
    while todo:
        f = todo.pop()
        an, targets, _, _ = flows[f]
        live = solve(f)
        entry = live[(0, 0)] & set(FLAGS)
        if entry - needs.get(f, set()):
            needs[f] = needs.get(f, set()) | entry
            reasons.setdefault(f, set()).add('reads ' + '/'.join(FLAGS[x] for x in sorted(entry)) + ' at its entry')
            todo += [c for c in callers.get(f, ()) if c in flows]
        for n, (t, ret) in an.call_target.items():
            back = live[(an.index[ret], 0)] & set(FLAGS)
            if back or needs.get(t):
                reasons.setdefault(f, set()).add(f'passes flags at the call {an.body[n[0]][0]:x} to {t:x}')
            if back - gives.get(t, set()):
                gives[t] = gives.get(t, set()) | back
                reasons.setdefault(t, set()).add('returns ' + '/'.join(FLAGS[x] for x in sorted(back)))
                if t in flows:
                    todo.append(t)
        for n, t in list(an.jump_target.items()):  # a CALL that returns into the next function
            if an.exit_kind.get(n) == 'call' and n not in an.call_target:
                a, length, _ = an.body[n[0]]
                if needs.get(a + length, set()) - gives.get(t, set()):
                    gives[t] = gives.get(t, set()) | needs[a + length]
                    reasons.setdefault(t, set()).add(f'returns flags to {a + length:x}')
                    if t in flows:
                        todo.append(t)
        for n, ret in an.icall_ret.items():
            if live[(an.index[ret], 0)] & set(FLAGS):
                reasons.setdefault(f, set()).add(f'reads flags after the indirect call {an.body[n[0]][0]:x}')
        for n, t in an.jump_target.items():
            if n not in an.call_target and an.exit_kind.get(n) != 'call' and (needs.get(t) or gives.get(f)):
                reasons.setdefault(f, set()).add(f'passes flags at the jump {an.body[n[0]][0]:x} to {t:x}')
                if gives.get(f, set()) - gives.get(t, set()):
                    gives[t] = gives.get(t, set()) | gives[f]
                    reasons.setdefault(t, set()).add('returns ' + '/'.join(FLAGS[x] for x in sorted(gives[f])))
                    if t in flows:
                        todo.append(t)
    return reasons


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    carriers = '--carriers' in argv
    paths = [Path(p) for p in argv if p != '--carriers']
    if carriers:
        import fnlevel
        for path in paths:
            insns, userops, funcs = pcode2c.parse(path)
            found = flag_carriers(insns, funcs, userops, fnlevel.parse_bodies(path))
            print(f'{path.name}: {len(found)} functions carry flags across a call')
            for f in sorted(found):
                print(f'  {f:x}: ' + '; '.join(sorted(found[f])))
            print('  list: ' + ','.join(f'{f:x}' for f in sorted(found)))
        return 0
    for path in paths:
        after_call, at_entry = check(path)
        print(f'{path.name}: {len(after_call)} reads after a return, {len(at_entry)} at an entry')
        for site, addr, flag, op in after_call:
            print(f'  after call, return site {site:#x}: {flag} read at {addr:#x} ({op})')
        for entry, addr, flag, op in at_entry:
            print(f'  entry {entry:#x}: {flag} read at {addr:#x} ({op})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
