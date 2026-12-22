#!/usr/bin/env python3
"""Short map benchmark on the phone: load a map from the console, measure a fixed window.

Default scene: ``stalingrad`` (Volga crossing; the boat moves by script, so the
camera moves without input).  The window ends before the plane that kills a
player who stays still; keep skip + seconds <= 40.  For screening only; a full A/B/A/B still uses
android_abab.py.

    python tools/recomp/diagnostics/android_mapbench.py --serial S --out DIR A.apk B.apk ...
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

PACKAGE = 'org.callofrecomp'
LOG = 'files/profile/codrecomp.log'
sys.path.insert(0, str(Path(__file__).resolve().parent))
from android_abab import play_center  # noqa: E402

FRAME = re.compile(r'frame stats: fps=([\d.]+) .*? cpu=([\d.]+)')


def summarize(rows: list[tuple[float, float]]) -> dict:
    if not rows:
        return {'windows': 0}
    fps = sorted(r[0] for r in rows)
    cpu = [r[1] for r in rows]
    return {'windows': len(rows), 'median_fps': statistics.median(fps),
            'p10_fps': fps[max(0, len(fps) // 10 - 1)] if len(fps) >= 10 else fps[0],
            'median_cpu_ms': statistics.median(cpu)}


class Bench:
    def __init__(self, serial: str, out: Path):
        self.serial, self.out = serial, out
        self.simpleperf: Path | None = None

    def adb(self, *args: str, check: bool = True) -> str:
        env = dict(os.environ, MSYS_NO_PATHCONV='1')
        r = subprocess.run(['adb', '-s', self.serial, *args], capture_output=True,
                           text=True, errors='replace', env=env)
        if check and r.returncode:
            raise RuntimeError(f'adb {args}: {r.stderr.strip()}')
        return r.stdout

    def log(self) -> str:
        return self.adb('shell', 'run-as', PACKAGE, 'cat', LOG, check=False)

    def wait(self, pred, timeout: float, what: str) -> None:
        end = time.time() + timeout
        while time.time() < end:
            if pred(self.log()):
                return
            time.sleep(2)
        raise RuntimeError('timeout waiting for ' + what)

    def console(self, text: str) -> None:
        self.adb('shell', 'input', 'keyevent', '68')
        time.sleep(1)
        self.adb('shell', 'input', 'text', text.replace(' ', '%s'))
        time.sleep(0.5)
        self.adb('shell', 'input', 'keyevent', '66')
        time.sleep(0.5)
        self.adb('shell', 'input', 'keyevent', '68')

    def run(self, apk: Path, label: str, game_map: str, skip: float, seconds: float, gl_env: str = '') -> dict:
        self.adb('shell', 'am', 'force-stop', PACKAGE)
        self.adb('install', '-r', str(apk))
        # Experiment variables for gl4es (apk@KEY=V,KEY=V); none -> file removed.
        self.adb('shell', 'run-as', PACKAGE, 'rm', '-f', 'files/profile/gl_env', check=False)
        if gl_env:
            body = '\n'.join(gl_env.split(',')) + '\n'
            subprocess.run(['adb', '-s', self.serial, 'shell', 'run-as', PACKAGE, 'sh', '-c',
                            "'cat > files/profile/gl_env'"], input=body, text=True,
                           env=dict(os.environ, MSYS_NO_PATHCONV='1'), check=True)
        self.adb('shell', 'run-as', PACKAGE, 'touch', 'files/profile/frame_stats')
        self.adb('shell', 'am', 'start', '-W', '-n', PACKAGE + '/.LauncherActivity')
        time.sleep(3)
        self.adb('shell', 'uiautomator', 'dump', '/sdcard/callofrecomp-ui.xml', check=False)
        where = play_center(self.adb('shell', 'cat', '/sdcard/callofrecomp-ui.xml', check=False)) or (540, 1140)
        self.adb('shell', 'input', 'tap', str(where[0]), str(where[1]))
        self.wait(lambda t: '--- Common Initialization Complete ---' in t, 120, 'init')
        time.sleep(6)
        self.console('devmap ' + game_map)
        self.wait(lambda t: 'CL_InitCGame:' in t, 240, 'map load')
        time.sleep(15)
        self.adb('shell', 'input', 'tap', '1190', '1010')
        time.sleep(3)
        start = len(FRAME.findall(self.log()))
        if self.simpleperf:
            time.sleep(skip)
            subprocess.run([sys.executable, str(self.simpleperf / 'app_profiler.py'), '-p', PACKAGE,
                            '-r', f'-e cpu-clock -f 2000 --duration {int(seconds)}', '-nb',
                            '-o', str(self.out / f'{label}-perf.data')],
                           env=dict(os.environ, ANDROID_SERIAL=self.serial, MSYS_NO_PATHCONV='1'),
                           capture_output=True)
        else:
            time.sleep(skip + seconds)
        text = self.log()
        self.adb('shell', 'screencap', '-p', '/sdcard/mapbench.png', check=False)
        png = self.out / f'{label}.png'
        self.adb('pull', '/sdcard/mapbench.png', str(png), check=False)
        rows = [(float(a), float(b)) for a, b in FRAME.findall(text)][start:]
        rows = rows[int(skip):int(skip + seconds)]  # one row per second
        self.adb('shell', 'am', 'force-stop', PACKAGE)
        fatal = [l for l in text.splitlines() if 'FATAL' in l][:3]
        (self.out / f'{label}.log').write_text(text, encoding='utf-8')
        result = {'label': label, 'apk': str(apk), **summarize(rows), 'fatal': fatal}
        print(json.dumps(result), flush=True)
        return result


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--serial', required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--map', default='stalingrad')
    p.add_argument('--skip', type=float, default=10, help='seconds after start before measuring')
    p.add_argument('--seconds', type=float, default=30)
    p.add_argument('--simpleperf', type=Path, help='NDK simpleperf dir: profile the window')
    p.add_argument('apks', nargs='+', help='APK, or APK@LIBGL_KEY=V,LIBGL_KEY=V for a gl4es variant')
    a = p.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    bench = Bench(a.serial, a.out)
    bench.simpleperf = a.simpleperf
    results = []
    for i, item in enumerate(a.apks):
        apk, _, gl_env = item.partition('@')
        result = bench.run(Path(apk), chr(ord('A') + i), a.map, a.skip, a.seconds, gl_env)
        result['gl_env'] = gl_env
        results.append(result)
    (a.out / 'results.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    base = results[0].get('median_cpu_ms')
    for r in results[1:]:
        if base and r.get('median_cpu_ms'):
            print(f"{r['label']} vs A: cpu {100 * (r['median_cpu_ms'] / base - 1):+.1f}%, "
                  f"fps {r['median_fps']} vs {results[0]['median_fps']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
