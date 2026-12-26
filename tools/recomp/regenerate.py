#!/usr/bin/env python3
"""Regenerate the private recomp_out/ (p-code + generated C) for the four modules of a game.

One command replaces the manual chain: verify the original binary, export
p-code with Ghidra headless (ExportPcode.java + verified entry arguments),
then translate with pcode2c.py. Outputs stay in ignored recomp_out/.

    python tools/recomp/regenerate.py --game-dir ".local/private/Call of Duty Deluxe Edition" \
        --ghidra C:/tools/ghidra_12.1.4_PUBLIC [--modules codsp gamex86] [--skip-export]

--game uo does the same for United Offensive 1.51 (its lists and addresses: UO
below; analysis/united_offensive_findings.md says where they come from).

Checks after each module: binary SHA-256 against analysis/baselines, exported
instruction count against the last known build, and for CoDSP the p-code
SHA-256 pinned in pcode2c.py (HOT_CODSP_PCODE_SHA256).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]

# name, PE file, generated-C parts, verified entries (export arguments), instructions in the last build
MODULES = {
    'codsp': ('CoDSP.exe', 12, 'analysis/recomp_verified_code_entries.json', 333220),
    'gamex86': ('gamex86.dll', 8, 'analysis/recomp_verified_game_entries.json', 144114),
    'cgamex86': ('cgamex86.dll', 4, 'analysis/recomp_verified_cgame_entries.json', 81943),
    'uix86': ('uix86.dll', 1, 'analysis/recomp_verified_ui_entries.json', 40508),
}
DEFAULT_EXPORT_ARGS = ['--discover-data-code-pointers']


def sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def export_arguments(entries_json: str | None) -> list[str]:
    if entries_json is None:
        return list(DEFAULT_EXPORT_ARGS)
    data = json.loads((ROOT / entries_json).read_text(encoding='utf-8'))
    args = data.get('export_arguments')
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise SystemExit(f'{entries_json}: missing export_arguments list')
    return args


def find_binary(game_dir: Path, name: str) -> Path:
    for candidate in (game_dir / name, game_dir / 'Main' / name, game_dir / 'main' / name):
        if candidate.is_file():
            return candidate
    raise SystemExit(f'{name} not found under {game_dir}')


def headless(ghidra: Path) -> Path:
    for name in ('analyzeHeadless.bat', 'analyzeHeadless'):
        path = ghidra / 'support' / name
        if path.is_file():
            return path
    raise SystemExit(f'analyzeHeadless not found under {ghidra}/support')


def pinned_codsp_pcode_sha() -> str:
    source = (ROOT / 'tools/recomp/pcode2c.py').read_text(encoding='utf-8')
    match = re.search(r"HOT_CODSP_PCODE_SHA256\s*=\s*\(\s*'([0-9a-f]{64})'", source)
    return match[1] if match else ''


def export_pcode(ghidra: Path, project: Path | None, binary: Path, out: Path, args: list[str]) -> None:
    """Export p-code without ever modifying the analyzed private project.

    With an analyzed project (`.gpr` file) the program is processed read-only:
    that analysis state is what produced the published builds (a fresh import
    marks a few verified code bytes as data). Without one, the binary is
    imported into a throw-away project.
    """
    script = ['-scriptPath', str(ROOT / 'tools/ghidra'), '-postScript', 'ExportPcode.java', str(out), *args]
    log = out.with_suffix('.ghidra.log')
    with tempfile.TemporaryDirectory(prefix='codrecomp-ghidra-') as tmp:
        if project is not None:
            command = [str(headless(ghidra)), str(project.parent), project.stem,
                       '-process', binary.name, '-noanalysis', '-readOnly', *script]
        else:
            command = [str(headless(ghidra)), tmp, 'regen', '-import', str(binary), *script,
                       '-deleteProject']
        if out.exists():
            out.unlink()
        with log.open('w', encoding='utf-8') as stream:
            result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    if result.returncode or not out.is_file():
        raise SystemExit(f'Ghidra export failed for {binary.name}; see {log}')


def instruction_count(pcode: Path) -> int:
    with pcode.open(encoding='utf-8', errors='replace') as stream:
        return sum(1 for line in stream if line.startswith('I '))


# Default translation (A/B/A/B 2026-12-21, TECNO heavy training scene: +10.5 % FPS
# over 0.2.5; Stalingrad crossing 54.6 -> 38.75 ms). uix86 goes without direct
# calls; cgamex86 has them since 2026-12-24 (its Android compass hooks left in
# 6d5eae4), so its fnlevel units get unit/indirect/thunk calls too
# (--no-cgamex86-direct-calls restores the old translation).
# 0.2.6 (A/B/A/B 2026-12-21: +13 % FPS over E): x87 ST slots as binary64 in all
# four modules (build with CODRECOMP_X87_DOUBLE_SLOTS, the builder default) and
# the verified hot CoDSP functions as typed function units (fnlevel.py).
FAST = ['--x87-virtual-stack', '--x87-value-cache', '--fast-entry-chunks=all', '--x87-double-slots']
# 2026-12-23 (exact: synthetic tests and the 37 hot CoDSP functions through fnlevel
# units, 0 mismatches; pending phone measurement): the virtual x87 stack follows
# direct jumps and loops, and dead x87 C0..C3 status writes are removed.
# fnlevel units follow (--x87-vstack-cfg). --no-x87-vstack-cfg /
# --no-x87-status-liveness turn them off.
X87_VSTACK_CFG, X87_STATUS_LIVENESS = '--x87-vstack-cfg', '--x87-status-liveness'
FAST += [X87_VSTACK_CFG, X87_STATUS_LIVENESS]
# fnlevel units get --abi-flags by default (CF/PF/ZF/SF/OF dead across CALL/RET,
# proven by abi_flags_check.py; A+B build played and full A/B/A/B 2026-12-21),
# except the CRT functions of ABI_EXCLUDE. --no-fnlevel-abi-flags turns it off.
ABI_EXCLUDE = ROOT / 'analysis/fnlevel_abi_exclude.txt'
# fnlevel callee copies (fnlevel.py --inline-callees N): a CALL between units
# whose callee reaches at most N instructions (N/2 when it calls others), every
# path ending in RET, no indirect jumps, runs a p-code copy of the callee in the
# caller. Default since 2026-12-24 (exact: fnlevel_diff over 120 callers of the
# three modules and the hot CoDSP units, 0 new mismatches; .text of the generated
# parts +3.2 %; pending phone measurement). --fnlevel-inline-callees N changes
# N, --no-fnlevel-inline-callees turns it off.
FNLEVEL_INLINE_CALLEES = 64
FNLEVEL_FUNCTIONS = {m: ROOT / f'analysis/fnlevel_hot_{m}.txt' for m in ('codsp', 'gamex86', 'cgamex86')}
# 0.2.7: CoDSP uses every swept unit except its C/C++ library (>= 0x51a800: its
# math functions pass ZF to each other and were built with ABI flags, see
# abi_flags_check.py --carriers), plus the verified hot CRT units. A/B/A/B 2026-12-22: training 17.71 -> 17.14 ms, Stalingrad -9.4 %.
FNLEVEL_FUNCTIONS['codsp'] = ROOT / 'analysis/fnlevel_main_codsp.txt'
# 2026-12-24: gamex86 and cgamex86 the same way: every swept unit below their
# statically linked MSVC CRT (gamex86 >= 0x200747c0, cgamex86 >= 0x3003d850:
# _sprintf onwards), plus __ftol and the large math helper (the twins of CoDSP
# 52e218/52e8e9, no ABI flags). Verified with fnlevel_diff and the current
# options (real callees, unit/indirect/thunk calls); pending phone measurement.
# Bisect with --fnlevel-list gamex86=analysis/fnlevel_hot_gamex86.txt.
FNLEVEL_FUNCTIONS['gamex86'] = ROOT / 'analysis/fnlevel_main_gamex86.txt'
FNLEVEL_FUNCTIONS['cgamex86'] = ROOT / 'analysis/fnlevel_main_cgamex86.txt'
# --fnlevel-crt (default since 2026-12-25; off: --no-fnlevel-crt): hot C runtime
# functions of each module. All: __getptd, sqrt (three of its functions pass ZF,
# so ABI_EXCLUDE builds them without ABI flags) and the /GS check. CoDSP and
# gamex86: __chkstk; CoDSP: tolower, rand; gamex86: atan2 (0x20085a8c and
# 0x20085ae5 are its cases, reached through a table), stricmp, isdigit, isspace;
# cgamex86: atof.
FNLEVEL_CRT = {m: ROOT / f'analysis/fnlevel_crt_{m}.txt' for m in ('codsp', 'gamex86', 'cgamex86')}
# --fnlevel-starts (default since 2026-12-25; off: --no-fnlevel-starts): functions that
# Ghidra left inside the range of another one and that the game only reaches
# through pointers (syscall trampoline and dispatchers of the DLLs, script and
# menu command tables), so they were entries in the middle of another unit:
# every indirect call to them ran guest_chunk_call and the chunk wrapper. The
# lists hold those that the deterministic PC bench entered at least 8 times per
# frame in Stalingrad or the heavy training scene.
FNLEVEL_STARTS = {m: ROOT / f'analysis/fnlevel_starts_{m}.txt' for m in ('codsp', 'gamex86', 'cgamex86')}
# With it the units of the game DLLs also call the units of the engine without
# guest_chunk_call: its syscall trampoline (CoDSP 0x44f040, the only value their
# syscall pointer ever holds; compared at run time) directly, any other address
# of the engine (the import table of gamex86) through its unit table. Not the
# other way round: CoDSP is never unloaded, the DLLs are.
ENGINE_CALLS = {m: ['--direct-target=0x44f040=codsp_fnl_44f040',
                    '--module-call=0x400000-0x1864000=codsp_fnl_icall'] for m in ('gamex86', 'cgamex86')}
# --crt-rounding (default since 2026-12-25; off: --no-crt-rounding): the
# FRNDINT that the MSVC floor, ceil and modf of each module run after loading a
# control word that rounds down/up/toward zero (helper 0x525201 of CoDSP and its
# twins). They are the only FRNDINT/FIST(P) of the game that execute with another
# rounding mode than nearest; without the option floor(38.87) returns 39.
CRT_ROUNDING = {'codsp': '0x525207', 'gamex86': '0x2007a04a', 'cgamex86': '0x300475f5', 'uix86': '0x4001cc72'}
# --fnlevel-all: every function accepted by tools/recomp/fnlevel_sweep.py.
FNLEVEL_ALL = {m: ROOT / f'analysis/fnlevel_all_{m}.txt' for m in ('codsp', 'gamex86', 'cgamex86', 'uix86')}


def hle_registry(module: str) -> dict:
    """{unit start: hle.HleUnit} that `fnlevel.py patch` applies to MODULE (tools/recomp/hle)."""
    sys.path.insert(0, str(ROOT / 'tools/recomp'))
    import hle
    return hle.registry(module)


def read_hex_list(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [u for u in re.split(r'[,\s]+', path.read_text(encoding='utf-8')) if u]


def crt_lists(modules: list[str] | None, lists: dict[str, Path] = FNLEVEL_CRT) -> dict[str, Path]:
    """`lists` of the modules --fnlevel-crt names (none given: all of them; option absent: none)."""
    return {} if modules is None else {m: p for m, p in lists.items() if not modules or m in modules}


def fnlevel_batches(module: str, listing: Path, abi_flags: bool, full: bool,
                    extra: Path | None = None, starts: Path | None = None,
                    abi_exclude: Path | None = None) -> tuple[list[str], set[str]]:
    """(units, units patched without --abi-flags) for one module; `extra`, `starts`: more lists
    (--fnlevel-crt, --fnlevel-starts)."""
    units = read_hex_list(listing)
    for more in (extra, starts):
        if more is not None:
            units += [u for u in read_hex_list(more) if u not in units]
    if not abi_flags:
        return units, set(units)
    excluded = set(read_hex_list(abi_exclude or ABI_EXCLUDE))
    if full:  # swept functions that passed only the conservative differential check
        excluded |= set(read_hex_list(listing.with_name(f'fnlevel_all_{module}_noabi.txt')))
    return units, excluded
UI_ASPECT_HOOKS = ['--entry-hook=0x4cd300=codsp_ui_aspect_stretch_pic',
                   '--entry-hook=0x4cd540=codsp_ui_aspect_gradient_pic',
                   '--entry-hook=0x4cd740=codsp_ui_aspect_rotated_pic',
                   '--entry-hook=0x4cda10=codsp_ui_aspect_quad',
                   '--entry-hook=0x4cdcc0=codsp_ui_aspect_text']  # zone per whole string
# cgame crosshair: field of view of the 4:3 area where it is drawn, square bars.
CROSSHAIR_HOOKS = ['--entry-hook=0x3000f500=codsp_ui_aspect_crosshair',
                   '--entry-hook=0x3000ff00=codsp_ui_aspect_crosshair',
                   '--entry-hook=0x30022ee0=codsp_ui_aspect_crosshair_bar']
# Static model cache (r_smc): start and only writer of its vertices, reported to
# GL4ES so it can draw them from a VBO mirror (runtime/smc_vbo.c).
SMC_HOOKS = ['--entry-hook=0x4db0f0=codsp_smc_init', '--entry-hook=0x4da9f0=codsp_smc_fill']
# REP MOVS/STOS as one memmove/fill when ECX != 0, DF = 0 and the ranges are
# contiguous and do not overlap forward (pcode2c Gen.rep_prefix; differential
# tests/test_fnlevel.py RepStringTests and fnlevel_diff --rep-fast on 0x4f5940).
# fnlevel units get it too. --no-rep-string-fast turns it off.
REP_STRING_FAST = '--rep-string-fast'
DEFAULT_PCODE2C_ARGS = {
    # UI_ASPECT_HOOKS: all 2D (stretch, gradient, rotated pics and quads) drawn in a
    # centred 4:3 area (runtime guest.c codsp_ui_aspect_*; switch: profile/ui_aspect).
    'codsp': FAST + ['--fast-direct-calls', REP_STRING_FAST] + UI_ASPECT_HOOKS + SMC_HOOKS,
    'gamex86': FAST + ['--fast-direct-calls', REP_STRING_FAST],
    'cgamex86': FAST + ['--fast-direct-calls', REP_STRING_FAST] + CROSSHAIR_HOOKS,
    'uix86': FAST + [REP_STRING_FAST],
}


COD1 = SimpleNamespace(
    title='CoD 1.5', baseline=ROOT / 'analysis/baselines/cod1_sp_pc_1_5.json', modules=MODULES,
    pcode2c_args=DEFAULT_PCODE2C_ARGS, crt_rounding=CRT_ROUNDING, abi_exclude=ABI_EXCLUDE,
    functions=FNLEVEL_FUNCTIONS, all=FNLEVEL_ALL, crt=FNLEVEL_CRT, starts=FNLEVEL_STARTS,
    engine_calls=ENGINE_CALLS, project=lambda module: ROOT / 'ghidra_projects/codrecomp.gpr')

# United Offensive 1.51: the same translation with its own addresses. Twins of the
# CoD 1.5 functions come from tools/recomp/match_functions.py; main lists: every
# function below the statically linked CRT (0x526900, 0x20079dbc, 0x30046f08).
UO_MODULES = ('coduosp', 'uo_gamex86', 'uo_cgamex86', 'uo_uix86')
UO_UNITS = UO_MODULES[:3]
UO_HOOKS = ['--entry-hook=0x4d8490=codsp_ui_aspect_stretch_pic',  # the runtime functions of UI_ASPECT_HOOKS, SMC_HOOKS
            '--entry-hook=0x4d86d0=codsp_ui_aspect_gradient_pic',
            '--entry-hook=0x4d88d0=codsp_ui_aspect_rotated_pic',
            '--entry-hook=0x4d8ba0=codsp_ui_aspect_quad',
            '--entry-hook=0x4d8ef0=codsp_ui_aspect_text',
            '--entry-hook=0x408120=codsp_ui_aspect_video',
            '--entry-hook=0x4e62e0=codsp_smc_init', '--entry-hook=0x4e5c10=codsp_smc_fill']
UO_CROSSHAIR_HOOKS = ['--entry-hook=0x30010e40=codsp_ui_aspect_crosshair',
                      '--entry-hook=0x300117d0=codsp_ui_aspect_crosshair',
                      '--entry-hook=0x3002a880=codsp_ui_aspect_crosshair_bar']
UO = SimpleNamespace(
    title='United Offensive 1.51', baseline=ROOT / 'analysis/baselines/uo_sp_pc_1_51.json',
    modules={'coduosp': ('CoDUOSP.exe', 12, None, 353734), 'uo_gamex86': ('uo_gamex86.dll', 8, None, 154326),
             'uo_cgamex86': ('uo_cgamex86.dll', 4, None, 94367), 'uo_uix86': ('uo_uix86.dll', 1, None, 45119)},
    pcode2c_args={m: FAST + (['--fast-direct-calls'] if m in UO_UNITS else []) + [REP_STRING_FAST]
                  + {'coduosp': UO_HOOKS, 'uo_cgamex86': UO_CROSSHAIR_HOOKS}.get(m, []) for m in UO_MODULES},
    crt_rounding={'coduosp': '0x5319ad', 'uo_gamex86': '0x2007fe4b', 'uo_cgamex86': '0x30051930',
                  'uo_uix86': '0x4001d90e'},
    abi_exclude=ROOT / 'analysis/fnlevel_abi_exclude_uo.txt',
    functions={m: ROOT / f'analysis/fnlevel_main_{m}.txt' for m in UO_UNITS},
    all={m: ROOT / f'analysis/fnlevel_all_{m}.txt' for m in UO_MODULES},
    crt={m: ROOT / f'analysis/fnlevel_crt_{m}.txt' for m in UO_UNITS},
    starts={m: ROOT / f'analysis/fnlevel_starts_{m}.txt' for m in UO_UNITS},
    engine_calls={m: ['--direct-target=0x451300=coduosp_fnl_451300',
                      '--module-call=0x400000-0x492a000=coduosp_fnl_icall'] for m in UO_UNITS[1:]},
    project=lambda module: ROOT / f'ghidra_projects/uo/{module}.gpr')
GAMES = {'cod1': COD1, 'uo': UO}


def drop_code_from(pcode: Path, end: int) -> None:
    """Remove the instructions and functions at or above `end` (UO: disc-protection leftovers)."""
    keep, tmp = True, pcode.with_suffix('.tmp')
    with pcode.open(encoding='utf-8', newline='') as src, tmp.open('w', encoding='utf-8', newline='') as dst:
        for line in src:
            if line.startswith('F '):
                if int(line.split()[1]) < end:
                    dst.write(line)
                continue
            if line.startswith('I '):
                keep = int(line.split()[1]) < end
            if keep:
                dst.write(line)
    os.replace(tmp, pcode)


def fnlevel_patch_args(module_args: list[str], abi: bool, hle: bool, unit_calls: Path | None,
                       indirect: bool = False, thunks: bool = False, inline: int = 0,
                       abi_exclude: Path | None = None, chunks: bool = False,
                       self_calls: bool = False, targets: list[str] = ()) -> list[str]:
    """Options of `fnlevel.py patch` for one batch of a module translated with module_args.

    indirect: --indirect-unit-calls (only with unit calls); thunks: also
    --thunk-calls (only with indirect unit calls); inline: --inline-callees N
    (only with unit calls), abi_exclude: the module's units without ABI flags;
    self_calls: --self-calls (only with unit calls); targets:
    --direct-target/--module-call options (only with indirect unit and chunk calls)."""
    direct = '--fast-direct-calls' in module_args
    indirect = indirect and unit_calls is not None and direct
    return [*(['--x87-double-slots'] if '--x87-double-slots' in module_args else []),
            *([X87_VSTACK_CFG] if X87_VSTACK_CFG in module_args else []),
            *(['--abi-flags'] if abi else []),
            *([] if hle else ['--no-hle']),
            *([] if direct else ['--no-direct-calls']),
            *([REP_STRING_FAST] if REP_STRING_FAST in module_args else []),
            # the units of hooked functions call the hook at their entry (fnlevel.build_unit)
            *[a for a in module_args if a.startswith(('--entry-hook=', '--x87-rounding-control='))],
            *(['--unit-calls', f'@{unit_calls}'] if unit_calls is not None and direct else []),
            *(['--indirect-unit-calls'] if indirect else []),
            *(['--thunk-calls'] if indirect and thunks else []),
            *(['--chunk-calls'] if indirect and chunks else []),
            *(targets if indirect and chunks else []),
            *(['--self-calls'] if self_calls and unit_calls is not None and direct else []),
            *(['--inline-callees', str(inline)] if inline and unit_calls is not None and direct else []),
            *(['--abi-exclude', f'@{abi_exclude}'] if inline and abi_exclude is not None
              and unit_calls is not None and direct else [])]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--game-dir', type=Path, required=True, help='original install (private)')
    parser.add_argument('--game', choices=sorted(GAMES), default='cod1')
    parser.add_argument('--ghidra', type=Path, default=os.environ.get('GHIDRA_HOME'),
                        help='Ghidra install directory (or GHIDRA_HOME)')
    parser.add_argument('--project', type=Path,
                        help='analyzed Ghidra project processed read-only; "none" imports fresh')
    parser.add_argument('--out', type=Path, default=ROOT / 'recomp_out')
    parser.add_argument('--modules', nargs='+', choices=sorted({**MODULES, **UO.modules}))
    parser.add_argument('--skip-export', action='store_true', help='reuse existing <module>.pcode')
    parser.add_argument('--pcode2c-arg', action='append', default=[],
                        help='extra pcode2c.py option (repeatable), added after the defaults')
    parser.add_argument('--no-fnlevel-abi-flags', dest='fnlevel_abi_flags', action='store_false',
                        help='fnlevel units without --abi-flags (the default gives them --abi-flags, '
                             'except analysis/fnlevel_abi_exclude.txt)')
    parser.add_argument('--fnlevel-abi-flags', dest='fnlevel_abi_flags', action='store_true', default=True,
                        help=argparse.SUPPRESS)  # the default since 2026-12-21; kept for old command lines
    parser.add_argument('--fnlevel-all', action='store_true',
                        help='EXPERIMENT: patch the swept lists analysis/fnlevel_all_<module>.txt '
                             '(tools/recomp/fnlevel_sweep.py, uix86 included) instead of the hot lists; '
                             'functions of fnlevel_all_<module>_noabi.txt get no --abi-flags')
    parser.add_argument('--fnlevel-all-modules', default='',
                        help='bisecting: comma list of modules that use the swept lists (others keep the hot lists)')
    parser.add_argument('--fnlevel-list', action='append', default=[], metavar='MODULE=FILE',
                        help='bisecting: use this comma-separated function list for MODULE (no-ABI exclusions still apply)')
    parser.add_argument('--fnlevel-crt', nargs='*', default=[], choices=sorted({**FNLEVEL_CRT, **UO.crt}), metavar='MODULE',
                        help='also the hot C runtime functions of analysis/fnlevel_crt_<module>.txt as units, in the '
                             'given modules or, without a list, in all that have one (the default)')
    parser.add_argument('--no-fnlevel-crt', dest='fnlevel_crt', action='store_const', const=None,
                        help='the C runtime of every module stays chunk code')
    # Default since 2026-12-25 with --fnlevel-starts and --fnlevel-crt. TECNO, Stalingrad: CPU -3 % (A/B/A/B),
    # dispatcher and chunk code 24 % -> 2 % of the game thread; continue, die, level changes checked.
    parser.add_argument('--crt-rounding', action=argparse.BooleanOptionalAction, default=True,
                        help='floor, ceil and modf of the four modules round down/up/toward zero as in the original '
                             'instead of to nearest (pcode2c --x87-rounding-control; the default)')
    parser.add_argument('--no-hle', dest='hle', action='store_false',
                        help='fnlevel units without the hand-written C of tools/recomp/hle/<module>.py '
                             '(the default applies it to the units it covers)')
    # Default since 2026-12-22 (A/B/A/B: training 17.09 -> 16.74 ms; Stalingrad -16.5 %).
    parser.add_argument('--fnlevel-unit-calls', dest='fnlevel_unit_calls', action='store_true', default=True,
                        help=argparse.SUPPRESS)
    parser.add_argument('--no-fnlevel-unit-calls', dest='fnlevel_unit_calls', action='store_false',
                        help='CALLs between fnlevel units go through the wrapper/dispatcher (pre-0.2.8)')
    # Default since 2026-12-23 (exact: fnlevel_diff with real callees, 0 mismatches).
    parser.add_argument('--fnlevel-indirect-calls', dest='fnlevel_indirect_calls', action='store_true',
                        default=True, help=argparse.SUPPRESS)
    parser.add_argument('--no-fnlevel-indirect-calls', dest='fnlevel_indirect_calls', action='store_false',
                        help='CALLIND/BRANCHIND/tail jumps of units leave through the dispatcher (the default '
                             'reaches other units through a per-module unit table: fnlevel.py --indirect-unit-calls)')
    # Default since 2026-12-23 (exact: runtime guest_thunk_call shares guest_run's
    # thunk code; fnlevel_diff with harness thunks, 0 mismatches).
    parser.add_argument('--no-fnlevel-thunk-calls', dest='fnlevel_thunk_calls', action='store_false',
                        help='CALLIND/BRANCHIND of units to host thunks (imports: OpenGL, CRT, kernel32) leave '
                             'through the dispatcher (the default runs the thunk in place: fnlevel.py --thunk-calls)')
    # Default since 2026-12-25 (exact: runtime guest_chunk_call is guest_run's page
    # shortcut, nested like fnl_call; fnlevel_diff, 0 mismatches). Profile of the
    # TECNO, Stalingrad: ~10 % of the game thread was dispatcher round trips and
    # chunk wrappers after units left at calls into other modules (game/cgame
    # imports and exports) and library code reached through pointers.
    parser.add_argument('--no-fnlevel-chunk-calls', dest='fnlevel_chunk_calls', action='store_false',
                        help='CALLIND/BRANCHIND/jumps of units to a PC that starts no unit of their module (other '
                             'modules, library code) leave through the dispatcher (the default runs that chunk '
                             'nested: fnlevel.py --chunk-calls)')
    parser.add_argument('--fnlevel-self-calls', action=argparse.BooleanOptionalAction, default=True,
                        help='a CALL of a unit to one of its own entries (recursion) calls the unit again, so the '
                             'RET returns to its C caller (fnlevel.py --self-calls); without it every such RET '
                             'unwinds the whole call chain into the dispatcher (default)')
    parser.add_argument('--fnlevel-starts', action=argparse.BooleanOptionalAction, default=True,
                        help='also the functions of analysis/fnlevel_starts_<module>.txt as units (undeclared function '
                             'starts reached through pointers, the DLL syscall path among them), and the units of '
                             'the game DLLs call those of the engine directly (default)')
    parser.add_argument('--fnlevel-inline-callees', type=int, default=FNLEVEL_INLINE_CALLEES, metavar='N',
                        help='CALLs between fnlevel units to a callee of at most N instructions run a p-code copy '
                             f'of it in the caller (fnlevel.py --inline-callees; default {FNLEVEL_INLINE_CALLEES})')
    parser.add_argument('--no-fnlevel-inline-callees', dest='fnlevel_inline_callees', action='store_const', const=0,
                        help='no callee copies: every CALL between units is a C call (fnlevel.py without --inline-callees)')
    parser.add_argument('--no-x87-vstack-cfg', dest='x87_vstack_cfg', action='store_false',
                        help='virtual x87 stack only inside straight-line runs (no pcode2c/fnlevel --x87-vstack-cfg)')
    parser.add_argument('--no-x87-status-liveness', dest='x87_status_liveness', action='store_false',
                        help='keep every x87 C0..C3 status write (no pcode2c --x87-status-liveness)')
    parser.add_argument('--no-rep-string-fast', dest='rep_string_fast', action='store_false',
                        help='translate REP MOVS/STOS element by element (the default uses '
                             'pcode2c --rep-string-fast in all four modules)')
    parser.add_argument('--no-cgamex86-direct-calls', dest='cgamex86_direct_calls', action='store_false',
                        help='bisecting: cgamex86 without pcode2c --fast-direct-calls (before 2026-12-24); '
                             'its fnlevel units then leave through the dispatcher at every CALL')
    parser.add_argument('--no-default-args', action='store_true',
                        help='translate without DEFAULT_PCODE2C_ARGS (the 0.2.4 plain translation)')
    args = parser.parse_args(argv)
    game = GAMES[args.game]
    baselines = json.loads(game.baseline.read_text(encoding='utf-8'))['binaries']
    args.out.mkdir(parents=True, exist_ok=True)
    report = {}
    for module in args.modules or game.modules:
        if module not in game.modules:
            parser.error(f'{module} is not a module of --game {args.game}')
        pe_name, parts, entries, expected_insns = game.modules[module]
        module_args = ([] if args.no_default_args else game.pcode2c_args[module]) + args.pcode2c_arg
        if not args.rep_string_fast:
            module_args = [a for a in module_args if a != REP_STRING_FAST]
        if module == 'cgamex86' and not args.cgamex86_direct_calls:
            module_args = [a for a in module_args if a != '--fast-direct-calls']
        if not args.x87_vstack_cfg:
            module_args = [a for a in module_args if a != X87_VSTACK_CFG]
        if not args.x87_status_liveness:
            module_args = [a for a in module_args if a != X87_STATUS_LIVENESS]
        if args.crt_rounding:
            module_args = [*module_args, f'--x87-rounding-control={game.crt_rounding[module]}']
        binary = find_binary(args.game_dir, pe_name)
        if sha256(binary) != baselines[pe_name]['sha256']:
            raise SystemExit(f'{pe_name}: SHA-256 does not match the supported {game.title} baseline')
        pcode = args.out / f'{module}.pcode'
        if not args.skip_export:
            if not args.ghidra:
                parser.error('--ghidra or GHIDRA_HOME is required unless --skip-export')
            print(f'[{module}] exporting p-code with Ghidra...', flush=True)
            project = None if str(args.project).lower() == 'none' else args.project or game.project(module)
            if project is not None and not project.is_file():
                parser.error(f'Ghidra project not found: {project} (pass --project none to import fresh)')
            export = export_arguments(entries)
            for address in baselines[pe_name].get('code_entries', []):
                export += ['--code-entry', address]
            export_pcode(args.ghidra, project, binary, pcode, export)
            if 'code_end' in baselines[pe_name]:
                drop_code_from(pcode, int(baselines[pe_name]['code_end'], 16))
        insns = instruction_count(pcode)
        pcode_sha = sha256(pcode)
        print(f'[{module}] {insns} instructions (last build {expected_insns}), p-code {pcode_sha[:16]}', flush=True)
        if module == 'codsp' and pcode_sha != pinned_codsp_pcode_sha():
            print('[codsp] WARNING: p-code differs from HOT_CODSP_PCODE_SHA256 pinned in pcode2c.py', flush=True)
        # pcode2c derives the C identifier from the PE file name, so pass the original binary.
        subprocess.run([sys.executable, str(ROOT / 'tools/recomp/pcode2c.py'), str(pcode), str(binary),
                        '-o', str(args.out / f'{module}_recomp.c'), '--parts', str(parts),
                        *module_args], check=True)
        units, hle_units = [], []
        use_all = args.fnlevel_all or module in args.fnlevel_all_modules.split(',')
        lists = dict(game.all if use_all else game.functions)
        for item in args.fnlevel_list:
            name, _, path = item.partition('=')
            if name == module:
                lists[module], use_all = Path(path), True
        if not args.no_default_args and module in lists:
            units, excluded = fnlevel_batches(module, lists[module], args.fnlevel_abi_flags, use_all,
                                              crt_lists(args.fnlevel_crt, game.crt).get(module),
                                              game.starts.get(module) if args.fnlevel_starts else None,
                                              game.abi_exclude)
            # @file: thousands of addresses do not fit a Windows command line
            with tempfile.TemporaryDirectory() as tmp:
                every = None
                noabi = Path(tmp) / 'noabi.txt'
                noabi.write_text(','.join(u for u in units if u in excluded), encoding='utf-8')
                if args.fnlevel_unit_calls:  # every batch must know all units of the module
                    every = Path(tmp) / 'units.txt'
                    every.write_text(','.join(units), encoding='utf-8')
                for batch, abi in (([u for u in units if u in excluded], False), ([u for u in units if u not in excluded], True)):
                    if not batch:
                        continue
                    listing = Path(tmp) / 'functions.txt'
                    listing.write_text(','.join(batch), encoding='utf-8')
                    subprocess.run([sys.executable, str(ROOT / 'tools/recomp/fnlevel.py'), 'patch', '--pcode', str(pcode),
                                    '--pe', str(binary), '--functions', f'@{listing}', '--c-dir', str(args.out),
                                    *fnlevel_patch_args(module_args, abi, args.hle, every,
                                                        args.fnlevel_indirect_calls, args.fnlevel_thunk_calls,
                                                        args.fnlevel_inline_callees, noabi,
                                                        args.fnlevel_chunk_calls, args.fnlevel_self_calls,
                                                        game.engine_calls.get(module, []) if args.fnlevel_starts
                                                        else [])],
                                   check=True, stdout=subprocess.DEVNULL)
            hle_units = sorted(f'{lo:x}' for lo in hle_registry(module) if f'{lo:x}' in units) if args.hle else []
            print(f'[{module}] fnlevel units: {len(units)} ({len(units) - len(excluded & set(units))} with ABI flags, '
                  f'{len(hle_units)} with HLE)', flush=True)
        report[module] = {'instructions': insns, 'expected_instructions': expected_insns,
                          'pcode_sha256': pcode_sha, 'pcode2c_args': module_args, 'fnlevel_units': units,
                          'hle_units': hle_units, 'fnlevel_unit_calls': bool(units) and args.fnlevel_unit_calls,
                          'fnlevel_indirect_calls': bool(units) and args.fnlevel_unit_calls
                          and args.fnlevel_indirect_calls and '--fast-direct-calls' in module_args,
                          'fnlevel_thunk_calls': bool(units) and args.fnlevel_unit_calls
                          and args.fnlevel_indirect_calls and args.fnlevel_thunk_calls
                          and '--fast-direct-calls' in module_args,
                          'fnlevel_chunk_calls': bool(units) and args.fnlevel_unit_calls
                          and args.fnlevel_indirect_calls and args.fnlevel_chunk_calls
                          and '--fast-direct-calls' in module_args,
                          'fnlevel_self_calls': bool(units) and args.fnlevel_unit_calls and args.fnlevel_self_calls
                          and '--fast-direct-calls' in module_args,
                          'fnlevel_starts': bool(units) and args.fnlevel_starts and module in game.starts,
                          'fnlevel_inline_callees': args.fnlevel_inline_callees if units and args.fnlevel_unit_calls
                          and '--fast-direct-calls' in module_args else 0}
    generated = sorted(args.out.glob('*_recomp*.c'))
    (args.out / 'SHA256SUMS').write_text(''.join(f'{sha256(p)} *{p.name}\n' for p in generated), encoding='utf-8')
    (args.out / ('regenerate-report.json' if game is COD1 else f'regenerate-report-{args.game}.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    mismatched = [m for m, r in report.items() if r['instructions'] != r['expected_instructions']]
    if mismatched:
        print('Instruction count differs from the last build for: ' + ', '.join(mismatched))
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
