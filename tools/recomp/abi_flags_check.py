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

    python tools/recomp/abi_flags_check.py recomp_out/codsp.pcode [...]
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


def main(argv=None) -> int:
    paths = [Path(p) for p in (argv or sys.argv[1:])]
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
