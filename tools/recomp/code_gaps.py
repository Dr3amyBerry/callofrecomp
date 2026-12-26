#!/usr/bin/env python3
"""Code of a PE that its exported p-code misses: switch cases and functions only reached through pointers.

Ghidra's analysis can leave a jump table unresolved or never declare a function whose
address is only stored in data; the engine then stops with "no recompiled code at this
address". Two sources, both from the original bytes:

  tables    every `jmp [reg*4+table]` of the exported code: cases without an exported instruction;
  pointers  dwords (data, or inside exported instructions) that point at a 16-byte
            aligned address of .text right after padding or a RET, not exported and
            not a jump table itself.

    python tools/recomp/code_gaps.py CoDUOSP.exe coduosp.pcode

Prints the addresses as `--code-entry` values; repeat after exporting them until none is left.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pefile

JMP_TABLE = re.compile(rb'\xff\x24[\x85\x8d\x95\x9d\xad\xb5\xbd](....)', re.S)
MAX_CASE_DISTANCE = 0x8000


def instructions(pcode: Path) -> dict[int, int]:
    with pcode.open(encoding='utf-8', errors='replace') as stream:
        return {int(f[1]): int(f[2]) for f in (line.split() for line in stream if line.startswith('I '))}


def missing_cases(text: bytes, lo: int, insns: dict[int, int]) -> set[int]:
    hi = lo + len(text)
    word = lambda va: int.from_bytes(text[va - lo:va - lo + 4], 'little')  # noqa: E731
    jumps = {lo + m.start(): int.from_bytes(m[1], 'little') for m in JMP_TABLE.finditer(text) if lo + m.start() in insns}
    tables, out = set(jumps.values()), set()
    for jump, table in jumps.items():
        slot = table
        while lo <= slot <= hi - 4 and (slot == table or slot not in tables):
            case = word(slot)
            if not lo <= case < hi or abs(case - jump) > MAX_CASE_DISTANCE:
                break
            if case not in insns:
                out.add(case)
            slot += 4
    return out


def missing_pointer_targets(text: bytes, lo: int, insns: dict[int, int], data: list[bytes]) -> set[int]:
    hi = lo + len(text)
    covered = bytearray(len(text))
    for va, size in insns.items():
        if lo <= va < hi:
            covered[va - lo:va - lo + size] = b'\1' * size
    covered = covered[:len(text)]
    tables = {int.from_bytes(m[1], 'little') for m in JMP_TABLE.finditer(text)}
    out = set()

    def check(value: int) -> None:
        if (lo < value < hi and value % 16 == 0 and not covered[value - lo] and value not in tables
                and text[value - lo - 1] in (0x90, 0xcc, 0xc3)):
            out.add(value)
    for i in range(len(text) - 3):
        if covered[i]:
            check(int.from_bytes(text[i:i + 4], 'little'))
    for section in data:
        for i in range(0, len(section) - 3, 4):
            check(int.from_bytes(section[i:i + 4], 'little'))
    return out


def gaps(pe_path: Path, pcode: Path) -> set[int]:
    pe = pefile.PE(str(pe_path), fast_load=True)
    base = pe.OPTIONAL_HEADER.ImageBase
    section = pe.sections[0]
    text = section.get_data()[:section.Misc_VirtualSize]
    lo = base + section.VirtualAddress
    data = [s.get_data() for s in pe.sections if s.Name.rstrip(b'\0') in (b'.rdata', b'.data')]
    insns = instructions(pcode)
    return missing_cases(text, lo, insns) | missing_pointer_targets(text, lo, insns, data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('pe', type=Path)
    parser.add_argument('pcode', type=Path)
    args = parser.parse_args()
    found = sorted(gaps(args.pe, args.pcode))
    print(' '.join(f'0x{va:08X}' for va in found) if found else 'no gaps')
    return 1 if found else 0


if __name__ == '__main__':
    raise SystemExit(main())
