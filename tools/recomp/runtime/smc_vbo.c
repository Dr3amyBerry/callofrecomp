// Host half of patches/gl4es/static-cache-vbo.patch: tells GL4ES when its VBO
// mirror of CoDSP's static model cache (r_smc) is still exact.
//
// The renderer keeps world-space vertices of static models in a 1.5 MiB client
// array ({st, rgba, xyz}, stride 24) that survives from frame to frame. Its base
// is *0x154955c when *0x1549558 is 0xc (client memory, the only kind this port
// offers). In the whole executable:
//   allocated  0x4db0f0 (renderer/map start), which also empties the entry table
//   written    0x4da9f0 (new entry), case 0xc, REP MOVS of count*24 bytes at
//              entry.first*24; only caller 0x4fa790, which stores the returned
//              entry at [[esi+0x2b0]+ebp] right after the call (0x4fa87b)
//   read       0x4f70f0 / 0x4f7950: xyz at base+12, 3 floats, stride 24; an entry
//              is only drawn through that stored pointer
// pcode2c entry hooks (regenerate.py SMC_HOOKS) run at both writers. The fill is
// not done yet at the hook, so its range is taken from the stored entry when it
// is next needed: the next fill, the next cache draw or the end of the frame.
//
// LIBGL_CR_CACHE (profile/gl_env): 0 = client arrays as before, 2 = compare the
// whole cache with the mirror at every draw (diagnostic, slow).
#include "recomp_rt.h"
#include "guest_addresses.h"
#ifdef SMC_VBO_TEST
#define gl_mt_on 0
#define gl_mt_smc_set(base, settle) ((void)0)
#define gl_mt_smc_written(offset, size, note) ((void)0)
#define gl_mt_smc_copy() ((void *)0)
#define gl_mt_fixed_start(array) ((void)0)
#define gl_mt_run(fn, arg) fn(arg)
#define gl_mt_post(fn, arg) fn(arg)
#else
#include "gl_mt.h"
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SMC_BASE_PTR GAME_SMC_BASE_PTR
#define SMC_KIND GAME_SMC_KIND
#define SMC_KIND_CLIENT 0xcu
#define SMC_BYTES 0x180000u
#define SMC_STRIDE 24u
#define SMC_XYZ 12u
#define SMC_TABLE GAME_SMC_TABLE       // 128 blocks of 0x1c8 bytes with their entries
#define SMC_TABLE_BYTES 0xe400u
#define SMC_CALLER_RET GAME_SMC_CALLER_RET

#ifdef __ANDROID__
extern int gl4es_cr_cache_declare(const void *, size_t, const void *, int, int (*)(void)) __attribute__((weak));
extern void gl4es_cr_cache_written(const void *, size_t) __attribute__((weak));
extern void gl4es_cr_cache_frame(void) __attribute__((weak));
extern unsigned long long gl4es_cr_cache_stats[8] __attribute__((weak));
extern int gl4es_cr_cache_verify __attribute__((weak));
#define SMC_HAVE_GL4ES() (gl4es_cr_cache_declare != NULL)
#elif defined(SMC_VBO_TEST)
int gl4es_cr_cache_declare(const void *, size_t, const void *, int, int (*)(void));
void gl4es_cr_cache_written(const void *, size_t);
void gl4es_cr_cache_frame(void);
extern unsigned long long gl4es_cr_cache_stats[8];
extern int gl4es_cr_cache_verify;
#define SMC_HAVE_GL4ES() 1
#else  // host builds without GL4ES: only the GL thread (gl_mt.c) wants the cache
static int gl4es_cr_cache_declare(const void *a, size_t b, const void *c, int d, int (*e)(void)) { (void)a; (void)b; (void)c; (void)d; (void)e; return 0; }
static void gl4es_cr_cache_written(const void *a, size_t b) { (void)a; (void)b; }
static void gl4es_cr_cache_frame(void) {}
static unsigned long long gl4es_cr_cache_stats[8];
static int gl4es_cr_cache_verify;
#define SMC_HAVE_GL4ES() 0
#endif

enum { FILL_NONE, FILL_ENTRY, FILL_UNKNOWN };
static uint32_t smc_base;           // declared cache, 0 = none
static int smc_fill;                // a fill whose range has not been reported
static uint32_t smc_fill_slot, smc_fill_surface;
static int smc_mode = -1;
static int smc_mirrored;            // GL4ES accepted the cache: report the bytes written

static uint32_t smc_reg(const uint8_t *regs, unsigned off) {
    uint32_t v;
    memcpy(&v, regs + off, sizeof v);
    return v;
}

// With the GL thread, draws read a private copy of the cache (same offsets) and
// GL4ES mirrors that copy: both are updated in the order of the recorded calls.
static void smc_written(uint32_t offset, uint32_t size) {
    if (gl_mt_on) gl_mt_smc_written(offset, size, smc_mirrored ? gl4es_cr_cache_written : NULL);
    else gl4es_cr_cache_written(G(smc_base + offset), size);
}

static void smc_settle(void) {
    const int fill = smc_fill;
    smc_fill = FILL_NONE;
    if (fill == FILL_NONE || !smc_base) return;
    if (fill == FILL_ENTRY) {
        const uint32_t entry = mem32(smc_fill_slot);
        if (!entry) return;         // cache full: 0x4da9f0 returned 0 before writing
        if (entry - SMC_TABLE < SMC_TABLE_BYTES && mem32(entry + 4) == smc_fill_surface) {
            const uint32_t first = mem32(entry + 8), count = mem32(smc_fill_surface + 0x10) >> 16;
            if (first < SMC_BYTES / SMC_STRIDE && count <= SMC_BYTES / SMC_STRIDE - first) {
                smc_written(first * SMC_STRIDE, count * SMC_STRIDE);
                return;
            }
        }
    }
    smc_written(0, SMC_BYTES);
}

// GL4ES, before using the mirror for a draw.
static int smc_sync(void) {
    if (gl_mt_on) return 1;         // the copy is exact at every recorded draw
    smc_settle();
    return smc_base && mem32(SMC_BASE_PTR) == smc_base && mem32(SMC_KIND) == SMC_KIND_CLIENT;
}

// Geometry of the map. Each shader that the map uses owns one array with all the
// vertices drawn with it ({st, lightmap st, rgba, xyz}, stride 32) at
// [shader+0x18c]; [shader+0x188] = 0x19 says it is client memory. Writers in the
// whole executable (CoD 1 / United Offensive):
//   allocated  0x4d0a20 / 0x4dbc20, only called by the next one's caller
//   filled     0x4d0c10 / 0x4dbe10, only called while loading a map (0x4d3590 /
//              its twin), which calls 0x4db0f0 / 0x4e62e0 (codsp_smc_init) first
#ifndef SMC_VBO_TEST
static uint32_t map_array(void) {
    const uint32_t shader = mem32(GAME_DRAW_SHADER);
    if (shader < 0x1000u || !guest_committed(shader) || !guest_committed(shader + 0x18fu)) return 0;
    return mem32(shader + 0x188u) == 0x19u ? mem32(shader + 0x18cu) : 0;
}
#endif

void codsp_smc_init(uint8_t *regs, uint8_t *mem) {
    (void)regs; (void)mem;
    gl_mt_fixed_start(map_array);
    smc_base = 0;
    smc_fill = FILL_NONE;
    if (gl_mt_on) gl_mt_smc_set(0, NULL);
}

static void smc_declare_copy(void *ok) {
    const uint8_t *copy = gl_mt_smc_copy();
    *(int *)ok = gl4es_cr_cache_declare(copy, SMC_BYTES, copy + SMC_XYZ, SMC_STRIDE, smc_sync);
}
static void smc_frame_gl(void *unused) { (void)unused; gl4es_cr_cache_frame(); }

void codsp_smc_fill(uint8_t *regs, uint8_t *mem) {
    (void)mem;
    if (smc_mode < 0) {
        const char *v = getenv("LIBGL_CR_CACHE");
        smc_mode = v && *v ? atoi(v) : 1;
#ifdef CODRECOMP_NATIVE_GL
        smc_mode = 0;               // the native path reads the client arrays itself
#endif
        if (SMC_HAVE_GL4ES()) {
            if (smc_mode == 2) gl4es_cr_cache_verify = 1;
            printf("smc vbo: %s\n", smc_mode == 2 ? "on, verifying" : smc_mode ? "on" : "off");
        }
    }
    if (!smc_mode || !(SMC_HAVE_GL4ES() || gl_mt_on)) return;
    smc_settle();
    const uint32_t base = mem32(SMC_KIND) == SMC_KIND_CLIENT ? mem32(SMC_BASE_PTR) : 0;
    if (gl_mt_on) {
        if (base != smc_base) {
            smc_base = base;
            smc_mirrored = 0;
            if (base && SMC_HAVE_GL4ES()) gl_mt_run(smc_declare_copy, &smc_mirrored);
            gl_mt_smc_set(base, smc_settle);
            if (base) smc_written(0, SMC_BYTES);
        }
    } else if (base != smc_base)
        smc_base = base && gl4es_cr_cache_declare(G(base), SMC_BYTES, G(base + SMC_XYZ), SMC_STRIDE, smc_sync)
            ? base : 0;
    if (!smc_base) return;
    if (mem32(smc_reg(regs, 0x10)) == SMC_CALLER_RET) {
        smc_fill = FILL_ENTRY;
        smc_fill_surface = smc_reg(regs, 4);                                      // ECX
        smc_fill_slot = mem32(smc_reg(regs, 0x18) + 0x2b0u) + smc_reg(regs, 0x14); // [ESI+0x2b0]+EBP
    } else {
        smc_fill = FILL_UNKNOWN;
    }
}

void smc_vbo_frame(uint64_t now_ms) {
    if (!SMC_HAVE_GL4ES() || !smc_base) return;
    smc_settle();
    gl_mt_post(smc_frame_gl, NULL);
    static int stats = -1;
    static uint64_t start;
    static unsigned frames;
    static unsigned long long prev[8];
    if (stats < 0) stats = getenv("CODRECOMP_FRAME_STATS") != NULL;
    if (!stats) return;
    frames++;
    if (!start) start = now_ms;
    if (now_ms - start < 5000) return;
    unsigned long long d[8];
    for (int i = 0; i < 8; i++) { d[i] = gl4es_cr_cache_stats[i] - prev[i]; prev[i] = gl4es_cr_cache_stats[i]; }
    printf("smc vbo: frames=%u vbo_draws/f=%.1f client_draws/f=%.1f upload_KB/f=%.2f uploads/f=%.2f compacted/f=%.1f vertices/f=%.0f verified=%llu bad=%llu\n",
           frames, (double)d[0] / frames, (double)d[1] / frames, (double)d[2] / 1024 / frames,
           (double)d[3] / frames, (double)d[6] / frames, (double)d[7] / frames, d[4], d[5]);
    fflush(stdout);
    frames = 0;
    start = now_ms;
}
