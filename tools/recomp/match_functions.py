#!/usr/bin/env python3
"""Find the twins of the functions of one guest binary in another build of the same source.

United Offensive shares most of its source with CoD 1.5 but was compiled by a
newer MSVC, so addresses and most code bytes differ. Every function (`F` entry
of the p-code export) becomes a bag of features that survive a recompilation:
strings and floating-point constants it refers to, immediates, structure
displacements, imported functions and a coarse instruction mix. Matching:

1. pairs whose rare features agree and that are each other's best (anchors);
2. rounds that add the matched callees and callers as features, and the
   position between matched neighbours (the linker keeps the object order).

Output: one line per function `old new score margin` (margin: distance to the
second candidate; `*`: undeclared start, inside another function of the export),
only addresses. A match is a lead: read both functions
before using an address (hooks, HLE, constants).

    python tools/recomp/match_functions.py --old codsp.pcode CoDSP.exe --new coduosp.pcode CoDUOSP.exe -o twins.txt
"""
from __future__ import annotations

import argparse
import bisect
import math
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path


class Image:
    """Functions, features and calls of one PE and its p-code export."""

    def __init__(self, pcode: Path, binary: Path):
        import capstone
        import pefile
        pe = pefile.PE(str(binary), fast_load=True)
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT']])
        self.base = pe.OPTIONAL_HEADER.ImageBase
        self.mem = pe.get_memory_mapped_image()
        self.text = [(self.base + s.VirtualAddress, self.base + s.VirtualAddress + s.Misc_VirtualSize)
                     for s in pe.sections if s.Characteristics & 0x20000000]
        self.imports = {i.address: (i.name or str(i.ordinal).encode()).decode('latin1')
                        for d in getattr(pe, 'DIRECTORY_ENTRY_IMPORT', []) for i in d.imports}
        starts, insns = set(), []
        with open(pcode, encoding='utf-8', errors='replace') as stream:
            for line in stream:
                if line.startswith('I '):
                    f = line.split()
                    insns.append((int(f[1]), int(f[2])))
                elif line.startswith('F '):
                    starts.add(int(line.split()[1]))
        insns.sort()
        self.undeclared = self._pointer_starts({a for a, _ in insns}, starts)
        self.starts = sorted(starts | self.undeclared)
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        md.detail = True
        self.features, self.calls, self.size = {}, defaultdict(set), Counter()
        self.pointers = set()
        cur, k = None, 0
        for a, n in insns:
            while k < len(self.starts) and self.starts[k] <= a:
                cur, k = self.starts[k], k + 1
            if cur is None:
                continue
            bag = self.features.setdefault(cur, Counter())
            for i in md.disasm(self.mem[a - self.base:a - self.base + n], a):
                self.size[cur] += 1
                self._insn(i, cur, bag, capstone)
        self.callers = defaultdict(set)
        for f, targets in self.calls.items():
            for t in targets:
                self.callers[t].add(f)

    def _pointer_starts(self, exported, declared):
        """Function starts that Ghidra left inside another function: aligned, after
        padding or a RET/JMP, and named by a 4-byte pointer anywhere in the image."""
        out = set()
        for m in re.finditer(rb'(?=(' + b'|'.join(
                re.escape(bytes([hi])) for hi in sorted({a >> 24 for lo, h in self.text for a in (lo, h)})) + rb'))',
                self.mem[3:], re.S):
            v = struct.unpack_from('<I', self.mem, m.start())[0]
            if v % 16 == 0 and v in exported and v not in declared and v not in out:
                before = self.mem[v - self.base - 5:v - self.base]
                if before[4] in (0x90, 0xcc, 0xc3) or before[2] == 0xc2 or before[0] == 0xe9 or before[3] == 0xeb:
                    out.add(v)
        return out

    def owner(self, a):
        k = bisect.bisect_right(self.starts, a) - 1
        return self.starts[k] if k >= 0 else None

    def in_text(self, a):
        return any(lo <= a < hi for lo, hi in self.text)

    def _data(self, a, size):
        o = a - self.base
        return self.mem[o:o + size] if 0 <= o < len(self.mem) - size else b''

    def _address(self, v, bag, cur, size=4, fp=False):
        if v in self.imports:
            bag['imp:' + self.imports[v]] += 1
        elif self.in_text(v):
            if v in self.features or v in self.starts:
                self.calls[cur].add(v)
        elif fp:
            raw = self._data(v, size)
            if raw and any(raw):
                bag[f'fp:{raw.hex()}'] += 1
        else:
            m = re.match(rb'[\x09\x0a\x0d\x20-\x7e\xa0-\xff]{4,}\x00', self._data(v, 160))
            if m:
                bag['str:' + m[0][:-1].decode('latin1')] += 1

    def _insn(self, i, cur, bag, cs):
        mn = i.mnemonic
        bag['op:' + (mn if mn[0] in 'cfrsid' else mn[:3])] += 1
        x = cs.x86
        for o in i.operands:
            if o.type == x.X86_OP_IMM:
                v = o.imm & 0xffffffff
                if mn == 'call' or mn[0] == 'j':
                    if self.in_text(v) and (mn == 'call' or self.owner(v) != cur):
                        self.calls[cur].add(v)
                elif self.base + 0x1000 <= v < self.base + len(self.mem):
                    self._address(v, bag, cur)
                elif v > 8 and v < 0xfffffff8:
                    bag[f'imm:{v:x}'] += 1
            elif o.type == x.X86_OP_MEM:
                v = o.mem.disp & 0xffffffff
                if self.base + 0x1000 <= v < self.base + len(self.mem):
                    self._address(v, bag, cur, o.size, mn[0] == 'f')
                elif o.mem.base not in (0, x.X86_REG_ESP, x.X86_REG_EBP) and 0x10 <= v < 0x80000000:
                    bag[f'off:{v:x}'] += 1


WEIGHT = {'op': 0.15, 'imm': 1.0, 'off': 0.7, 'fp': 1.5, 'str': 4.0, 'imp': 2.0, 'callee': 3.0, 'caller': 2.0}


def match(old: Image, new: Image, rounds: int = 5):
    olds, news = sorted(old.features), sorted(new.features)
    df = Counter()
    for im in (old, new):
        for bag in im.features.values():
            df.update(bag.keys())
    total = len(olds) + len(news)

    def weights(bag, extra=()):
        out = {}
        for k, c in bag.items():
            kind = k.partition(':')[0]
            out[k] = WEIGHT[kind] * math.log(1 + total / df[k]) * (math.sqrt(c) if kind != 'op' else c / 4)
        for k in extra:
            out[k] = WEIGHT[k.partition(':')[0]] * 5
        return out

    pairs, score = {}, {}
    for r in range(rounds):
        back = {n: o for o, n in pairs.items()}
        W_old = {f: weights(old.features[f], [f'callee:{c:x}' for c in old.calls[f] if c in pairs]
                            + [f'caller:{c:x}' for c in old.callers[f] if c in pairs]) for f in olds}
        W_new = {f: weights(new.features[f], [f'callee:{back[c]:x}' for c in new.calls[f] if c in back]
                            + [f'caller:{back[c]:x}' for c in new.callers[f] if c in back]) for f in news}
        index = defaultdict(list)
        for f, w in W_new.items():
            for k in w:
                if not k.startswith('op:'):
                    index[k].append(f)
        anchors = sorted(pairs)
        cand = {}
        for f, w in W_old.items():
            seen = Counter()
            for k in w:
                hits = index.get(k, ())
                if len(hits) <= 60:
                    for g in hits:
                        seen[g] += w[k]
            pool = {g for g, _ in seen.most_common(25)}
            if anchors:  # functions between the twins of the nearest matched neighbours
                k = bisect.bisect_left(anchors, f)
                lo = pairs[anchors[k - 1]] if k else news[0]
                hi = pairs[anchors[min(k + (k < len(anchors) and anchors[k] == f), len(anchors) - 1)]]
                if lo < hi:
                    a, b = bisect.bisect_left(news, lo), bisect.bisect_right(news, hi)
                    if b - a <= 60:
                        near = set(news[a:b])
                        pool |= near
                    else:
                        near = set()
                else:
                    near = set()
            else:
                near = set()
            sims = []
            for g in pool:
                v = W_new[g]
                inter = sum(min(w[k], v[k]) for k in w.keys() & v.keys())
                union = sum(w.values()) + sum(v.values()) - inter
                s = inter / union if union else 0
                sims.append((s + (0.12 if g in near else 0), g))
            sims.sort(reverse=True)
            if sims:
                cand[f] = (sims[0][1], sims[0][0], sims[0][0] - (sims[1][0] if len(sims) > 1 else 0))
        best = {}
        for f, (g, s, m) in cand.items():
            if s > best.get(g, (0,))[0]:
                best[g] = (s, f)
        need, gap = (0.45, 0.08) if r == 0 else (0.3, 0.03)
        pairs = {f: g for f, (g, s, m) in cand.items() if best[g][1] == f and s >= need and m >= gap}
        score = {f: cand[f][1:] for f in pairs}
    return pairs, score


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--old', nargs=2, type=Path, required=True, metavar=('PCODE', 'PE'))
    ap.add_argument('--new', nargs=2, type=Path, required=True, metavar=('PCODE', 'PE'))
    ap.add_argument('-o', '--out', type=Path, required=True)
    a = ap.parse_args(argv)
    old, new = Image(*a.old), Image(*a.new)
    pairs, score = match(old, new)
    a.out.write_text(''.join(f'{f:x} {g:x} {score[f][0]:.2f} {score[f][1]:.2f}{" *" if f in old.undeclared else ""}\n' for f, g in sorted(pairs.items())),
                     encoding='utf-8')
    done, all_ = sum(old.size[f] for f in pairs), sum(old.size.values())
    print(f'undeclared starts: {len(old.undeclared)} old, {len(new.undeclared)} new')
    print(f'{a.out.name}: {len(pairs)} of {len(old.features)} functions ({100 * done / all_:.0f} % of the instructions)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
