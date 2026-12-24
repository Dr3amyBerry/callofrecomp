// Offline pixel-equivalence and CPU check of the native GLES3 draw path
// against GL4ES, on the PC (Windows) through ANGLE (libEGL/libGLESv2, an
// OpenGL ES 3 implementation shipped with Chromium/Electron apps).
//
// The same fixed-function call sequence (modelled on CoD's stage iterator:
// locked client arrays, multi-pass depth EQUAL, lightmap/multitexture
// blending, alpha test, fog, texenv modes incl. COMBINE with RGB_SCALE,
// texture matrix, 2D ortho, polygon offset, and draws the native path must
// covers by mirroring GL4ES' conversions (GL_QUADS, GL_POLYGON) and
// fixed-function lighting (directional, positional with attenuation, spot,
// local viewer, specular), plus glBegin/glEnd which stays on GL4ES) is rendered:
//   A) GL4ES only (as the APK does today);
//   B) through the native path wrappers (native_gl.c, NGL_HOST_TEST), with
//      GL4ES (patched with gl4es-native-bridge) as fallback;
// then both framebuffers are read back and compared. A third run repeats
// each path many times to compare CPU time per draw.
//
// Build: tests/test_native_gl.py (needs a host GL4ES build with the bridge
// patch and ANGLE DLLs; skips otherwise). Usage:
//   native_gl_angle_check <dir with libEGL.dll> [bench frames] [out.ppm prefix]
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "native_gl.h"
#include "native_gl_bridge.h"

// ---- EGL (dynamically loaded) ----
typedef void *EGLDisplay, *EGLConfig, *EGLSurface, *EGLContext;
typedef int EGLint;
#define EGL_NONE 0x3038
#define EGL_RED_SIZE 0x3024
#define EGL_GREEN_SIZE 0x3023
#define EGL_BLUE_SIZE 0x3022
#define EGL_ALPHA_SIZE 0x3021
#define EGL_DEPTH_SIZE 0x3025
#define EGL_STENCIL_SIZE 0x3026
#define EGL_SURFACE_TYPE 0x3033
#define EGL_PBUFFER_BIT 0x0001
#define EGL_RENDERABLE_TYPE 0x3040
#define EGL_OPENGL_ES2_BIT 0x0004
#define EGL_WIDTH 0x3057
#define EGL_HEIGHT 0x3056
#define EGL_CONTEXT_CLIENT_VERSION 0x3098
static void *(*p_eglGetProcAddress)(const char *);
static EGLDisplay (*p_eglGetDisplay)(void *);
static unsigned (*p_eglInitialize)(EGLDisplay, EGLint *, EGLint *);
static unsigned (*p_eglChooseConfig)(EGLDisplay, const EGLint *, EGLConfig *, EGLint, EGLint *);
static EGLSurface (*p_eglCreatePbufferSurface)(EGLDisplay, EGLConfig, const EGLint *);
static EGLContext (*p_eglCreateContext)(EGLDisplay, EGLConfig, EGLContext, const EGLint *);
static unsigned (*p_eglMakeCurrent)(EGLDisplay, EGLSurface, EGLSurface, EGLContext);
static HMODULE gles_lib;

#define W 256
#define H 256

// "Null driver" for the CPU benchmark: the GLES calls that do the driver's
// heavy work (draws and buffer uploads) can be turned into no-ops, so the
// timing compares the GL4ES layer with the native layer, not ANGLE/D3D.
static int null_driver;
static void (*real_DrawElements)(unsigned, int, unsigned, const void *);
static void (*real_DrawArrays)(unsigned, int, int);
static void (*real_BufferSubData)(unsigned, intptr_t, intptr_t, const void *);
static void tramp_DrawElements(unsigned m, int c, unsigned t, const void *p) { if (!null_driver) real_DrawElements(m, c, t, p); }
static void tramp_DrawArrays(unsigned m, int f, int c) { if (!null_driver) real_DrawArrays(m, f, c); }
static void tramp_BufferSubData(unsigned t, intptr_t o, intptr_t n, const void *d) { if (!null_driver) real_BufferSubData(t, o, n, d); }

static void *getproc(const char *name) {
    void *p = p_eglGetProcAddress(name);
    if (!p) p = (void *)GetProcAddress(gles_lib, name);
    if (p && !strcmp(name, "glDrawElements")) { *(void **)&real_DrawElements = p; return (void *)tramp_DrawElements; }
    if (p && !strcmp(name, "glDrawArrays")) { *(void **)&real_DrawArrays = p; return (void *)tramp_DrawArrays; }
    if (p && !strcmp(name, "glBufferSubData")) { *(void **)&real_BufferSubData = p; return (void *)tramp_BufferSubData; }
    return p;
}
static void fbsize(int *w, int *h) { *w = W; *h = H; }

// GL4ES init API (include/gl4esinit.h)
void set_getprocaddress(void *(*new_proc_address)(const char *));
void set_getmainfbsize(void (*new_getMainFBSize)(int *width, int *height));
void initialize_gl4es(void);
void *gl4es_GetProcAddress(const char *name);
int gl4es_cr_native_prepare(gl4es_cr_native_state *state, int mode);

// test hooks exported by native_gl.c under NGL_HOST_TEST
int native_gl_setup(void *(*getproc)(const char *), gl4es_cr_native_prepare_fn prepare,
                    const char *config, char *why, size_t why_cap);
void native_gl_test_wrap(const native_gl_slot *slots, int count);
uint64_t native_gl_test_native_draws(void);
uint64_t native_gl_test_reason(int r);

// ---- the GL 1.x entry points, resolved from GL4ES ----
#define GLFUNCS(X) \
    X(void, Enable, (unsigned)) X(void, Disable, (unsigned)) \
    X(void, EnableClientState, (unsigned)) X(void, DisableClientState, (unsigned)) \
    X(void, VertexPointer, (int, unsigned, int, const void *)) \
    X(void, ColorPointer, (int, unsigned, int, const void *)) \
    X(void, TexCoordPointer, (int, unsigned, int, const void *)) \
    X(void, NormalPointer, (unsigned, int, const void *)) \
    X(void, ClientActiveTexture, (unsigned)) X(void, ActiveTexture, (unsigned)) \
    X(void, BindTexture, (unsigned, unsigned)) \
    X(void, TexImage2D, (unsigned, int, int, int, int, int, unsigned, unsigned, const void *)) \
    X(void, TexParameteri, (unsigned, unsigned, int)) \
    X(void, TexEnvi, (unsigned, unsigned, int)) X(void, TexEnvf, (unsigned, unsigned, float)) \
    X(void, TexEnvfv, (unsigned, unsigned, const float *)) \
    X(void, BlendFunc, (unsigned, unsigned)) X(void, DepthFunc, (unsigned)) X(void, DepthMask, (unsigned char)) \
    X(void, AlphaFunc, (unsigned, float)) X(void, CullFace, (unsigned)) X(void, PolygonOffset, (float, float)) \
    X(void, Fogi, (unsigned, int)) X(void, Fogf, (unsigned, float)) X(void, Fogfv, (unsigned, const float *)) \
    X(void, Color4f, (float, float, float, float)) X(void, Color4ubv, (const unsigned char *)) \
    X(void, MatrixMode, (unsigned)) X(void, LoadMatrixf, (const float *)) X(void, LoadIdentity, (void)) \
    X(void, Ortho, (double, double, double, double, double, double)) \
    X(void, Translatef, (float, float, float)) X(void, Scalef, (float, float, float)) \
    X(void, Viewport, (int, int, int, int)) X(void, ClearColor, (float, float, float, float)) \
    X(void, Clear, (unsigned)) X(void, ClearDepthf, (float)) \
    X(void, LockArraysEXT, (int, int)) X(void, UnlockArraysEXT, (void)) \
    X(void, DrawElements, (unsigned, int, unsigned, const void *)) X(void, DrawArrays, (unsigned, int, int)) \
    X(void, Begin, (unsigned)) X(void, End, (void)) X(void, Vertex3f, (float, float, float)) \
    X(void, TexCoord2f, (float, float)) X(void, Lightfv, (unsigned, unsigned, const float *)) \
    X(void, Normal3f, (float, float, float)) X(void, Lightf, (unsigned, unsigned, float)) \
    X(void, LightModelfv, (unsigned, const float *)) X(void, LightModeli, (unsigned, int)) \
    X(void, Materialfv, (unsigned, unsigned, const float *)) X(void, Materialf, (unsigned, unsigned, float)) \
    X(void, ReadPixels, (int, int, int, int, unsigned, unsigned, void *)) X(void, Finish, (void))
#define DECL(ret, name, args) static ret (*gl##name) args;
GLFUNCS(DECL)
#undef DECL

// Calls GL4ES handles without touching GLES program/VAO/array buffer go
// straight through; the others sync first, exactly like the generated thunks.
static int native_mode;
#define SYNC() do { if (native_mode && native_gl_dirty) native_gl_sync(); } while (0)

// ---- scene data ----
#define GRID 24
#define NV ((GRID + 1) * (GRID + 1))
#define NI (GRID * GRID * 6)
static float xyz4[NV][4], xyz3s[NV][4];  // vec4 tight; vec3 with stride 16
static unsigned char rgba[NV][4];
static float st0[NV][2], st1[NV][2], st_pad[NV][4];
static uint16_t idx[NI];

static void make_mesh(void) {
    int v = 0;
    for (int y = 0; y <= GRID; y++)
        for (int x = 0; x <= GRID; x++, v++) {
            float fx = (float)x / GRID * 2.f - 1.f, fy = (float)y / GRID * 2.f - 1.f;
            float z = 0.25f * sinf(fx * 3.1f) * cosf(fy * 2.3f);
            xyz4[v][0] = fx; xyz4[v][1] = fy; xyz4[v][2] = z; xyz4[v][3] = 1.f;
            xyz3s[v][0] = fx * 0.8f; xyz3s[v][1] = fy * 0.8f; xyz3s[v][2] = z - 0.2f; xyz3s[v][3] = 12345.f;
            rgba[v][0] = (unsigned char)(x * 255 / GRID);
            rgba[v][1] = (unsigned char)(y * 255 / GRID);
            rgba[v][2] = (unsigned char)(255 - x * 7);
            rgba[v][3] = (unsigned char)((x + y) * 255 / (2 * GRID));
            st0[v][0] = (float)x / 6.f; st0[v][1] = (float)y / 6.f;
            st1[v][0] = (float)x / GRID; st1[v][1] = (float)y / GRID;
            st_pad[v][0] = (float)x / 9.f; st_pad[v][1] = (float)y / 5.f; st_pad[v][2] = 7.f; st_pad[v][3] = 9.f;
        }
    int i = 0;
    for (int y = 0; y < GRID; y++)
        for (int x = 0; x < GRID; x++) {
            uint16_t a = (uint16_t)(y * (GRID + 1) + x), b = (uint16_t)(a + 1);
            uint16_t c = (uint16_t)(a + GRID + 1), d = (uint16_t)(c + 1);
            idx[i++] = a; idx[i++] = b; idx[i++] = c;
            idx[i++] = b; idx[i++] = d; idx[i++] = c;
        }
}

static void upload_textures(void) {
    static unsigned char img[64 * 64 * 4];
    // 1: RGBA checker with alpha ramp
    for (int y = 0; y < 64; y++)
        for (int x = 0; x < 64; x++) {
            unsigned char *p = img + (y * 64 + x) * 4;
            int c = ((x >> 3) ^ (y >> 3)) & 1;
            p[0] = (unsigned char)(c ? 230 : 40); p[1] = (unsigned char)(x * 4); p[2] = (unsigned char)(y * 4);
            p[3] = (unsigned char)((x * 4 + y * 2) & 255);
        }
    SYNC(); glBindTexture(0x0DE1, 1);
    SYNC(); glTexImage2D(0x0DE1, 0, 0x1908, 64, 64, 0, 0x1908, 0x1401, img);
    SYNC(); glTexParameteri(0x0DE1, 0x2801, 0x2601);
    SYNC(); glTexParameteri(0x0DE1, 0x2800, 0x2601);
    // 2: RGB lightmap
    for (int i = 0; i < 32 * 32; i++) {
        img[i * 3] = (unsigned char)(128 + (i % 32) * 3); img[i * 3 + 1] = (unsigned char)(200 - (i / 32) * 4);
        img[i * 3 + 2] = (unsigned char)(90 + (i * 7) % 120);
    }
    glBindTexture(0x0DE1, 2);
    SYNC(); glTexImage2D(0x0DE1, 0, 0x1907, 32, 32, 0, 0x1907, 0x1401, img);
    SYNC(); glTexParameteri(0x0DE1, 0x2801, 0x2601);
    SYNC(); glTexParameteri(0x0DE1, 0x2802, 0x812F);
    SYNC(); glTexParameteri(0x0DE1, 0x2803, 0x812F);
    // 3: LUMINANCE, 4: ALPHA, 5: RGBA noise (nearest)
    for (int i = 0; i < 16 * 16; i++) img[i] = (unsigned char)((i * 37) & 255);
    glBindTexture(0x0DE1, 3);
    SYNC(); glTexImage2D(0x0DE1, 0, 0x1909, 16, 16, 0, 0x1909, 0x1401, img);
    SYNC(); glTexParameteri(0x0DE1, 0x2801, 0x2600);
    glBindTexture(0x0DE1, 4);
    SYNC(); glTexImage2D(0x0DE1, 0, 0x1906, 16, 16, 0, 0x1906, 0x1401, img);
    SYNC(); glTexParameteri(0x0DE1, 0x2801, 0x2601);
    unsigned s = 99;
    for (int i = 0; i < 32 * 32 * 4; i++) { s = s * 1103515245u + 12345u; img[i] = (unsigned char)(s >> 16); }
    glBindTexture(0x0DE1, 5);
    SYNC(); glTexImage2D(0x0DE1, 0, 0x1908, 32, 32, 0, 0x1908, 0x1401, img);
    SYNC(); glTexParameteri(0x0DE1, 0x2801, 0x2600);
    SYNC(); glTexParameteri(0x0DE1, 0x2800, 0x2600);
}

static const float persp[16] = {1.5f, 0, 0, 0, 0, 1.5f, 0, 0, 0, 0, -1.02f, -1, 0, 0, -0.202f, 0};

static void modelview(float angle, float tz) {
    const float c = cosf(angle), s = sinf(angle);
    const float m[16] = {c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0.1f, -0.05f, tz, 1};
    glMatrixMode(0x1700);
    glLoadMatrixf(m);
}

static int scene_draws, tile_index;
// Each case gets its own 64x64 tile so no pass hides another.
static void next_tile(void) {
    const int k = tile_index++;
    glViewport((k % 4) * 64, (k / 4) * 64, 64, 64);
}
#define DRAW_E() do { glDrawElements(4, NI, 0x1403, idx); scene_draws++; } while (0)

static void scene(void) {
    SYNC(); glViewport(0, 0, W, H);
    SYNC(); glClearColor(0.1f, 0.2f, 0.3f, 1.f);
    SYNC(); glClearDepthf(1.f);
    glDepthMask(1);
    SYNC(); glClear(0x4100);
    tile_index = 0;
    next_tile();
    glMatrixMode(0x1701); glLoadMatrixf(persp);
    modelview(0.35f, -2.6f);
    glEnable(0x0B71); glDepthFunc(0x0203);
    glDisable(0x0BE2); glDisable(0x0B60); glDisable(0x0BC0);
    glEnable(0x0B44); glCullFace(0x0405);
    // --- stage iterator: locked positions, three passes ---
    glEnableClientState(0x8074); glVertexPointer(4, 0x1406, 0, xyz4);
    glEnableClientState(0x8076); glColorPointer(4, 0x1401, 0, rgba);
    glClientActiveTexture(0x84C0); glEnableClientState(0x8078); glTexCoordPointer(2, 0x1406, 0, st0);
    glLockArraysEXT(0, NV);
    glActiveTexture(0x84C0); glEnable(0x0DE1); glBindTexture(0x0DE1, 1);
    glTexEnvi(0x2300, 0x2200, 0x2100);  // MODULATE
    DRAW_E();
    glDepthFunc(0x0202); glDepthMask(0);  // EQUAL
    glEnable(0x0BE2); glBlendFunc(0x0306, 0);  // DST_COLOR, ZERO (lightmap)
    glDisableClientState(0x8076);
    glColor4f(1, 1, 1, 1);
    glTexCoordPointer(2, 0x1406, 0, st1);
    glBindTexture(0x0DE1, 2);
    glTexEnvi(0x2300, 0x2200, 0x1E01);  // REPLACE
    DRAW_E();
    // multitexture pass (ARB): unit0 noise MODULATE, unit1 lightmap MODULATE, additive
    glBlendFunc(1, 1);
    glTexCoordPointer(2, 0x1406, 16, st_pad);
    glBindTexture(0x0DE1, 5); glTexEnvi(0x2300, 0x2200, 0x2100);
    glActiveTexture(0x84C1); glEnable(0x0DE1); glBindTexture(0x0DE1, 2); glTexEnvi(0x2300, 0x2200, 0x2100);
    glClientActiveTexture(0x84C1); glEnableClientState(0x8078); glTexCoordPointer(2, 0x1406, 0, st1);
    glColor4f(0.5f, 0.4f, 0.3f, 1.f);
    DRAW_E();
    glDisableClientState(0x8078); glClientActiveTexture(0x84C0);
    glDisable(0x0DE1); glActiveTexture(0x84C0);
    glUnlockArraysEXT();
    next_tile();
    // --- second object: alpha test + linear fog, vec3 positions with stride 16 ---
    glDepthFunc(0x0203); glDepthMask(1); glDisable(0x0BE2);
    modelview(-0.5f, -3.4f);
    glVertexPointer(3, 0x1406, 16, xyz3s);
    glEnableClientState(0x8076); glColorPointer(4, 0x1401, 0, rgba);
    glTexCoordPointer(2, 0x1406, 0, st0);
    glBindTexture(0x0DE1, 1); glTexEnvi(0x2300, 0x2200, 0x2100);
    glEnable(0x0BC0); glAlphaFunc(0x0206, 0.5f);  // GE 0.5
    const float fogc[4] = {0.6f, 0.5f, 0.4f, 1.f};
    glEnable(0x0B60); glFogi(0x0B65, 0x2601); glFogf(0x0B63, 2.0f); glFogf(0x0B64, 4.5f); glFogfv(0x0B66, fogc);
    DRAW_E();
    glDisable(0x0BC0);
    next_tile();
    // EXP2 fog, ADD with LUMINANCE, alpha blend, constant color
    glFogi(0x0B65, 0x0801); glFogf(0x0B62, 0.35f);
    glDisableClientState(0x8076); glColor4f(0.3f, 0.2f, 0.6f, 0.7f);
    glEnable(0x0BE2); glBlendFunc(0x0302, 0x0303);
    glBindTexture(0x0DE1, 3); glTexEnvi(0x2300, 0x2200, 0x0104);  // ADD
    glEnable(0x8037); glPolygonOffset(-1.f, -2.f);
    DRAW_E();
    glDisable(0x8037);
    glDisable(0x0B60);
    next_tile();
    // DECAL with an ALPHA texture
    modelview(0.9f, -3.0f);
    glBindTexture(0x0DE1, 4); glTexEnvi(0x2300, 0x2200, 0x2101);
    DRAW_E();
    next_tile();
    // COMBINE: RGB = TEXTURE * PRIMARY, scale 2 (overbright); alpha REPLACE(TEXTURE)
    glEnableClientState(0x8076);
    glBindTexture(0x0DE1, 5);
    glTexEnvi(0x2300, 0x2200, 0x8570);
    glTexEnvi(0x2300, 0x8571, 0x2100); glTexEnvi(0x2300, 0x8572, 0x1E01);
    glTexEnvi(0x2300, 0x8580, 0x1702); glTexEnvi(0x2300, 0x8581, 0x8577);
    glTexEnvi(0x2300, 0x8588, 0x1702);
    glTexEnvf(0x2300, 0x8573, 2.f);
    glBlendFunc(1, 0x0303);
    DRAW_E();
    glTexEnvf(0x2300, 0x8573, 1.f);
    glTexEnvi(0x2300, 0x2200, 0x2100);
    next_tile();
    // texture matrix
    glMatrixMode(0x1702); glLoadIdentity(); glTranslatef(0.25f, 0.1f, 0); glScalef(1.7f, 0.6f, 1);
    glBindTexture(0x0DE1, 1);
    modelview(0.2f, -4.2f);
    DRAW_E();
    glMatrixMode(0x1702); glLoadIdentity();
    // --- draws the native path leaves to GL4ES, interleaved ---
    glDisableClientState(0x8076);
    glColor4f(1, 0.8f, 0.5f, 1);
    next_tile();
    SYNC(); glDrawArrays(7, 0, 4); scene_draws++;   // GL_QUADS from the client arrays
    next_tile();
    SYNC(); glBegin(0x0004);  // immediate mode
    glTexCoord2f(0, 0); glVertex3f(-0.5f, -0.5f, 0);
    glTexCoord2f(1, 0); glVertex3f(0.5f, -0.5f, 0);
    glTexCoord2f(0, 1); glVertex3f(0, 0.6f, 0);
    SYNC(); glEnd(); scene_draws++;
    next_tile();
    glEnable(0x0B50); glEnable(0x4000);  // lighting, as CoD sets it up (GL_State + R_SetupLights)
    const float lpos[4] = {0.3f, 0.5f, 1.f, 0}, ldif[4] = {0.9f, 0.7f, 0.5f, 1};
    const float amb[4] = {0.25f, 0.2f, 0.3f, 1}, mat_ad[4] = {0.8f, 0.8f, 0.7f, 0.9f}, mat_sp[4] = {0.3f, 0.3f, 0.3f, 1};
    const float mat_em[4] = {0.05f, 0, 0.02f, 1};
    glLightModelfv(0x0B53, amb);
    glMaterialfv(0x0404, 0x1602, mat_ad); glMaterialfv(0x0404, 0x1202, mat_sp); glMaterialfv(0x0404, 0x1600, mat_em);
    glMaterialf(0x0404, 0x1601, 0.f);
    glLightfv(0x4000, 0x1203, lpos); glLightfv(0x4000, 0x1201, ldif);
    glEnableClientState(0x8075); glNormalPointer(0x1406, 16, xyz3s);
    modelview(-0.2f, -3.8f);
    DRAW_E();
    // positional light with attenuation, a spot light, local viewer and shininess
    next_tile();
    const float p1[4] = {0.5f, 0.2f, 0.8f, 1}, d1[4] = {0.6f, 0.9f, 0.4f, 1}, s1[4] = {1, 1, 1, 1};
    const float p2[4] = {-0.4f, 0.6f, 0.5f, 1}, d2[4] = {0.9f, 0.3f, 0.2f, 1}, dir2[3] = {0.4f, -0.6f, -0.7f};
    glEnable(0x4001); glLightfv(0x4001, 0x1203, p1); glLightfv(0x4001, 0x1201, d1); glLightfv(0x4001, 0x1202, s1);
    glLightf(0x4001, 0x1207, 0.5f); glLightf(0x4001, 0x1208, 0.4f); glLightf(0x4001, 0x1209, 0.2f);
    glEnable(0x4002); glLightfv(0x4002, 0x1203, p2); glLightfv(0x4002, 0x1201, d2);
    glLightfv(0x4002, 0x1204, dir2); glLightf(0x4002, 0x1206, 40.f); glLightf(0x4002, 0x1205, 3.f);
    glLightModeli(0x0B51, 1);
    glMaterialf(0x0404, 0x1601, 12.f);
    modelview(0.3f, -3.6f);
    DRAW_E();
    glLightModeli(0x0B51, 0);
    glDisable(0x4001); glDisable(0x4002);
    glDisableClientState(0x8075); glDisable(0x0B50); glDisable(0x4000);
    next_tile();
    DRAW_E();  // native again right after a GL4ES draw
    // --- 2D: ortho, triangle fan from DrawArrays ---
    glDisable(0x0B71); glDisable(0x0B44);
    glViewport(0, 0, W, H);
    glMatrixMode(0x1701); glLoadIdentity(); glOrtho(0, W, H, 0, 0, 1);
    glMatrixMode(0x1700); glLoadIdentity();
    static float quad[4][4] = {{10, 10, 0, 1}, {120, 10, 0, 1}, {120, 70, 0, 1}, {10, 70, 0, 1}};
    static float quadst[4][2] = {{0, 0}, {1, 0}, {1, 1}, {0, 1}};
    glVertexPointer(4, 0x1406, 0, quad); glTexCoordPointer(2, 0x1406, 0, quadst);
    glColor4f(1, 1, 1, 0.8f);
    glBindTexture(0x0DE1, 1);
    glDrawArrays(6, 0, 4); scene_draws++;
    static float quad2[8][4] = {{140, 10, 0, 1}, {250, 20, 0, 1}, {240, 80, 0, 1}, {150, 70, 0, 1},
                                {140, 90, 0, 1}, {200, 90, 0, 1}, {200, 120, 0, 1}, {140, 125, 0, 1}};
    static float quad2st[8][2] = {{0, 0}, {1, 0}, {1, 1}, {0, 1}, {0, 0}, {1, 0}, {1, 1}, {0, 1}};
    glVertexPointer(4, 0x1406, 0, quad2); glTexCoordPointer(2, 0x1406, 0, quad2st);
    glDrawArrays(7, 0, 8); scene_draws++;   // GL_QUADS (decals)
    glVertexPointer(4, 0x1406, 0, quad2[4]);
    glColor4f(0.6f, 1, 0.6f, 1);
    glDrawArrays(9, 0, 4); scene_draws++;   // GL_POLYGON
    glDisable(0x0BE2); glDisable(0x0DE1);
    SYNC();
}

static int setup_egl(const char *dir) {
    char path[MAX_PATH];
    snprintf(path, sizeof path, "%s\\libGLESv2.dll", dir);
    gles_lib = LoadLibraryA(path);
    snprintf(path, sizeof path, "%s\\libEGL.dll", dir);
    HMODULE egl = LoadLibraryA(path);
    if (!egl || !gles_lib) { printf("SKIP: ANGLE not found in %s\n", dir); return 0; }
#define LOAD(n) *(void **)&p_##n = (void *)GetProcAddress(egl, #n)
    LOAD(eglGetProcAddress); LOAD(eglGetDisplay); LOAD(eglInitialize); LOAD(eglChooseConfig);
    LOAD(eglCreatePbufferSurface); LOAD(eglCreateContext); LOAD(eglMakeCurrent);
    EGLDisplay d = p_eglGetDisplay(NULL);
    EGLint maj, min;
    if (!p_eglInitialize(d, &maj, &min)) { printf("SKIP: eglInitialize\n"); return 0; }
    const EGLint cfg_attr[] = {EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
                               EGL_DEPTH_SIZE, 24, EGL_STENCIL_SIZE, 8, EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
                               EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_NONE};
    EGLConfig cfg; EGLint n = 0;
    if (!p_eglChooseConfig(d, cfg_attr, &cfg, 1, &n) || n < 1) { printf("SKIP: no config\n"); return 0; }
    const EGLint pb[] = {EGL_WIDTH, W, EGL_HEIGHT, H, EGL_NONE};
    EGLSurface s = p_eglCreatePbufferSurface(d, cfg, pb);
    // Same request as the APK (window.c): an ES 2.0 context; ANGLE, like
    // Mali, may return a 3.x context, which the native path requires.
    const EGLint ctx_attr[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    EGLContext c = p_eglCreateContext(d, cfg, NULL, ctx_attr);
    if (!s || !c || !p_eglMakeCurrent(d, s, s, c)) { printf("SKIP: context\n"); return 0; }
    return 1;
}

static double now_us(void) {
    LARGE_INTEGER f, t;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&t);
    return (double)t.QuadPart * 1e6 / (double)f.QuadPart;
}

static void write_ppm(const char *name, const unsigned char *px) {
    FILE *f = fopen(name, "wb");
    if (!f) return;
    fprintf(f, "P6\n%d %d\n255\n", W, H);
    for (int y = H - 1; y >= 0; y--)
        for (int x = 0; x < W; x++) fwrite(px + (y * W + x) * 4, 1, 3, f);
    fclose(f);
}

int main(int argc, char **argv) {
    if (argc < 2) { printf("usage: %s <angle dir> [bench frames] [ppm prefix]\n", argv[0]); return 2; }
    const int bench = argc > 2 ? atoi(argv[2]) : 200;
    _putenv("LIBGL_ES=2"); _putenv("LIBGL_GL=21"); _putenv("LIBGL_NOBANNER=1"); _putenv("LIBGL_NOPSA=1");
    if (!setup_egl(argv[1])) return 0;
    set_getprocaddress(getproc);
    set_getmainfbsize(fbsize);
    initialize_gl4es();
#define LOADGL(ret, name, args) *(void **)&gl##name = gl4es_GetProcAddress("gl" #name);
    GLFUNCS(LOADGL)
#undef LOADGL
    if (!glClearDepthf) *(void **)&glClearDepthf = gl4es_GetProcAddress("glClearDepth");
    const char *ver = (const char *)((const unsigned char *(*)(unsigned))getproc("glGetString"))(0x1F02);
    printf("ANGLE: %s\n", ver ? ver : "?");
    make_mesh();
    upload_textures();
    static unsigned char a[W * H * 4], b[W * H * 4];
    // A) GL4ES only
    scene();
    glReadPixels(0, 0, W, H, 0x1908, 0x1401, a);
    // B) native path with GL4ES fallback
    char why[256];
    const char *config = argc > 4 ? argv[4] : "1 verify nostats";
    if (!native_gl_setup(getproc, gl4es_cr_native_prepare, config, why, sizeof why)) {
        printf("FAIL: native path did not start: %s\n", why);
        return 1;
    }
    printf("native: %s\n", why);
    const native_gl_slot slots[] = {
        {"glDrawElements", (void **)&glDrawElements}, {"glDrawArrays", (void **)&glDrawArrays},
        {"glLockArraysEXT", (void **)&glLockArraysEXT}, {"glUnlockArraysEXT", (void **)&glUnlockArraysEXT},
    };
    native_gl_test_wrap(slots, 4);
    native_mode = 1;
    scene();
    native_gl_frame(0);
    glReadPixels(0, 0, W, H, 0x1908, 0x1401, b);
    const uint64_t natives = native_gl_test_native_draws();
    int diff_px = 0, max_diff = 0;
    for (int i = 0; i < W * H; i++) {
        int d = 0;
        for (int c = 0; c < 4; c++) {
            int e = abs((int)a[i * 4 + c] - (int)b[i * 4 + c]);
            d = e > d ? e : d;
        }
        if (d) diff_px++;
        if (d > max_diff) max_diff = d;
    }
    printf("pixels: differing=%d of %d, max channel diff=%d; draws per scene=%d, native draws=%llu\n",
           diff_px, W * H, max_diff, scene_draws / 2, (unsigned long long)natives);
    printf("fallback reasons: primitive=%llu lighting=%llu\n",
           (unsigned long long)native_gl_test_reason(32), (unsigned long long)native_gl_test_reason(34));
    if (argc > 3 && strcmp(argv[3], "-")) {
        char name[512];
        snprintf(name, sizeof name, "%s_gl4es.ppm", argv[3]); write_ppm(name, a);
        snprintf(name, sizeof name, "%s_native.ppm", argv[3]); write_ppm(name, b);
    }
    int ok = diff_px == 0 && natives >= 14;
    // CPU per scene: both paths, same calls (GPU waits excluded by glFinish outside the timer)
    double t_native = 0, t_gl4es = 0;
    null_driver = 1;
    for (int round = 0; round < 2; round++) {
        native_mode = round == 0;
        if (!native_mode) {  // back to plain GL4ES entry points
            *(void **)&glDrawElements = gl4es_GetProcAddress("glDrawElements");
            *(void **)&glDrawArrays = gl4es_GetProcAddress("glDrawArrays");
            *(void **)&glLockArraysEXT = gl4es_GetProcAddress("glLockArraysEXT");
            *(void **)&glUnlockArraysEXT = gl4es_GetProcAddress("glUnlockArraysEXT");
        }
        double total = 0;
        for (int f = 0; f < bench; f++) {
            const double t0 = now_us();
            scene();
            if (native_mode) native_gl_frame(0);
            total += now_us() - t0;
            glFinish();
        }
        if (native_mode) t_native = total / bench; else t_gl4es = total / bench;
    }
    null_driver = 0;
    printf("cpu per scene, null driver (13 draws + state calls): gl4es %.1f us, native %.1f us (%.2fx)\n",
           t_gl4es, t_native, t_native > 0 ? t_gl4es / t_native : 0);
    printf("%s\n", ok ? "PASS" : "FAIL");
    return ok ? 0 : 1;
}
