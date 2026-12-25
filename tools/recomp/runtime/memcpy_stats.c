// Opt-in memcpy/memmove accounting by call site (build_android.py --memcpy-stats).
//
// libmain is linked with -Wl,--wrap=memcpy,--wrap=memmove,--wrap=__memcpy_chk,
// --wrap=__memmove_chk, so every call from OUR code (generated rep movs,
// Com_Memcpy HLE, runtime, GL thunks, audio) lands here first and is bucketed by
// its return address: calls, bytes, a size histogram and the CPU counter ticks
// spent inside libc. With profile/frame_stats present it prints every 5 s:
//
//   memcpy stats: frames=… ms/frame=… calls/f=… KB/f=… us/f=… sizes<=64/256/1K/4K/16K/more=…
//   memcpy site: <lib>+0x<off> <symbol>+0x<off> calls/f=… KB/f=… us/f=… avg=…B
//   gl4es client arrays: draws/f=… client/f=… locked/f=… verts/f=… used_KB/f=… stale_KB/f=…
//     index_KB/f=… pos_repeat_KB/f=… interleaved_KB/f=…
//   texcoords 4f5940: calls/f=… copies/f=… copy_KB/f=… avoidable/f=… avoidable_KB/f=… transformed/f=…
//     transformed_KB/f=… restores/f=… poisoned/f=… avoidable_kept/f=…
//   texcoords 4f5940 kind=<tcGen> fast=0|1 tcmod=0|1: bundles/f=… KB/f=…
//
// used/stale: client attributes the GLES program reads / leaves enabled but does
// not read. pos_repeat: positions with the same pointer and index range as the
// previous draw under a lock (upper bound for a per-lock position VBO).
// interleaved: attributes inside the same vertex struct as an earlier one
// (copied twice if the driver copies each attribute on its own).
//
// <lib>+0x<off> feeds llvm-symbolizer --obj=<unstripped libmain.so>. The GL4ES
// line comes from patches/gl4es/client-array-copy-stats.patch: copies the GLES
// driver itself makes (Mali's memmove for client arrays) cannot be wrapped from
// here, so they are estimated from the arrays and index ranges of each draw.
// Timing reads CNTVCT_EL0 (13–26 MHz): small copies are 0 or 1 tick, unbiased
// only in aggregate. This build is for attribution, not for FPS.
#ifdef CODRECOMP_MEMCPY_STATS
#define _GNU_SOURCE
#include "memcpy_stats.h"
#include <dlfcn.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void *__real_memcpy(void *dst, const void *src, size_t n);
void *__real_memmove(void *dst, const void *src, size_t n);
void *__real___memcpy_chk(void *dst, const void *src, size_t n, size_t dst_len);
void *__real___memmove_chk(void *dst, const void *src, size_t n, size_t dst_len);

#define MS_SLOTS 4096u
#define MS_PROBES 64
#define MS_BUCKETS 6

typedef struct ms_slot {
    uintptr_t site;
    uint64_t calls, bytes, ticks;
    uint64_t hist[MS_BUCKETS];
} ms_slot;

static ms_slot ms_table[MS_SLOTS];
static uint64_t ms_lost_calls, ms_lost_bytes;

static inline uint64_t ms_ticks(void) {
#if defined(__aarch64__)
    uint64_t t;
    __asm__ volatile("mrs %0, cntvct_el0" : "=r"(t));
    return t;
#else
    return 0;
#endif
}

static inline unsigned ms_bucket(size_t n) {
    return n <= 64 ? 0 : n <= 256 ? 1 : n <= 1024 ? 2 : n <= 4096 ? 3 : n <= 16384 ? 4 : 5;
}

static void ms_record(uintptr_t site, size_t n, uint64_t ticks) {
    uint32_t h = (uint32_t)((uint64_t)(site >> 2) * 2654435761u) & (MS_SLOTS - 1);
    for (int probe = 0; probe < MS_PROBES; probe++, h = (h + 1) & (MS_SLOTS - 1)) {
        ms_slot *s = &ms_table[h];
        uintptr_t cur = __atomic_load_n(&s->site, __ATOMIC_RELAXED);
        if (cur == 0) {
            uintptr_t expected = 0;
            if (!__atomic_compare_exchange_n(&s->site, &expected, site, 0, __ATOMIC_RELAXED,
                                             __ATOMIC_RELAXED) && expected != site)
                continue;
        } else if (cur != site) {
            continue;
        }
        __atomic_fetch_add(&s->calls, 1, __ATOMIC_RELAXED);
        __atomic_fetch_add(&s->bytes, (uint64_t)n, __ATOMIC_RELAXED);
        __atomic_fetch_add(&s->ticks, ticks, __ATOMIC_RELAXED);
        __atomic_fetch_add(&s->hist[ms_bucket(n)], 1, __ATOMIC_RELAXED);
        return;
    }
    __atomic_fetch_add(&ms_lost_calls, 1, __ATOMIC_RELAXED);
    __atomic_fetch_add(&ms_lost_bytes, (uint64_t)n, __ATOMIC_RELAXED);
}

#define MS_SITE() ((uintptr_t)__builtin_return_address(0))

void *__wrap_memcpy(void *dst, const void *src, size_t n) {
    uint64_t t0 = ms_ticks();
    void *r = __real_memcpy(dst, src, n);
    ms_record(MS_SITE(), n, ms_ticks() - t0);
    return r;
}

void *__wrap_memmove(void *dst, const void *src, size_t n) {
    uint64_t t0 = ms_ticks();
    void *r = __real_memmove(dst, src, n);
    ms_record(MS_SITE(), n, ms_ticks() - t0);
    return r;
}

void *__wrap___memcpy_chk(void *dst, const void *src, size_t n, size_t dst_len) {
    uint64_t t0 = ms_ticks();
    void *r = __real___memcpy_chk(dst, src, n, dst_len);
    ms_record(MS_SITE(), n, ms_ticks() - t0);
    return r;
}

void *__wrap___memmove_chk(void *dst, const void *src, size_t n, size_t dst_len) {
    uint64_t t0 = ms_ticks();
    void *r = __real___memmove_chk(dst, src, n, dst_len);
    ms_record(MS_SITE(), n, ms_ticks() - t0);
    return r;
}

typedef struct ms_row {
    uintptr_t site;
    uint64_t calls, bytes, ticks;
} ms_row;

static int ms_row_cmp(const void *a, const void *b) {
    const ms_row *x = a, *y = b;
    uint64_t kx = x->ticks ? x->ticks : x->bytes >> 10, ky = y->ticks ? y->ticks : y->bytes >> 10;
    if (kx != ky) return kx < ky ? 1 : -1;
    return x->bytes < y->bytes ? 1 : x->bytes > y->bytes ? -1 : 0;
}

static ms_row ms_rows[MS_SLOTS];
// ComputeTexCoords HLE counters (tools/recomp/hle/codsp_tc.py, CODSP_TC_STATS_LAYOUT),
// defined in the generated unit when it is compiled with CODRECOMP_TC_STATS.
extern unsigned long long codsp_hle_tc_stats[64] __attribute__((weak));
static unsigned long long ms_tc_prev[64];
#define MS_GL_COUNTERS 9  // gl4es_cr_copy_stats[] in client-array-copy-stats.patch
static unsigned long long ms_gl_prev[MS_GL_COUNTERS];
static const unsigned long long *ms_gl;  // GL4ES counters, NULL if libGL lacks the patch

static void ms_take_gl(unsigned long long out[MS_GL_COUNTERS]) {
    for (int i = 0; i < MS_GL_COUNTERS; i++) {
        unsigned long long v = ms_gl ? __atomic_load_n(&ms_gl[i], __ATOMIC_RELAXED) : 0;
        out[i] = v - ms_gl_prev[i];
        ms_gl_prev[i] = v;
    }
}

static void ms_take(ms_row *rows, unsigned *count, uint64_t hist[MS_BUCKETS]) {
    unsigned n = 0;
    for (unsigned i = 0; i < MS_SLOTS; i++) {
        ms_slot *s = &ms_table[i];
        uintptr_t site = __atomic_load_n(&s->site, __ATOMIC_RELAXED);
        if (!site) continue;
        ms_row r = { site, __atomic_exchange_n(&s->calls, 0, __ATOMIC_RELAXED),
                     __atomic_exchange_n(&s->bytes, 0, __ATOMIC_RELAXED),
                     __atomic_exchange_n(&s->ticks, 0, __ATOMIC_RELAXED) };
        for (int b = 0; b < MS_BUCKETS; b++)
            if (hist) hist[b] += __atomic_exchange_n(&s->hist[b], 0, __ATOMIC_RELAXED);
            else __atomic_store_n(&s->hist[b], 0, __ATOMIC_RELAXED);
        if (rows && r.calls) rows[n++] = r;
    }
    if (count) *count = n;
}

static uint64_t ms_freq(void) {
#if defined(__aarch64__)
    uint64_t f;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(f));
    return f ? f : 1;
#else
    return 1;
#endif
}

void memcpy_stats_frame(uint64_t now_ms) {
    static int enabled = -1;
    static uint64_t start_ms, frames;
    if (enabled < 0) {
        enabled = getenv("CODRECOMP_FRAME_STATS") != NULL;
        if (enabled) {
            ms_gl = (const unsigned long long *)dlsym(RTLD_DEFAULT, "gl4es_cr_copy_stats");
            printf("memcpy stats: on (wrapping memcpy/memmove/__memcpy_chk/__memmove_chk; gl4es client-array counters %s)\n",
                   ms_gl ? "present" : "absent");
        }
    }
    if (!enabled) return;
    if (!start_ms) {  // drop everything copied while loading before the first frame
        start_ms = now_ms; frames = 0;
        ms_take(NULL, NULL, NULL);
        unsigned long long gl[MS_GL_COUNTERS]; ms_take_gl(gl);
        __atomic_store_n(&ms_lost_calls, 0, __ATOMIC_RELAXED);
        __atomic_store_n(&ms_lost_bytes, 0, __ATOMIC_RELAXED);
        return;
    }
    frames++;
    if (now_ms - start_ms < 5000) return;
    uint64_t hist[MS_BUCKETS] = {0};
    unsigned n = 0;
    ms_take(ms_rows, &n, hist);
    unsigned long long gl[MS_GL_COUNTERS];
    ms_take_gl(gl);
    qsort(ms_rows, n, sizeof ms_rows[0], ms_row_cmp);
    const double f = frames ? (double)frames : 1.0, us = 1e6 / (double)ms_freq();
    uint64_t calls = 0, bytes = 0, ticks = 0;
    for (unsigned i = 0; i < n; i++) { calls += ms_rows[i].calls; bytes += ms_rows[i].bytes; ticks += ms_rows[i].ticks; }
    printf("memcpy stats: frames=%llu ms/frame=%.2f sites=%u calls/f=%.1f KB/f=%.1f us/f=%.1f"
           " sizes<=64/256/1K/4K/16K/more=%llu/%llu/%llu/%llu/%llu/%llu lost=%llu/%lluB\n",
           (unsigned long long)frames, (double)(now_ms - start_ms) / f, n, calls / f, bytes / 1024.0 / f,
           ticks * us / f, (unsigned long long)hist[0], (unsigned long long)hist[1],
           (unsigned long long)hist[2], (unsigned long long)hist[3], (unsigned long long)hist[4],
           (unsigned long long)hist[5], (unsigned long long)__atomic_exchange_n(&ms_lost_calls, 0, __ATOMIC_RELAXED),
           (unsigned long long)__atomic_exchange_n(&ms_lost_bytes, 0, __ATOMIC_RELAXED));
    for (unsigned i = 0; i < n && i < 20; i++) {
        const ms_row *r = &ms_rows[i];
        Dl_info info;
        const char *lib = "?", *sym = "?";
        uintptr_t lib_off = r->site, sym_off = 0;
        if (dladdr((const void *)r->site, &info)) {
            if (info.dli_fname) { lib = strrchr(info.dli_fname, '/'); lib = lib ? lib + 1 : info.dli_fname; }
            if (info.dli_fbase) lib_off = r->site - (uintptr_t)info.dli_fbase;
            if (info.dli_sname) { sym = info.dli_sname; sym_off = r->site - (uintptr_t)info.dli_saddr; }
        }
        printf("memcpy site: %s+0x%llx %s+0x%llx calls/f=%.1f KB/f=%.2f us/f=%.1f avg=%lluB\n",
               lib, (unsigned long long)lib_off, sym, (unsigned long long)sym_off, r->calls / f,
               r->bytes / 1024.0 / f, r->ticks * us / f, (unsigned long long)(r->bytes / r->calls));
    }
    if (ms_gl)
        printf("gl4es client arrays: draws/f=%.1f client/f=%.1f locked/f=%.1f verts/f=%.0f used_KB/f=%.1f"
               " stale_KB/f=%.1f index_KB/f=%.1f pos_repeat_KB/f=%.1f interleaved_KB/f=%.1f\n",
               gl[0] / f, gl[6] / f, gl[7] / f, gl[1] / f, gl[2] / 1024.0 / f, gl[3] / 1024.0 / f,
               gl[4] / 1024.0 / f, gl[5] / 1024.0 / f, gl[8] / 1024.0 / f);
    if (codsp_hle_tc_stats) {
        static const char *const kinds[7] = {"texture", "lightmap", "normal3", "tangent3", "binormal3", "zero", "other"};
        unsigned long long d[64];
        for (int i = 0; i < 64; i++) {
            unsigned long long v = __atomic_load_n(&codsp_hle_tc_stats[i], __ATOMIC_RELAXED);
            d[i] = v - ms_tc_prev[i]; ms_tc_prev[i] = v;
        }
        unsigned long long copies = 0, copy_bytes = 0;  // memmove copies of kinds 0-4 (zero fill excluded)
        for (int i = 0; i < 40; i += 2) if (d[i + 1]) { copies += d[i]; copy_bytes += d[i + 1]; }
        printf("texcoords 4f5940: calls/f=%.1f copies/f=%.1f copy_KB/f=%.1f avoidable/f=%.1f avoidable_KB/f=%.1f"
               " transformed/f=%.1f transformed_KB/f=%.1f restores/f=%.1f poisoned/f=%.1f avoidable_kept/f=%.1f\n",
               d[56] / f, copies / f, copy_bytes / 1024.0 / f, d[61] / f, d[62] / 1024.0 / f, d[57] / f,
               d[58] / 1024.0 / f, d[59] / f, d[60] / f, d[63] / f);
        for (int k = 0; k < 7; k++)
            for (int fast = 0; fast < 2; fast++)
                for (int mod = 0; mod < 2; mod++) {
                    const int i = ((k * 2 + fast) * 2 + mod) * 2;
                    if (d[i]) printf("texcoords 4f5940 kind=%s fast=%d tcmod=%d: bundles/f=%.1f KB/f=%.1f\n",
                                     kinds[k], fast, mod, d[i] / f, d[i + 1] / 1024.0 / f);
                }
    }
    fflush(stdout);
    start_ms = now_ms; frames = 0;
}
#endif
