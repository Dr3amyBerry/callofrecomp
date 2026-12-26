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
extern unsigned long long gl4es_cr_cache_stats[6] __attribute__((weak));
extern int gl4es_cr_cache_verify __attribute__((weak));
#define SMC_HAVE_GL4ES() (gl4es_cr_cache_declare != NULL)
#elif defined(SMC_VBO_TEST)
int gl4es_cr_cache_declare(const void *, size_t, const void *, int, int (*)(void));
void gl4es_cr_cache_written(const void *, size_t);
void gl4es_cr_cache_frame(void);
extern unsigned long long gl4es_cr_cache_stats[6];
extern int gl4es_cr_cache_verify;
#define SMC_HAVE_GL4ES() 1
#endif

#ifdef SMC_HAVE_GL4ES
enum { FILL_NONE, FILL_ENTRY, FILL_UNKNOWN };
static uint32_t smc_base;           // declared cache, 0 = none
static int smc_fill;                // a fill whose range has not been reported
static uint32_t smc_fill_slot, smc_fill_surface;
static int smc_mode = -1;

static uint32_t smc_reg(const uint8_t *regs, unsigned off) {
    uint32_t v;
    memcpy(&v, regs + off, sizeof v);
    return v;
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
                gl4es_cr_cache_written(G(smc_base + first * SMC_STRIDE), count * SMC_STRIDE);
                return;
            }
        }
    }
    gl4es_cr_cache_written(G(smc_base), SMC_BYTES);
}

// GL4ES, before using the mirror for a draw.
static int smc_sync(void) {
    smc_settle();
    return smc_base && mem32(SMC_BASE_PTR) == smc_base && mem32(SMC_KIND) == SMC_KIND_CLIENT;
}

void codsp_smc_init(uint8_t *regs, uint8_t *mem) {
    (void)regs; (void)mem;
    smc_base = 0;
    smc_fill = FILL_NONE;
}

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
    if (!smc_mode || !SMC_HAVE_GL4ES()) return;
    smc_settle();
    const uint32_t base = mem32(SMC_KIND) == SMC_KIND_CLIENT ? mem32(SMC_BASE_PTR) : 0;
    if (base != smc_base)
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
    gl4es_cr_cache_frame();
    static int stats = -1;
    static uint64_t start;
    static unsigned frames;
    static unsigned long long prev[6];
    if (stats < 0) stats = getenv("CODRECOMP_FRAME_STATS") != NULL;
    if (!stats) return;
    frames++;
    if (!start) start = now_ms;
    if (now_ms - start < 5000) return;
    unsigned long long d[6];
    for (int i = 0; i < 6; i++) { d[i] = gl4es_cr_cache_stats[i] - prev[i]; prev[i] = gl4es_cr_cache_stats[i]; }
    printf("smc vbo: frames=%u vbo_draws/f=%.1f client_draws/f=%.1f upload_KB/f=%.2f uploads/f=%.2f verified=%llu bad=%llu\n",
           frames, (double)d[0] / frames, (double)d[1] / frames, (double)d[2] / 1024 / frames,
           (double)d[3] / frames, d[4], d[5]);
    fflush(stdout);
    frames = 0;
    start = now_ms;
}
#else  // host builds without GL4ES: the hooks have nothing to report
void codsp_smc_init(uint8_t *regs, uint8_t *mem) { (void)regs; (void)mem; }
void codsp_smc_fill(uint8_t *regs, uint8_t *mem) { (void)regs; (void)mem; }
#endif
