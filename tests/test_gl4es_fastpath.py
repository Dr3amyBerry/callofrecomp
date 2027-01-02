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
                         for name in cls.module.FASTPATH_PATCHES
                         for path in cls.module.fastpath_files(name)}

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
        # 5 fpe_GoUniform* guards + 4 cr_GoUniform* fast paths (fpe-uniform-slot-table)
        self.assertEqual(fpe.count('if(location==-1) { noerrorShim(); return; }'), 9)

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
            # warm-programs: only replaces an entry without a program, not the memo's concern
            stand_in = re.compile(r'    if\(glstate->fpe->glprogram==NULL\) \{\s+fpe_fpe_t \*generic.*?\n    \}\r?\n', re.S)
            text, found = stand_in.subn('', text)
            self.assertEqual(found, prefix == 'new')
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

    def test_slot_table_is_cleared_with_the_uniforms(self):
        # The memo holds uniform_t pointers: clear_program() frees them, so the
        # memo must be zeroed right there, and program_t gets it zeroed at
        # creation (calloc) and on re-creation (memset).
        sources = self.patched_sources()
        program_c = sources['src/gl/program.c']
        clear = function_text(program_c, 'static void clear_program(program_t *glprogram)')
        free_at = clear.index('free(m->name); free(m);')
        reset_at = clear.index('memset(&glprogram->cr_memo, 0, sizeof(glprogram->cr_memo));')
        self.assertLess(free_at, reset_at)
        self.assertIn('(program_t*)calloc(1, sizeof(program_t))', program_c)
        self.assertIn('memset(glprogram, 0, sizeof(program_t));', program_c)
        # Every fill_program() (where uniforms and builtin locations are made)
        # comes right after a clear_program().
        kinds = [m.group(1) for m in re.finditer(r'\n\s*(clear|fill)_program\(glprogram\);', program_c)]
        self.assertEqual(kinds, ['clear', 'fill', 'clear', 'fill'])
        self.assertIn('cr_program_memo_t               cr_memo;', sources['src/gl/program.h'])
        fpe = sources['src/gl/fpe.c']
        # realize_glenv is the only user of the redirected GoUniform*/GetUniformi.
        after = fpe[fpe.index('#define GetUniformi cr_GetUniformi'):]
        self.assertEqual(after.count('void realize_glenv('), 1)
        tail = after[after.index('void realize_glenv('):]
        tail = tail[len(function_text(tail, 'void realize_glenv(')):]
        self.assertIsNone(re.search(r'\bGoUniform|\bGetUniformi\b', tail))

    def uniform_harness_parts(self):
        sources = self.patched_sources()
        uniform, fpe = sources['src/gl/uniform.c'], sources['src/gl/fpe.c']
        gl4es_h = subprocess.check_output(
            ['git', '-C', str(UPSTREAM), 'show', f'{self.module.PINNED_REVISION}:src/gl/gl4es.h'],
            text=True)
        shims = ''.join(function_text(gl4es_h, f'static inline void {n}(') + '\n'
                        for n in ('errorGL', 'errorShim', 'noerrorShim'))
        go = ''.join(function_text(uniform, sig) + '\n' for sig in (
            'int n_uniform(GLenum type)', 'int is_uniform_float(GLenum type)',
            'int is_uniform_int(GLenum type)', 'static inline int uniform_cache_same(',
            'void GoUniformfv(program_t *glprogram, GLint location,',
            'void GoUniformiv(program_t *glprogram, GLint location,',
            'void GoUniformMatrix3fv(program_t *glprogram, GLint location,',
            'void GoUniformMatrix4fv(program_t *glprogram, GLint location,',
            'int GetUniformi(program_t *glprogram, GLint location)'))
        start = fpe.index('static inline uniform_t *cr_uniform_lookup(')
        end = fpe.index('#undef GoUniformfv\n')
        fast = fpe[start:end]
        loops = fast[fast.index('// Per-link counts'):]
        fast = fast[:fast.index('// Per-link counts')]
        return shims, go, fast, loops

    UNIFORM_PRELUDE = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "khash.h"
typedef unsigned GLenum, GLuint; typedef int GLint, GLsizei; typedef float GLfloat; typedef unsigned char GLboolean;
enum { GL_NO_ERROR = 0, GL_INVALID_ENUM = 0x500, GL_INVALID_VALUE = 0x501, GL_INVALID_OPERATION = 0x502,
       GL_INT = 0x1404, GL_FLOAT = 0x1406, GL_FLOAT_VEC2 = 0x8B50, GL_FLOAT_VEC3, GL_FLOAT_VEC4, GL_INT_VEC2,
       GL_INT_VEC3, GL_INT_VEC4, GL_BOOL, GL_BOOL_VEC2, GL_BOOL_VEC3, GL_BOOL_VEC4, GL_FLOAT_MAT2, GL_FLOAT_MAT3,
       GL_FLOAT_MAT4, GL_SAMPLER_2D = 0x8B5E, GL_SAMPLER_CUBE = 0x8B60 };
#define GL_FALSE 0
#define GL_TRUE 1
#define DBG(a)
#define LOAD_GLES2(name)
typedef struct {
    GLuint internal_id; GLuint id; GLenum type; GLint size; char *name; int builtin;
    uintptr_t cache_offs; int cache_size; uintptr_t parent_offs; int parent_size;
} uniform_t;
KHASH_MAP_INIT_INT(uniformlist, uniform_t *)
#define CR_UNIFORM_SLOTS 64
typedef struct { uniform_t *slot[CR_UNIFORM_SLOTS]; int known, texmat_any, texenv_n, texgen_n, texsampler_n; } cr_program_memo_t;
typedef struct { void *cache; int cap; int size; } uniformcache_t;
typedef struct { khash_t(uniformlist) *uniform; uniformcache_t cache; cr_program_memo_t cr_memo; } program_t;
static struct { int type_error; GLenum shim_error; } gs_state, *glstate = &gs_state;
/* driver calls are recorded, not executed */
static unsigned char trace[1 << 16]; static size_t trace_n;
static void rec(int kind, GLint loc, GLsizei count, const void *v, size_t n) {
    if (trace_n + 16 + n > sizeof trace) trace_n = 0;
    memcpy(trace + trace_n, &kind, 4); memcpy(trace + trace_n + 4, &loc, 4);
    memcpy(trace + trace_n + 8, &count, 4); memcpy(trace + trace_n + 12, v, n); trace_n += 12 + n;
}
#define REC(k, T, w) static void k(GLint l, GLsizei c, const T *v) { rec(__LINE__, l, c, v, sizeof(T) * (w) * c); } \
    static void (*gles_##k)(GLint, GLsizei, const T *) = k;
REC(glUniform1fv, GLfloat, 1) REC(glUniform2fv, GLfloat, 2) REC(glUniform3fv, GLfloat, 3) REC(glUniform4fv, GLfloat, 4)
REC(glUniform1iv, GLint, 1) REC(glUniform2iv, GLint, 2) REC(glUniform3iv, GLint, 3) REC(glUniform4iv, GLint, 4)
static void glUniformMatrix3fv(GLint l, GLsizei c, GLboolean t, const GLfloat *v) { rec(30 + t, l, c, v, 36u * c); }
static void glUniformMatrix4fv(GLint l, GLsizei c, GLboolean t, const GLfloat *v) { rec(40 + t, l, c, v, 64u * c); }
static void (*gles_glUniformMatrix3fv)(GLint, GLsizei, GLboolean, const GLfloat *) = glUniformMatrix3fv;
static void (*gles_glUniformMatrix4fv)(GLint, GLsizei, GLboolean, const GLfloat *) = glUniformMatrix4fv;
static void matrix_transpose(const GLfloat *a, GLfloat *b) {
    for (int i = 0; i < 4; i++) for (int j = 0; j < 4; j++) b[i * 4 + j] = a[j * 4 + i];
}
'''

    def test_type_checks_match_uniform_c(self):
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        shims, go, fast, _ = self.uniform_harness_parts()
        harness = self.UNIFORM_PRELUDE + shims + go + fast + r'''
int main(void) {
    for (unsigned t = 0; t < 0x10000; ++t) {
        if (cr_n_uniform(t) != n_uniform(t)) return 1;
        if (cr_is_uniform_float(t) != is_uniform_float(t)) return 2;
        if (cr_is_uniform_int(t) != is_uniform_int(t)) return 3;
    }
    puts("65536 enums: cr_n_uniform / cr_is_uniform_* == uniform.c");
    return 0;
}
'''
        self.run_c(compiler, harness, self.gl4es_includes())

    def test_fast_uniform_upload_is_observably_identical(self):
        # Two copies of the same program; one gets GoUniform*/GetUniformi, the
        # other cr_GoUniform*/cr_GetUniformi (with the slot memo), for random
        # calls (absent/-1/wrong-type/oversized locations, transpose, values
        # equal or not to the cache), interleaved with relinks that free and
        # remake the uniforms (as clear_program()+fill_program() do). After every
        # call: same cache bytes, same shim/type error state, same driver calls.
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        shims, go, fast, _ = self.uniform_harness_parts()
        harness = self.UNIFORM_PRELUDE + shims + go + fast + r'''
static uint32_t rng = 12345;
static uint32_t next(void) { rng = rng * 1664525u + 1013904223u; return rng >> 8; }
static const GLenum types[] = { GL_FLOAT, GL_FLOAT_VEC2, GL_FLOAT_VEC3, GL_FLOAT_VEC4, GL_INT, GL_INT_VEC2,
    GL_INT_VEC3, GL_INT_VEC4, GL_BOOL, GL_BOOL_VEC4, GL_SAMPLER_2D, GL_SAMPLER_CUBE, GL_FLOAT_MAT2,
    GL_FLOAT_MAT3, GL_FLOAT_MAT4 };
static int tsize(GLenum t) { return t == GL_FLOAT_MAT2 ? 16 : t == GL_FLOAT_MAT3 ? 36 : t == GL_FLOAT_MAT4 ? 64 : 4 * (n_uniform(t) ? n_uniform(t) : 1); }
/* (re)link: free every uniform, zero the memo, make a new random layout */
static void relink(program_t *p, uint32_t seed) {
    uniform_t *m; khint_t k;
    kh_foreach_value(p->uniform, m, free(m->name); free(m); )
    kh_clear(uniformlist, p->uniform);
    memset(&p->cr_memo, 0, sizeof p->cr_memo);   /* clear_program() */
    uint32_t save = rng; rng = seed;
    int offs = 0, n = 1 + (int)(next() % 40);
    for (int i = 0; i < n; i++) {
        int loc = (int)(next() % 80), ret;     /* some beyond CR_UNIFORM_SLOTS */
        GLenum t = types[next() % (sizeof types / sizeof *types)];
        int size = 1 + (int)(next() % 3);
        k = kh_put(uniformlist, p->uniform, loc, &ret);
        if (!ret) { free(kh_value(p->uniform, k)->name); free(kh_value(p->uniform, k)); }
        m = kh_value(p->uniform, k) = calloc(1, sizeof *m);
        m->name = strdup("u"); m->id = (GLuint)(loc + 1000); m->type = t; m->size = size;
        m->cache_offs = (uintptr_t)offs; m->cache_size = tsize(t) * size; offs += m->cache_size;
    }
    free(p->cache.cache); p->cache.cap = offs + 64; p->cache.cache = calloc(1, (size_t)p->cache.cap);
    for (int i = 0; i < offs; i++) ((unsigned char *)p->cache.cache)[i] = (unsigned char)(next() % 3);
    rng = save;
}
int main(void) {
    program_t a = {0}, b = {0};
    a.uniform = kh_init(uniformlist); b.uniform = kh_init(uniformlist);
    static unsigned char ta[sizeof trace], tb[sizeof trace];
    long calls = 0, writes = 0, hits = 0;
    for (int round = 0; round < 400; round++) {
        uint32_t seed = next();
        relink(&a, seed); relink(&b, seed);
        for (int step = 0; step < 2000; step++) {
            int op = (int)(next() % 5), loc = (next() % 8 == 0) ? -1 : (int)(next() % 84);
            int size = 1 + (int)(next() % 4), count = (next() % 16 == 0) ? -1 : 1 + (int)(next() % 3);
            GLboolean tr = (GLboolean)(next() % 6 == 0);
            if (next() % 2) {   /* half the calls: a well-formed upload to an existing uniform */
                int j = (int)(next() % kh_size(a.uniform)), seen = 0;
                uniform_t *m, *pick = NULL;
                kh_foreach_value(a.uniform, m, if (seen++ == j) pick = m; )
                GLenum t = pick->type;
                loc = (int)pick->id - 1000;
                op = t == GL_FLOAT_MAT3 ? 2 : t == GL_FLOAT_MAT4 ? 3 : is_uniform_int(t) ? 1 : 0;
                size = n_uniform(t);
                count = 1 + (int)(next() % pick->size);
                tr = (GLboolean)(next() % 16 == 0);
            }
            union { GLfloat f[64]; GLint i[64]; unsigned char c[256]; } v;
            if (next() % 4) {   /* mostly the value already in the cache */
                khint_t k = kh_get(uniformlist, a.uniform, loc);
                memset(&v, 0, sizeof v);
                if (loc != -1 && k != kh_end(a.uniform)) {
                    uniform_t *m = kh_value(a.uniform, k);
                    int avail = a.cache.cap - (int)m->cache_offs;
                    memcpy(&v, (char *)a.cache.cache + m->cache_offs, (size_t)(avail < 256 ? avail : 256));
                }
                if (next() % 3 == 0) v.c[next() % 64] ^= (unsigned char)(1u << (next() % 8));
            } else for (int i = 0; i < 256; i++) v.c[i] = (unsigned char)(next() % 3);
            gs_state.type_error = (int)(next() % 3); gs_state.shim_error = (next() % 4) ? 0 : GL_INVALID_ENUM;
            int te = gs_state.type_error; GLenum se = gs_state.shim_error;
            int ra = 0, rb = 0;
            trace_n = 0;
            switch (op) {
            case 0: GoUniformfv(&a, loc, size, count, v.f); break;
            case 1: GoUniformiv(&a, loc, size, count, v.i); break;
            case 2: GoUniformMatrix3fv(&a, loc, count > 1 ? 1 : count, tr, v.f); break;
            case 3: GoUniformMatrix4fv(&a, loc, count > 1 ? 1 : count, tr, v.f); break;
            case 4: ra = GetUniformi(&a, loc); break;
            }
            size_t na = trace_n; memcpy(ta, trace, na);
            int te_a = gs_state.type_error; GLenum se_a = gs_state.shim_error;
            gs_state.type_error = te; gs_state.shim_error = se;
            trace_n = 0;
            switch (op) {
            case 0: cr_GoUniformfv(&b, loc, size, count, v.f); break;
            case 1: cr_GoUniformiv(&b, loc, size, count, v.i); break;
            case 2: cr_GoUniformMatrix3fv(&b, loc, count > 1 ? 1 : count, tr, v.f); break;
            case 3: cr_GoUniformMatrix4fv(&b, loc, count > 1 ? 1 : count, tr, v.f); break;
            case 4: rb = cr_GetUniformi(&b, loc); break;
            }
            size_t nb = trace_n; memcpy(tb, trace, nb);
            calls++; writes += na != 0; hits += op < 4 && loc != -1 && !na && se_a == se;
            if (ra != rb) return 1;
            if (te_a != gs_state.type_error || se_a != gs_state.shim_error) return 2;
            if (na != nb || memcmp(ta, tb, na)) return 3;
            if (a.cache.cap != b.cache.cap || memcmp(a.cache.cache, b.cache.cache, (size_t)a.cache.cap)) return 4;
        }
    }
    printf("%ld calls (%ld driver uploads, %ld unchanged values), 400 relinks: identical cache, errors"
           " and uploads\n", calls, writes, hits);
    if (writes < calls / 20 || hits < calls / 10) return 9;   /* both paths must be exercised */
    return 0;
}
'''
        self.run_c(compiler, harness, self.gl4es_includes())

    def test_truncated_unit_loops_leave_the_same_error_state(self):
        # cr_loop_count(): a per-unit loop whose units past `last` only hold
        # location -1. Exhaustive over the shim state (type_error 0..2,
        # shim_error none/set), loop lengths and the event each executed call
        # ends with (noerrorShim, errorShim(e), errorGL): running every unit
        # versus running `last` units (+ one noerrorShim() when last == 0).
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        shims, _, _, loops = self.uniform_harness_parts()
        count_fn = function_text(loops, 'static inline int cr_loop_count(')
        self.assertIn('if(!last && hardext.maxtex>0)\n        noerrorShim();', count_fn)
        harness = r'''
#include <stdio.h>
typedef unsigned GLenum;
#define GL_NO_ERROR 0
static struct { int type_error; GLenum shim_error; } gs_state, *glstate = &gs_state;
''' + shims + r'''
static void event(int e) { if (e == 0) noerrorShim(); else if (e == 1) errorShim(0x500 + e); else if (e == 2) errorShim(0x501); else errorGL(); }
int main(void) {
    long cases = 0;
    for (int maxtex = 0; maxtex <= 6; maxtex++)
    for (int last = 0; last <= maxtex; last++)
    for (int t0 = 0; t0 < 3; t0++) for (int s0 = 0; s0 < 2; s0++)
    for (int ev = 0; ev < (1 << (2 * (last ? last : 1))); ev++) {
        /* full loop: units < last end with their recorded event, the rest are location -1 */
        gs_state.type_error = t0; gs_state.shim_error = s0 ? 0x502 : 0;
        for (int u = 0; u < maxtex; u++) event(u < last ? (ev >> (2 * u)) & 3 : 0);
        int tf = gs_state.type_error; GLenum sf = gs_state.shim_error;
        /* truncated */
        gs_state.type_error = t0; gs_state.shim_error = s0 ? 0x502 : 0;
        if (!last && maxtex > 0) noerrorShim();
        for (int u = 0; u < last; u++) event((ev >> (2 * u)) & 3);
        if (tf != gs_state.type_error || sf != gs_state.shim_error) return 1;
        cases++;
    }
    printf("%ld loop shapes: identical shim state\n", cases);
    return 0;
}
'''
        self.run_c(compiler, harness, [])

    def gl4es_includes(self):
        return [f'-I{UPSTREAM / p}' for p in ('include', 'src', 'src/gl', 'src/util', 'src/glx')]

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


class StaticModelCacheCompaction(unittest.TestCase):
    """cr_cache_compact: every index reads the same vertex as before, only used vertices are copied."""
    def test_same_vertices(self):
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        patch_text = (ROOT / 'tools/recomp/patches/gl4es/static-cache-vbo.patch').read_text()
        added = '\n'.join(line[1:] for line in patch_text.splitlines() if line.startswith('+'))
        start = added.index('const char *cr_cache_compact(const GLushort *in, int count, const GLushort **out) {')
        body = added[start:added.index('\n}\n', start) + 3]
        harness = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned short GLushort;
static struct { const char *base; int stride; } cr_cache;
static struct { size_t size; } cr_cv;
static unsigned long long gl4es_cr_cache_stats[8];
BODY
static char cache[65536 * 24];
static GLushort in[30000];
#define CHECK(c) do { if (!(c)) { printf("line %d: %s\\n", __LINE__, #c); return 1; } } while (0)
int main(void) {
    const GLushort *out = NULL;
    for (size_t i = 0; i < sizeof cache; i++) cache[i] = (char)rand();
    cr_cache.base = cache; cr_cache.stride = 24; cr_cv.size = sizeof cache;
    for (int t = 0; t < 3000; t++) {
        const int count = 1 + rand() % 3000, parts = 1 + rand() % 8;
        unsigned at[8], lo = 65535, hi = 0;
        for (int p = 0; p < parts; p++) at[p] = (rand() * 32768u + rand()) % 65000;
        for (int i = 0; i < count; i++) {
            in[i] = at[i * parts / count] + rand() % 500;
            lo = in[i] < lo ? in[i] : lo; hi = in[i] > hi ? in[i] : hi;
        }
        const unsigned long long before = gl4es_cr_cache_stats[7];
        const char *v = cr_cache_compact(in, count, &out);
        CHECK(!v == (hi - lo < (unsigned)count));
        if (!v) continue;
        const unsigned used = (unsigned)(gl4es_cr_cache_stats[7] - before);
        CHECK(used && used <= (unsigned)count);
        for (int i = 0; i < count; i++) CHECK(out[i] < used && !memcmp(v + out[i] * 24, cache + in[i] * 24, 24));
    }
    in[0] = 0; in[1] = 65535; in[2] = 7;
    CHECK(cr_cache_compact(in, 3, &out) && out[0] == 0 && out[1] == 1 && out[2] == 2);
    cr_cv.size = 1000 * 24; in[1] = 1000;
    CHECK(!cr_cache_compact(in, 3, &out) && !cr_cache_compact(in, 0, &out));  /* past the cache, empty */
    puts("ok");
    return 0;
}
'''.replace('BODY', body)
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / 'compact.c', Path(tmp) / 'compact.exe'
            src.write_text(harness)
            subprocess.run([compiler, '-O2', '-std=gnu11', str(src), '-o', str(exe)], check=True)
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.stdout.strip(), 'ok', run.stdout + run.stderr)


class StaticModelCacheHooks(unittest.TestCase):
    """runtime/smc_vbo.c against a recording GL4ES: which bytes it reports."""

    def test_reported_ranges(self):
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        harness = r'''
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#define SMC_VBO_TEST
#include "SMC_VBO_C"
static uint8_t guest[0x01800000];
uint8_t *MEM = guest;
unsigned long long gl4es_cr_cache_stats[8];
int gl4es_cr_cache_verify;
static int declares, writes, frames;
static uint32_t lo, len;
static int (*sync_cb)(void);
int gl4es_cr_cache_declare(const void *b, size_t n, const void *v, int stride, int (*s)(void)) {
    declares++; sync_cb = s;
    if ((const uint8_t *)v != (const uint8_t *)b + 12 || n != 0x180000 || stride != 24) exit(90);
    return 1;
}
void gl4es_cr_cache_written(const void *p, size_t n) { writes++; lo = (uint32_t)((const uint8_t *)p - guest); len = (uint32_t)n; }
void gl4es_cr_cache_frame(void) { frames++; }
static void p32(uint32_t a, uint32_t v) { memcpy(guest + a, &v, 4); }
#define BASE 0x01600000u
#define SURF 0x01000000u
#define SLOTS 0x01100000u
#define ENTRY (0x011bec28u + 0x1c8u * 3 + 0x20u)
static void fill(uint32_t ret, uint32_t slot) {
    uint8_t r[64] = {0};
    const uint32_t ecx = SURF, esp = 0x01200000u, ebp = slot * 4, esi = SLOTS;
    memcpy(r + 4, &ecx, 4); memcpy(r + 16, &esp, 4); memcpy(r + 20, &ebp, 4); memcpy(r + 24, &esi, 4);
    p32(esp, ret);
    codsp_smc_fill(r, guest);
}
#define CHECK(c) do { if (!(c)) { printf("line %d: %s (writes=%d lo=%x len=%x)\n", __LINE__, #c, writes, lo, len); return 1; } } while (0)
int main(void) {
    p32(0x154955c, BASE); p32(0x1549558, 0xc);
    p32(SLOTS + 0x2b0, SLOTS + 0x1000);
    p32(SURF + 0x10, 100u << 16 | 0x55);
    smc_vbo_frame(0); CHECK(!frames);                      /* nothing declared yet */
    fill(0x4fa872, 5); CHECK(declares == 1 && !writes);
    p32(ENTRY + 4, SURF); p32(ENTRY + 8, 640); p32(SLOTS + 0x1000 + 20, ENTRY);
    CHECK(sync_cb() && writes == 1 && lo == BASE + 640 * 24 && len == 2400);
    CHECK(sync_cb() && writes == 1);                       /* reported once */
    fill(0x4fa872, 6);                                     /* no entry stored: cache full */
    CHECK(sync_cb() && writes == 1);
    fill(0x4fa872, 5); fill(0x4fa872, 6);                  /* settled by the next fill */
    CHECK(writes == 2 && lo == BASE + 640 * 24 && declares == 1);
    fill(0x4fa872, 5); smc_vbo_frame(0);                   /* settled by the frame */
    CHECK(writes == 3 && frames == 1);
    fill(0x401000, 5); CHECK(sync_cb() && writes == 4 && lo == BASE && len == 0x180000);
    p32(ENTRY + 4, SURF + 0x20); fill(0x4fa872, 5);        /* entry of another surface */
    CHECK(sync_cb() && writes == 5 && lo == BASE && len == 0x180000);
    p32(ENTRY + 4, SURF); p32(ENTRY + 8, 65500); fill(0x4fa872, 5);   /* past the end */
    CHECK(sync_cb() && writes == 6 && lo == BASE && len == 0x180000);
    p32(SLOTS + 0x1000 + 20, 0x01000100u); fill(0x4fa872, 5);         /* not an entry */
    CHECK(sync_cb() && writes == 7 && len == 0x180000);
    p32(0x1549558, 0x8892); CHECK(!sync_cb());             /* no longer client memory */
    p32(0x1549558, 0xc); CHECK(sync_cb());
    p32(0x154955c, BASE + 64); CHECK(!sync_cb());          /* moved: not until declared again */
    fill(0x4fa872, 6); CHECK(declares == 2 && sync_cb());
    uint8_t r[64] = {0};
    codsp_smc_init(r, guest); CHECK(!sync_cb());           /* emptied until the next fill */
    fill(0x4fa872, 6); CHECK(declares == 3 && sync_cb());
    return 0;
}
'''.replace('SMC_VBO_C', (ROOT / 'tools/recomp/runtime/smc_vbo.c').as_posix())
        FastPathPatchTests.run_c(self, compiler, harness, [f'-I{ROOT / "tools/recomp"}'])


ANGLE_ENV = ('GL4ES_FASTPATH_ANGLE_DIR', 'GL4ES_FASTPATH_BASE_LIB', 'GL4ES_FASTPATH_LIB')


@unittest.skipUnless(all(os.environ.get(k) for k in ANGLE_ENV),
                     'set ' + ', '.join(ANGLE_ENV) + ' to run the ANGLE pixel check')
class FastPathAngle(unittest.TestCase):
    """tests/gl4es_fastpath_angle_check.c built against two host GL4ES builds
    (static libOPENGL32.a, e.g. the pinned checkout with --fastpath none or
    without the patch under test, and with it) and run through ANGLE: every
    frame's RGBA hash, the final image and the GLES calls per frame must be
    identical; the null-driver CPU time per frame is printed.

    The static model cache scene (SMC_SCENE) draws from the static-cache-vbo
    mirror when the library has that patch: there the images must be identical
    and the driver calls may differ."""

    SMC_VBO = ROOT / 'tools/recomp/runtime/smc_vbo.c'

    def build_smc(self, lib, tmp, tag, hooks=None):
        """The check with the cache scene; `hooks` replaces smc_vbo.c."""
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        source = (ROOT / 'tests/gl4es_fastpath_angle_check.c').read_text()
        path = Path(tmp) / f'smc_{tag}.h'
        path.write_text(hooks or self.SMC_VBO.read_text())
        include = '../tools/recomp/runtime/smc_vbo.c'
        self.assertIn(include, source)
        check = Path(tmp) / f'smc_{tag}.c'
        check.write_text(source.replace(include, path.name))
        exe = Path(tmp) / f'smc_{tag}.exe'
        mirror = ['-DCR_CACHE'] if b'gl4es_cr_cache_declare' in Path(lib).read_bytes() else []
        subprocess.run([compiler, '-O2', '-std=gnu11', *mirror, f'-I{ROOT / "tools/recomp"}',
                        str(check), lib, '-o', str(exe)], check=True)
        return exe, bool(mirror)

    def run_smc(self, exe, tmp, mode):
        ppm = Path(tmp) / 'smc.ppm'
        env = dict(os.environ, SMC_SCENE='1', LIBGL_CR_CACHE=mode)
        run = subprocess.run([str(exe), os.environ['GL4ES_FASTPATH_ANGLE_DIR'], '40', '0', str(ppm)],
                             capture_output=True, text=True, timeout=600, env=env)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertNotIn('SKIP', run.stdout)
        frames = [l for l in run.stdout.splitlines() if l.startswith('frame ')]
        self.assertEqual(len(frames), 40)
        counters = {k: int(v) for k, v in re.findall(r'(\w+)=(\d+)', run.stdout.splitlines()[-1])}
        return frames, ppm.read_bytes(), counters

    def test_static_model_cache_images_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            fast, mirror = self.build_smc(os.environ['GL4ES_FASTPATH_LIB'], tmp, 'fast')
            if not mirror:
                self.skipTest('GL4ES_FASTPATH_LIB has no static-cache-vbo patch')
            base, _ = self.build_smc(os.environ['GL4ES_FASTPATH_BASE_LIB'], tmp, 'base')
            frames, image, _ = self.run_smc(base, tmp, '0')
            for mode in ('1', '2', '0'):
                got, got_image, n = self.run_smc(fast, tmp, mode)
                self.assertEqual(frames, got, f'LIBGL_CR_CACHE={mode}')
                self.assertEqual(image, got_image)
                if mode == '0':
                    self.assertEqual(n['vbo_draws'], 0)
                    continue
                # both ways of drawing, and evictions, must have been exercised
                self.assertGreater(n['vbo_draws'], 300)
                self.assertGreater(n['client_draws'], 100)
                self.assertGreater(n['uploads'], 10)
                self.assertEqual(n['bad'], 0)
                self.assertEqual(n['verified'], n['vbo_draws'] if mode == '2' else 0)

    def test_static_model_cache_check_catches_missed_writes(self):
        source = self.SMC_VBO.read_text()
        written = 'smc_written(first * SMC_STRIDE, count * SMC_STRIDE);'
        bugs = {
            'fill not reported': (written, ''),
            'half of the entry': (written, written.replace('count * SMC_STRIDE', 'count * SMC_STRIDE / 2')),
            'unknown caller ignored': ('smc_fill = FILL_UNKNOWN;', 'smc_fill = FILL_NONE;'),
            'pending fill not seen by the draw': ('    smc_settle();\n    return smc_base &&', '    return smc_base &&'),
        }
        with tempfile.TemporaryDirectory() as tmp:
            base, _ = self.build_smc(os.environ['GL4ES_FASTPATH_BASE_LIB'], tmp, 'base')
            frames, _, _ = self.run_smc(base, tmp, '0')
            for i, (name, (old, new)) in enumerate(bugs.items()):
                with self.subTest(name):
                    self.assertEqual(source.count(old), 1)
                    exe, mirror = self.build_smc(os.environ['GL4ES_FASTPATH_LIB'], tmp, f'bug{i}',
                                                 source.replace(old, new))
                    if not mirror:
                        self.skipTest('GL4ES_FASTPATH_LIB has no static-cache-vbo patch')
                    got, _, _ = self.run_smc(exe, tmp, '1')
                    self.assertNotEqual(frames, got)
                    _, _, n = self.run_smc(exe, tmp, '2')
                    self.assertGreater(n['bad'], 0)

    def run_check(self, lib, tmp, tag):
        compiler = host_compiler()
        if not compiler:
            self.skipTest('C compiler unavailable; set RECOMP_TEST_CC')
        exe = Path(tmp) / f'check_{tag}.exe'
        subprocess.run([compiler, '-O2', '-std=gnu11', str(ROOT / 'tests/gl4es_fastpath_angle_check.c'),
                        lib, '-o', str(exe)], check=True)
        ppm = Path(tmp) / f'{tag}.ppm'
        run = subprocess.run([str(exe), os.environ['GL4ES_FASTPATH_ANGLE_DIR'], '10', '100', str(ppm)],
                             capture_output=True, text=True, timeout=600)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertNotIn('SKIP', run.stdout)
        lines = run.stdout.splitlines()
        cpu = [l for l in lines if l.startswith('cpu_us_per_frame')]
        return [l for l in lines if not l.startswith('cpu_us_per_frame')], ppm.read_bytes(), cpu

    def test_frames_and_driver_calls_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, base_img, base_cpu = self.run_check(os.environ['GL4ES_FASTPATH_BASE_LIB'], tmp, 'base')
            fast, fast_img, fast_cpu = self.run_check(os.environ['GL4ES_FASTPATH_LIB'], tmp, 'fast')
        self.assertTrue(any(l.startswith('frame 9 ') for l in base), base)
        self.assertEqual(base, fast)
        self.assertEqual(base_img, fast_img)
        print(f'\nbase {base_cpu} / fast {fast_cpu}')


if __name__ == '__main__':
    unittest.main()
