"""GL4ES per-draw fast-path patches: provenance, round trip and exactness.

The patches live in tools/recomp/patches/gl4es and are applied by
tools/recomp/patch_gl4es.py (default ON in build_android.py). Tests that need
the pinned upstream sources skip when build-android-deps/gl4es is absent; the
C tests need a host compiler (RECOMP_TEST_CC, cc, clang or gcc).
"""
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tools/recomp/patch_gl4es.py'
UPSTREAM = ROOT / 'build-android-deps/gl4es'


def load_module():
    spec = importlib.util.spec_from_file_location('patch_gl4es', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def host_compiler():
    return (os.environ.get('RECOMP_TEST_CC') or shutil.which('cc')
            or shutil.which('clang') or shutil.which('gcc'))


def upstream_file(module, path):
    return subprocess.check_output(
        ['git', '-C', str(UPSTREAM), 'show', f'{module.PINNED_REVISION}:{path}']
    ).replace(b'\r\n', b'\n')


def function_text(source, signature):
    """Text of the C function whose definition starts with `signature`."""
    start = source.index(signature)
    brace = source.index('{', start)
    depth = 0
    for i in range(brace, len(source)):
        depth += {'{': 1, '}': -1}.get(source[i], 0)
        if depth == 0:
            return source[start:i + 1]
    raise AssertionError(f'unbalanced braces after {signature}')


def replace_block(source, opener, body):
    """Replace the braced block opened by `opener` (which ends with '{')."""
    start = source.index(opener)
    depth = 0
    for i in range(start + len(opener) - 1, len(source)):
        depth += {'{': 1, '}': -1}.get(source[i], 0)
        if depth == 0:
            return source[:start] + opener + body + '}' + source[i + 1:]
    raise AssertionError(f'unbalanced braces after {opener}')


@unittest.skipUnless(UPSTREAM.is_dir(), 'pinned GL4ES checkout unavailable')
class FastPathPatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_module()
        cls.originals = {path: upstream_file(cls.module, path)
                         for path in cls.module.FASTPATH_PATCHES.values()}

    def fixture(self, root, crlf=False):
        subprocess.run(['git', 'init', '-q', str(root)], check=True)
        subprocess.run(['git', '-C', str(root), 'config', 'core.autocrlf', 'false'], check=True)
        for path, data in self.originals.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data.replace(b'\n', b'\r\n') if crlf else data)
        subprocess.run(['git', '-C', str(root), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(root), '-c', 'user.name=Fixture',
                        '-c', 'user.email=fixture@example.invalid',
                        'commit', '-qm', 'Pinned GL4ES fast-path fixture'], check=True)
        return subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                                       text=True).strip()

    def snapshot(self, root):
        return {path: (root / path).read_bytes() for path in self.originals}

    def test_round_trip_select_and_idempotence(self):
        for crlf in (False, True):
            with self.subTest(crlf=crlf), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                revision = self.fixture(root, crlf)
                original = self.snapshot(root)
                names = list(self.module.FASTPATH_PATCHES)
                with patch.object(self.module, 'PINNED_REVISION', revision):
                    self.assertEqual(set(self.module.set_fastpaths(root, names).values()), {'applied'})
                    self.assertEqual(set(self.module.set_fastpaths(root, names).values()),
                                     {'already applied'})
                    patched = self.snapshot(root)
                    for path in original:
                        self.assertNotEqual(patched[path], original[path])
                        if crlf:
                            self.assertNotIn(b'\n', patched[path].replace(b'\r\n', b''))
                    actions = self.module.set_fastpaths(root, [names[1]])
                    self.assertEqual(actions[names[1]], 'already applied')
                    self.assertEqual({actions[n] for n in names if n != names[1]}, {'reverted'})
                    self.assertEqual(set(self.module.set_fastpaths(root, []).values()) - {'off'},
                                     {'reverted'})
                self.assertEqual(self.snapshot(root), original)

    def test_foreign_edit_and_wrong_revision_fail_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            revision = self.fixture(root)
            with self.assertRaises(RuntimeError):
                self.module.set_fastpaths(root, list(self.module.FASTPATH_PATCHES))
            with patch.object(self.module, 'PINNED_REVISION', revision):
                fpe = root / 'src/gl/fpe.c'
                fpe.write_bytes(fpe.read_bytes().replace(b'void free_scratch', b'void  free_scratch'))
                before = self.snapshot(root)
                with self.assertRaises(RuntimeError):
                    self.module.set_fastpaths(root, list(self.module.FASTPATH_PATCHES))
                self.assertEqual(self.snapshot(root), before)
            with self.assertRaises(RuntimeError):
                self.module.fastpath_names('all,bogus')
            self.assertEqual(self.module.fastpath_names('none'), [])

    def patched_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            revision = self.fixture(root)
            with patch.object(self.module, 'PINNED_REVISION', revision):
                self.module.set_fastpaths(root, list(self.module.FASTPATH_PATCHES))
            return {path: (root / path).read_text() for path in self.originals}

    def test_loader_once_flags_are_not_thread_local(self):
        loader = self.patched_sources()['src/gl/loader.h']
        self.assertEqual(loader.count('static bool first = true;'), 4)
        self.assertNotIn('static THREAD_LOCAL bool first', loader)
        # The cached pointers themselves were always plain statics.
        self.assertIn('#define DEFINE_RAW(lib, name) static name##_PTR lib##_##name = NULL', loader)

    def test_copy_stats_compiles_away_without_its_define(self):
        # Instrumentation only: without CODRECOMP_MEMCPY_STATS the preprocessed
        # drawing.c must be upstream's, line numbers included (WARN_NULL uses
        # __LINE__), so the normal libGL.so does not change.
        patched = self.patched_sources()['src/gl/drawing.c']
        upstream = self.originals['src/gl/drawing.c'].decode()
        kept, skipping, line = [], False, 0
        for text in patched.split('\n'):
            if text.startswith('#ifdef CODRECOMP_MEMCPY_STATS'):
                skipping = True
                continue
            if skipping:
                skipping = text != '#endif'
                continue
            m = re.fullmatch(r'#line (\d+)', text)
            if m:
                self.assertEqual(int(m[1]), len(kept) + 1)
                continue
            kept.append(text)
        self.assertEqual('\n'.join(kept), upstream)
        self.assertEqual(patched.count('cr_copy_stats_draw('), 2)

    def test_inline_uniform_guard_matches_go_uniform_prologue(self):
        # fpe_GoUniform*(loc == -1) does noerrorShim() inline; upstream GoUniform*
        # does exactly that and nothing else before returning.
        upstream = self.originals['src/gl/uniform.c'].decode()
        for name in ('GoUniformfv', 'GoUniformiv', 'GoUniformMatrix2fv',
                     'GoUniformMatrix3fv', 'GoUniformMatrix4fv'):
            body = function_text(upstream, f'void {name}(program_t *glprogram, GLint location,')
            statements = re.sub(r'^\s*DBG\(.*\)\s*$', '', body, flags=re.M)
            first = re.search(r'\{\s*(if\(location==-1\) \{\s*noerrorShim\(\);\s*return;\s*\})',
                              statements)
            self.assertIsNotNone(first, name)
        fpe = self.patched_sources()['src/gl/fpe.c']
        self.assertEqual(fpe.count('if(location==-1) { noerrorShim(); return; }'), 5)

    def test_uniform_cache_compare_matches_memcmp(self):
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        uniform = self.patched_sources()['src/gl/uniform.c']
        helper = function_text(uniform, 'static inline int uniform_cache_same(')
        self.assertEqual(uniform.count('uniform_cache_same((char*)glprogram->cache.cache'), 5)
        self.assertNotIn('memcmp((char*)glprogram->cache.cache', uniform)
        harness = r'''
#include <stdint.h>
#include <stdio.h>
#include <string.h>
''' + helper + r'''
static uint32_t rng = 7;
static uint32_t next(void) { rng = rng * 1664525u + 1013904223u; return rng; }
int main(void) {
    unsigned char a[4 + 16 * 4 * 4 + 4], b[sizeof a];
    long same = 0;
    for (int trial = 0; trial < 400000; ++trial) {
        int words = (int)(next() % 65);          /* 0..64 floats: up to one mat4 x4 */
        int rsize = words * 4;
        int ao = (int)(next() % 4), bo = (int)(next() % 4); /* unaligned cache/value */
        for (size_t i = 0; i < sizeof a; ++i) a[i] = b[i] = (unsigned char)next();
        memcpy(b + bo, a + ao, (size_t)rsize);
        if (rsize && trial % 3) {                /* one differing byte, incl. -0.0/NaN bits */
            int at = (int)(next() % rsize);
            b[bo + at] ^= (unsigned char)(1u << (next() % 8));
        }
        int expect = memcmp(a + ao, b + bo, (size_t)rsize) == 0;
        if (uniform_cache_same(a + ao, b + bo, rsize) != expect) return 1;
        same += expect;
    }
    printf("400000 cases (%ld equal): identical to memcmp()==0\n", same);
    return 0;
}
'''
        self.run_c(compiler, harness, [])

    def test_fpe_program_memo_is_observably_identical(self):
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        upstream = self.originals['src/gl/fpe.c'].decode()
        patched = self.patched_sources()['src/gl/fpe.c']
        relevant = function_text(upstream, 'void APIENTRY_GL4ES fpe_ReleventState(')
        stub = ' builds++; glstate->fpe->glprogram = (program_t*)&dummy_program; '

        def program(source, prefix):
            text = function_text(source, 'void APIENTRY_GL4ES fpe_program(int ispoint)')
            text = replace_block(text, 'if(glstate->fpe->glprogram==NULL) {', stub)
            self.assertNotIn('gl4es_', text)
            return text.replace('fpe_program(int ispoint)', f'{prefix}_fpe_program(int ispoint)')

        memo_decls = re.search(r'static glstate_t \*fpe_memo_glstate.*?static fpe_state_t fpe_memo_raw;',
                               patched, re.S).group(0)
        harness = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gl/fpe.h"
#define DBG(a)
struct glstate_s { fpe_state_t *fpe_state; fpe_fpe_t *fpe; void *fpe_cache; }; /* glstate_t */
static glstate_t *glstate;
static int dummy_program, builds;
typedef struct { fpe_fpe_t *e[4096]; int n; } model_cache_t;  /* fpe_GetCache semantics */
fpe_fpe_t *fpe_GetCache(fpe_cache_t *cur, fpe_state_t *state, int fixed) {
    model_cache_t *c = (model_cache_t*)cur; (void)fixed;
    for (int i = 0; i < c->n; ++i)
        if (!memcmp(&c->e[i]->state, state, sizeof *state)) return c->e[i];
    if (c->n == 4096) abort();
    fpe_fpe_t *n = calloc(1, sizeof *n);
    memcpy(&n->state, state, sizeof *state);
    return c->e[c->n++] = n;
}
static int entry_index(model_cache_t *c, fpe_fpe_t *f) {
    for (int i = 0; i < c->n; ++i) if (c->e[i] == f) return i;
    return -1;
}
''' + relevant + '\n' + program(upstream, 'base') + '\n' + memo_decls + '\n' + \
            program(patched, 'new').replace(memo_decls, '') + r'''
static uint32_t rng = 99;
static uint32_t next(void) { rng = rng * 1664525u + 1013904223u; return rng; }
int main(void) {
    enum { CTX = 2, POOL = 24 };
    static fpe_state_t pool[POOL];
    for (int p = 0; p < POOL; ++p)
        for (size_t i = 0; i < sizeof pool[p]; ++i)   /* sparse, like real FPE state */
            ((unsigned char*)&pool[p])[i] = (next() % 5) ? 0 : (unsigned char)next();
    static model_cache_t cache[2][CTX];
    static fpe_state_t raw[2][CTX];
    glstate_t gs[2][CTX];
    for (int v = 0; v < 2; ++v) for (int c = 0; c < CTX; ++c)
        gs[v][c] = (glstate_t){ &raw[v][c], NULL, &cache[v][c] };
    int calls = 0, base_builds = 0, new_builds = 0;
    for (int step = 0; step < 300000; ++step) {
        int c = (int)(next() % 100 < 97 ? 0 : 1);     /* mostly one context, some switching */
        uint32_t op = next() % 100;
        if (op < 10) {                                /* new surface state from the pool */
            fpe_state_t s = pool[next() % POOL];
            raw[0][c] = s; raw[1][c] = s;
        } else if (op < 18) {                         /* a pool state with one bit changed */
            static const size_t offsets[8] = { 0, 3, 64, 130, 200, 260, 330, sizeof(fpe_state_t) - 1 };
            fpe_state_t s = pool[next() % POOL];
            ((unsigned char*)&s)[offsets[next() % 8]] ^= (unsigned char)(1u << (next() % 8));
            raw[0][c] = s; raw[1][c] = s;
        } else if (op < 20) {                         /* gl4es invalidation (enable.c, alpha func) */
            gs[0][c].fpe = NULL; gs[1][c].fpe = NULL;
        }
        int point = (int)(next() % 8 == 0);
        builds = 0; glstate = &gs[0][c]; base_fpe_program(point); base_builds += builds;
        builds = 0; glstate = &gs[1][c]; new_fpe_program(point); new_builds += builds;
        ++calls;
        if (memcmp(&raw[0][c], &raw[1][c], sizeof raw[0][c])) return 1;
        if (!gs[0][c].fpe || !gs[1][c].fpe) return 2;
        if (memcmp(&gs[0][c].fpe->state, &gs[1][c].fpe->state, sizeof(fpe_state_t))) return 3;
        if (entry_index(&cache[0][c], gs[0][c].fpe) != entry_index(&cache[1][c], gs[1][c].fpe)) return 4;
        if (cache[0][c].n != cache[1][c].n || base_builds != new_builds) return 5;
        if (!gs[1][c].fpe->glprogram) return 6;
    }
    printf("%d fpe_program calls: same raw state, selected entry, cache and builds\n", calls);
    return 0;
}
'''
        include = [f'-I{UPSTREAM / p}' for p in ('include', 'src', 'src/gl', 'src/util', 'src/glx')]
        self.run_c(compiler, harness, ['-DNOX11', '-DNOEGL', *include])

    def run_c(self, compiler, source_text, flags):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'harness.c'
            binary = Path(tmp) / ('harness.exe' if os.name == 'nt' else 'harness')
            source.write_text(source_text)
            for opt in ('-O0', '-O2'):
                subprocess.run([compiler, '-std=gnu11', opt, *flags, str(source), '-o', str(binary)],
                               check=True)
                result = subprocess.run([str(binary)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
