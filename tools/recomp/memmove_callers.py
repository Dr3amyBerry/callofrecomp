#!/usr/bin/env python3
"""Who calls a libc leaf (default __memmove_aarch64_simd) in a simpleperf profile.

`simpleperf report` lists the leaf with no callers, but the samples of a
`--call-graph dwarf` recording do carry full chains: this reads them from
`simpleperf dump` and buckets each sample of the game thread by

  * the immediate caller (driver DSO, or our function via llvm-symbolizer),
  * the GL4ES frame and the guest GL thunk above a driver caller,
  * the first generated guest function (codsp_fnl_*, cgamex86_* ...).

Example (the run directory holds perf.data and binary_cache/ from app_profiler.py):

  python tools/recomp/memmove_callers.py .local/profiles/runs/tecno/<date>/<run> \
      --libmain <run>/lib/libmain.so --libgl <run>/lib/libGL.so

`--libmain/--libgl` must be the unstripped libraries of the recorded APK.
"""
import argparse
import collections
import os
from pathlib import Path
import re
import subprocess
import sys

FRAME = re.compile(r'^\s{4}(.*?) \((.*)\)$')
OFFSET = re.compile(r'\[\+([0-9a-f]+)\]$')
GUEST = re.compile(r'^(codsp|cgamex86|uix86|gamex86)_(fnl|chunk)_')


def ndk_tool(name):
    for base in (os.environ.get('ANDROID_NDK_ROOT'), os.environ.get('ANDROID_NDK_HOME')):
        if base:
            hits = list(Path(base).glob(f'toolchains/llvm/prebuilt/*/bin/{name}*'))
            if hits:
                return str(hits[0])
    sdk = Path(os.environ.get('ANDROID_SDK_ROOT') or os.environ.get('ANDROID_HOME')
               or Path.home() / 'AppData/Local/Android/Sdk')
    hits = sorted(sdk.glob(f'ndk/*/toolchains/llvm/prebuilt/*/bin/{name}*')) + \
        sorted(sdk.glob(f'ndk/*/simpleperf/bin/*/x86_64/{name}*'))
    if not hits:
        sys.exit(f'{name} not found; set ANDROID_NDK_ROOT')
    return str(hits[-1])


def samples(dump_text):
    for record in dump_text.split('record sample:')[1:]:
        tid = re.search(r'\btid (\d+)', record)
        if '  callchain:\n' not in record or not tid:
            continue
        chain = []
        for line in record.split('  callchain:\n', 1)[1].split('\n'):
            m = FRAME.match(line)
            if not m:
                break
            chain.append((m[1], m[2]))
        if chain:
            yield tid[1], chain


class Symbolizer:
    def __init__(self, objs):
        self.objs = {k: v for k, v in objs.items() if v}
        self.cache = {}
        self.tool = ndk_tool('llvm-symbolizer') if self.objs else None

    def name(self, symbol, location):
        """Function name for a frame, symbolizing bare <lib>[+off] frames of our libraries."""
        lib = Path(location.split('[')[0]).name
        off = OFFSET.search(location)
        if not symbol.startswith(lib + '[') or lib not in self.objs or not off:
            return symbol
        key = (lib, off[1])
        if key not in self.cache:
            out = subprocess.run([self.tool, f'--obj={self.objs[lib]}', '--functions=linkage',
                                  '--no-inlines', f'0x{off[1]}'], capture_output=True, text=True).stdout
            self.cache[key] = (out.split('\n')[0].strip() or symbol)
        return self.cache[key]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('run', type=Path, help='directory with perf.data (and binary_cache/)')
    parser.add_argument('--leaf', default='__memmove_aarch64_simd')
    parser.add_argument('--libmain', type=Path)
    parser.add_argument('--libgl', type=Path)
    parser.add_argument('--top', type=int, default=15)
    args = parser.parse_args()
    dump = subprocess.run([ndk_tool('simpleperf'), 'dump', 'perf.data'], cwd=args.run,
                          capture_output=True, text=True, errors='replace').stdout
    sym = Symbolizer({'libmain.so': args.libmain, 'libGL.so': args.libgl})
    per_thread = collections.Counter()
    leaf = collections.defaultdict(list)
    for tid, chain in samples(dump):
        per_thread[tid] += 1
        if args.leaf in chain[0][0] and len(chain) > 1:
            leaf[tid].append(chain)
    if not per_thread:
        sys.exit('no samples with call chains (record with --call-graph dwarf)')
    game = per_thread.most_common(1)[0][0]  # the game thread has most samples
    chains = leaf[game]
    print(f'game thread {game}: {per_thread[game]} samples, {args.leaf}: {len(chains)} '
          f'({100.0 * len(chains) / per_thread[game]:.2f} %)')
    tables = {k: collections.Counter() for k in ('immediate caller', 'driver path: GL4ES frame',
                                                 'driver path: guest GL thunk', 'first guest function')}
    for chain in chains:
        caller_sym, caller_loc = chain[1]
        lib = Path(caller_loc.split('[')[0]).name
        ours = lib in ('libmain.so', 'libGL.so')
        tables['immediate caller'][sym.name(caller_sym, caller_loc) if ours else lib] += 1
        names = [sym.name(s, l) for s, l in chain[1:]]
        if not ours:
            gl = next((n for (s, l), n in zip(chain[1:], names) if 'libGL.so' in l), None)
            thunk = next((n for n in names if n.startswith('t_gl')), None)
            tables['driver path: GL4ES frame'][gl or '-'] += 1
            tables['driver path: guest GL thunk'][thunk or '-'] += 1
        tables['first guest function'][next((n for n in names if GUEST.match(n)), '-')] += 1
    for title, table in tables.items():
        total = sum(table.values())
        print(f'\n{title} (% of {args.leaf} samples):')
        for name, n in table.most_common(args.top):
            print(f'  {100.0 * n / len(chains):6.2f} %  {n:6d}  {name}')
        if total < len(chains):
            print(f'  ({len(chains) - total} samples not on this path)')


if __name__ == '__main__':
    main()
