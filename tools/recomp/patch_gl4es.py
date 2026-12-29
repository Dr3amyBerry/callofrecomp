#!/usr/bin/env python3
"""Apply the reviewed patches to the pinned offline GL4ES checkout.

1. Normalization patch (always): only the exact upstream array.c or its exact
   patched form is accepted. Revert using git apply --reverse with PATCH_FILE.
2. Per-draw CPU fast paths (patches/gl4es/*.patch, on by default): each one is
   pixel-identical by construction and touches the file(s) listed for it
   (patches on the same file change disjoint regions). --fastpath selects
   them: 'all', 'none' or a comma list of names; unselected ones are reverted,
   so switching back and forth works on the same checkout. Any file that is
   neither upstream nor exactly patched makes the run fail before writing.
"""
import argparse
from pathlib import Path
import subprocess

PINNED_REVISION = 'ec16bedd8819c475326f4f1a3063772c6d986e06'
PATCH_FILE = Path(__file__).resolve().parent / 'patches/gl4es-array-normalization.patch'
TARGET = 'src/gl/array.c'
FASTPATH_DIR = Path(__file__).resolve().parent / 'patches/gl4es'
# name -> the file(s) it changes (patch files are LF; CRLF checkouts are matched).
FASTPATH_PATCHES = {
    'loader-plain-static-once': 'src/gl/loader.h',
    'uniform-inline-cache-compare': 'src/gl/uniform.c',
    'fpe-uniform-guard-and-program-memo': 'src/gl/fpe.c',
    # Not a per-draw path: persists compiled FPE programs (atomic write, host
    # flush entry point) and exports counters for the hitch log.
    'psa-persist-and-counters': 'src/gl/fpe_cache.c',
    # Instrumentation only: counts the client-array bytes the GLES driver copies
    # per draw, compiled in only with CODRECOMP_MEMCPY_STATS (--memcpy-stats);
    # without it drawing.c builds to the same object as upstream (#line kept).
    'client-array-copy-stats': 'src/gl/drawing.c',
    # realize_glenv: unchanged builtin uniform uploads return inline (uniform_t
    # memoized per program instead of the hash lookup) and the per-texture-unit
    # loops stop after the program's last real location. Needs the program_t
    # field and its reset in clear_program(), hence three files.
    'fpe-uniform-slot-table': ('src/gl/program.h', 'src/gl/program.c', 'src/gl/fpe.c'),
    # Draws from the game's static model cache (declared by runtime/smc_vbo.c, kept
    # exact by the entry hook on its only writer) read a VBO mirror of it instead
    # of making the driver copy the client vertices again. Without the runtime
    # half nothing is declared and every draw takes the original path.
    'static-cache-vbo': ('src/gl/buffers.c', 'src/gl/buffers.h', 'src/gl/fpe.c'),
    # Programs built on the loading screen, and generic lit programs (any mix of
    # light kinds) that stand in for one not built yet. Also fixes the inverted
    # test that kept every spotlight cosine at 0. Last: appended to fpe.c after
    # every other change.
    'warm-programs': ('src/gl/fpe.c', 'src/gl/fpe.h', 'src/gl/fpe_cache.c', 'src/gl/fpe_cache.h',
                      'src/gl/fpe_shader.c'),
}


def fastpath_files(name):
    files = FASTPATH_PATCHES[name]
    return (files,) if isinstance(files, str) else tuple(files)


def git(root, *args, check=True, input=None):
    result = subprocess.run(['git', '-C', str(root), *args], capture_output=True, input=input)
    if check and result.returncode:
        raise RuntimeError(f'git {args[0]} failed: {result.stderr.decode(errors="replace").strip()}')
    return result


def check_revision(root):
    revision = git(root, 'rev-parse', 'HEAD').stdout.decode().strip()
    if revision != PINNED_REVISION:
        raise RuntimeError(f'GL4ES HEAD must be {PINNED_REVISION}; found {revision}')


def optimized_source(source):
    for kind in ('us', 'ui'):
        anchor = f'    getminmax_indices_{kind}(indices, max, min, count);\n'.encode()
        if source.count(anchor) != 1:
            raise RuntimeError(f'Unexpected GL4ES normalization source ({kind})')
        source = source.replace(anchor, anchor + b'    if (count > 0 && *min == 0) return;\n')
    return source


def apply_patch(root):
    root = Path(root).resolve()
    check_revision(root)
    original = git(root, 'show', f'HEAD:{TARGET}').stdout.replace(b'\r\n', b'\n')
    expected = optimized_source(original)
    raw = (root / TARGET).read_bytes()
    current = raw.replace(b'\r\n', b'\n')
    # Git for Windows may check out the upstream source and our patch as CRLF.
    # Match the target's line endings without changing its unrelated bytes.
    patch = PATCH_FILE.read_bytes().replace(b'\r\n', b'\n')
    if b'\r\n' in raw:
        patch = patch.replace(b'\n', b'\r\n')
    if current == expected:
        git(root, 'apply', '--reverse', '--check', '-', input=patch)
        return 'already applied'
    if current != original:
        raise RuntimeError('GL4ES array.c has unexpected changes; refusing to patch')
    git(root, 'apply', '--check', '-', input=patch)
    git(root, 'apply', '-', input=patch)
    actual = (root / TARGET).read_bytes().replace(b'\r\n', b'\n')
    if actual != expected:
        raise RuntimeError('GL4ES patch postcondition failed')
    git(root, 'apply', '--reverse', '--check', '-', input=patch)
    return 'applied'


def fastpath_names(spec):
    if spec == 'all':
        return list(FASTPATH_PATCHES)
    if spec == 'none':
        return []
    names = [name.strip() for name in spec.split(',') if name.strip()]
    unknown = [name for name in names if name not in FASTPATH_PATCHES]
    if unknown:
        raise RuntimeError(f'unknown GL4ES fast path(s): {", ".join(unknown)}; '
                           f'known: {", ".join(FASTPATH_PATCHES)}')
    return names


def fastpath_bytes(root, name):
    patch = (FASTPATH_DIR / f'{name}.patch').read_bytes().replace(b'\r\n', b'\n')
    crlf = {b'\r\n' in (Path(root) / path).read_bytes() for path in fastpath_files(name)}
    if len(crlf) != 1:
        raise RuntimeError(f'GL4ES fast path {name}: mixed line endings in '
                           f'{", ".join(fastpath_files(name))}')
    if crlf.pop():
        patch = patch.replace(b'\n', b'\r\n')
    return patch


def fastpath_state(root, name):
    """'applied' or 'clean'; anything else is a foreign edit and fails closed."""
    patch = fastpath_bytes(root, name)
    if not git(root, 'apply', '--reverse', '--check', '-', check=False, input=patch).returncode:
        return 'applied'
    if not git(root, 'apply', '--check', '-', check=False, input=patch).returncode:
        return 'clean'
    raise RuntimeError(f'GL4ES {", ".join(fastpath_files(name))} is neither upstream nor patched '
                       f'by {name}; refusing to touch it')


def set_fastpaths(root, wanted):
    root = Path(root).resolve()
    check_revision(root)
    wanted = set(wanted)
    states = {name: fastpath_state(root, name) for name in FASTPATH_PATCHES}  # all checks first
    actions = {}
    for name, state in states.items():
        patch = fastpath_bytes(root, name)
        if name in wanted and state == 'clean':
            git(root, 'apply', '-', input=patch)
            actions[name] = 'applied'
        elif name not in wanted and state == 'applied':
            git(root, 'apply', '--reverse', '-', input=patch)
            actions[name] = 'reverted'
        else:
            actions[name] = 'already applied' if state == 'applied' else 'off'
        if fastpath_state(root, name) != ('applied' if name in wanted else 'clean'):
            raise RuntimeError(f'GL4ES fast path {name}: postcondition failed')
    return actions


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('checkout', type=Path)
    parser.add_argument('--fastpath', default='all',
                        help="per-draw CPU patches: 'all' (default), 'none' or a comma list of: "
                             + ', '.join(FASTPATH_PATCHES))
    args = parser.parse_args()
    try:
        print(f'GL4ES normalization patch: {apply_patch(args.checkout)}')
        for name, action in set_fastpaths(args.checkout, fastpath_names(args.fastpath)).items():
            print(f'GL4ES fast path {name}: {action}')
    except (RuntimeError, OSError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
