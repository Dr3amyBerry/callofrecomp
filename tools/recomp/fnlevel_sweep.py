#!/usr/bin/env python3
"""Whole-module fnlevel sweep: build and verify a unit for every guest function.

Every `F` entry of the p-code export is a candidate. For each one the sweep
selects the function's instructions exactly as `fnlevel.py patch` does
(`function_insns`: [entry, next entry) plus the Ghidra body ranges beyond
it), builds its unit and runs the compiled differential check of
`fnlevel_diff.verify_one` (-O0 and -O2 -ffp-model=strict, bit for bit,
--x87-double-slots as in the default translation). Functions run in parallel
over CPU cores, largest first. A function is accepted when the unit builds,
both compilations run with no mismatch, and at least one comparison round
happened at -O2 ('untested' otherwise: every trial hit the step/memory
budget). A miss (both sides reach the same PC the translation has no entry
for, with equal state) or a guest #DE (both sides trap at the same point)
ends a trial without failing it.

Trials: --trials (default 100) per function, --hot-trials (default 400) for
the functions of analysis/fnlevel_hot_<module>.txt and any --hot list.
--abi-flags-too verifies a second time with --abi-flags (functions of
analysis/fnlevel_abi_exclude.txt excepted); a function that passes only
the conservative check goes to fnlevel_all_<module>_noabi.txt and is
patched without --abi-flags by `regenerate.py --fnlevel-all --fnlevel-abi-flags`.

Outputs (only addresses and counts, no derived code):
    analysis/fnlevel_all_<module>.txt         accepted functions (comma-separated hex)
    analysis/fnlevel_all_<module>_noabi.txt   accepted, conservative only
    analysis/fnlevel_all_<module>_report.txt  coverage, rejection breakdown, rejected list
Per-function results are cached in <work>/results.jsonl (same configuration
=> skipped on rerun), so an interrupted sweep resumes.

    python tools/recomp/fnlevel_sweep.py --module gamex86 --pcode .local/builds/fnlevel-c/gamex86.pcode \\
        --work .local/builds/fnlevel-c/sweep-gamex86 --jobs 11 --abi-flags-too
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pcode2c  # noqa: E402
import fnlevel  # noqa: E402
import fnlevel_diff  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
# Modules translated without --fast-direct-calls (regenerate.py DEFAULT_PCODE2C_ARGS).
NO_DIRECT_CALLS = {'uix86', 'uo_uix86'}
UO = ('coduosp', 'uo_gamex86', 'uo_cgamex86', 'uo_uix86')  # United Offensive (regenerate.py --game uo)
STATS = re.compile(r'(\w+)=(\d+)')

_W = {}


def _init(userops, dslots, cc, work, timeout):
    fnlevel.DSLOTS = dslots
    _W.update(userops=userops, cc=cc, work=work, timeout=timeout)


def _classify(results):
    """(reason or None, stats of the -O2 run)."""
    stats = {}
    for label, rc, out in results:
        if out.startswith('compile failed'):
            return 'compile_error', stats
        line = next((l for l in out.splitlines() if l.startswith('trials=')), '')
        st = {k: int(v) for k, v in STATS.findall(line)}
        if label.startswith('-O2'):
            stats = st
        if st.get('mismatches'):
            return 'mismatch', st
        if rc != 0 or not st:
            return f'crash:{rc & 0xffffffff:x}', st
    if not stats.get('rounds'):
        return 'untested', stats
    return None, stats


def _verify(task):
    lo, fn, funcs, trials, modes, direct_calls = task
    t0 = time.time()
    res = {'function': f'{lo:x}', 'instructions': len(fn), 'trials': trials}
    for mode in modes:
        abi = mode == 'abi'
        try:
            info, results = fnlevel_diff.verify_one(fn, funcs, lo, _W['userops'], trials=trials, seed=1,
                                                    abi_flags=abi, cc=_W['cc'], directory=_W['work'],
                                                    direct_calls=direct_calls, timeout=_W['timeout'])
            reason, stats = _classify(results)
            if mode == 'cons':
                res['info'] = {k: info[k] for k in ('entries', 'direct_calls', 'typed_ops', 'fallback_ops',
                                                    'trial_starts')}
            if reason:
                res[f'{mode}_detail'] = '\n'.join(o[:600] for _, _, o in results)[:1500]
        except subprocess.TimeoutExpired:
            reason, stats = 'timeout', {}
        except ValueError as e:
            m = str(e)
            if 'CALLOTHER' in m:
                reason = 'callother:' + m.split('CALLOTHER ')[1].split(' at')[0]
            elif m.startswith('unsupported ops'):
                reason = 'unsupported_op:' + ','.join(sorted(re.findall(r"'(\w+)'", m)))
            else:
                reason = 'build_error'
            stats = {}
            res[f'{mode}_detail'] = m[:300]
        except Exception as e:  # noqa: BLE001 - report, never stop the sweep
            reason, stats = f'build_error:{type(e).__name__}', {}
            res[f'{mode}_detail'] = str(e)[:300]
        res[mode] = reason or 'ok'
        res[f'{mode}_stats'] = stats
        if reason:
            break
    res['seconds'] = round(time.time() - t0, 1)
    return res


def read_list(path):
    if not Path(path).is_file():
        return set()
    return {int(x, 16) for x in fnlevel.read_functions('@' + str(path))}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--module', required=True, help='name of the output lists; one of regenerate.py or any other')
    ap.add_argument('--abi-exclude', type=Path, help='functions without --abi-flags (default: the list of the game)')
    ap.add_argument('--pcode', type=Path, required=True)
    ap.add_argument('--work', type=Path, required=True, help='scratch directory (private, ignored by git)')
    ap.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument('--trials', type=int, default=100)
    ap.add_argument('--hot-trials', type=int, default=400)
    ap.add_argument('--hot', action='append', default=[], type=Path, help='extra hot function lists')
    ap.add_argument('--max-insns', type=int, default=20000, help='larger functions are rejected (too_large)')
    ap.add_argument('--abi-flags-too', action='store_true')
    ap.add_argument('--retry', action='store_true', help='re-verify cached rejections (after a fix)')
    ap.add_argument('--functions', help='only these (comma-separated hex or @file); report not written')
    ap.add_argument('--timeout', type=int, default=600, help='seconds per compile or run')
    ap.add_argument('--cc', default=shutil.which('clang') or shutil.which('cc'))
    ap.add_argument('--out-dir', type=Path, default=ROOT / 'analysis')
    args = ap.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    direct_calls = args.module not in NO_DIRECT_CALLS
    abi_excluded = read_list(args.abi_exclude
                             or ROOT / f"analysis/fnlevel_abi_exclude{'_uo' if args.module in UO else ''}.txt")
    hot = read_list(ROOT / f'analysis/fnlevel_hot_{args.module}.txt')
    for h in args.hot:
        hot |= read_list(h)

    t0 = time.time()
    insns, userops, funcs = pcode2c.parse(args.pcode)
    bodies = fnlevel.parse_bodies(args.pcode)
    starts = sorted(set(funcs))
    if args.functions:
        starts = sorted(int(x, 16) for x in fnlevel.read_functions(args.functions))
    print(f'[{args.module}] {len(insns)} instructions, {len(starts)} functions '
          f'(parsed in {time.time() - t0:.0f} s)', flush=True)

    cache_path = args.work / 'results.jsonl'
    # The cache ignores the tool sources (recorded as 'fnlevel'): --retry re-verifies
    # rejected functions after a fix; a change of the translation itself needs a new --work.
    config = dict(dslots=True, direct_calls=direct_calls, trials=args.trials, hot_trials=args.hot_trials,
                  abi=args.abi_flags_too, cc=args.cc)
    cache = {}
    if cache_path.is_file():
        for line in cache_path.read_text().splitlines():
            r = json.loads(line)
            c = {k: v for k, v in r.get('config', {}).items() if k not in ('fnlevel', 'max_insns')}
            if c == config and not (args.retry and r.get('cons') != 'ok'):
                cache[r['function']] = r
    config['fnlevel'] = fnlevel_sha()
    results, tasks = {}, []
    sizes = {}
    for lo in starts:
        key = f'{lo:x}'
        try:
            fn = fnlevel.function_insns(insns, funcs, lo, bodies)
        except ValueError as e:
            results[key] = {'function': key, 'cons': 'hook' if 'hooked' in str(e) else 'no_insn',
                            'instructions': 0}
            continue
        sizes[key] = len(fn)
        if len(fn) > args.max_insns:
            results[key] = {'function': key, 'cons': 'too_large', 'instructions': len(fn)}
            continue
        if key in cache:
            results[key] = cache[key]
            continue
        inside = {x[0] for x in fn}
        modes = ['cons'] + (['abi'] if args.abi_flags_too and lo not in abi_excluded else [])
        tasks.append((lo, fn, [f for f in funcs if f in inside], args.hot_trials if lo in hot else args.trials,
                      modes, direct_calls))
    tasks.sort(key=lambda t: -len(t[1]))
    print(f'[{args.module}] {len(tasks)} to verify, {len(cache)} cached, jobs={args.jobs}', flush=True)
    done = 0
    with cache_path.open('a') as cache_out, ProcessPoolExecutor(
            args.jobs, initializer=_init,
            initargs=(userops, True, args.cc, str(args.work), args.timeout)) as pool:
        futures = [pool.submit(_verify, t) for t in tasks]
        for f in as_completed(futures):
            r = f.result()
            r['config'] = config
            results[r['function']] = r
            cache_out.write(json.dumps(r) + '\n')
            cache_out.flush()
            done += 1
            if done % 25 == 0 or done == len(tasks):
                ok = sum(1 for x in results.values() if x.get('cons') == 'ok')
                print(f'[{args.module}] {done}/{len(tasks)} verified, {ok} accepted, '
                      f'{time.time() - t0:.0f} s', flush=True)
    if args.functions:
        for k in sorted(results):
            r = results[k]
            print(k, r.get('cons'), r.get('abi', '-'), r.get('cons_stats', {}), r.get('seconds'))
        return 0
    write_outputs(args, insns, results, hot, abi_excluded)
    return 0


def fnlevel_sha():
    import hashlib
    h = hashlib.sha256()
    for name in ('fnlevel.py', 'fnlevel_diff.py', 'fnlevel_rt.h', 'pcode2c.py', 'recomp_rt.h'):
        h.update((Path(__file__).resolve().parent / name).read_bytes())
    return h.hexdigest()[:16]


def write_outputs(args, insns, results, hot, abi_excluded):
    m = args.module
    accepted = sorted(int(k, 16) for k, r in results.items() if r.get('cons') == 'ok')
    noabi = sorted(int(k, 16) for k, r in results.items()
                   if r.get('cons') == 'ok' and args.abi_flags_too and int(k, 16) not in abi_excluded
                   and r.get('abi') != 'ok')
    out = args.out_dir
    (out / f'fnlevel_all_{m}.txt').write_text(','.join(f'{a:x}' for a in accepted) + '\n', encoding='utf-8')
    (out / f'fnlevel_all_{m}_noabi.txt').write_text(','.join(f'{a:x}' for a in noabi) + '\n', encoding='utf-8')
    reasons = collections.Counter()
    insn_by_reason = collections.Counter()
    for r in results.values():
        reason = r.get('cons')
        if reason == 'ok' and args.abi_flags_too and r.get('abi') not in (None, 'ok'):
            reasons['  of which abi check: ' + r['abi']] += 1
        reasons[reason] += 1
        insn_by_reason[reason] += r.get('instructions', 0)
    # Unique instruction coverage: a body range can belong to several units.
    bodies = fnlevel.parse_bodies(args.pcode)
    covered = set()
    k_insns = {a for a, _, _ in insns}
    starts = sorted({int(k, 16) for k in results})
    import bisect
    for lo in accepted:
        k = bisect.bisect_right(starts, lo)
        hi = starts[k] if k < len(starts) else lo + 0x10000
        i = bisect.bisect_left(insns, (lo,))
        while i < len(insns) and insns[i][0] < hi:
            covered.add(insns[i][0])
            i += 1
        for a, b in bodies.get(lo, ()):
            a, b = max(a, hi), min(b, lo + fnlevel.MAX_SPAN - 1)
            if a <= b:
                i = bisect.bisect_left(insns, (a,))
                while i < len(insns) and insns[i][0] <= b:
                    covered.add(insns[i][0])
                    i += 1
    total = len(k_insns)
    secs = sum(r.get('seconds', 0) for r in results.values())
    lines = [f'fnlevel sweep, module {m}',
             f'generated by tools/recomp/fnlevel_sweep.py; trials {args.trials} per function, '
             f'{args.hot_trials} for hot functions; checks -O0 and -O2 -ffp-model=strict bit for bit, '
             f'--x87-double-slots, direct calls {"off" if m in NO_DIRECT_CALLS else "on"}'
             + (', plus --abi-flags' if args.abi_flags_too else ''),
             f'functions: {len(results)}; accepted: {len(accepted)} ({100 * len(accepted) / max(1, len(results)):.1f} %); '
             f'accepted without abi flags only: {len(noabi)}',
             f'instructions covered by accepted units: {len(covered)} of {total} '
             f'({100 * len(covered) / max(1, total):.1f} %)',
             f'hot functions accepted: {sum(1 for h in hot if h in set(accepted))}/{len(hot)}',
             f'worker time: {secs / 3600:.2f} h', '',
             'reason                              functions   instructions']
    for reason, n in reasons.most_common():
        lines.append(f'{reason:<36}{n:>10}{insn_by_reason.get(reason, 0):>15}')
    lines += ['', 'rejected (function reason instructions):']
    for k in sorted(results, key=lambda k: int(k, 16)):
        r = results[k]
        if r.get('cons') != 'ok':
            lines.append(f'{k} {r.get("cons")} {r.get("instructions", 0)}')
    (out / f'fnlevel_all_{m}_report.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines[:20]))


if __name__ == '__main__':
    raise SystemExit(main())
