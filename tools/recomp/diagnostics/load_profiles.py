"""Reference loading curves for the real loading bar.

A map load reads the same bytes on every phone, so the app shows progress as
"KB read so far" mapped through a per-map curve (KB read -> fraction of the
load time) measured once on the reference phone.

  measure: load each map on the phone with frame stats on (devmap, no input,
           so the mission never starts and no autosave is written) and keep
           the "loadtrace:" lines of each load.
  table:   put the maps of DIR into android/java/org/callofrecomp/LoadProfiles.java's
           table (other maps stay). The logs of android_mapbench.py also serve.

    python tools/recomp/diagnostics/load_profiles.py measure --serial S --out DIR [--maps a,b] [--game uo] [--package ID]
    python tools/recomp/diagnostics/load_profiles.py table DIR
"""
import argparse
import hashlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path

PACKAGE = 'org.callofrecomp'
ROOT = Path(__file__).resolve().parents[3]
JAVA = ROOT / 'android/java/org/callofrecomp/LoadProfiles.java'
MAPS = ('airfield allied_start berlin brecourt burnville carride chateau credits dam dawnville factory '
        'hurtgen pathfinder pavlov pegasusday pegasusnight powcamp railyard redsquare rocket ru_stalingrad '
        'sewer ship stalingrad tankdrivecountry tankdrivetown training trainstation truckride uk_6ab uk_sas '
        'us_intro us_mid').split()
UO_MAPS = ('bastogne1 bastogne2 bomber foy kharkov1 kharkov2 kursk noville ponyri sicily1 sicily2 '
           'trainbridge trenches').split()
PROFILES = {'cod1': ('files/profile', 'main/save'), 'uo': ('files/profile-uo', 'uo/save')}  # Game.java
sys.path.insert(0, str(Path(__file__).resolve().parent))
from android_abab import play_center  # noqa: E402
START = re.compile(r'^loadtrace: start map=(\S+)', re.M)
POINT = re.compile(r'^loadtrace: ms=(\d+) kb=(\d+)', re.M)
END = re.compile(r'^loadtrace: end map=(\S+) ms=(\d+) kb=(\d+)', re.M)
POINTS = 24


def adb(serial, *args, check=True, binary=False):
    r = subprocess.run(['adb', '-s', serial, *args], capture_output=True,
                       env=dict(os.environ, MSYS_NO_PATHCONV='1'))
    if check and r.returncode:
        raise RuntimeError(f'adb {" ".join(args)}: {r.stderr.decode(errors="replace")}')
    return r.stdout if binary else r.stdout.decode('utf-8', errors='replace')


def save_hash(serial, package, folder):
    """SHA-256 over the names and contents of every save file."""
    names = adb(serial, 'shell', 'run-as', package, 'find', folder, '-type', 'f',
                check=False).split()
    h = hashlib.sha256()
    for name in sorted(names):
        h.update(name.encode())
        h.update(adb(serial, 'exec-out', 'run-as', package, 'cat', name, binary=True))
    return h.hexdigest(), len(names)


def write(serial, package, path, text):
    tmp = '/data/local/tmp/cr-loadprof'
    local = Path(os.environ.get('TEMP', '.')) / 'cr-loadprof.txt'
    local.write_text(text, encoding='utf-8')
    adb(serial, 'push', str(local), tmp)
    adb(serial, 'shell', 'run-as', package, 'cp', tmp, path)
    adb(serial, 'shell', 'rm', '-f', tmp, check=False)


def measure(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    maps = a.maps.split(',') if a.maps else list(UO_MAPS if a.game == 'uo' else MAPS)
    package, (profile, saves) = a.package, PROFILES[a.game]
    saves = f'{profile}/{saves}'
    before = save_hash(a.serial, package, saves)
    print(f'saves before: {before[1]} files sha256={before[0][:16]}')
    adb(a.serial, 'shell', 'run-as', package, 'touch', f'{profile}/frame_stats')
    try:
        for game_map in maps:
            adb(a.serial, 'shell', 'am', 'force-stop', package)
            write(a.serial, package, f'{profile}/bench_args', f'+devmap {game_map}\n')
            adb(a.serial, 'shell', 'am', 'start', '-W', '-n', package + '/org.callofrecomp.LauncherActivity',
                '--es', 'game', a.game)
            time.sleep(3)
            adb(a.serial, 'shell', 'uiautomator', 'dump', '/sdcard/callofrecomp-ui.xml', check=False)
            where = play_center(adb(a.serial, 'shell', 'cat', '/sdcard/callofrecomp-ui.xml', check=False))
            if not where:
                print(f'{game_map}: no Play button (skipped)', flush=True)
                continue
            adb(a.serial, 'shell', 'input', 'tap', *map(str, where))
            deadline, text = time.time() + 240, ''
            while time.time() < deadline:
                time.sleep(3)
                text = adb(a.serial, 'shell', 'run-as', package, 'cat', f'{profile}/codrecomp.log', check=False)
                if END.search(text):
                    break
            adb(a.serial, 'shell', 'am', 'force-stop', package)
            (out / f'{game_map}.log').write_text(text, encoding='utf-8')
            end = END.search(text)
            print(f'{game_map}: ' + (f'{end.group(2)} ms, {end.group(3)} KB' if end else 'NO END (skipped)'), flush=True)
    finally:
        adb(a.serial, 'shell', 'run-as', package, 'rm', '-f', f'{profile}/bench_args', check=False)
        adb(a.serial, 'shell', 'rm', '-f', '/sdcard/callofrecomp-ui.xml', check=False)
        adb(a.serial, 'shell', 'am', 'force-stop', package, check=False)
        after = save_hash(a.serial, package, saves)
        print(f'saves after:  {after[1]} files sha256={after[0][:16]} '
              + ('(unchanged)' if after == before else '(CHANGED!)'))
    return 0


def curve(text):
    """[(kb, permille)] of the last complete load in one log."""
    start = None
    for m in START.finditer(text):
        start = m
    end = END.search(text, start.end()) if start else None
    if not end:
        return None, None
    total_ms, total_kb = int(end.group(2)), int(end.group(3))
    points = [(int(m.group(1)), int(m.group(2))) for m in POINT.finditer(text, start.end(), end.start())]
    # The load waits for the effects before its first read; the bar counts them
    # apart (GameActivity.updateLoadingBar), so the curve starts at that read.
    wait = points[0][0] if points and points[0][1] <= 1 else 0
    total_ms -= wait
    pts = [(0, 0)]
    for ms, kb in points:
        ms -= wait
        if kb > pts[-1][0]:
            pts.append((kb, min(1000, ms * 1000 // max(total_ms, 1))))
    if total_kb > pts[-1][0]:
        pts.append((total_kb, pts[-1][1]))
    # Keep at most POINTS points, evenly spaced in KB; progress never decreases.
    if len(pts) > POINTS:
        step = (len(pts) - 1) / (POINTS - 1)
        pts = [pts[round(i * step)] for i in range(POINTS)]
    mono, best = [], 0
    for kb, p in pts:
        best = max(best, p)
        mono.append((kb, best))
    return start.group(1).lower(), mono


def table(a):
    rows = {}
    for log in sorted(Path(a.dir).glob('*.log')):
        name, pts = curve(log.read_text(encoding='utf-8', errors='replace'))
        if not pts or len(pts) < 2:
            print(f'{log.stem}: no complete load, skipped')
            continue
        flat = ', '.join(f'{kb}, {p}' for kb, p in pts)
        rows[name] = (f'        CURVES.put("{name}", new int[]{{{flat}}});')
    src = JAVA.read_text(encoding='utf-8')
    begin, finish = '        // BEGIN GENERATED TABLE\n', '        // END GENERATED TABLE\n'
    head, rest = src.split(begin)
    old, tail = rest.split(finish)
    added = len(rows)
    for line in old.splitlines():
        rows.setdefault(line.split('"')[1], line)
    rows = [rows[name] for name in sorted(rows)]
    JAVA.write_text(head + begin + ''.join(r + '\n' for r in rows) + finish + tail, encoding='utf-8', newline='\n')
    print(f'{added} of {len(rows)} maps written to {JAVA.relative_to(ROOT)}')
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = p.add_subparsers(dest='cmd', required=True)
    m = sub.add_parser('measure')
    m.add_argument('--serial', required=True)
    m.add_argument('--out', required=True)
    m.add_argument('--maps', default='')
    m.add_argument('--game', choices=sorted(PROFILES), default='cod1')
    m.add_argument('--package', default=PACKAGE, help='application id (build_android.py --app-id)')
    t = sub.add_parser('table')
    t.add_argument('dir')
    a = p.parse_args()
    return measure(a) if a.cmd == 'measure' else table(a)


if __name__ == '__main__':
    sys.exit(main())
