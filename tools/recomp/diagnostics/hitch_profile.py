"""Attribute the game thread's CPU samples inside hitch frames.

The runtime's frame-stats hitch log prints, for every frame slower than 40 ms,
``ms=<frame ms>`` and ``mono_us=<frame end, CLOCK_MONOTONIC>``. A simpleperf
recording made with ``--clockid monotonic`` timestamps samples on the same
clock, so the samples of each hitch frame are those in
``[mono_us - ms, mono_us]``. This prints the top symbols inside hitch frames,
next to the same thread's top symbols over the whole recording, and the top
symbols of each of the slowest hitches.

    python tools/recomp/diagnostics/hitch_profile.py --log run.log \
        --perf perf.data --symfs binary_cache --simpleperf <ndk>/simpleperf
"""
import argparse
import collections
import re
import sys
from pathlib import Path

HITCH = re.compile(r'^hitch: t=([\d.]+) ms=([\d.]+) .*? cpu=([\d.]+) .*?biggest=(\S+) mono_us=(\d+)', re.M)


def hitch_windows(text: str, min_ms: float):
    windows = []
    for t, ms, cpu, biggest, mono in HITCH.findall(text):
        ms, end = float(ms), int(mono) * 1000
        if ms >= min_ms and end:
            windows.append((end - int(ms * 1e6), end, float(t), ms, float(cpu), biggest))
    windows.sort()
    return windows


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--log', required=True)
    p.add_argument('--perf', required=True)
    p.add_argument('--symfs', default='binary_cache')
    p.add_argument('--simpleperf', required=True, help='NDK simpleperf directory')
    p.add_argument('--thread', default='SDLThread')
    p.add_argument('--min-ms', type=float, default=50.0)
    p.add_argument('--top', type=int, default=25)
    a = p.parse_args()
    sys.path.insert(0, a.simpleperf)
    from simpleperf_report_lib import ReportLib  # noqa: E402

    windows = hitch_windows(Path(a.log).read_text(encoding='utf-8', errors='replace'), a.min_ms)
    if not windows:
        print('no hitch lines with mono_us in the log')
        return 1
    lib = ReportLib()
    lib.SetRecordFile(a.perf)
    lib.SetSymfs(a.symfs)
    inside, overall = collections.Counter(), collections.Counter()
    per_hitch = collections.defaultdict(collections.Counter)
    first = last = None
    n_in = n_all = 0
    while (sample := lib.GetNextSample()) is not None:
        if sample.thread_comm != a.thread:
            continue
        sym = lib.GetSymbolOfCurrentSample()
        name = sym.symbol_name or '?'
        dso = sym.dso_name.rsplit('/', 1)[-1]
        key = f'{name} [{dso}]'
        ts = sample.time
        first = ts if first is None else first
        last = ts
        overall[key] += 1
        n_all += 1
        for i, (lo, hi, *_rest) in enumerate(windows):
            if lo <= ts <= hi:
                inside[key] += 1
                per_hitch[i][key] += 1
                n_in += 1
                break
    covered = [w for i, w in enumerate(windows) if per_hitch[i]]
    print(f'samples: {n_all} on {a.thread}, {n_in} inside {len(covered)}/{len(windows)} hitch frames >= {a.min_ms} ms')
    if first is not None:
        print(f'recording spans mono {first / 1e9:.2f}..{last / 1e9:.2f} s; '
              f'hitches span {windows[0][0] / 1e9:.2f}..{windows[-1][1] / 1e9:.2f} s')
    print('\n== inside hitch frames ==')
    for key, n in inside.most_common(a.top):
        print(f'{100 * n / max(n_in, 1):6.2f}%  {key}')
    print('\n== whole recording ==')
    for key, n in overall.most_common(a.top):
        print(f'{100 * n / max(n_all, 1):6.2f}%  {key}')
    slow = sorted(((w[3], i) for i, w in enumerate(windows) if per_hitch[i]), reverse=True)[:6]
    for ms, i in slow:
        lo, hi, t, ms, cpu, biggest = windows[i]
        total = sum(per_hitch[i].values())
        top = ', '.join(f'{k.split(" [")[0]} {100 * n / total:.0f}%' for k, n in per_hitch[i].most_common(6))
        print(f'\nhitch t={t:.2f} ms={ms:.0f} cpu={cpu:.0f} file={biggest}: {top}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
