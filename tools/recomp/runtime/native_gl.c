// Native GLES3 draw path. See native_gl.h and
// docs/guides/NATIVE_GLES3_RENDERER.md. Compiled only with
// CODRECOMP_NATIVE_GL (android/CMakeLists.txt option, build_android.py
// --native-gl); NGL_HOST_TEST builds the same code for host tests.
#if defined(CODRECOMP_NATIVE_GL) || defined(NGL_HOST_TEST)
#include "native_gl.h"
#include "native_gl_bridge.h"
#include "native_gl_ring.h"
#include "native_gl_shader.h"
#include <math.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifndef NGL_HOST_TEST
#include <SDL.h>
#endif

#if defined(_WIN32) && !defined(_WIN64)
#define NGL_APIENTRY __stdcall
#elif defined(_WIN32)
#define NGL_APIENTRY __stdcall
#else
#define NGL_APIENTRY
#endif

// ---- GLES 3.0 subset (self-contained: no GLES headers needed) ----
typedef unsigned int GLenum_;
enum {
    NGL_GL_TRIANGLES = 0x0004, NGL_GL_TRIANGLE_STRIP = 0x0005, NGL_GL_TRIANGLE_FAN = 0x0006,
    NGL_GL_QUADS = 0x0007, NGL_GL_QUAD_STRIP = 0x0008, NGL_GL_POLYGON = 0x0009,
    NGL_GL_UNSIGNED_BYTE = 0x1401, NGL_GL_UNSIGNED_SHORT = 0x1403, NGL_GL_FLOAT = 0x1406,
    NGL_GL_VERSION = 0x1F02, NGL_GL_EXTENSIONS = 0x1F03,
    NGL_GL_ARRAY_BUFFER = 0x8892, NGL_GL_ELEMENT_ARRAY_BUFFER = 0x8893, NGL_GL_STREAM_DRAW = 0x88E0,
    NGL_GL_FRAGMENT_SHADER = 0x8B30, NGL_GL_VERTEX_SHADER = 0x8B31,
    NGL_GL_COMPILE_STATUS = 0x8B81, NGL_GL_LINK_STATUS = 0x8B82, NGL_GL_INFO_LOG_LENGTH = 0x8B84,
    NGL_GL_MAP_WRITE_BIT = 0x0002, NGL_GL_MAP_INVALIDATE_RANGE_BIT = 0x0004,
    NGL_GL_MAP_UNSYNCHRONIZED_BIT = 0x0020, NGL_GL_MAP_PERSISTENT_BIT = 0x0040,
    NGL_GL_MAP_COHERENT_BIT = 0x0080, NGL_GL_MAP_FLUSH_EXPLICIT_BIT = 0x0010,
    NGL_GL_SYNC_GPU_COMMANDS_COMPLETE = 0x9117, NGL_GL_SYNC_FLUSH_COMMANDS_BIT = 0x0001,
    NGL_GL_ALREADY_SIGNALED = 0x911A, NGL_GL_CONDITION_SATISFIED = 0x911C,
};

#define NGL_FUNCS(X) \
    X(const unsigned char *, GetString, (GLenum_)) \
    X(void, GetIntegerv, (GLenum_, int *)) \
    X(GLenum_, GetError, (void)) \
    X(unsigned, CreateShader, (GLenum_)) \
    X(void, ShaderSource, (unsigned, int, const char *const *, const int *)) \
    X(void, CompileShader, (unsigned)) \
    X(void, GetShaderiv, (unsigned, GLenum_, int *)) \
    X(void, GetShaderInfoLog, (unsigned, int, int *, char *)) \
    X(void, DeleteShader, (unsigned)) \
    X(unsigned, CreateProgram, (void)) \
    X(void, AttachShader, (unsigned, unsigned)) \
    X(void, BindAttribLocation, (unsigned, unsigned, const char *)) \
    X(void, LinkProgram, (unsigned)) \
    X(void, GetProgramiv, (unsigned, GLenum_, int *)) \
    X(void, GetProgramInfoLog, (unsigned, int, int *, char *)) \
    X(void, DeleteProgram, (unsigned)) \
    X(void, UseProgram, (unsigned)) \
    X(int, GetUniformLocation, (unsigned, const char *)) \
    X(void, Uniform1i, (int, int)) \
    X(void, Uniform1f, (int, float)) \
    X(void, Uniform4fv, (int, int, const float *)) \
    X(void, UniformMatrix4fv, (int, int, unsigned char, const float *)) \
    X(void, UniformMatrix3fv, (int, int, unsigned char, const float *)) \
    X(void, Uniform3fv, (int, int, const float *)) \
    X(void, GenBuffers, (int, unsigned *)) \
    X(void, BindBuffer, (GLenum_, unsigned)) \
    X(void, BufferData, (GLenum_, intptr_t, const void *, GLenum_)) \
    X(void, BufferSubData, (GLenum_, intptr_t, intptr_t, const void *)) \
    X(void *, MapBufferRange, (GLenum_, intptr_t, intptr_t, unsigned)) \
    X(unsigned char, UnmapBuffer, (GLenum_)) \
    X(void, GenVertexArrays, (int, unsigned *)) \
    X(void, BindVertexArray, (unsigned)) \
    X(void, VertexAttribPointer, (unsigned, int, GLenum_, unsigned char, int, const void *)) \
    X(void, EnableVertexAttribArray, (unsigned)) \
    X(void, DisableVertexAttribArray, (unsigned)) \
    X(void, DrawElements, (GLenum_, int, GLenum_, const void *)) \
    X(void, DrawArrays, (GLenum_, int, int)) \
    X(void, DrawRangeElements, (GLenum_, unsigned, unsigned, int, GLenum_, const void *)) \
    X(void, FlushMappedBufferRange, (GLenum_, intptr_t, intptr_t)) \
    X(void *, FenceSync, (GLenum_, unsigned)) \
    X(GLenum_, ClientWaitSync, (void *, unsigned, uint64_t)) \
    X(void, DeleteSync, (void *))

#define NGL_DECL(ret, name, args) typedef ret (NGL_APIENTRY *ngl_pfn_##name) args;
NGL_FUNCS(NGL_DECL)
#undef NGL_DECL
typedef void (NGL_APIENTRY *ngl_pfn_BufferStorageEXT)(GLenum_, intptr_t, const void *, unsigned);

static struct {
#define NGL_MEMBER(ret, name, args) ngl_pfn_##name name;
    NGL_FUNCS(NGL_MEMBER)
#undef NGL_MEMBER
    ngl_pfn_BufferStorageEXT BufferStorageEXT;
} gl;

// ---- configuration / state ----
enum { NGL_UPLOAD_PERSISTENT = 0, NGL_UPLOAD_MAP = 1, NGL_UPLOAD_SUBDATA = 2 };
enum { NGL_PROGRAMS = 256, NGL_RING_BYTES = 16u << 20, NGL_CHECKED_DRAWS = 64 };

typedef struct {
    ngl_key key;
    int used, failed;
    unsigned program, uniforms;
    int loc_mvp, loc_mv, loc_tm[2], loc_color, loc_alpharef;
    int loc_fog_color, loc_fog_density, loc_fog_start, loc_fog_end, loc_fog_scale;
    int loc_env[2], loc_rgbscale[2], loc_alphascale[2];
    // lighting: normal matrix, scene color, material, per light
    int loc_normal_matrix, loc_scene, loc_shininess, loc_mat_alpha, loc_packed;
    int loc_lpos[8], loc_ldir[8], loc_lexp[8], loc_lcos[8], loc_latt[8][3], loc_lprod[8][3];
    float spot_old_cutoff[8], spot_cos[8];   // GL4ES per-program spotCosCutoff cache (same quirk)
    float lights[16 + 8 * 24];
    // last uploaded values
    float mvp[16], mv[16], tm[2][16], color[4], alpharef;
    float fog[8], env[2][4], scales[4];
    int fresh;
} ngl_program;

typedef struct { uint32_t offset; int size, type, stride, valid; } ngl_vao_ptr;

typedef void (NGL_APIENTRY *pfn_draw_elements)(int, int, int, void *);
typedef void (NGL_APIENTRY *pfn_draw_arrays)(int, int, int);
typedef void (NGL_APIENTRY *pfn_draw_range)(int, int, int, int, int, void *);
typedef void (NGL_APIENTRY *pfn_lock)(int, int);
typedef void (NGL_APIENTRY *pfn_unlock)(void);

static struct {
    int enabled, verify, upload, position_cache, stats, timing;
    int use_range, index_data, flush_explicit, uniform_cache, pack_lights, lock_sync;
    unsigned index_buffer;
    // "timing": per-segment thread CPU time of native draws and GLES call counts
    uint64_t seg_ns[8], calls[16], sync_ns, syncs, fence_ns, wait_ns, frames, gl4es_call_ns;
    uint64_t native_ns, gl4es_ns, timed_native, timed_gl4es;
    gl4es_cr_native_prepare_fn prepare;
    // GL4ES originals of the wrapped entry points.
    pfn_draw_elements draw_elements;
    pfn_draw_arrays draw_arrays;
    pfn_draw_range draw_range, draw_range_ext;
    pfn_lock lock;
    pfn_unlock unlock;
    // GLES objects
    unsigned vao, buffer;
    uint8_t *persistent;
    ngl_ring ring;
    ngl_program programs[NGL_PROGRAMS];
    int program_count;
    ngl_program *current;      // native program bound (valid while dirty)
    unsigned vao_attribs;      // enabled attribute mask of our VAO
    ngl_vao_ptr vao_ptr[5];    // pointers set in our VAO
    // what GL4ES believes is bound; restored by native_gl_sync
    unsigned gl4es_program, gl4es_array_buffer;
    // lock tracking for the position cache
    unsigned lock_generation;
    struct { unsigned generation; const void *pointer; int size, type, stride, first, count;
             uint32_t offset; uint64_t frame; int valid; } poscache;
    uint64_t frame;
    int used_this_frame;
    unsigned checked_draws;
    gl4es_cr_native_state st;
    // stats
    uint64_t native_draws, fallback_draws, reasons[NGL_R_COUNT], compiles, pos_hits;
    uint64_t verify_mismatch, stats_start_ms;
} ngl;

int native_gl_dirty;

// Thread CPU clock for the opt-in "timing" breakdown.
static uint64_t ngl_now_ns(void) {
#if defined(_WIN32)
    return 0;
#else
    struct timespec ts;
    clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
#endif
}
enum { NGL_SEG_PREPARE, NGL_SEG_PROGRAM, NGL_SEG_COPY, NGL_SEG_UNIFORMS, NGL_SEG_ATTRIBS, NGL_SEG_DRAW, NGL_SEG_COUNT };
enum { NGL_C_UNIFORM, NGL_C_ATTRIB_PTR, NGL_C_ATTRIB_ENABLE, NGL_C_USE_PROGRAM, NGL_C_BIND_VAO, NGL_C_BIND_BUFFER,
       NGL_C_DRAW, NGL_C_UPLOAD, NGL_C_COUNT };
#define NGL_MARK(seg) do { if (ngl.timing) { const uint64_t now_ = ngl_now_ns(); ngl.seg_ns[seg] += now_ - tmark; tmark = now_; } } while (0)

static ngl_pfn_Uniform1i real_Uniform1i; static ngl_pfn_Uniform1f real_Uniform1f;
static ngl_pfn_Uniform4fv real_Uniform4fv; static ngl_pfn_Uniform3fv real_Uniform3fv;
static ngl_pfn_UniformMatrix4fv real_UniformMatrix4fv; static ngl_pfn_UniformMatrix3fv real_UniformMatrix3fv;
static ngl_pfn_VertexAttribPointer real_VertexAttribPointer;
static ngl_pfn_EnableVertexAttribArray real_EnableVertexAttribArray;
static ngl_pfn_DisableVertexAttribArray real_DisableVertexAttribArray;
static ngl_pfn_UseProgram real_UseProgram; static ngl_pfn_BindVertexArray real_BindVertexArray;
static ngl_pfn_BindBuffer real_BindBuffer;
static void NGL_APIENTRY c_Uniform1i(int l, int v) { ngl.calls[NGL_C_UNIFORM]++; real_Uniform1i(l, v); }
static void NGL_APIENTRY c_Uniform1f(int l, float v) { ngl.calls[NGL_C_UNIFORM]++; real_Uniform1f(l, v); }
static void NGL_APIENTRY c_Uniform4fv(int l, int n, const float *v) { ngl.calls[NGL_C_UNIFORM]++; real_Uniform4fv(l, n, v); }
static void NGL_APIENTRY c_Uniform3fv(int l, int n, const float *v) { ngl.calls[NGL_C_UNIFORM]++; real_Uniform3fv(l, n, v); }
static void NGL_APIENTRY c_UniformMatrix4fv(int l, int n, unsigned char t, const float *v) { ngl.calls[NGL_C_UNIFORM]++; real_UniformMatrix4fv(l, n, t, v); }
static void NGL_APIENTRY c_UniformMatrix3fv(int l, int n, unsigned char t, const float *v) { ngl.calls[NGL_C_UNIFORM]++; real_UniformMatrix3fv(l, n, t, v); }
static void NGL_APIENTRY c_VertexAttribPointer(unsigned i, int s, GLenum_ t, unsigned char n, int st, const void *p) { ngl.calls[NGL_C_ATTRIB_PTR]++; real_VertexAttribPointer(i, s, t, n, st, p); }
static void NGL_APIENTRY c_EnableVertexAttribArray(unsigned i) { ngl.calls[NGL_C_ATTRIB_ENABLE]++; real_EnableVertexAttribArray(i); }
static void NGL_APIENTRY c_DisableVertexAttribArray(unsigned i) { ngl.calls[NGL_C_ATTRIB_ENABLE]++; real_DisableVertexAttribArray(i); }
static void NGL_APIENTRY c_UseProgram(unsigned p) { ngl.calls[NGL_C_USE_PROGRAM]++; real_UseProgram(p); }
static void NGL_APIENTRY c_BindVertexArray(unsigned v) { ngl.calls[NGL_C_BIND_VAO]++; real_BindVertexArray(v); }
static void NGL_APIENTRY c_BindBuffer(GLenum_ t, unsigned b) { ngl.calls[NGL_C_BIND_BUFFER]++; real_BindBuffer(t, b); }
static void ngl_install_counters(void) {
#define NGL_WRAPC(name) real_##name = gl.name; gl.name = c_##name;
    NGL_WRAPC(Uniform1i) NGL_WRAPC(Uniform1f) NGL_WRAPC(Uniform4fv) NGL_WRAPC(Uniform3fv)
    NGL_WRAPC(UniformMatrix4fv) NGL_WRAPC(UniformMatrix3fv) NGL_WRAPC(VertexAttribPointer)
    NGL_WRAPC(EnableVertexAttribArray) NGL_WRAPC(DisableVertexAttribArray) NGL_WRAPC(UseProgram)
    NGL_WRAPC(BindVertexArray) NGL_WRAPC(BindBuffer)
#undef NGL_WRAPC
}

static void ngl_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    printf("codrecomp: native_gl: ");
    vprintf(fmt, ap);
    printf("\n");
    fflush(stdout);
    va_end(ap);
}

static int ngl_poll(void *ctx, uint64_t fence, int wait) {
    (void)ctx;
    void *sync = (void *)(uintptr_t)fence;
    const uint64_t t0 = ngl.timing ? ngl_now_ns() : 0;
    GLenum_ r = gl.ClientWaitSync(sync, wait ? NGL_GL_SYNC_FLUSH_COMMANDS_BIT : 0,
                                  wait ? 1000000000ull : 0);
    if (ngl.timing) ngl.wait_ns += ngl_now_ns() - t0;
    return r == NGL_GL_ALREADY_SIGNALED || r == NGL_GL_CONDITION_SATISFIED;
}
static void ngl_release(void *ctx, uint64_t fence) {
    (void)ctx;
    gl.DeleteSync((void *)(uintptr_t)fence);
}

static void ngl_disable(const char *why) {
    if (!ngl.enabled) return;
    if (native_gl_dirty) native_gl_sync();
    ngl.enabled = 0;
    ngl_log("OFF at runtime (%s); every draw goes to GL4ES from now on", why);
}

// ---- programs ----
static unsigned ngl_compile(GLenum_ type, const char *src, char *log, size_t cap) {
    unsigned s = gl.CreateShader(type);
    if (!s) return 0;
    gl.ShaderSource(s, 1, &src, NULL);
    gl.CompileShader(s);
    int ok = 0;
    gl.GetShaderiv(s, NGL_GL_COMPILE_STATUS, &ok);
    if (!ok) {
        int n = 0;
        gl.GetShaderInfoLog(s, (int)cap, &n, log);
        gl.DeleteShader(s);
        return 0;
    }
    return s;
}

static int ngl_build_program(ngl_program *p) {
    static char vs[8192], fs[8192];
    char log[1024] = "";
    if (ngl_shader_source(&p->key, vs, sizeof vs, fs, sizeof fs)) return 0;
    unsigned v = ngl_compile(NGL_GL_VERTEX_SHADER, vs, log, sizeof log);
    unsigned f = v ? ngl_compile(NGL_GL_FRAGMENT_SHADER, fs, log, sizeof log) : 0;
    if (!v || !f) {
        ngl_log("shader compile failed (draw stays on GL4ES): %s", log);
        if (v) gl.DeleteShader(v);
        return 0;
    }
    unsigned prog = gl.CreateProgram();
    gl.AttachShader(prog, v);
    gl.AttachShader(prog, f);
    gl.BindAttribLocation(prog, NGL_A_VERTEX, "_gl4es_Vertex");
    if (p->key.color_array) gl.BindAttribLocation(prog, NGL_A_COLOR, "_gl4es_Color");
    gl.BindAttribLocation(prog, NGL_A_TC0, "_gl4es_MultiTexCoord0");
    gl.BindAttribLocation(prog, NGL_A_TC1, "_gl4es_MultiTexCoord1");
    if (p->key.lighting) gl.BindAttribLocation(prog, NGL_A_NORMAL, "_gl4es_Normal");
    gl.LinkProgram(prog);
    gl.DeleteShader(v);
    gl.DeleteShader(f);
    int ok = 0;
    gl.GetProgramiv(prog, NGL_GL_LINK_STATUS, &ok);
    if (!ok) {
        int n = 0;
        gl.GetProgramInfoLog(prog, (int)sizeof log, &n, log);
        ngl_log("program link failed (draw stays on GL4ES): %s", log);
        gl.DeleteProgram(prog);
        return 0;
    }
    p->program = prog;
    p->uniforms = ngl_key_uniforms(&p->key);
    p->loc_mvp = gl.GetUniformLocation(prog, "_gl4es_ModelViewProjectionMatrix");
    p->loc_mv = gl.GetUniformLocation(prog, "_gl4es_ModelViewMatrix");
    p->loc_tm[0] = gl.GetUniformLocation(prog, "_gl4es_TextureMatrix_0");
    p->loc_tm[1] = gl.GetUniformLocation(prog, "_gl4es_TextureMatrix_1");
    p->loc_color = p->key.color_array ? -1 : gl.GetUniformLocation(prog, "_gl4es_Color");
    p->loc_alpharef = gl.GetUniformLocation(prog, "_gl4es_AlphaRef");
    p->loc_normal_matrix = gl.GetUniformLocation(prog, "_gl4es_NormalMatrix");
    p->loc_scene = gl.GetUniformLocation(prog, "_gl4es_FrontLightModelProduct.sceneColor");
    p->loc_shininess = gl.GetUniformLocation(prog, "_gl4es_FrontMaterial_shininess");
    p->loc_mat_alpha = gl.GetUniformLocation(prog, "_gl4es_FrontMaterial_alpha");
    p->loc_packed = gl.GetUniformLocation(prog, "_ngl_L");
    for (int i = 0; i < 8; i++) {
        static const char *att[3] = {"constantAttenuation", "linearAttenuation", "quadraticAttenuation"};
        static const char *prod[3] = {"ambient", "diffuse", "specular"};
        char n[96];
        snprintf(n, sizeof n, "_gl4es_LightSource_%d.position", i); p->loc_lpos[i] = gl.GetUniformLocation(prog, n);
        snprintf(n, sizeof n, "_gl4es_LightSource_%d.spotDirection", i); p->loc_ldir[i] = gl.GetUniformLocation(prog, n);
        snprintf(n, sizeof n, "_gl4es_LightSource_%d.spotExponent", i); p->loc_lexp[i] = gl.GetUniformLocation(prog, n);
        snprintf(n, sizeof n, "_gl4es_LightSource_%d.spotCosCutoff", i); p->loc_lcos[i] = gl.GetUniformLocation(prog, n);
        for (int j = 0; j < 3; j++) {
            snprintf(n, sizeof n, "_gl4es_LightSource_%d.%s", i, att[j]); p->loc_latt[i][j] = gl.GetUniformLocation(prog, n);
            snprintf(n, sizeof n, "_gl4es_FrontLightProduct_%d.%s", i, prod[j]); p->loc_lprod[i][j] = gl.GetUniformLocation(prog, n);
        }
    }
    p->loc_fog_color = gl.GetUniformLocation(prog, "_gl4es_Fog_color");
    p->loc_fog_density = gl.GetUniformLocation(prog, "_gl4es_Fog_density");
    p->loc_fog_start = gl.GetUniformLocation(prog, "_gl4es_Fog_start");
    p->loc_fog_end = gl.GetUniformLocation(prog, "_gl4es_Fog_end");
    p->loc_fog_scale = gl.GetUniformLocation(prog, "_gl4es_Fog_scale");
    char name[64];
    for (int i = 0; i < 2; i++) {
        snprintf(name, sizeof name, "_gl4es_TextureEnvColor_%d", i);
        p->loc_env[i] = gl.GetUniformLocation(prog, name);
        snprintf(name, sizeof name, "_gl4es_TexEnvRGBScale_%d", i);
        p->loc_rgbscale[i] = gl.GetUniformLocation(prog, name);
        snprintf(name, sizeof name, "_gl4es_TexEnvAlphaScale_%d", i);
        p->loc_alphascale[i] = gl.GetUniformLocation(prog, name);
    }
    gl.UseProgram(prog);
    for (int i = 0; i < 2; i++) {
        snprintf(name, sizeof name, "_gl4es_TexSampler_%d", i);
        int loc = gl.GetUniformLocation(prog, name);
        if (loc >= 0) gl.Uniform1i(loc, i);
    }
    if (ngl.current != p) ngl.current = NULL;  // UseProgram above changed the binding
    p->fresh = 1;
    ngl.compiles++;
    return 1;
}

static ngl_program *ngl_program_for(const ngl_key *key) {
    static ngl_program *last;
    if (last && last->used && !memcmp(&last->key, key, sizeof *key)) return last;
    ngl_program *found = NULL;
    uint32_t h = ngl_key_hash(key) & (NGL_PROGRAMS - 1);
    for (int i = 0; i < NGL_PROGRAMS; i++) {
        ngl_program *p = &ngl.programs[(h + (uint32_t)i) & (NGL_PROGRAMS - 1)];
        if (!p->used) {
            if (ngl.program_count >= NGL_PROGRAMS * 3 / 4) return NULL;
            p->used = 1;
            p->key = *key;
            ngl.program_count++;
            p->failed = !ngl_build_program(p);
            if (!p->failed && gl.GetError()) {  // keep GL errors out of the guest's view
                p->failed = 1;
            }
            found = p;
            break;
        }
        if (!memcmp(&p->key, key, sizeof *key)) { found = p; break; }
    }
    last = found;
    return found;
}

static void ngl_upload_uniforms(ngl_program *p, const gl4es_cr_native_state *s) {
    const int force = p->fresh || !ngl.uniform_cache;
    p->fresh = 0;
#define NGL_CHANGED(dst, src, n) (force || memcmp((dst), (src), (n) * sizeof(float)))
    if (NGL_CHANGED(p->mvp, s->mvp, 16)) {
        memcpy(p->mvp, s->mvp, sizeof p->mvp);
        gl.UniformMatrix4fv(p->loc_mvp, 1, 0, p->mvp);
    }
    if ((p->uniforms & NGL_U_MV) && NGL_CHANGED(p->mv, s->mv, 16)) {
        memcpy(p->mv, s->mv, sizeof p->mv);
        gl.UniformMatrix4fv(p->loc_mv, 1, 0, p->mv);
    }
    for (int i = 0; i < 2; i++)
        if ((p->uniforms & (i ? NGL_U_TM1 : NGL_U_TM0)) && s->tex_matrix[i] &&
            NGL_CHANGED(p->tm[i], s->tex_matrix[i], 16)) {
            memcpy(p->tm[i], s->tex_matrix[i], sizeof p->tm[i]);
            gl.UniformMatrix4fv(p->loc_tm[i], 1, 0, p->tm[i]);
        }
    if ((p->uniforms & NGL_U_COLOR) && NGL_CHANGED(p->color, s->color, 4)) {
        memcpy(p->color, s->color, sizeof p->color);
        gl.Uniform4fv(p->loc_color, 1, p->color);
    }
    if ((p->uniforms & NGL_U_ALPHAREF) && (force || p->alpharef != s->alpha_ref)) {
        p->alpharef = s->alpha_ref;
        gl.Uniform1f(p->loc_alpharef, p->alpharef);
    }
    if (p->uniforms & NGL_U_FOG) {
        const float fog[8] = {s->fog_color[0], s->fog_color[1], s->fog_color[2], s->fog_color[3],
                              s->fog_density, s->fog_start, s->fog_end, s->fog_scale};
        if (NGL_CHANGED(p->fog, fog, 8)) {
            memcpy(p->fog, fog, sizeof fog);
            gl.Uniform4fv(p->loc_fog_color, 1, p->fog);
            if (p->loc_fog_density >= 0) gl.Uniform1f(p->loc_fog_density, fog[4]);
            if (p->loc_fog_start >= 0) gl.Uniform1f(p->loc_fog_start, fog[5]);
            if (p->loc_fog_end >= 0) gl.Uniform1f(p->loc_fog_end, fog[6]);
            if (p->loc_fog_scale >= 0) gl.Uniform1f(p->loc_fog_scale, fog[7]);
        }
    }
    for (int i = 0; i < 2; i++) {
        if ((p->uniforms & (i ? NGL_U_ENV1 : NGL_U_ENV0)) && NGL_CHANGED(p->env[i], s->env_color[i], 4)) {
            memcpy(p->env[i], s->env_color[i], sizeof p->env[i]);
            gl.Uniform4fv(p->loc_env[i], 1, p->env[i]);
        }
        if ((p->uniforms & (i ? NGL_U_RGBSCALE1 : NGL_U_RGBSCALE0)) && (force || p->scales[i] != s->rgb_scale[i])) {
            p->scales[i] = s->rgb_scale[i];
            gl.Uniform1f(p->loc_rgbscale[i], p->scales[i]);
        }
        if ((p->uniforms & (i ? NGL_U_ALPHASCALE1 : NGL_U_ALPHASCALE0)) &&
            (force || p->scales[2 + i] != s->alpha_scale[i])) {
            p->scales[2 + i] = s->alpha_scale[i];
            gl.Uniform1f(p->loc_alphascale[i], p->scales[2 + i]);
        }
    }
    if (p->uniforms & NGL_U_LIGHTS) {
        // Same values GL4ES uploads (fpe.c realize_glenv), packed to detect changes.
        float v[16 + 8 * 24];
        int n = 0;
        memcpy(v + n, s->scene_color, 16); n += 4;
        v[n++] = s->shininess;
        v[n++] = s->material_alpha;
        memcpy(v + n, s->normal_matrix, 36); n += 9;
        v[n++] = 0.f;
        for (int i = 0; i < 8; i++) {
            if (!(p->key.light_mask >> i & 1)) continue;
            const float cutoff = s->light_spot_cutoff[i];
            if (!memcmp(&p->spot_old_cutoff[i], &cutoff, sizeof cutoff)) {  // GL4ES quirk, kept on purpose
                p->spot_old_cutoff[i] = cutoff;
                p->spot_cos[i] = cosf(cutoff * 3.1415926535f / 180.0f);
            }
            memcpy(v + n, s->light_position[i], 16); n += 4;
            memcpy(v + n, s->light_spot_direction[i], 12); n += 3;
            v[n++] = s->light_spot_exponent[i];
            v[n++] = p->spot_cos[i];
            memcpy(v + n, s->light_attenuation[i], 12); n += 3;
            memcpy(v + n, s->light_product[i], 48); n += 12;
        }
        if (NGL_CHANGED(p->lights, v, n)) {
            memcpy(p->lights, v, (size_t)n * sizeof(float));
            gl.Uniform4fv(p->loc_scene, 1, v);
            if (!p->key.pack_lights) {
                gl.Uniform1f(p->loc_shininess, v[4]);
                gl.Uniform1f(p->loc_mat_alpha, v[5]);
            }
            gl.UniformMatrix3fv(p->loc_normal_matrix, 1, 0, v + 6);
            if (p->key.pack_lights) {
                // Same per-light order as the packed GLSL layout: one call for all lights.
                float packed[4 + 8 * 24];
                packed[0] = v[4]; packed[1] = v[5]; packed[2] = packed[3] = 0.f;
                memcpy(packed + 4, v + 16, (size_t)(n - 16) * sizeof(float));
                gl.Uniform4fv(p->loc_packed, ngl_packed_light_vec4s(&p->key), packed);
                goto lights_done;
            }
            const float *l = v + 16;
            for (int i = 0; i < 8; i++) {
                if (!(p->key.light_mask >> i & 1)) continue;
                gl.Uniform4fv(p->loc_lpos[i], 1, l);
                if (p->loc_ldir[i] >= 0) gl.Uniform3fv(p->loc_ldir[i], 1, l + 4);
                if (p->loc_lexp[i] >= 0) gl.Uniform1f(p->loc_lexp[i], l[7]);
                if (p->loc_lcos[i] >= 0) gl.Uniform1f(p->loc_lcos[i], l[8]);
                for (int j = 0; j < 3; j++) {
                    if (p->loc_latt[i][j] >= 0) gl.Uniform1f(p->loc_latt[i][j], l[9 + j]);
                    if (p->loc_lprod[i][j] >= 0) gl.Uniform4fv(p->loc_lprod[i][j], 1, l + 12 + 4 * j);
                }
                l += 24;
            }
        }
    }
lights_done:;
#undef NGL_CHANGED
}

// ---- vertex streaming ----
typedef struct {
    const gl4es_cr_array *a;
    int loc, elem, src_stride;   // elem = packed bytes per vertex
    uint32_t offset;             // ring offset of vertex `base`
    int cached;
} ngl_attr;

static int ngl_type_size(int type) {
    return type == NGL_GL_FLOAT ? 4 : type == NGL_GL_UNSIGNED_BYTE ? 1 : 0;
}

static void ngl_copy_attr(uint8_t *dst, const ngl_attr *at, int first, int n) {
    const uint8_t *src = (const uint8_t *)at->a->pointer + (size_t)first * (size_t)at->src_stride;
    if (at->src_stride == at->elem) {
        memcpy(dst, src, (size_t)n * (size_t)at->elem);
        return;
    }
    const size_t ss = (size_t)at->src_stride;
#define NGL_GATHER(bytes) for (int i = 0; i < n; i++) memcpy(dst + (size_t)i * (bytes), src + (size_t)i * ss, (bytes))
    switch (at->elem) {
    case 4: NGL_GATHER(4); break;
    case 8: NGL_GATHER(8); break;
    case 12: NGL_GATHER(12); break;
    case 16: NGL_GATHER(16); break;
    default: for (int i = 0; i < n; i++) memcpy(dst + (size_t)i * at->elem, src + (size_t)i * ss, (size_t)at->elem);
    }
#undef NGL_GATHER
}

void native_gl_sync(void) {
    if (!native_gl_dirty) return;
    const uint64_t t0 = ngl.timing ? ngl_now_ns() : 0;
    gl.BindVertexArray(0);
    gl.BindBuffer(NGL_GL_ARRAY_BUFFER, ngl.gl4es_array_buffer);
    gl.UseProgram(ngl.gl4es_program);
    ngl.current = NULL;
    native_gl_dirty = 0;
    if (ngl.timing) { ngl.sync_ns += ngl_now_ns() - t0; ngl.syncs++; }
}

static void ngl_enter(const gl4es_cr_native_state *s) {
    if (native_gl_dirty) return;
    // First native draw since GL4ES last ran: remember its bindings.
    ngl.gl4es_program = s->program;
    ngl.gl4es_array_buffer = s->array_buffer;
    gl.BindVertexArray(ngl.vao);
    gl.BindBuffer(NGL_GL_ARRAY_BUFFER, ngl.buffer);
    native_gl_dirty = 1;
    ngl.current = NULL;
}

// Returns NGL_OK when the draw was issued natively. Any other result leaves
// the draw to GL4ES (the caller restores GL4ES bindings first).
static int ngl_draw(int mode, int count, int first, const uint16_t *indices) {
    if (!ngl.enabled) return NGL_R_DISABLED;
    uint64_t tmark = ngl.timing ? ngl_now_ns() : 0;
    const int guest_mode = mode;
    switch (mode) {  // GL4ES adjust_vertices + mode mapping
    case NGL_GL_TRIANGLES: count -= count % 3; break;
    case NGL_GL_TRIANGLE_STRIP: case NGL_GL_TRIANGLE_FAN: case NGL_GL_POLYGON: if (count < 3) count = 0; break;
    case NGL_GL_QUADS: count -= count % 4; break;
    case NGL_GL_QUAD_STRIP: count = count > 4 ? count - count % 2 : 0; break;
    default: return NGL_R_PRIMITIVE;
    }
    if (count <= 0) return NGL_R_EMPTY;
    if (mode == NGL_GL_QUAD_STRIP) mode = NGL_GL_TRIANGLE_STRIP;
    else if (mode == NGL_GL_POLYGON) mode = NGL_GL_TRIANGLE_FAN;
    else if (mode == NGL_GL_QUADS) {
        // GL4ES splits each quad (0,1,2,3) into (0,1,2) (0,2,3).
        static uint16_t *quad;
        static int quad_cap;
        const int out = count / 4 * 6;
        if (quad_cap < out) {
            free(quad);
            quad_cap = out * 2;
            quad = (uint16_t *)malloc((size_t)quad_cap * sizeof *quad);
            if (!quad) { quad_cap = 0; return NGL_R_RING; }
        }
        for (int i = 0, j = 0; i + 3 < count; i += 4, j += 6) {
            const uint16_t a = indices ? indices[i] : (uint16_t)(first + i);
            const uint16_t b = indices ? indices[i + 1] : (uint16_t)(first + i + 1);
            const uint16_t c = indices ? indices[i + 2] : (uint16_t)(first + i + 2);
            const uint16_t d = indices ? indices[i + 3] : (uint16_t)(first + i + 3);
            quad[j] = a; quad[j + 1] = b; quad[j + 2] = c;
            quad[j + 3] = a; quad[j + 4] = c; quad[j + 5] = d;
        }
        if (!indices && first + count > 0x10000) return NGL_R_PRIMITIVE;
        indices = quad;
        count = out;
        mode = NGL_GL_TRIANGLES;
    }
    gl4es_cr_native_state *s = &ngl.st;
    s->version = GL4ES_CR_BRIDGE_VERSION;
    s->struct_size = (int)sizeof *s;
    int r = ngl.prepare(s, guest_mode);
    if (r) return r;
    ngl_key key;
    r = ngl_key_build(s, &key);
    if (r) return r;
    key.pack_lights = (uint8_t)(ngl.pack_lights && key.lighting);
    // attributes (the position is always at[0])
    ngl_attr at[5];
    int nat = 0;
    {
        const gl4es_cr_array *v = &s->vertex;
        if (!v->enabled || v->type != NGL_GL_FLOAT || v->size < 2 || v->size > 4) return NGL_R_ARRAY;
        at[nat++] = (ngl_attr){v, NGL_A_VERTEX, v->size * 4, v->stride ? v->stride : v->size * 4, 0, 0};
        if (key.color_array) {
            const gl4es_cr_array *c = &s->color_array;
            const int ts = ngl_type_size(c->type);
            if (!ts || c->size < 3 || c->size > 4) return NGL_R_ARRAY;
            at[nat++] = (ngl_attr){c, NGL_A_COLOR, c->size * ts, c->stride ? c->stride : c->size * ts, 0, 0};
        }
        for (int i = 0; i < 2; i++) {
            if (!key.tex[i]) continue;
            const gl4es_cr_array *t = &s->texcoord[i];
            if (!t->enabled || t->type != NGL_GL_FLOAT || t->size < 2 || t->size > 4) return NGL_R_ARRAY;
            at[nat++] = (ngl_attr){t, NGL_A_TC0 + i, t->size * 4, t->stride ? t->stride : t->size * 4, 0, 0};
        }
        if (key.lighting) {  // GL4ES would use the current normal without the array; not mirrored
            const gl4es_cr_array *nm = &s->normal;
            if (!nm->enabled || nm->type != NGL_GL_FLOAT || nm->size != 3) return NGL_R_ARRAY;
            at[nat++] = (ngl_attr){nm, NGL_A_NORMAL, 12, nm->stride ? nm->stride : 12, 0, 0};
        }
    }
    NGL_MARK(NGL_SEG_PREPARE);
    // From here on GLES bindings change: GL4ES gets them back in native_gl_sync.
    ngl_enter(s);
    ngl_program *p = ngl_program_for(&key);
    if (!p || p->failed) return NGL_R_SHADER;
    NGL_MARK(NGL_SEG_PROGRAM);
    // vertex range
    int lo, hi;
    if (indices) {
        unsigned mn = 0xffff, mx = 0;
        for (int i = 0; i < count; i++) {
            const unsigned x = indices[i];
            mn = x < mn ? x : mn;
            mx = x > mx ? x : mx;
        }
        lo = (int)mn;
        hi = (int)mx;
    } else {
        lo = first;
        hi = first + count - 1;
    }
    const int n = hi - lo + 1;
    // Position cache: the locked vertex array is uploaded once per lock. Quake 3
    // and CoD only keep positions constant while locked (GL4ES' NB_LOCKVA makes
    // the same assumption); colors and texcoords are uploaded for every draw.
    ngl_attr *pos = &at[0];
    const int cacheable = ngl.position_cache && s->locked && s->lock_count > 0 &&
                          lo >= s->lock_first && hi < s->lock_first + s->lock_count;
    // v4: cache exactly the range the first draw of the lock uses (most locks
    // have one draw, so copying the whole lock range was wasted); later
    // stages hit when their index range lies inside it.
    const int hit = cacheable && ngl.poscache.valid && ngl.poscache.generation == ngl.lock_generation &&
                    ngl.poscache.frame == ngl.frame && ngl.poscache.pointer == pos->a->pointer &&
                    ngl.poscache.size == pos->a->size && ngl.poscache.stride == pos->a->stride &&
                    lo >= ngl.poscache.first && hi < ngl.poscache.first + ngl.poscache.count;
    const int pos_first = hit ? ngl.poscache.first : lo, pos_count = hit ? ngl.poscache.count : n;
    uint32_t total = 0, offs[5];
    for (int i = 0; i < nat; i++) {
        const uint32_t bytes = i == 0 ? (hit ? 0u : (uint32_t)pos_count * (uint32_t)pos->elem)
                                      : (uint32_t)n * (uint32_t)at[i].elem;
        offs[i] = total;
        total += (bytes + 15u) & ~15u;
    }
    const uint32_t index_off = total;
    const int ring_indices = indices && !ngl.index_data;
    if (ring_indices) total += ((uint32_t)count * 2u + 15u) & ~15u;
    if (!total) total = 16;
    const uint32_t base = ngl_ring_alloc(&ngl.ring, total, 64);
    if (base == UINT32_MAX) return NGL_R_RING;
    uint8_t *dst;
    static uint8_t *staging;
    static uint32_t staging_cap;
    if (ngl.upload == NGL_UPLOAD_PERSISTENT) dst = ngl.persistent + base;
    else if (ngl.upload == NGL_UPLOAD_MAP) {
        dst = (uint8_t *)gl.MapBufferRange(NGL_GL_ARRAY_BUFFER, base, total,
                                           NGL_GL_MAP_WRITE_BIT | NGL_GL_MAP_UNSYNCHRONIZED_BIT |
                                           NGL_GL_MAP_INVALIDATE_RANGE_BIT);
        if (!dst) { ngl_disable("glMapBufferRange failed"); return NGL_R_DISABLED; }
    } else {
        if (staging_cap < total) {
            free(staging);
            staging_cap = total * 2;
            staging = (uint8_t *)malloc(staging_cap);
            if (!staging) { staging_cap = 0; return NGL_R_RING; }
        }
        dst = staging;
    }
    if (hit) {
        pos->offset = ngl.poscache.offset + (uint32_t)(lo - pos_first) * (uint32_t)pos->elem;
        ngl.pos_hits++;
        if (ngl.verify && ngl.persistent) {  // the cached copy must still equal the guest array
            const uint8_t *cached = ngl.persistent + pos->offset;
            const uint8_t *src = (const uint8_t *)pos->a->pointer;
            for (int v = 0; v < n; v++)
                if (memcmp(cached + (size_t)v * pos->elem, src + (size_t)(lo + v) * pos->src_stride, (size_t)pos->elem)) {
                    ngl.verify_mismatch++;
                    break;
                }
        }
    } else {
        ngl_copy_attr(dst + offs[0], pos, pos_first, pos_count);
        pos->offset = base + offs[0] + (uint32_t)(lo - pos_first) * (uint32_t)pos->elem;
        if (cacheable) {
            ngl.poscache.valid = 1;
            ngl.poscache.generation = ngl.lock_generation;
            ngl.poscache.frame = ngl.frame;
            ngl.poscache.pointer = pos->a->pointer;
            ngl.poscache.size = pos->a->size;
            ngl.poscache.type = pos->a->type;
            ngl.poscache.stride = pos->a->stride;
            ngl.poscache.first = pos_first;
            ngl.poscache.count = pos_count;
            ngl.poscache.offset = base + offs[0];
        }
    }
    for (int i = 1; i < nat; i++) {
        ngl_copy_attr(dst + offs[i], &at[i], lo, n);
        at[i].offset = base + offs[i];
    }
    static uint16_t *cpu_ix;
    static int cpu_ix_cap;
    if (indices) {
        uint16_t *ix;
        if (ring_indices) ix = (uint16_t *)(dst + index_off);
        else {
            if (cpu_ix_cap < count) {
                free(cpu_ix);
                cpu_ix_cap = count * 2;
                cpu_ix = (uint16_t *)malloc((size_t)cpu_ix_cap * sizeof *cpu_ix);
                if (!cpu_ix) { cpu_ix_cap = 0; return NGL_R_RING; }
            }
            ix = cpu_ix;
        }
        const unsigned b = (unsigned)lo;
        for (int i = 0; i < count; i++) ix[i] = (uint16_t)(indices[i] - b);
    }
    if (ngl.upload == NGL_UPLOAD_MAP) gl.UnmapBuffer(NGL_GL_ARRAY_BUFFER);
    else if (ngl.upload == NGL_UPLOAD_SUBDATA) gl.BufferSubData(NGL_GL_ARRAY_BUFFER, base, total, dst);
    else if (ngl.flush_explicit) gl.FlushMappedBufferRange(NGL_GL_ARRAY_BUFFER, base, total);
    if (indices && !ring_indices)  // "ibodata": orphaned element buffer per draw
        gl.BufferData(NGL_GL_ELEMENT_ARRAY_BUFFER, (intptr_t)count * 2, cpu_ix, NGL_GL_STREAM_DRAW);
    if (ngl.timing) ngl.calls[NGL_C_UPLOAD]++;
    NGL_MARK(NGL_SEG_COPY);
    if (ngl.current != p) {
        gl.UseProgram(p->program);
        ngl.current = p;
    }
    ngl_upload_uniforms(p, s);
    NGL_MARK(NGL_SEG_UNIFORMS);
    unsigned want = 0;
    for (int i = 0; i < nat; i++) {
        const int norm = at[i].a->type == NGL_GL_UNSIGNED_BYTE;
        // Our VAO keeps its pointers: skip the call when nothing changed
        // (the cached locked positions repeat across the stages of a shader).
        ngl_vao_ptr *vp = &ngl.vao_ptr[at[i].loc];
        if (!vp->valid || vp->offset != at[i].offset || vp->size != at[i].a->size || vp->type != at[i].a->type ||
            vp->stride != at[i].elem) {
            gl.VertexAttribPointer((unsigned)at[i].loc, at[i].a->size, (GLenum_)at[i].a->type, (unsigned char)norm,
                                   at[i].elem, (const void *)(uintptr_t)at[i].offset);
            vp->valid = 1; vp->offset = at[i].offset; vp->size = at[i].a->size; vp->type = at[i].a->type;
            vp->stride = at[i].elem;
        }
        want |= 1u << at[i].loc;
    }
    for (int l = 0; l < 5; l++) {
        const unsigned bit = 1u << l;
        if ((want & bit) && !(ngl.vao_attribs & bit)) gl.EnableVertexAttribArray((unsigned)l);
        if (!(want & bit) && (ngl.vao_attribs & bit)) gl.DisableVertexAttribArray((unsigned)l);
    }
    ngl.vao_attribs = want;
    const int check = ngl.verify || ngl.checked_draws < NGL_CHECKED_DRAWS;
    if (check) while (gl.GetError()) {}
    NGL_MARK(NGL_SEG_ATTRIBS);
    const void *ix_ptr = (const void *)(uintptr_t)(ring_indices ? base + index_off : 0);
    if (indices && ngl.use_range)  // explicit range: the driver need not scan the indices
        gl.DrawRangeElements((GLenum_)mode, 0, (unsigned)(n - 1), count, NGL_GL_UNSIGNED_SHORT, ix_ptr);
    else if (indices) gl.DrawElements((GLenum_)mode, count, NGL_GL_UNSIGNED_SHORT, ix_ptr);
    else gl.DrawArrays((GLenum_)mode, 0, count);
    if (ngl.timing) ngl.calls[NGL_C_DRAW]++;
    NGL_MARK(NGL_SEG_DRAW);
    ngl.used_this_frame = 1;
    if (check) {
        ngl.checked_draws++;
        GLenum_ e = gl.GetError();
        if (e) {
            char why[64];
            snprintf(why, sizeof why, "GL error 0x%04x after a native draw", e);
            ngl_disable(why);
        }
    }
    return NGL_OK;
}


static void ngl_count(int reason) {
    if (reason == NGL_OK) ngl.native_draws++;
    else {
        ngl.fallback_draws++;
        ngl.reasons[reason < NGL_R_COUNT ? reason : 0]++;
    }
}

// ---- wrappers installed in the generated p_gl* slots ----
static void NGL_APIENTRY ngl_glDrawElements(int mode, int count, int type, void *indices) {
    const uint64_t t0 = ngl.timing ? ngl_now_ns() : 0;
    int r = type == NGL_GL_UNSIGNED_SHORT ? ngl_draw(mode, count, 0, (const uint16_t *)indices) : NGL_R_INDEX_TYPE;
    ngl_count(r);
    if (r == NGL_OK) {
        if (ngl.timing) { ngl.native_ns += ngl_now_ns() - t0; ngl.timed_native++; }
        return;
    }
    if (native_gl_dirty) native_gl_sync();
    const uint64_t t1 = ngl.timing ? ngl_now_ns() : 0;
    ngl.draw_elements(mode, count, type, indices);
    if (ngl.timing) { const uint64_t t2 = ngl_now_ns(); ngl.gl4es_ns += t2 - t0; ngl.gl4es_call_ns += t2 - t1; ngl.timed_gl4es++; }
}
static void NGL_APIENTRY ngl_glDrawRangeElementsEXT(int mode, int start, int end, int count, int type, void *indices) {
    const uint64_t t0 = ngl.timing ? ngl_now_ns() : 0;
    int r = type == NGL_GL_UNSIGNED_SHORT ? ngl_draw(mode, count, 0, (const uint16_t *)indices) : NGL_R_INDEX_TYPE;
    ngl_count(r);
    if (r == NGL_OK) {
        if (ngl.timing) { ngl.native_ns += ngl_now_ns() - t0; ngl.timed_native++; }
        return;
    }
    if (native_gl_dirty) native_gl_sync();
    const uint64_t t1 = ngl.timing ? ngl_now_ns() : 0;
    ngl.draw_range_ext(mode, start, end, count, type, indices);
    if (ngl.timing) { const uint64_t t2 = ngl_now_ns(); ngl.gl4es_ns += t2 - t0; ngl.gl4es_call_ns += t2 - t1; ngl.timed_gl4es++; }
}
static void NGL_APIENTRY ngl_glDrawRangeElements(int mode, int start, int end, int count, int type, void *indices) {
    const uint64_t t0 = ngl.timing ? ngl_now_ns() : 0;
    int r = type == NGL_GL_UNSIGNED_SHORT ? ngl_draw(mode, count, 0, (const uint16_t *)indices) : NGL_R_INDEX_TYPE;
    ngl_count(r);
    if (r == NGL_OK) {
        if (ngl.timing) { ngl.native_ns += ngl_now_ns() - t0; ngl.timed_native++; }
        return;
    }
    if (native_gl_dirty) native_gl_sync();
    const uint64_t t1 = ngl.timing ? ngl_now_ns() : 0;
    ngl.draw_range(mode, start, end, count, type, indices);
    if (ngl.timing) { const uint64_t t2 = ngl_now_ns(); ngl.gl4es_ns += t2 - t0; ngl.gl4es_call_ns += t2 - t1; ngl.timed_gl4es++; }
}
static void NGL_APIENTRY ngl_glDrawArrays(int mode, int first, int count) {
    const uint64_t t0 = ngl.timing ? ngl_now_ns() : 0;
    int r = ngl_draw(mode, count, first, NULL);
    ngl_count(r);
    if (r == NGL_OK) {
        if (ngl.timing) { ngl.native_ns += ngl_now_ns() - t0; ngl.timed_native++; }
        return;
    }
    if (native_gl_dirty) native_gl_sync();
    const uint64_t t1 = ngl.timing ? ngl_now_ns() : 0;
    ngl.draw_arrays(mode, first, count);
    if (ngl.timing) { const uint64_t t2 = ngl_now_ns(); ngl.gl4es_ns += t2 - t0; ngl.gl4es_call_ns += t2 - t1; ngl.timed_gl4es++; }
}
static void NGL_APIENTRY ngl_glLockArraysEXT(int first, int count) {
    ngl.lock_generation++;
    if (native_gl_dirty && ngl.lock_sync) native_gl_sync();
    ngl.lock(first, count);
}
static void NGL_APIENTRY ngl_glUnlockArraysEXT(void) {
    ngl.lock_generation++;
    if (native_gl_dirty && ngl.lock_sync) native_gl_sync();
    ngl.unlock();
}

void native_gl_frame(uint64_t now_ms) {
    if (!ngl.enabled && !native_gl_dirty) return;
    if (native_gl_dirty) native_gl_sync();
    if (ngl.used_this_frame) {
        const uint64_t t0 = ngl.timing ? ngl_now_ns() : 0;
        void *sync = gl.FenceSync(NGL_GL_SYNC_GPU_COMMANDS_COMPLETE, 0);
        if (sync && !ngl_ring_frame_end(&ngl.ring, (uint64_t)(uintptr_t)sync)) gl.DeleteSync(sync);
        ngl.used_this_frame = 0;
        if (ngl.timing) ngl.fence_ns += ngl_now_ns() - t0;
    }
    ngl.frame++;
    ngl.frames++;
    ngl.poscache.valid = 0;
    if (!ngl.stats) return;
    if (!ngl.stats_start_ms) { ngl.stats_start_ms = now_ms; return; }
    if (now_ms - ngl.stats_start_ms < 5000) return;
    char reasons[512] = "";
    size_t len = 0;
    for (int i = 1; i < NGL_R_COUNT; i++)
        if (ngl.reasons[i] && len < sizeof reasons - 40)
            len += (size_t)snprintf(reasons + len, sizeof reasons - len, " %s=%llu", ngl_reason_name(i),
                                    (unsigned long long)ngl.reasons[i]);
    ngl_log("stats: native=%llu gl4es=%llu programs=%d compiles=%llu pos_hits=%llu ring_waits=%llu ring_fails=%llu"
            " ring_mb=%.1f verify_mismatch=%llu fallback:%s",
            (unsigned long long)ngl.native_draws, (unsigned long long)ngl.fallback_draws, ngl.program_count,
            (unsigned long long)ngl.compiles, (unsigned long long)ngl.pos_hits,
            (unsigned long long)ngl.ring.waits, (unsigned long long)ngl.ring.fails,
            (double)ngl.ring.bytes / 1048576.0, (unsigned long long)ngl.verify_mismatch, reasons);
    if (ngl.timing) {
        const double nd = ngl.timed_native ? (double)ngl.timed_native : 1.0, fr = ngl.frames ? (double)ngl.frames : 1.0;
        const double gd = ngl.timed_gl4es ? (double)ngl.timed_gl4es : 1.0;
#define US(x) ((double)(x) / 1000.0)
        ngl_log("timing: native %.2f us/draw (%llu) = prepare %.2f + program %.2f + copy %.2f + uniforms %.2f"
                " + attribs %.2f + draw %.2f; gl4es %.2f us/draw (%llu; its own call %.2f)",
                US(ngl.native_ns) / nd, (unsigned long long)ngl.timed_native,
                US(ngl.seg_ns[NGL_SEG_PREPARE]) / nd, US(ngl.seg_ns[NGL_SEG_PROGRAM]) / nd,
                US(ngl.seg_ns[NGL_SEG_COPY]) / nd, US(ngl.seg_ns[NGL_SEG_UNIFORMS]) / nd,
                US(ngl.seg_ns[NGL_SEG_ATTRIBS]) / nd, US(ngl.seg_ns[NGL_SEG_DRAW]) / nd,
                US(ngl.gl4es_ns) / gd, (unsigned long long)ngl.timed_gl4es, US(ngl.gl4es_call_ns) / gd);
        ngl_log("timing calls/draw: uniform %.2f attrib_ptr %.2f attrib_enable %.2f use_program %.3f bind_vao %.3f"
                " bind_buffer %.3f; per frame: native draws %.1f, native %.3f ms, syncs %.2f (%.1f us),"
                " fence %.1f us, fence waits %.1f us, frames %llu",
                (double)ngl.calls[NGL_C_UNIFORM] / nd, (double)ngl.calls[NGL_C_ATTRIB_PTR] / nd,
                (double)ngl.calls[NGL_C_ATTRIB_ENABLE] / nd, (double)ngl.calls[NGL_C_USE_PROGRAM] / nd,
                (double)ngl.calls[NGL_C_BIND_VAO] / nd, (double)ngl.calls[NGL_C_BIND_BUFFER] / nd,
                nd / fr, US(ngl.native_ns) / 1000.0 / fr, (double)ngl.syncs / fr, US(ngl.sync_ns) / fr,
                US(ngl.fence_ns) / fr, US(ngl.wait_ns) / fr, (unsigned long long)ngl.frames);
#undef US
    }
    ngl.native_ns = ngl.gl4es_ns = ngl.timed_native = ngl.timed_gl4es = 0;
    memset(ngl.seg_ns, 0, sizeof ngl.seg_ns);
    memset(ngl.calls, 0, sizeof ngl.calls);
    ngl.sync_ns = ngl.syncs = ngl.fence_ns = ngl.wait_ns = ngl.frames = ngl.gl4es_call_ns = 0;
    ngl.native_draws = ngl.fallback_draws = ngl.pos_hits = 0;
    memset(ngl.reasons, 0, sizeof ngl.reasons);
    ngl.ring.waits = ngl.ring.fails = ngl.ring.bytes = 0;
    ngl.stats_start_ms = now_ms;
}

// ---- startup ----
static int ngl_has_ext(const char *exts, const char *name) {
    if (!exts) return 0;
    const size_t n = strlen(name);
    for (const char *p = exts; (p = strstr(p, name)); p += n)
        if ((p == exts || p[-1] == ' ') && (p[n] == ' ' || !p[n])) return 1;
    return 0;
}

// Decide and set up the native path. config: NULL/"" = off; otherwise words:
// "1"/"on", "verify", "persistent"/"map"/"subdata", "flush", "range", "ibodata",
// "nouniformcache", "nocache", "nostats", "timing" (see the guide).
// Returns 1 when enabled; why receives the reason in every case.
int native_gl_setup(void *(*getproc)(const char *), gl4es_cr_native_prepare_fn prepare,
                    const char *config, char *why, size_t why_cap) {
    memset(&ngl, 0, sizeof ngl);
    native_gl_dirty = 0;
    if (!config || !*config || config[0] == '0') { snprintf(why, why_cap, "not requested"); return 0; }
    ngl.verify = strstr(config, "verify") != NULL;
    ngl.position_cache = strstr(config, "nocache") == NULL;
    ngl.stats = strstr(config, "nostats") == NULL;
    ngl.timing = strstr(config, "timing") != NULL;
    ngl.use_range = strstr(config, "norange") == NULL;   // default since v4
    ngl.pack_lights = strstr(config, "nopack") == NULL;  // default since v4
    // GL4ES' lock/unlock only touch its own vao fields unless its VBO modes 2/3 are on.
    ngl.lock_sync = strstr(config, "locksync") != NULL || (getenv("LIBGL_USEVBO") && atoi(getenv("LIBGL_USEVBO")) > 1);
    ngl.index_data = strstr(config, "ibodata") != NULL;
    ngl.flush_explicit = strstr(config, "flush") != NULL;
    ngl.uniform_cache = strstr(config, "nouniformcache") == NULL;
    ngl.upload = strstr(config, "subdata") ? NGL_UPLOAD_SUBDATA : strstr(config, " map") || !strncmp(config, "map", 3)
                     ? NGL_UPLOAD_MAP : NGL_UPLOAD_PERSISTENT;
    if (!prepare) { snprintf(why, why_cap, "GL4ES lacks the native bridge (build without --native-gl patch)"); return 0; }
    ngl.prepare = prepare;
    {   // bridge version probe: a NULL-safe call with a wrong version must fail closed
        gl4es_cr_native_state probe = {0};
        probe.version = GL4ES_CR_BRIDGE_VERSION + 1000;
        probe.struct_size = (int)sizeof probe;
        if (prepare(&probe, NGL_GL_TRIANGLES) != NGL_R_BRIDGE_VERSION) {
            snprintf(why, why_cap, "GL4ES bridge version mismatch");
            return 0;
        }
    }
#define NGL_LOAD(ret, name, args) gl.name = (ngl_pfn_##name)getproc("gl" #name);
    NGL_FUNCS(NGL_LOAD)
#undef NGL_LOAD
#define NGL_CHECK(ret, name, args) if (!gl.name) { snprintf(why, why_cap, "missing gl" #name); return 0; }
    NGL_FUNCS(NGL_CHECK)
#undef NGL_CHECK
    const char *version = (const char *)gl.GetString(NGL_GL_VERSION);
    int major = 0;
    if (!version || sscanf(version, "OpenGL ES %d", &major) != 1 || major < 3) {
        snprintf(why, why_cap, "context is not OpenGL ES 3 (%s)", version ? version : "no version");
        return 0;
    }
    const char *exts = (const char *)gl.GetString(NGL_GL_EXTENSIONS);
    gl.BufferStorageEXT = (ngl_pfn_BufferStorageEXT)getproc("glBufferStorageEXT");
    if (ngl.upload == NGL_UPLOAD_PERSISTENT && (!gl.BufferStorageEXT || !ngl_has_ext(exts, "GL_EXT_buffer_storage")))
        ngl.upload = NGL_UPLOAD_MAP;
    while (gl.GetError()) {}
    // Save what GL4ES has bound, create our objects, restore.
    int prev_vao = 0, prev_array = 0, prev_program = 0;
    gl.GetIntegerv(0x85B5 /* GL_VERTEX_ARRAY_BINDING */, &prev_vao);
    gl.GetIntegerv(0x8894 /* GL_ARRAY_BUFFER_BINDING */, &prev_array);
    gl.GetIntegerv(0x8B8D /* GL_CURRENT_PROGRAM */, &prev_program);
    gl.GenVertexArrays(1, &ngl.vao);
    gl.GenBuffers(1, &ngl.buffer);
    gl.BindVertexArray(ngl.vao);
    gl.BindBuffer(NGL_GL_ARRAY_BUFFER, ngl.buffer);
    gl.BindBuffer(NGL_GL_ELEMENT_ARRAY_BUFFER, ngl.buffer);  // VAO state: indices share the ring
    if (ngl.upload == NGL_UPLOAD_PERSISTENT) {
        const unsigned coherency = ngl.flush_explicit ? 0u : (unsigned)NGL_GL_MAP_COHERENT_BIT;
        gl.BufferStorageEXT(NGL_GL_ARRAY_BUFFER, NGL_RING_BYTES, NULL,
                            NGL_GL_MAP_WRITE_BIT | NGL_GL_MAP_PERSISTENT_BIT | coherency);
        ngl.persistent = (uint8_t *)gl.MapBufferRange(NGL_GL_ARRAY_BUFFER, 0, NGL_RING_BYTES,
                                                      NGL_GL_MAP_WRITE_BIT | NGL_GL_MAP_PERSISTENT_BIT | coherency |
                                                      (ngl.flush_explicit ? (unsigned)NGL_GL_MAP_FLUSH_EXPLICIT_BIT : 0u));
        if (!ngl.persistent || gl.GetError()) {
            // A fresh buffer name: storage is immutable once allocated.
            ngl.persistent = NULL;
            ngl.upload = NGL_UPLOAD_MAP;
            gl.BindVertexArray(0);
            unsigned old = ngl.buffer;
            (void)old;
            gl.GenBuffers(1, &ngl.buffer);
            gl.BindVertexArray(ngl.vao);
            gl.BindBuffer(NGL_GL_ARRAY_BUFFER, ngl.buffer);
            gl.BindBuffer(NGL_GL_ELEMENT_ARRAY_BUFFER, ngl.buffer);
        }
    }
    if (ngl.upload != NGL_UPLOAD_PERSISTENT) { gl.BufferData(NGL_GL_ARRAY_BUFFER, NGL_RING_BYTES, NULL, NGL_GL_STREAM_DRAW); ngl.flush_explicit = 0; }
    if (ngl.index_data) {  // separate element buffer, re-specified (orphaned) by every indexed draw
        gl.GenBuffers(1, &ngl.index_buffer);
        gl.BindBuffer(NGL_GL_ELEMENT_ARRAY_BUFFER, ngl.index_buffer);
    }
    gl.BindVertexArray((unsigned)prev_vao);
    gl.BindBuffer(NGL_GL_ARRAY_BUFFER, (unsigned)prev_array);
    GLenum_ err = gl.GetError();
    if (err) { snprintf(why, why_cap, "GL error 0x%04x creating the streaming buffer", err); return 0; }
    ngl_ring_init(&ngl.ring, NGL_RING_BYTES, ngl_poll, ngl_release, NULL);
    // A representative program must compile and link on this driver.
    ngl_key probe_key;
    memset(&probe_key, 0, sizeof probe_key);
    probe_key.tex[0] = 1; probe_key.tex[1] = 1;
    probe_key.color_array = 1; probe_key.alpha_test = 1; probe_key.alpha_func = 5;
    probe_key.fog = 1; probe_key.fog_mode = NGL_FPE_FOG_LINEAR;
    ngl_program *p = ngl_program_for(&probe_key);
    gl.UseProgram((unsigned)prev_program);
    ngl.current = NULL;
    if (!p || p->failed) { snprintf(why, why_cap, "probe shader failed to build"); return 0; }
    while (gl.GetError()) {}
    ngl.enabled = 1;
    if (ngl.timing) ngl_install_counters();
    snprintf(why, why_cap, "%s, upload=%s%s, ring=%u MB%s%s%s%s%s%s", version,
             ngl.upload == NGL_UPLOAD_PERSISTENT ? "persistent" : ngl.upload == NGL_UPLOAD_MAP ? "map" : "subdata",
             ngl.flush_explicit ? "+flush" : "", NGL_RING_BYTES >> 20, ngl.position_cache ? ", position cache" : "",
             ngl.verify ? ", verify" : "", ngl.use_range ? ", range" : ", norange", ngl.index_data ? ", ibodata" : "",
             ngl.uniform_cache ? "" : ", nouniformcache", ngl.timing ? ", timing" : "");
    {
        size_t len = strlen(why);
        snprintf(why + len, why_cap - len, "%s%s", ngl.pack_lights ? ", packed lights" : "", ngl.lock_sync ? ", locksync" : "");
    }
    return 1;
}

static void ngl_wrap(const native_gl_slot *slots, int count) {
    for (int i = 0; i < count; i++) {
        void **slot = slots[i].slot;
        const char *n = slots[i].name;
        if (!*slot) continue;
#define NGL_SWAP(name, field, type) \
        if (!strcmp(n, #name)) { ngl.field = (type)*slot; *slot = (void *)ngl_##name; continue; }
        NGL_SWAP(glDrawElements, draw_elements, pfn_draw_elements)
        NGL_SWAP(glDrawArrays, draw_arrays, pfn_draw_arrays)
        NGL_SWAP(glDrawRangeElements, draw_range, pfn_draw_range)
        NGL_SWAP(glDrawRangeElementsEXT, draw_range_ext, pfn_draw_range)
        NGL_SWAP(glLockArraysEXT, lock, pfn_lock)
        NGL_SWAP(glUnlockArraysEXT, unlock, pfn_unlock)
#undef NGL_SWAP
    }
}

#ifndef NGL_HOST_TEST
extern int gl4es_cr_native_prepare(gl4es_cr_native_state *state, int mode) __attribute__((weak));
extern const char *files_home_dir;

void native_gl_install(const native_gl_slot *slots, int count) {
    char config[128] = "";
    const char *env = getenv("CODRECOMP_NATIVE_GL");
    if (env) snprintf(config, sizeof config, "%s", env);
    else if (files_home_dir) {
        char path[4096];
        snprintf(path, sizeof path, "%s/native_gl", files_home_dir);
        FILE *f = fopen(path, "rb");
        if (f) {
            size_t n = fread(config, 1, sizeof config - 1, f);
            config[n] = 0;
            fclose(f);
            if (!n) snprintf(config, sizeof config, "1");  // an empty marker file means on
        }
    }
    char why[256];
    if (native_gl_setup(SDL_GL_GetProcAddress, gl4es_cr_native_prepare, config, why, sizeof why)) {
        ngl_wrap(slots, count);
        if (!ngl.draw_elements || !ngl.draw_arrays) {
            ngl.enabled = 0;
            ngl_log("path=gl4es (native requested, but draw entry points were not resolved)");
            return;
        }
        ngl_log("path=native GLES3 for supported draws, GL4ES for the rest (%s)", why);
    } else {
        ngl_log("path=gl4es (%s)", why);
    }
}
#else
// Host tests drive the same wrappers.
void native_gl_test_wrap(const native_gl_slot *slots, int count) { ngl_wrap(slots, count); }
int native_gl_test_enabled(void) { return ngl.enabled; }
uint64_t native_gl_test_native_draws(void) { return ngl.native_draws; }
uint64_t native_gl_test_reason(int r) { return ngl.reasons[r]; }
#endif
#endif
