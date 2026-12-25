// Offline check of the GL4ES per-draw fast paths (tools/recomp/patches/gl4es)
// on the PC, through ANGLE (libEGL/libGLESv2), against an unpatched GL4ES.
//
// The same CoD-like frame (stage iterator with locked client arrays, multi-pass
// world surfaces with lightmap multitexture, fog, alpha test and blending;
// entities with their own modelview and fixed-function lighting set up the way
// CoD's R_SetupEntityLighting does: glLightModelfv + 5 glLightfv + 5 glLightf
// per light under the view matrix; additive effects; a 2D overlay) is rendered
// for several frames with animated matrices and lights. Built once against
// each GL4ES library; tests/test_gl4es_fastpath.py runs both and compares:
//   * the RGBA hash of every frame and the final frame (pixel identity);
//   * the GLES calls GL4ES makes per frame (counted by trampolines);
//   * the CPU time of the GL4ES layer with a null driver (every GLES call
//     except getters is a no-op).
//
// Usage: gl4es_fastpath_angle_check <dir with libEGL.dll> [frames] [bench] [out.ppm|-]
// Output lines: "frame <i> <hash>", "calls <name> <per frame>", "cpu_us_per_frame <x>".
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void *EGLDisplay, *EGLConfig, *EGLSurface, *EGLContext;
typedef int EGLint;
#define EGL_NONE 0x3038
static void *(*p_eglGetProcAddress)(const char *);
static EGLDisplay (*p_eglGetDisplay)(void *);
static unsigned (*p_eglInitialize)(EGLDisplay, EGLint *, EGLint *);
static unsigned (*p_eglChooseConfig)(EGLDisplay, const EGLint *, EGLConfig *, EGLint, EGLint *);
static EGLSurface (*p_eglCreatePbufferSurface)(EGLDisplay, EGLConfig, const EGLint *);
static EGLContext (*p_eglCreateContext)(EGLDisplay, EGLConfig, EGLContext, const EGLint *);
static unsigned (*p_eglMakeCurrent)(EGLDisplay, EGLSurface, EGLSurface, EGLContext);
static HMODULE gles_lib;

#define W 320
#define H 240

// ---- counting / null-driver trampolines for every GLES entry GL4ES loads ----
#define NSLOT 384
void *g_tramp_real[NSLOT];
uint64_t g_tramp_count[NSLOT];
static const char *slot_name[NSLOT];
static void *slot_driver[NSLOT];
static int nslots, null_driver;

static uint64_t noop_ret0(void) { return 0; }

#define S_(x) #x
#define S(x) S_(x)
// Slot n: count[n]++ then tail-jump to real[n] (all arguments untouched).
#define T1(id, off) __attribute__((naked, used)) static void tramp_##id(void) { \
    __asm__ volatile("incq g_tramp_count+8*(" S(off) ")(%rip)\n\tjmpq *g_tramp_real+8*(" S(off) ")(%rip)"); }
#define T8(b, o) T1(b##0, o+0) T1(b##1, o+1) T1(b##2, o+2) T1(b##3, o+3) \
                 T1(b##4, o+4) T1(b##5, o+5) T1(b##6, o+6) T1(b##7, o+7)
#define T64(c, o) T8(c##0, o+0) T8(c##1, o+8) T8(c##2, o+16) T8(c##3, o+24) \
                  T8(c##4, o+32) T8(c##5, o+40) T8(c##6, o+48) T8(c##7, o+56)
T64(a, 0) T64(b, 64) T64(c, 128) T64(d, 192) T64(e, 256) T64(f, 320)
#define D8(b) tramp_##b##0, tramp_##b##1, tramp_##b##2, tramp_##b##3, \
              tramp_##b##4, tramp_##b##5, tramp_##b##6, tramp_##b##7,
#define D64(c) D8(c##0) D8(c##1) D8(c##2) D8(c##3) D8(c##4) D8(c##5) D8(c##6) D8(c##7)
static void (*const tramp_table[NSLOT])(void) = {D64(a) D64(b) D64(c) D64(d) D64(e) D64(f)};

static int keep_real(const char *n) {
    return !strncmp(n, "glGet", 5) || !strncmp(n, "glIs", 4) || !strcmp(n, "glCheckFramebufferStatus")
        || !strcmp(n, "glReadPixels") || !strcmp(n, "glFinish") || !strncmp(n, "glCreate", 8)
        || !strncmp(n, "glGen", 5) || !strcmp(n, "glLinkProgram") || !strcmp(n, "glCompileShader")
        || !strcmp(n, "glShaderSource") || !strcmp(n, "glAttachShader") || !strcmp(n, "glBindAttribLocation")
        || !strncmp(n, "egl", 3);
}

static void set_null_driver(int on) {
    null_driver = on;
    for (int i = 0; i < nslots; i++)
        g_tramp_real[i] = (on && !keep_real(slot_name[i])) ? (void *)noop_ret0 : slot_driver[i];
}

static void *getproc(const char *name) {
    void *p = p_eglGetProcAddress(name);
    if (!p) p = (void *)GetProcAddress(gles_lib, name);
    if (!p) return NULL;
    for (int i = 0; i < nslots; i++)
        if (!strcmp(slot_name[i], name)) return (void *)tramp_table[i];
    if (nslots >= NSLOT) return p;
    slot_name[nslots] = _strdup(name);
    slot_driver[nslots] = p;
    g_tramp_real[nslots] = p;
    return (void *)tramp_table[nslots++];
}
static void fbsize(int *w, int *h) { *w = W; *h = H; }

void set_getprocaddress(void *(*new_proc_address)(const char *));
void set_getmainfbsize(void (*new_getMainFBSize)(int *width, int *height));
void initialize_gl4es(void);
void *gl4es_GetProcAddress(const char *name);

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
    X(void, BlendFunc, (unsigned, unsigned)) X(void, DepthFunc, (unsigned)) X(void, DepthMask, (unsigned char)) \
    X(void, AlphaFunc, (unsigned, float)) X(void, CullFace, (unsigned)) X(void, PolygonOffset, (float, float)) \
    X(void, Fogi, (unsigned, int)) X(void, Fogf, (unsigned, float)) X(void, Fogfv, (unsigned, const float *)) \
    X(void, Color4f, (float, float, float, float)) \
    X(void, MatrixMode, (unsigned)) X(void, LoadMatrixf, (const float *)) X(void, LoadIdentity, (void)) \
    X(void, Ortho, (double, double, double, double, double, double)) \
    X(void, Translatef, (float, float, float)) \
    X(void, Viewport, (int, int, int, int)) X(void, ClearColor, (float, float, float, float)) \
    X(void, Clear, (unsigned)) \
    X(void, LockArraysEXT, (int, int)) X(void, UnlockArraysEXT, (void)) \
    X(void, DrawElements, (unsigned, int, unsigned, const void *)) X(void, DrawArrays, (unsigned, int, int)) \
    X(void, Lightfv, (unsigned, unsigned, const float *)) X(void, Lightf, (unsigned, unsigned, float)) \
    X(void, LightModelfv, (unsigned, const float *)) \
    X(void, Materialfv, (unsigned, unsigned, const float *)) X(void, Materialf, (unsigned, unsigned, float)) \
    X(void, ReadPixels, (int, int, int, int, unsigned, unsigned, void *)) X(void, Finish, (void))
#define DECL(ret, name, args) static ret (*gl##name) args;
GLFUNCS(DECL)
#undef DECL

// ---- scene data: one tessellated patch reused by every surface ----
#define GRID 16
#define NV ((GRID + 1) * (GRID + 1))
#define NI (GRID * GRID * 6)
static float xyz[NV][4];             // CoD tess.xyz: vec3 + pad, stride 16
static float mesh[NV][4];            // the unit patch the surfaces are made from
static float nrm[NV][4];             // tess.normal, stride 16
static unsigned char rgba[NV][4];
static float st[2][NV][2];           // svars.texcoords[0..1]
static uint16_t idx[NI];

static void make_mesh(void) {
    int v = 0;
    for (int y = 0; y <= GRID; y++)
        for (int x = 0; x <= GRID; x++, v++) {
            float fx = (float)x / GRID * 2.f - 1.f, fy = (float)y / GRID * 2.f - 1.f;
            float z = 0.2f * sinf(fx * 2.7f) * cosf(fy * 1.9f);
            mesh[v][0] = fx; mesh[v][1] = fy; mesh[v][2] = z; mesh[v][3] = 0.f;
            float nx = -0.2f * 2.7f * cosf(fx * 2.7f) * cosf(fy * 1.9f), ny = 0.2f * 1.9f * sinf(fx * 2.7f) * sinf(fy * 1.9f);
            float l = sqrtf(nx * nx + ny * ny + 1.f);
            nrm[v][0] = nx / l; nrm[v][1] = ny / l; nrm[v][2] = 1.f / l; nrm[v][3] = 0.f;
            rgba[v][0] = (unsigned char)(x * 255 / GRID); rgba[v][1] = (unsigned char)(y * 255 / GRID);
            rgba[v][2] = (unsigned char)(200 - x * 5); rgba[v][3] = (unsigned char)((x + y) * 255 / (2 * GRID));
            st[0][v][0] = (float)x / 4.f; st[0][v][1] = (float)y / 4.f;
            st[1][v][0] = (float)x / GRID; st[1][v][1] = (float)y / GRID;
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
    for (int t = 1; t <= 6; t++) {
        int sz = t <= 3 ? 64 : 32;
        for (int y = 0; y < sz; y++)
            for (int x = 0; x < sz; x++) {
                unsigned char *p = img + (y * sz + x) * 4;
                int c = ((x >> (t & 3)) ^ (y >> 2)) & 1;
                p[0] = (unsigned char)(c ? 220 - t * 20 : 30 + t * 10); p[1] = (unsigned char)(x * 255 / sz);
                p[2] = (unsigned char)(y * 255 / sz); p[3] = (unsigned char)((x * 3 + y * 5 + t * 40) & 255);
            }
        glBindTexture(0x0DE1, t);
        glTexImage2D(0x0DE1, 0, 0x1908, sz, sz, 0, 0x1908, 0x1401, img);
        glTexParameteri(0x0DE1, 0x2801, t == 4 ? 0x2600 : 0x2601);
        glTexParameteri(0x0DE1, 0x2800, t == 4 ? 0x2600 : 0x2601);
        if (t == 2) { glTexParameteri(0x0DE1, 0x2802, 0x812F); glTexParameteri(0x0DE1, 0x2803, 0x812F); }
    }
}

static const float persp[16] = {1.2f, 0, 0, 0, 0, 1.6f, 0, 0, 0, 0, -1.02f, -1, 0, 0, -0.202f, 0};
static float view[16];

static void make_view(float yaw) {
    const float c = cosf(yaw), s = sinf(yaw);
    const float m[16] = {c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1};
    memcpy(view, m, sizeof m);
}
static void load_mv(float ang, float tx, float ty, float tz, float scale) {
    const float c = cosf(ang) * scale, s = sinf(ang) * scale;
    float m[16] = {c, 0, -s, 0, 0, scale, 0, 0, s, 0, c, 0, tx, ty, tz, 1};
    float r[16];
    for (int i = 0; i < 4; i++)
        for (int j = 0; j < 4; j++)
            r[j * 4 + i] = view[0 * 4 + i] * m[j * 4 + 0] + view[1 * 4 + i] * m[j * 4 + 1]
                         + view[2 * 4 + i] * m[j * 4 + 2] + view[3 * 4 + i] * m[j * 4 + 3];
    glMatrixMode(0x1700);
    glLoadMatrixf(r);
}

static int draws;
#define DRAW() do { glDrawElements(4, NI, 0x1403, idx); draws++; } while (0)

// Generic stage state as CoD's GL_State/GL_TexEnv set it.
static void stage(unsigned tex0, unsigned env0, unsigned tex1, unsigned blend_src, unsigned blend_dst,
                  unsigned depthfunc, int depthmask, int alpha, int use_color, float *const_color) {
    glDepthFunc(depthfunc); glDepthMask((unsigned char)depthmask);
    if (blend_src) { glEnable(0x0BE2); glBlendFunc(blend_src, blend_dst); } else glDisable(0x0BE2);
    if (alpha) { glEnable(0x0BC0); glAlphaFunc(alpha == 1 ? 0x0204 : 0x0206, alpha == 1 ? 0.f : 0.5f); }
    else glDisable(0x0BC0);
    if (use_color) glEnableClientState(0x8076);
    else { glDisableClientState(0x8076); glColor4f(const_color[0], const_color[1], const_color[2], const_color[3]); }
    glActiveTexture(0x84C0); glClientActiveTexture(0x84C0);
    glBindTexture(0x0DE1, tex0); glTexEnvi(0x2300, 0x2200, env0);
    glTexCoordPointer(2, 0x1406, 0, st[0]);
    if (tex1) {
        glActiveTexture(0x84C1); glEnable(0x0DE1); glBindTexture(0x0DE1, tex1);
        glTexEnvi(0x2300, 0x2200, 0x2100);
        glClientActiveTexture(0x84C1); glEnableClientState(0x8078); glTexCoordPointer(2, 0x1406, 0, st[1]);
    }
    DRAW();
    if (tex1) {
        glDisableClientState(0x8078); glClientActiveTexture(0x84C0);
        glDisable(0x0DE1); glActiveTexture(0x84C0);
    }
}

// CoD R_SetupEntityLighting (0x4cc440 / 0x4cc300): under the view matrix.
static void setup_lights(int nlights, float phase, int prev_lights) {
    const float amb[4] = {0.18f + 0.05f * sinf(phase), 0.16f, 0.2f, 1.f};
    glLightModelfv(0x0B53, amb);
    glMatrixMode(0x1700); glLoadMatrixf(view);
    for (int l = 0; l < nlights; l++) {
        const float a[4] = {0, 0, 0, 1};
        const float d[4] = {0.6f + 0.1f * l, 0.5f + 0.2f * sinf(phase + l), 0.4f, 1};
        const float s[4] = {0, 0, 0, 1};
        const float p[4] = {cosf(phase + l) * 2.f, 1.f + l, sinf(phase + l) * 2.f - 3.f, l == 0 ? 0.f : 1.f};
        const float dir[3] = {0, 0, -1};
        const unsigned L = 0x4000 + (unsigned)l;
        glLightfv(L, 0x1200, a); glLightfv(L, 0x1201, d); glLightfv(L, 0x1202, s);
        glLightfv(L, 0x1203, p); glLightfv(L, 0x1204, dir);
        glLightf(L, 0x1205, 0.f); glLightf(L, 0x1206, 180.f);
        glLightf(L, 0x1207, 1.f); glLightf(L, 0x1208, l == 0 ? 0.f : 0.05f); glLightf(L, 0x1209, 0.f);
        glEnable(L);
    }
    for (int l = nlights; l < prev_lights; l++) glDisable(0x4000 + (unsigned)l);
}

static void frame(int f) {
    const float t = (float)f * 0.37f;
    float white[4] = {1, 1, 1, 1}, black[4] = {0, 0, 0, 1}, half[4] = {0.5f, 0.45f, 0.4f, 0.6f};
    glViewport(0, 0, W, H);
    glClearColor(0.1f, 0.15f, 0.2f, 1.f);
    glDepthMask(1);
    glClear(0x4100);
    glMatrixMode(0x1701); glLoadMatrixf(persp);
    make_view(0.15f * sinf(t));
    glEnable(0x0B71); glEnable(0x0B44); glCullFace(0x0405);
    glEnable(0x0DE1);
    const float fogc[4] = {0.35f, 0.33f, 0.3f, 1};
    glEnable(0x0B60); glFogi(0x0B65, 0x2601); glFogf(0x0B63, 2.f); glFogf(0x0B64, 14.f); glFogfv(0x0B66, fogc);
    glEnableClientState(0x8074); glVertexPointer(3, 0x1406, 16, xyz);
    glColorPointer(4, 0x1401, 0, rgba);
    glClientActiveTexture(0x84C0); glEnableClientState(0x8078);
    // world: many surfaces with the world modelview, 1-3 stages each
    // (CoD's world entity: one modelview for every world surface; the surface
    // vertices are written into the same tess arrays before each lock)
    load_mv(0.f, 0.f, 0.f, 0.f, 1.f);
    for (int s = 0; s < 40; s++) {
        const float ox = (float)(s % 8) * 0.5f - 2.f, oy = (float)(s / 8) * 0.4f - 1.f, oz = -4.f - (float)(s % 5);
        for (int v = 0; v < NV; v++) {
            xyz[v][0] = mesh[v][0] * 0.25f + ox; xyz[v][1] = mesh[v][1] * 0.25f + oy; xyz[v][2] = mesh[v][2] * 0.25f + oz;
        }
        glLockArraysEXT(0, NV);
        stage(1 + (unsigned)(s % 3), 0x2100, 2, 0, 0, 0x0203, 1, s % 7 == 0 ? 2 : 0, 0, white);  // lightmapped
        if (s % 3 == 0) stage(4, 0x2100, 0, 0x0306, 0, 0x0202, 0, 0, 1, white);                  // detail DST_COLOR
        if (s % 5 == 1) {                                                                         // additive, black fog
            glFogfv(0x0B66, black);
            stage(5, 0x0104, 0, 1, 1, 0x0202, 0, 0, 0, half);
            glFogfv(0x0B66, fogc);
        }
        glUnlockArraysEXT();
    }
    // entities: own modelview, fixed-function lighting, normals
    int prev = 0;
    glEnableClientState(0x8075); glNormalPointer(0x1406, 16, nrm);
    memcpy(xyz, mesh, sizeof xyz);
    for (int e = 0; e < 25; e++) {
        int nl = 1 + e % 3;
        setup_lights(nl, t + (float)e, prev);
        prev = nl;
        glEnable(0x0B50);
        const float mat_ad[4] = {1, 1, 1, 1};
        glMaterialfv(0x0408, 0x1602, mat_ad);
        load_mv(t * (e % 2 ? 1.f : -1.f) + (float)e, (float)(e % 5) * 0.8f - 1.6f, (float)(e / 5) * 0.5f - 1.2f,
                -3.f - (float)(e % 4), 0.3f);
        for (int surf = 0; surf < 2; surf++) {
            glLockArraysEXT(0, NV);
            stage(3 + (unsigned)surf, 0x2100, 0, 0, 0, 0x0203, 1, surf, 0, white);
            if (e % 4 == 0) { glDisable(0x0B50); stage(6, 0x2100, 0, 0x0302, 0x0303, 0x0202, 0, 0, 1, white); glEnable(0x0B50); }
            glUnlockArraysEXT();
        }
        glDisable(0x0B50);
    }
    for (int l = 0; l < prev; l++) glDisable(0x4000 + (unsigned)l);
    glDisableClientState(0x8075);
    // effects with the world modelview: additive, no depth write
    load_mv(0.f, 0.f, 0.f, 0.f, 1.f);
    for (int fx = 0; fx < 12; fx++) {
        const float ox = (float)fx * 0.35f - 2.f, oy = 0.5f * sinf(t + (float)fx);
        for (int v = 0; v < NV; v++) {
            xyz[v][0] = mesh[v][0] * 0.15f + ox; xyz[v][1] = mesh[v][1] * 0.15f + oy; xyz[v][2] = mesh[v][2] * 0.15f - 3.5f;
        }
        glLockArraysEXT(0, NV);
        stage(5, 0x2100, 0, 0x0302, 1, 0x0203, 0, 0, 1, white);
        glUnlockArraysEXT();
    }
    glDisable(0x0B60);
    // 2D overlay
    glDisable(0x0B71); glDisable(0x0B44);
    glMatrixMode(0x1701); glLoadIdentity(); glOrtho(0, W, H, 0, 0, 1);
    glMatrixMode(0x1700); glLoadIdentity();
    static float quad[4][4] = {{10, 10, 0, 1}, {120, 10, 0, 1}, {120, 50, 0, 1}, {10, 50, 0, 1}};
    static float quadst[4][2] = {{0, 0}, {1, 0}, {1, 1}, {0, 1}};
    glVertexPointer(4, 0x1406, 0, quad); glTexCoordPointer(2, 0x1406, 0, quadst);
    glDisableClientState(0x8076);
    glEnable(0x0BE2); glBlendFunc(0x0302, 0x0303);
    glColor4f(1, 1, 1, 0.8f); glBindTexture(0x0DE1, 1); glTexEnvi(0x2300, 0x2200, 0x2100);
    glDrawArrays(6, 0, 4); draws++;
    glDisable(0x0BE2);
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
    const EGLint cfg_attr[] = {0x3024, 8, 0x3023, 8, 0x3022, 8, 0x3021, 8, 0x3025, 24, 0x3026, 8,
                               0x3033, 0x0001, 0x3040, 0x0004, EGL_NONE};
    EGLConfig cfg; EGLint n = 0;
    if (!p_eglChooseConfig(d, cfg_attr, &cfg, 1, &n) || n < 1) { printf("SKIP: no config\n"); return 0; }
    const EGLint pb[] = {0x3057, W, 0x3056, H, EGL_NONE};
    EGLSurface s = p_eglCreatePbufferSurface(d, cfg, pb);
    const EGLint ctx_attr[] = {0x3098, 2, EGL_NONE};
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

static uint64_t fnv(const unsigned char *p, size_t n) {
    uint64_t h = 1469598103934665603ull;
    for (size_t i = 0; i < n; i++) { h ^= p[i]; h *= 1099511628211ull; }
    return h;
}

int main(int argc, char **argv) {
    if (argc < 2) { printf("usage: %s <angle dir> [frames] [bench] [out.ppm|-]\n", argv[0]); return 2; }
    const int frames = argc > 2 ? atoi(argv[2]) : 8;
    const int bench = argc > 3 ? atoi(argv[3]) : 200;
    _putenv("LIBGL_ES=2"); _putenv("LIBGL_GL=21"); _putenv("LIBGL_NOBANNER=1"); _putenv("LIBGL_NOPSA=1");
    if (!setup_egl(argv[1])) return 0;
    set_getprocaddress(getproc);
    set_getmainfbsize(fbsize);
    initialize_gl4es();
#define LOADGL(ret, name, args) *(void **)&gl##name = gl4es_GetProcAddress("gl" #name);
    GLFUNCS(LOADGL)
#undef LOADGL
    make_mesh();
    upload_textures();
    static unsigned char px[W * H * 4];
    uint64_t before[NSLOT], sum[NSLOT];
    memset(sum, 0, sizeof sum);
    for (int f = 0; f < frames; f++) {
        memcpy(before, g_tramp_count, sizeof before);
        draws = 0;
        frame(f);
        for (int i = 0; i < NSLOT; i++)
            if (f >= 2) sum[i] += g_tramp_count[i] - before[i];   // steady state: skip warm-up frames
        glReadPixels(0, 0, W, H, 0x1908, 0x1401, px);
        printf("frame %d %016llx\n", f, (unsigned long long)fnv(px, sizeof px));
    }
    printf("draws_per_frame %d\n", draws);
    const int counted = frames > 2 ? frames - 2 : 1;
    uint64_t total = 0;
    for (int i = 0; i < nslots; i++)
        if (sum[i]) { printf("calls %s %.2f\n", slot_name[i], (double)sum[i] / counted); total += sum[i]; }
    printf("calls_total %.2f\n", (double)total / counted);
    if (argc > 4 && strcmp(argv[4], "-")) {
        FILE *o = fopen(argv[4], "wb");
        if (o) {
            fprintf(o, "P6\n%d %d\n255\n", W, H);
            for (int y = H - 1; y >= 0; y--)
                for (int x = 0; x < W; x++) fwrite(px + (y * W + x) * 4, 1, 3, o);
            fclose(o);
        }
    }
    if (bench > 0) {
        set_null_driver(1);
        double best = 1e30;
        for (int round = 0; round < 5; round++) {
            const double t0 = now_us();
            for (int f = 0; f < bench; f++) frame(frames + f);
            const double us = (now_us() - t0) / bench;
            if (us < best) best = us;
        }
        set_null_driver(0);
        printf("cpu_us_per_frame %.2f\n", best);
    }
    return 0;
}
