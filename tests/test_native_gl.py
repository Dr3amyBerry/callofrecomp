"""Native GLES3 draw path (opt-in): host tests.

* the state -> GLSL mapping and the reasons a draw stays on GL4ES
  (tests/native_gl_shader_smoke.c);
* the streaming ring with a simulated GPU (tests/native_gl_ring_smoke.c);
* text mirror against GL4ES' own fixed-function shader generator for random
  states (tests/native_gl_mirror_check.c; needs build-android-deps/gl4es);
* the generated thunk hooks (sync placement, slot table, default build
  compiles them away);
* the GL4ES bridge patch: applies to the pinned upstream file, keeps the
  struct identical to runtime/native_gl_bridge.h, apply/revert round trip
  through build_android.py's helper.

The ANGLE pixel comparison (tests/native_gl_angle_check.c) needs a host GL4ES
build and ANGLE DLLs; it runs only when NATIVE_GL_ANGLE_DIR and
NATIVE_GL_GL4ES_LIB are set (see docs/guides/NATIVE_GLES3_RENDERER.md).
"""
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / 'tools/recomp/runtime'
GL4ES = ROOT / 'build-android-deps/gl4es'
PATCH = ROOT / 'tools/recomp/patches/gl4es-native-bridge.patch'
PINNED = 'ec16bedd8819c475326f4f1a3063772c6d986e06'


def host_compiler():
    return (os.environ.get('RECOMP_TEST_CC') or shutil.which('cc')
            or shutil.which('clang') or shutil.which('gcc'))


def build_and_run(test, sources, args=(), defines=(), includes=(), std='c11'):
    cc = host_compiler()
    if not cc:
        test.skipTest('no host C compiler')
    with tempfile.TemporaryDirectory() as d:
        exe = Path(d) / ('t.exe' if os.name == 'nt' else 't')
        cmd = [cc, f'-std={std}', '-O1', '-w', f'-I{RUNTIME}', *[f'-I{i}' for i in includes],
               *[f'-D{x}' for x in defines], *map(str, sources), '-o', str(exe), '-lm']
        built = subprocess.run(cmd, capture_output=True, text=True)
        test.assertEqual(built.returncode, 0, built.stderr[-3000:])
        run = subprocess.run([str(exe), *map(str, args)], capture_output=True, text=True, timeout=600)
        return run


class NativeGlHostTests(unittest.TestCase):
    def test_shader_mapping_smoke(self):
        run = build_and_run(self, [ROOT / 'tests/native_gl_shader_smoke.c', RUNTIME / 'native_gl_shader.c'])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('failures=0', run.stdout)

    def test_ring_never_overwrites_inflight_frames(self):
        run = build_and_run(self, [ROOT / 'tests/native_gl_ring_smoke.c'])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('failures=0', run.stdout)

    def test_native_runtime_compiles_on_host(self):
        cc = host_compiler()
        if not cc:
            self.skipTest('no host C compiler')
        with tempfile.TemporaryDirectory() as d:
            for src in ('native_gl.c', 'native_gl_shader.c'):
                r = subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-DNGL_HOST_TEST',
                                    f'-I{RUNTIME}', '-c', str(RUNTIME / src), '-o', str(Path(d) / 'x.o')],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_shaders_mirror_gl4es_generator(self):
        src = GL4ES / 'src/gl'
        if not (src / 'fpe_shader.c').exists():
            self.skipTest('GL4ES checkout absent')
        run = build_and_run(
            self, [ROOT / 'tests/native_gl_mirror_check.c', RUNTIME / 'native_gl_shader.c',
                   src / 'fpe_shader.c', src / 'string_utils.c'],
            args=('6000',), includes=(GL4ES / 'include', GL4ES / 'src', src), std='gnu11')
        self.assertEqual(run.returncode, 0, run.stdout[-4000:] + run.stderr[-2000:])
        compared = int(re.search(r'compared=(\d+)', run.stdout).group(1))
        self.assertGreater(compared, 5500)
        self.assertIn('failures=0', run.stdout)


def load_generator_test():
    spec = importlib.util.spec_from_file_location('test_gl_generator', ROOT / 'tests/test_gl_generator.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NativeGlGeneratorHooks(unittest.TestCase):
    def generate(self):
        gen = load_generator_test()
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        root = Path(d)
        (root / 'gl.xml').write_text(gen.xml_source())
        (root / 'names.txt').write_text('\n'.join(gen.COMMANDS))
        subprocess.run([sys.executable, str(ROOT / 'tools/recomp/gen_gl.py'), str(root / 'gl.xml'),
                        str(root / 'names.txt'), '-o', str(root / 'out.c')], check=True, capture_output=True)
        return (root / 'out.c').read_text()

    @staticmethod
    def body(s, name):
        b = s[s.index(f'static uint32_t t_{name}('):]
        return b[:b.index('\n}')]

    def test_sync_before_gl4es_calls_that_may_rebind(self):
        s = self.generate()
        self.assertIn('#include "native_gl.h"', s)
        tex = self.body(s, 'glTexImage2D')
        self.assertLess(tex.index('NGL_SYNC();'), tex.index('p_glTexImage2D('))
        self.assertIn('NGL_SYNC();', self.body(s, 'glBufferDataARB'))
        # wrapped draws sync themselves; pure state setters never need it
        for name in ('glDrawElements', 'glEnable', 'glBlendFunc', 'glTexEnvi', 'glLoadMatrixf',
                     'glVertexPointer', 'glAlphaFunc'):
            self.assertNotIn('NGL_SYNC', self.body(s, name), name)

    def test_slot_table_only_in_native_builds(self):
        s = self.generate()
        load = s[s.index('void gl_load('):]
        self.assertIn('#ifdef CODRECOMP_NATIVE_GL', load)
        self.assertIn('{"glDrawElements", (void **)&p_glDrawElements},', load)
        self.assertLess(load.index('p_glDrawElements = (pfn_glDrawElements)getproc'),
                        load.index('native_gl_install(slots'))

    def test_committed_thunks_match_generator_and_default_build_has_no_hooks(self):
        s = (RUNTIME / 'gl_thunks.c').read_text()
        self.assertEqual(s.count('NGL_SYNC();') + 69, s.count('static uint32_t t_gl'))  # 69 no-sync thunks
        cc = host_compiler()
        if not cc:
            self.skipTest('no host C compiler')
        pre = subprocess.run([cc, '-E', f'-I{ROOT / "tools/recomp"}', f'-I{RUNTIME}', str(RUNTIME / 'gl_thunks.c')],
                             capture_output=True, text=True)
        self.assertEqual(pre.returncode, 0, pre.stderr[-2000:])
        self.assertNotIn('native_gl_sync', pre.stdout)
        self.assertNotIn('native_gl_install', pre.stdout)


def bridge_struct(text):
    m = re.search(r'typedef struct \{\s*int version, struct_size;(.*?)\} gl4es_cr_native_state;', text, re.S)
    body = re.sub(r'//[^\n]*', '', m.group(1))
    return re.sub(r'\s+', ' ', body).strip()


class NativeGlBridgePatch(unittest.TestCase):
    def test_struct_identical_on_both_sides(self):
        header = (RUNTIME / 'native_gl_bridge.h').read_text()
        patch = PATCH.read_text()
        added = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+') and not line.startswith('+++'))
        self.assertEqual(bridge_struct(header), bridge_struct(added))
        self.assertIn('#define GL4ES_CR_BRIDGE_VERSION 2', header)
        self.assertIn('#define GL4ES_CR_BRIDGE_VERSION 2', added)
        # the patch only appends: no line of upstream is removed
        self.assertFalse([l for l in patch.splitlines() if l.startswith('-') and not l.startswith('---')])

    def test_patch_applies_to_pinned_upstream_and_round_trips(self):
        if not (GL4ES / '.git').exists():
            self.skipTest('GL4ES checkout absent')
        upstream = subprocess.run(['git', '-C', str(GL4ES), 'show', f'{PINNED}:src/gl/texture_params.c'],
                                  capture_output=True, check=True).stdout
        spec = importlib.util.spec_from_file_location('build_android', ROOT / 'tools/recomp/build_android.py')
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        for eol in (b'\n', b'\r\n'):
            with tempfile.TemporaryDirectory() as d:
                repo = Path(d)
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'core.autocrlf', 'false'], check=True)
                target = repo / 'src/gl/texture_params.c'
                target.parent.mkdir(parents=True)
                original = upstream.replace(b'\r\n', b'\n').replace(b'\n', eol)
                target.write_bytes(original)
                self.assertEqual(build.set_native_gl_bridge(repo, False), 'off')
                self.assertEqual(build.set_native_gl_bridge(repo, True), 'applied')
                self.assertIn(b'gl4es_cr_native_prepare', target.read_bytes())
                self.assertEqual(build.set_native_gl_bridge(repo, True), 'already applied')
                self.assertEqual(build.set_native_gl_bridge(repo, False), 'reverted')
                self.assertEqual(target.read_bytes(), original)
                target.write_bytes(original + b'// foreign edit' + eol)
                with self.assertRaises(SystemExit):
                    build.set_native_gl_bridge(repo, True)


@unittest.skipUnless(os.environ.get('NATIVE_GL_ANGLE_DIR') and os.environ.get('NATIVE_GL_GL4ES_LIB'),
                     'set NATIVE_GL_ANGLE_DIR and NATIVE_GL_GL4ES_LIB to run the ANGLE pixel check')
class NativeGlAngle(unittest.TestCase):
    def test_pixels_equal_gl4es(self):
        run = build_and_run(
            self, [ROOT / 'tests/native_gl_angle_check.c', RUNTIME / 'native_gl.c', RUNTIME / 'native_gl_shader.c',
                   os.environ['NATIVE_GL_GL4ES_LIB']],
            args=(os.environ['NATIVE_GL_ANGLE_DIR'], '20', '-', '1 verify nostats subdata'),
            defines=('NGL_HOST_TEST',), std='gnu11')
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('differing=0', run.stdout)


if __name__ == '__main__':
    unittest.main()
