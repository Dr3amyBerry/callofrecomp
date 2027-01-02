// Opt-in GL thread. See gl_mt.h and docs/guides/MULTITHREADING.md.
//
// Every thunk of gl_thunks.c takes its arguments from guest memory at ESP, so a
// recorded call is a copy of that stack frame inside guest address space (a
// region no guest code uses) and replaying it is calling the same thunk with
// the copy's address. Three kinds of call:
//   plain     only values, or a pointer to a few bytes that are copied: recorded
//   draws     glDrawElements/glDrawRangeElements/glDrawArrays with client arrays:
//             the vertices and indices the driver would read are copied, and the
//             arrays are pointed at the copy just before the draw
//   the rest  (queries, uploads, anything not listed): the game thread waits
//             until the GL thread has run it, so guest memory cannot change
// Not being listed is always correct, only slower.
#include "gl_mt.h"
#include "gl_thunks.h"
#include "gl_lookup.h"
#include <SDL.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#ifdef __ARM_NEON
#include <arm_neon.h>
#endif
#ifndef _WIN32
#include <time.h>
#endif

int gl_mt_on;

#ifndef CODRECOMP_GL_MT_ARENA  // guest addresses that the game never uses (above its heap)
#define CODRECOMP_GL_MT_ARENA 0x72000000u
#endif
#define ARENA CODRECOMP_GL_MT_ARENA
#define RING_BYTES (16u << 20)
#define MIRROR (ARENA + RING_BYTES)
#define MAX_RECORD (RING_BYTES / 4)
#define FIXED (MIRROR + 0x200000u)   // copy of the map's geometry: see fixed_range()
#define FIXED_BYTES (96u << 20)
#define FIXED_STRIDE 32u

enum { OP_SKIP, OP_CALL, OP_DRAW, OP_HOST, OP_COPY, OP_DATA };
enum { K_SYNC, K_VALUE, K_BYTES, K_PNAME, K_ARRAY, K_CLIENT_STATE, K_CLIENT_UNIT, K_DRAW_ELEMENTS,
       K_DRAW_RANGE, K_DRAW_ARRAYS, K_IGNORED, K_UNSUPPORTED };

typedef struct { uint32_t total, op, slot, extra; } record;    // 16 bytes, then the payload
// Read as two stack frames: {array, set_unit} is one of glClientActiveTexture, frame one of gl*Pointer.
typedef struct { uint32_t array, set_unit, frame[5], pad; } array_set;
typedef struct { void (*fn)(void *); void *arg; void (*note)(const void *, size_t); uint64_t pad; } host_call;

// ------------------------------------------------------------ call table

typedef struct { const char *name; uint8_t kind, arg, bytes; } rule;
// K_BYTES: argument `arg` points to `bytes` bytes. K_PNAME: the size depends on argument arg - 1.
static const rule rules[] = {
#define V(n) {#n, K_VALUE, 0, 0}
    V(glActiveTexture), V(glActiveTextureARB), V(glAlphaFunc), V(glBegin), V(glBindTexture), V(glBlendFunc),
    V(glClear), V(glClearColor), V(glClearDepth), V(glClearStencil), V(glColor3f), V(glColor3ub), V(glColor4f),
    V(glColor4ub), V(glColorMask), V(glColorMaterial), V(glCopyTexSubImage2D), V(glCullFace), V(glDepthFunc),
    V(glDepthMask), V(glDepthRange), V(glDisable), V(glDrawBuffer), V(glEnable), V(glEnd), V(glFinish), V(glFlush), V(glFogf),
    V(glFogi), V(glFrontFace), V(glHint), V(glLightModelf), V(glLightModeli), V(glLightf), V(glLighti),
    V(glLineWidth), V(glLoadIdentity), V(glMaterialf), V(glMateriali), V(glMatrixMode),
    V(glMultiTexCoord2f), V(glMultiTexCoord2fARB), V(glNormal3f), V(glOrtho), V(glPointSize), V(glPolygonMode),
    V(glPolygonOffset), V(glPopMatrix), V(glPushMatrix), V(glRotatef), V(glScalef), V(glScissor), V(glShadeModel),
    V(glStencilFunc), V(glStencilMask), V(glStencilOp), V(glTexCoord2f), V(glTexEnvf), V(glTexEnvi), V(glTexGenf),
    V(glTexGeni), V(glTexParameterf), V(glTexParameteri), V(glTranslatef), V(glVertex2f),
    V(glVertex3f), V(glViewport),
#undef V
    {"glClipPlane", K_BYTES, 1, 32}, {"glColor3fv", K_BYTES, 0, 12}, {"glColor3ubv", K_BYTES, 0, 3},
    {"glColor4fv", K_BYTES, 0, 16}, {"glColor4ubv", K_BYTES, 0, 4}, {"glLoadMatrixf", K_BYTES, 0, 64},
    {"glMultMatrixf", K_BYTES, 0, 64}, {"glNormal3fv", K_BYTES, 0, 12}, {"glTexCoord2fv", K_BYTES, 0, 8},
    {"glVertex2fv", K_BYTES, 0, 8}, {"glVertex3fv", K_BYTES, 0, 12},
    {"glFogfv", K_PNAME, 1, 0}, {"glFogiv", K_PNAME, 1, 0}, {"glLightModelfv", K_PNAME, 1, 0},
    {"glLightfv", K_PNAME, 2, 0}, {"glMaterialfv", K_PNAME, 2, 0}, {"glTexEnvfv", K_PNAME, 2, 0},
    {"glTexEnviv", K_PNAME, 2, 0}, {"glTexGenfv", K_PNAME, 2, 0}, {"glTexParameterfv", K_PNAME, 2, 0},
    {"glTexParameteriv", K_PNAME, 2, 0},
    {"glVertexPointer", K_ARRAY, 0, 0}, {"glNormalPointer", K_ARRAY, 1, 0}, {"glColorPointer", K_ARRAY, 2, 0},
    {"glTexCoordPointer", K_ARRAY, 3, 0},
    {"glEnableClientState", K_CLIENT_STATE, 1, 0}, {"glDisableClientState", K_CLIENT_STATE, 0, 0},
    {"glClientActiveTexture", K_CLIENT_UNIT, 0, 0}, {"glClientActiveTextureARB", K_CLIENT_UNIT, 0, 0},
    {"glDrawElements", K_DRAW_ELEMENTS, 0, 0}, {"glDrawRangeElements", K_DRAW_RANGE, 0, 0},
    {"glDrawRangeElementsEXT", K_DRAW_RANGE, 0, 0}, {"glDrawArrays", K_DRAW_ARRAYS, 0, 0},
    // Only a hint, and one that invites the driver to read vertices no draw uses.
    {"glLockArraysEXT", K_IGNORED, 0, 0}, {"glUnlockArraysEXT", K_IGNORED, 0, 0},
    // Anything that gives the arrays a meaning this file does not follow.
    {"glBindBuffer", K_UNSUPPORTED, 0, 0}, {"glBindBufferARB", K_UNSUPPORTED, 0, 0},
    {"glInterleavedArrays", K_UNSUPPORTED, 0, 0}, {"glPushClientAttrib", K_UNSUPPORTED, 0, 0},
    {"glPopClientAttrib", K_UNSUPPORTED, 0, 0}, {"glEnableVertexAttribArray", K_UNSUPPORTED, 0, 0},
    {"glEnableVertexAttribArrayARB", K_UNSUPPORTED, 0, 0},
};

#define SLOTS 4096
static struct { const char *name; thunk_fn fn; uint8_t args, kind, arg, bytes; unsigned count, waits; } calls[SLOTS];  // count, waits: statistics

int gl_mt_wanted(void) {
    static int wanted = -1;
    if (wanted < 0) {
        const char *v = getenv("LIBGL_CR_THREAD");
#ifdef __ANDROID__
        wanted = v && *v ? atoi(v) : 1;  // on by default since 0.3.0
#else
        wanted = v && *v ? atoi(v) : 0;
#endif
#ifdef CODRECOMP_NATIVE_GL
        wanted = 0;  // that path reads the client arrays itself
#endif
    }
    return wanted;  // 1 on; 2 recorded but replayed on the game thread; 3 on, checking the static cache copy
}

void gl_mt_bind(int slot, const char *name, thunk_fn fn, int pop) {
    if (slot < 0 || slot >= SLOTS) guest_fatal("GL thread: thunk slot %d", slot);
    calls[slot].name = name;
    calls[slot].fn = fn;
    calls[slot].args = (uint8_t)(pop / 4);
    calls[slot].kind = K_SYNC;
    for (size_t i = 0; i < sizeof rules / sizeof *rules; i++)
        if (!strcmp(rules[i].name, name)) {
            calls[slot].kind = rules[i].kind;
            calls[slot].arg = rules[i].arg;
            calls[slot].bytes = rules[i].bytes;
        }
}

// ------------------------------------------------------------ queue

// Each side's words on cache lines of their own: the two threads run on different
// cores and would otherwise fight for the line on every call.
#define LINE _Alignas(128)
static LINE _Atomic uint64_t head;        // bytes ever written (game thread)
static LINE _Atomic uint64_t tail;        // bytes ever executed (GL thread)
static LINE _Atomic uint64_t producer_waits;  // position the game thread sleeps for, 0 = awake
static _Atomic int consumer_sleeps;
static SDL_sem *producer_sem, *consumer_sem;
static SDL_Thread *thread;
static SDL_threadID game_thread;
static LINE uint64_t wpos;                // game thread only
static uint64_t published, woken;         // game thread: what head says; position of the last wake-up
static uint64_t tail_seen;                // game thread: a past value of tail
static int inline_mode;                   // the game thread replays (mode 2, or in the background)
static gl_mt_stats stats;
static SDL_Window *window;
static SDL_GLContext context;
static int trace;                         // CODRECOMP_FRAME_STATS: per-function counts of waits

static uint8_t *at(uint32_t guest) { return MEM + guest; }
static record *record_at(uint64_t pos) { return (record *)(void *)at(ARENA + (uint32_t)(pos % RING_BYTES)); }

static uint64_t thread_cpu_ns(void) {
#ifdef _WIN32
    extern __declspec(dllimport) void *__stdcall GetCurrentThread(void);
    extern __declspec(dllimport) int __stdcall GetThreadTimes(void *, void *, void *, void *, void *);
    uint64_t t[4] = {0};
    GetThreadTimes(GetCurrentThread(), t, t + 1, t + 2, t + 3);
    return (t[2] + t[3]) * 100;
#else
    struct timespec ts;
    return clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts) ? 0 : (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
#endif
}

static inline void relax(void) {
#if defined(__aarch64__)
    __asm__ volatile("yield");
#elif defined(__x86_64__) || defined(__i386__)
    __builtin_ia32_pause();
#endif
}

#ifdef CODRECOMP_GL_MT_TEST  // random stalls on either side (tests)
static void stall(int side) {
    static int amount = -1;
    static uint32_t seed[2] = {1, 2463534242u};
    if (amount < 0) { const char *v = getenv("CR_MT_STALL"); amount = v ? atoi(v) : 0; }
    if (!amount) return;
    uint32_t *s = seed + side;
    *s ^= *s << 13; *s ^= *s >> 17; *s ^= *s << 5;
    if (*s % 1000 < (uint32_t)amount) SDL_Delay(*s >> 20 & 1);
    else if (*s % 50 == 0) for (volatile int i = 0; i < 3000; i++) {}
}
#else
#define stall(side) ((void)0)
#endif

static struct { thunk_fn array[4], unit; } set;   // the pointer thunks a draw replays
static void execute(const record *r, uint32_t guest) {
    const uint32_t payload = guest + (uint32_t)sizeof *r;
    switch (r->op) {
    case OP_CALL:
        calls[r->slot].fn(payload);
        break;
    case OP_DRAW: {
        const array_set *a = (const array_set *)(const void *)at(payload);
        for (uint32_t i = 0; i < r->extra; i++) {
            const uint32_t base = payload + i * (uint32_t)sizeof *a;
            if (a[i].set_unit) set.unit(base);
            set.array[a[i].array](base + 8);
        }
        calls[r->slot].fn(payload + r->extra * (uint32_t)sizeof *a);
        break;
    }
    case OP_HOST: {
        host_call h;
        memcpy(&h, at(payload), sizeof h);
        h.fn(h.arg);
        break;
    }
    case OP_DATA: {
        void (*fn)(void *);
        memcpy(&fn, at(payload), sizeof fn);
        fn(at(payload + 16));
        break;
    }
    case OP_COPY: {  // extra = offset in the static cache copy
        host_call h;
        memcpy(&h, at(payload), sizeof h);
        const uint32_t size = (uint32_t)(uintptr_t)h.arg;
        memcpy(at(MIRROR + r->extra), at(payload + (uint32_t)sizeof h), size);
        if (h.note) h.note(at(MIRROR + r->extra), size);
        break;
    }
    default: break;
    }
}

static void consume(uint64_t from, uint64_t to) {
    uint64_t told = from;
    while (from != to) {
        record *r = record_at(from);
        const uint32_t total = r->total;
        execute(r, ARENA + (uint32_t)(from % RING_BYTES));
        from += total;
        stall(1);
        if (from != to && from - told < 4096) continue;
        told = from;
        atomic_store(&tail, from);
        uint64_t want = atomic_load(&producer_waits);
        if (want && from >= want && atomic_exchange(&producer_waits, 0)) SDL_SemPost(producer_sem);
    }
}

static _Atomic int stopping;
static int SDLCALL gl_thread(void *unused) {
    (void)unused;
    SDL_SetThreadPriority(SDL_THREAD_PRIORITY_HIGH);
    uint64_t t = atomic_load(&tail);
    for (;;) {
        uint64_t h = atomic_load_explicit(&head, memory_order_acquire);
        for (int spin = 0; h == t && spin < 2000; spin++) { relax(); h = atomic_load_explicit(&head, memory_order_acquire); }
        if (h == t) {
            atomic_store(&consumer_sleeps, 1);
            h = atomic_load(&head);
            if (h == t || !atomic_exchange(&consumer_sleeps, 0)) {
                SDL_SemWait(consumer_sem);
                if (atomic_load(&stopping)) return 0;
            }
            continue;
        }
        consume(atomic_load(&tail), h);  // not t: the game thread may have replayed some itself since
        t = h;
    }
}

static void wake(void) {
    if (atomic_load(&consumer_sleeps) && atomic_exchange(&consumer_sleeps, 0)) SDL_SemPost(consumer_sem);
}

// Recorded calls reach the GL thread in groups; everything does when `now`.
static void publish(int now) {
    if (inline_mode) { consume(atomic_load(&tail), wpos); return; }  // head stays: the GL thread sees nothing
    if (!now && wpos - published < 4096) return;
    published = wpos;
    atomic_store(&head, wpos);
    if (now || wpos - woken > 64u << 10) { woken = wpos; wake(); }
}

static void wait_for(uint64_t pos) {
    if (atomic_load(&tail) >= pos) return;
    const uint64_t start = SDL_GetPerformanceCounter();
    for (int spin = 0; spin < 2000; spin++) { relax(); if (atomic_load(&tail) >= pos) goto done; }
    do {  // look again after waking: the GL thread may have answered an older request with this one's flag
        atomic_store(&producer_waits, pos);
        if (atomic_load(&tail) < pos || !atomic_exchange(&producer_waits, 0)) SDL_SemWait(producer_sem);
    } while (atomic_load(&tail) < pos);
done:
    stats.wait_ns += (uint64_t)((double)(SDL_GetPerformanceCounter() - start) * 1e9 / (double)SDL_GetPerformanceFrequency());
}

// Space for one record; returns the guest address of its payload.
static uint32_t reserve(uint32_t bytes, uint32_t op, uint32_t slot, uint32_t extra) {
    const uint32_t total = ((uint32_t)sizeof(record) + bytes + 15u) & ~15u;
    const uint32_t left = RING_BYTES - (uint32_t)(wpos % RING_BYTES);
    const uint64_t end = wpos + total + (left < total ? left : 0);
    if (end - tail_seen > RING_BYTES && end - (tail_seen = atomic_load_explicit(&tail, memory_order_acquire)) > RING_BYTES) {
        publish(1);
        wait_for(end - RING_BYTES);
        tail_seen = atomic_load_explicit(&tail, memory_order_acquire);
    }
    if (left < total) {
        *record_at(wpos) = (record){left, OP_SKIP, 0, 0};
        wpos += left;
    }
    *record_at(wpos) = (record){total, op, slot, extra};
    const uint32_t payload = ARENA + (uint32_t)(wpos % RING_BYTES) + (uint32_t)sizeof(record);
    wpos += total;   // visible to the GL thread only after publish()
    return payload;
}

static void put32(uint32_t guest, uint32_t v) { memcpy(at(guest), &v, 4); }

static void host_run(void (*fn)(void *), void *arg) {
    host_call h = {fn, arg, NULL, 0};
    memcpy(at(reserve(sizeof h, OP_HOST, 0, 0)), &h, sizeof h);
    publish(1);
    wait_for(wpos);
}

// ------------------------------------------------------------ client arrays, as the game set them

typedef struct { uint32_t size, type, stride, ptr; uint8_t enabled, known, stale; } client_array;
static client_array arrays[11];  // vertex, normal, colour, texture coordinates 0..7
static uint32_t unit, gl_unit;   // glClientActiveTexture: the game's, and the GL thread's once it gets here
static int unsupported_arrays;
static uint32_t smc_base;
static void (*smc_settle)(void);
static struct { int slot[4], unit; } bound;

static uint32_t elem_bytes(const client_array *a) {
    uint32_t n;
    switch (a->type) {
    case 0x1400: case 0x1401: n = 1; break;
    case 0x1402: case 0x1403: n = 2; break;
    case 0x1404: case 0x1405: case 0x1406: n = 4; break;
    case 0x140A: n = 8; break;
    default: return 0;
    }
    return a->size >= 1 && a->size <= 4 ? n * a->size : 0;
}

static uint32_t emit_call(uint32_t slot, uint32_t args, uint32_t extra_bytes) {
    return reserve(4 + 4 * args + 12 + extra_bytes, OP_CALL, slot, 0);
}

static void need_unit(uint32_t u) {
    if (u == gl_unit) return;
    put32(emit_call((uint32_t)bound.unit, 1, 0) + 4, 0x84C0u + u);
    gl_unit = u;
}

static void fill_frame(uint32_t frame, int i, const client_array *a, uint32_t ptr) {
    if (i == 1) { put32(frame + 4, a->type); put32(frame + 8, a->stride); put32(frame + 12, ptr); return; }
    put32(frame + 4, a->size); put32(frame + 8, a->type); put32(frame + 12, a->stride); put32(frame + 16, ptr);
}

// Before a call the game thread waits for: the GL sees the game's own pointers.
static void restore_arrays(void) {
    for (int i = 0; i < 11; i++) {
        if (!arrays[i].known || !arrays[i].stale) continue;
        if (i >= 3) need_unit((uint32_t)i - 3);
        const int kind = i < 3 ? i : 3;
        fill_frame(emit_call((uint32_t)bound.slot[kind], 4, 0), i, &arrays[i], arrays[i].ptr);
        arrays[i].stale = 0;
    }
    need_unit(unit);
}

typedef struct { thunk_fn fn; uint32_t esp, result; } waited;
static void run_waited(void *p) { waited *w = p; w->result = w->fn(w->esp); }

static uint32_t call_and_wait(int slot, uint32_t esp) {
    restore_arrays();
    waited w = {calls[slot].fn, esp, 0};
    stats.syncs++;
    calls[slot].waits++;
    host_run(run_waited, &w);
    return w.result;
}

static int span_ok(uint32_t addr, uint32_t size) {
    return addr >= 0x1000u && size && addr <= UINT32_MAX - size && guest_committed(addr) && guest_committed(addr + size - 1);
}

// The geometry of the map: written while it loads, never again until the next map,
// and three quarters of what the draws of an open scene would copy every frame.
// Its first use copies each 4 KiB block to the same place of a window the GL
// thread reads; later draws only point there. A block is written before any
// recorded draw can name it, and gl_mt_fixed_start empties the queue before the
// blocks are forgotten, so neither thread ever sees a block change.
static uint32_t (*fixed_array)(void);    // base of the draw's array if it is map geometry, else 0
static uint32_t fixed_from;              // guest address at FIXED, 0 = not chosen yet
static uint8_t fixed_have[FIXED_BYTES >> 12], fixed_memory[FIXED_BYTES >> 20];

static int fixed_range(uint32_t first, uint32_t bytes) {
    if (!span_ok(first, bytes)) return 0;
    if (!fixed_from) fixed_from = first > FIXED_BYTES / 2 + (1u << 20) ? (first - FIXED_BYTES / 2) & ~0xFFFFFu : 1u << 20;
    if (first < fixed_from || (uint64_t)(first - fixed_from) + bytes > FIXED_BYTES) return 0;
    const uint32_t end = (first - fixed_from + bytes - 1) >> 12;
    for (uint32_t b = (first - fixed_from) >> 12; b <= end; b++) {
        if (fixed_have[b]) continue;
        if (!fixed_memory[b >> 8]) { guest_commit(FIXED + (b >> 8 << 20), 1u << 20); fixed_memory[b >> 8] = 1; }
        memcpy(at(FIXED + (b << 12)), G(fixed_from + (b << 12)), 4096);
        fixed_have[b] = 1;
    }
    return 1;
}

// Lowest and highest of `count` 16-bit indices: an open scene draws 100,000 of them.
static void index_limits(const uint8_t *p, uint32_t count, uint32_t *lo, uint32_t *hi) {
    uint16_t l = UINT16_MAX, h = 0;
    uint32_t i = 0;
#ifdef __ARM_NEON
    if (count >= 16) {
        uint16x8_t a = vdupq_n_u16(UINT16_MAX), b = vdupq_n_u16(0), c = a, d = b;
        for (; i + 16 <= count; i += 16) {
            const uint16x8_t v = vreinterpretq_u16_u8(vld1q_u8(p + 2 * i)), w = vreinterpretq_u16_u8(vld1q_u8(p + 2 * i + 16));
            a = vminq_u16(a, v); b = vmaxq_u16(b, v);
            c = vminq_u16(c, w); d = vmaxq_u16(d, w);
        }
        l = vminvq_u16(vminq_u16(a, c));
        h = vmaxvq_u16(vmaxq_u16(b, d));
    }
#endif
    for (; i < count; i++) { uint16_t v; memcpy(&v, p + 2 * i, 2); l = v < l ? v : l; h = v > h ? v : h; }
    *lo = l;
    *hi = h;
}

static int draw(int slot, uint32_t esp) {
    const int kind = calls[slot].kind;
    const uint32_t count = ARG(esp, kind == K_DRAW_RANGE ? 3 : kind == K_DRAW_ARRAYS ? 2 : 1);
    if (unsupported_arrays || (int32_t)count <= 0 || count > 1u << 22) return 0;
    uint32_t lo, hi, index_bytes = 0, index_ptr = 0, type = 0;
    if (kind == K_DRAW_ARRAYS) {
        lo = ARG(esp, 1);
        hi = lo + count - 1;
        if ((int32_t)lo < 0 || hi < lo) return 0;
    } else {
        type = ARG(esp, kind == K_DRAW_RANGE ? 4 : 2);
        index_ptr = ARG(esp, kind == K_DRAW_RANGE ? 5 : 3);
        index_bytes = count * (type == 0x1403 ? 2 : type == 0x1405 ? 4 : type == 0x1401 ? 1 : 0);
        if (!index_bytes || !span_ok(index_ptr, index_bytes)) return 0;
        lo = UINT32_MAX;
        hi = 0;
        const uint8_t *p = G(index_ptr);
        if (type == 0x1403) {
            index_limits(p, count, &lo, &hi);
        } else if (type == 0x1405) {
            for (uint32_t i = 0; i < count; i++) { uint32_t v; memcpy(&v, p + 4 * i, 4); lo = v < lo ? v : lo; hi = v > hi ? v : hi; }
        } else {
            for (uint32_t i = 0; i < count; i++) { lo = p[i] < lo ? p[i] : lo; hi = p[i] > hi ? p[i] : hi; }
        }
        if (kind == K_DRAW_RANGE) {  // drivers may read the whole range the caller declares
            const uint32_t start = ARG(esp, 1), end = ARG(esp, 2);
            if (start > end || end > 1u << 20) return 0;
            lo = start < lo ? start : lo;
            hi = end > hi ? end : hi;
        }
    }
    // Group the enabled arrays that share interleaved memory; each group is one copy.
    struct { uint32_t from, bytes, stride, at, limit; } group[11];
    struct { uint8_t array, group; uint32_t offset; } use[11];
    int groups = 0, used = 0, cached = 0;
    const uint32_t map = fixed_array ? fixed_array() : 0;
    int map_ready = -1;              // the range of this draw is in the window (-1 = not looked yet)
    uint64_t data = 0;
    for (int i = 0; i < 11; i++) {
        const client_array *a = arrays + i;
        if (!a->enabled) continue;
        const uint32_t elem = elem_bytes(a);
        if (!a->known || !elem || (int32_t)a->stride < 0) return 0;
        const uint32_t stride = a->stride ? a->stride : elem;
        use[used].array = (uint8_t)i;
        if (smc_base && a->ptr - smc_base < GL_MT_SMC_BYTES) {
            if (smc_settle) smc_settle();
            if (smc_base && a->ptr - smc_base < GL_MT_SMC_BYTES &&
                (uint64_t)(a->ptr - smc_base) + (uint64_t)stride * hi + elem <= GL_MT_SMC_BYTES) {
                cached = 1;
                use[used].group = 255;
                use[used++].offset = a->ptr - smc_base;
                continue;
            }
        }
        if (map && stride == FIXED_STRIDE && a->ptr - map < FIXED_STRIDE && a->ptr - map + elem <= FIXED_STRIDE && hi < 1u << 20) {
            if (map_ready < 0) map_ready = map <= UINT32_MAX - FIXED_STRIDE * (hi + 1) &&
                fixed_range(map + FIXED_STRIDE * lo, FIXED_STRIDE * (hi - lo + 1));
            if (map_ready) {
                use[used].group = 254;
                use[used++].offset = a->ptr - fixed_from;
                continue;
            }
        }
        const uint64_t first = (uint64_t)a->ptr + (uint64_t)stride * lo;
        if (first + (uint64_t)stride * (hi - lo) + elem > UINT32_MAX) return 0;
        int g = 0;
        for (; g < groups; g++)
            if (group[g].stride == stride && a->ptr - group[g].from < stride && a->ptr - group[g].from + elem <= stride) break;
        if (g == groups) {
            // the lowest pointer of an interleaved set may come later: look for it now
            uint32_t base = a->ptr;
            for (int k = i + 1; k < 11; k++) {
                const uint32_t e = elem_bytes(arrays + k);
                if (arrays[k].enabled && e && (arrays[k].stride ? arrays[k].stride : e) == stride &&
                    arrays[k].ptr < base && a->ptr - arrays[k].ptr + elem <= stride) base = arrays[k].ptr;
            }
            group[groups].from = base;
            group[groups].stride = stride;
            group[groups++].limit = 0;
        }
        const uint32_t end = a->ptr - group[g].from + elem;
        if (end > group[g].limit) group[g].limit = end;
        use[used].group = (uint8_t)g;
        use[used++].offset = a->ptr - group[g].from;
    }
    for (int g = 0; g < groups; g++) {
        const uint64_t bytes = (uint64_t)group[g].stride * (hi - lo) + group[g].limit;
        group[g].bytes = bytes < MAX_RECORD ? (uint32_t)bytes : MAX_RECORD;
        group[g].from += group[g].stride * lo;
        if (!span_ok(group[g].from, group[g].bytes)) return 0;  // let the driver do what it did
        data += group[g].bytes + 16;
    }
    const uint32_t args = calls[slot].args;
    const uint32_t frames = (uint32_t)used * (uint32_t)sizeof(array_set) + 4 + 4 * args + 12;
    if (data + index_bytes + frames + 64 > MAX_RECORD) return 0;

    const uint32_t payload = reserve(frames + (uint32_t)data + index_bytes + 32, OP_DRAW, (uint32_t)slot, (uint32_t)used);
    uint32_t to = (payload + frames + 15u) & ~15u;
    for (int g = 0; g < groups; g++) {
        memcpy(at(to), G(group[g].from), group[g].bytes);
        group[g].at = to - group[g].stride * lo;  // address of vertex 0 (never read below lo)
        to = (to + group[g].bytes + 15u) & ~15u;
    }
    for (int n = 0; n < used; n++) {
        client_array *a = arrays + use[n].array;
        const int i = use[n].array;
        array_set s = {(uint32_t)(i < 3 ? i : 3), 0, {0}, 0};
        if (i >= 3 && gl_unit != (uint32_t)i - 3) {
            gl_unit = (uint32_t)i - 3;
            s.set_unit = 0x84C0u + gl_unit;
        }
        const uint32_t set_at = payload + (uint32_t)n * (uint32_t)sizeof s;
        memcpy(at(set_at), &s, sizeof s);
        fill_frame(set_at + 8, i, a, (use[n].group == 255 ? MIRROR : use[n].group == 254 ? FIXED : group[use[n].group].at) + use[n].offset);
        a->stale = 1;
    }
    const uint32_t frame = payload + (uint32_t)used * (uint32_t)sizeof(array_set);
    memcpy(at(frame + 4), G(esp + 4), 4 * args);
    if (index_bytes) {
        memcpy(at(to), G(index_ptr), index_bytes);
        put32(frame + 4 + 4 * (kind == K_DRAW_RANGE ? 5u : 3u), to);
    }
    stats.draws++;
    stats.bytes += data + index_bytes;
    if (gl_mt_wanted() == 3 && map_ready == 1) {  // diagnostic: has the map's geometry changed since it was copied?
        static unsigned checked, bad;
        bad += memcmp(at(FIXED + (map - fixed_from) + FIXED_STRIDE * lo), G(map + FIXED_STRIDE * lo), FIXED_STRIDE * (hi - lo + 1)) != 0;
        if (++checked % 20000 == 0) printf("gl thread: map geometry copy checked=%u bad=%u\n", checked, bad);
    }
    if (gl_mt_wanted() == 3 && cached) {  // diagnostic: is the copy of the static cache exact?
        static unsigned checked, bad;
        publish(1);
        wait_for(wpos);
        bad += memcmp(at(MIRROR), G(smc_base), GL_MT_SMC_BYTES) != 0;
        if (++checked % 2000 == 0) printf("gl thread: static cache copy checked=%u bad=%u\n", checked, bad);
    }
    return 1;
}

#ifdef CODRECOMP_GL_MT_TEST
uint64_t gl_mt_direct_ticks, gl_mt_direct_calls;
int gl_mt_time_calls;
#endif
static uint32_t pname_bytes(uint32_t pname) {
    switch (pname) {
    case 0x1200: case 0x1201: case 0x1202: case 0x1203:  // ambient, diffuse, specular, position
    case 0x1600: case 0x1602: case 0x0B53: case 0x0B66:  // emission, ambient and diffuse, model ambient, fog colour
    case 0x2201: case 0x2501: case 0x2502: case 0x1004: return 16;  // env colour, texgen planes, border colour
    case 0x1204: case 0x1603: return 12;                 // spot direction, colour indexes
    default: return 4;
    }
}

uint32_t gl_mt_call(uint32_t esp) {
    const int slot = gl_mt_slot_now();
    const uint32_t kind = calls[slot].kind, args = calls[slot].args;
    if (!gl_mt_on) {  // before the context exists
#ifdef CODRECOMP_GL_MT_TEST
        const uint64_t t = SDL_GetPerformanceCounter();
        const uint32_t v = calls[slot].fn(esp);
        gl_mt_direct_ticks += SDL_GetPerformanceCounter() - t;
        gl_mt_direct_calls++;
        return v;
#endif
        return calls[slot].fn(esp);
    }
#ifdef CODRECOMP_GL_MT_TEST
    if (gl_mt_time_calls) {
        gl_mt_time_calls = 0;
        const uint64_t t = SDL_GetPerformanceCounter();
        const uint32_t v = gl_mt_call(esp);
        gl_mt_direct_ticks += SDL_GetPerformanceCounter() - t;
        gl_mt_direct_calls++;
        gl_mt_time_calls = 1;
        return v;
    }
#endif
    stats.calls++;
    calls[slot].count++;
    stall(0);
    switch (kind) {
    case K_VALUE:
        memcpy(at(emit_call((uint32_t)slot, args, 0) + 4), G(esp + 4), 4 * args);
        publish(0);
        return 0;
    case K_BYTES: case K_PNAME: {
        const uint32_t ptr = ARG(esp, calls[slot].arg);
        const uint32_t bytes = kind == K_BYTES ? calls[slot].bytes : pname_bytes(ARG(esp, calls[slot].arg - 1));
        if (!span_ok(ptr, bytes)) break;
        const uint32_t payload = emit_call((uint32_t)slot, args, bytes), copy = payload + 4 + 4 * args + 12;
        memcpy(at(payload + 4), G(esp + 4), 4 * args);
        memcpy(at(copy), G(ptr), bytes);
        put32(payload + 4 + 4 * calls[slot].arg, copy);
        publish(0);
        return 0;
    }
    case K_ARRAY: {
        const uint32_t which = calls[slot].arg;
        client_array *a = arrays + (which < 3 ? which : 3 + unit);
        if (which == 1) { a->size = 3; a->type = ARG(esp, 0); a->stride = ARG(esp, 1); a->ptr = ARG(esp, 2); }
        else { a->size = ARG(esp, 0); a->type = ARG(esp, 1); a->stride = ARG(esp, 2); a->ptr = ARG(esp, 3); }
        a->known = a->stale = 1;
        return 0;
    }
    case K_CLIENT_UNIT:
        if (ARG(esp, 0) - 0x84C0u >= 8) break;
        unit = ARG(esp, 0) - 0x84C0u;
        return 0;
    case K_CLIENT_STATE: {
        const uint32_t array = ARG(esp, 0) - 0x8074u;  // GL_VERTEX_ARRAY, NORMAL, COLOR, INDEX, TEXTURE_COORD
        if (array > 4 || array == 3) { unsupported_arrays |= calls[slot].arg; break; }
        if (array == 4) need_unit(unit);
        arrays[array < 3 ? array : 3 + unit].enabled = calls[slot].arg;
        memcpy(at(emit_call((uint32_t)slot, args, 0) + 4), G(esp + 4), 4 * args);
        publish(0);
        return 0;
    }
    case K_DRAW_ELEMENTS: case K_DRAW_RANGE: case K_DRAW_ARRAYS:
        if (!draw(slot, esp)) break;
        publish(0);
        return 0;
    case K_IGNORED:
        return 0;
    case K_UNSUPPORTED:
        unsupported_arrays = 1;
        break;
    default: break;
    }
    return call_and_wait(slot, esp);
}

// ------------------------------------------------------------ context, frames

static void take_context(void *result) { *(int *)result = SDL_GL_MakeCurrent(window, context); }
static void drop_context(void *unused) { (void)unused; SDL_GL_MakeCurrent(window, NULL); }

int gl_mt_owns_context(void) { return gl_mt_on && !inline_mode; }

// To the background: SDL saves and restores the context on the game thread, so
// the game thread takes it back and replays its own records until it returns.
static _Atomic int background;
static int SDLCALL app_event(void *unused, SDL_Event *e) {
    (void)unused;
    if (e->type == SDL_APP_DIDENTERFOREGROUND) atomic_store(&background, 0);
    if (e->type != SDL_APP_DIDENTERBACKGROUND || SDL_ThreadID() != game_thread) return 1;
    atomic_store(&background, 1);
    if (gl_mt_owns_context()) {
        host_run(drop_context, NULL);
        inline_mode = 1;
        SDL_GL_MakeCurrent(window, context);
        printf("gl thread: context back on the game thread (background)\n");
    }
    return 1;
}

static void hand_over(void) {
    int failed = 0;
    SDL_GL_MakeCurrent(window, NULL);
    inline_mode = 0;
    host_run(take_context, &failed);
    if (failed) {
        inline_mode = 1;
        SDL_GL_MakeCurrent(window, context);
        printf("gl thread: off, no context there: %s\n", SDL_GetError());
    }
}

static void stop(void) {
    if (!thread || SDL_ThreadID() == SDL_GetThreadID(thread)) return;  // a fatal error on the GL thread itself
    if (gl_mt_owns_context()) host_run(drop_context, NULL);
    inline_mode = 1;
    atomic_store(&stopping, 1);
    SDL_SemPost(consumer_sem);
    SDL_WaitThread(thread, NULL);
    thread = NULL;
}

static int failed_over;  // the GL thread could not take the context: do not try again
void gl_mt_start(void *w, void *c) {
    static const char *const pointer[4] = {"glVertexPointer", "glNormalPointer", "glColorPointer", "glTexCoordPointer"};
    if (gl_mt_on || !gl_mt_wanted() || gl_mt_wanted() == 4) return;  // 4: tests, times the direct calls
    window = w;
    context = c;
    game_thread = SDL_ThreadID();
    trace = getenv("CODRECOMP_FRAME_STATS") != NULL;
    size_t count = 0;
    while (gl_thunks[count].name) count++;
    for (int i = 0; i < 5; i++) {  // a private slot each, above every slot guest.c hands out
        const thunk_def *d = gl_find_sorted_thunk(gl_thunks, count, i < 4 ? pointer[i] : "glClientActiveTextureARB");
        if (!d) return;
        gl_mt_bind(SLOTS - 1 - i, d->name, d->fn, d->pop);
        if (i < 4) { bound.slot[i] = SLOTS - 1 - i; set.array[i] = d->fn; }
        else { bound.unit = SLOTS - 1 - i; set.unit = d->fn; }
    }
    guest_commit(ARENA, RING_BYTES + GL_MT_SMC_BYTES);
    producer_sem = SDL_CreateSemaphore(0);
    consumer_sem = SDL_CreateSemaphore(0);
    if (!producer_sem || !consumer_sem) return;
    if (gl_mt_wanted() == 2) inline_mode = 1;
    else {
        thread = SDL_CreateThreadWithStackSize(gl_thread, "CR GL", 4u << 20, NULL);
        if (!thread) { printf("gl thread: off, %s\n", SDL_GetError()); return; }
        SDL_AddEventWatch(app_event, NULL);
        atexit(stop);
    }
    gl_mt_on = 1;
    if (thread) { hand_over(); failed_over = inline_mode; }
    printf("gl thread: %s\n", inline_mode ? "recording, replayed on the game thread" : "on");
    fflush(stdout);
}

void gl_mt_run(void (*fn)(void *), void *arg) {
    if (!gl_mt_on) { fn(arg); return; }
    restore_arrays();
    host_run(fn, arg);
}

void gl_mt_post(void (*fn)(void *), void *arg) {
    if (!gl_mt_on) { fn(arg); return; }
    host_call h = {fn, arg, NULL, 0};
    memcpy(at(reserve(sizeof h, OP_HOST, 0, 0)), &h, sizeof h);
    publish(0);
}

void *gl_mt_record(void (*fn)(void *), uint32_t bytes) {
    uint8_t *payload = at(reserve(bytes + 16, OP_DATA, 0, 0));
    memcpy(payload, &fn, sizeof fn);
    return payload + 16;
}
void gl_mt_commit(void) { publish(0); }

static uint64_t frame_end[2];  // positions after the last two presented frames
void gl_mt_swap(void (*present)(void *), void *arg) {
    if (inline_mode && thread && !failed_over && !atomic_load(&background) && SDL_GL_GetCurrentContext() == context) {
        hand_over();
        failed_over = inline_mode;
        printf("gl thread: %s\n", inline_mode ? "stays off" : "on again");
    }
    host_call h = {present, arg, NULL, 0};
    memcpy(at(reserve(sizeof h, OP_HOST, 0, 0)), &h, sizeof h);
    publish(1);
    tail_seen = atomic_load_explicit(&tail, memory_order_acquire);
    if (wpos - tail_seen > stats.max_queue) stats.max_queue = wpos - tail_seen;
    frame_end[0] = frame_end[1];
    frame_end[1] = wpos;
    wait_for(frame_end[0]);  // the frame before this one must be out
}

// ------------------------------------------------------------ static model cache

void gl_mt_smc_set(uint32_t guest_base, void (*settle)(void)) { smc_base = guest_base; smc_settle = settle; }
void *gl_mt_smc_copy(void) { return at(MIRROR); }

void gl_mt_smc_written(uint32_t offset, uint32_t size, void (*note)(const void *, size_t)) {
    while (size) {
        const uint32_t n = size < 256u << 10 ? size : 256u << 10;
        host_call h = {NULL, (void *)(uintptr_t)n, note, 0};
        const uint32_t payload = reserve(sizeof h + n, OP_COPY, 0, offset);
        memcpy(at(payload), &h, sizeof h);
        memcpy(at(payload + (uint32_t)sizeof h), G(smc_base + offset), n);
        publish(0);
        offset += n;
        size -= n;
    }
}

// A map starts to load: forget the previous one.
void gl_mt_fixed_start(uint32_t (*array)(void)) {
    if (!gl_mt_on) return;
    if (fixed_from) {
        publish(1);
        wait_for(wpos);
        memset(fixed_have, 0, sizeof fixed_have);
        fixed_from = 0;
    }
    const char *v = getenv("LIBGL_CR_MAP");  // profile/gl_env: 0 = copy with each draw, as before
    fixed_array = v && *v == '0' ? NULL : array;
}

// ------------------------------------------------------------ statistics

static void read_cpu(void *out) { *(uint64_t *)out = thread_cpu_ns(); }
void gl_mt_take_stats(gl_mt_stats *out) {
    static uint64_t before;
    uint64_t cpu = 0;
    if (gl_mt_owns_context()) gl_mt_run(read_cpu, &cpu);
    *out = stats;
    out->cpu_ns = before && cpu > before ? cpu - before : 0;
    before = cpu;
    memset(&stats, 0, sizeof stats);
    if (!trace) return;
    static int reports;
    if (++reports % 5 == 0) {  // which functions make the game thread wait
        printf("gl thread waits:");
        for (int i = 0; i < SLOTS; i++) {
            if (calls[i].waits) printf(" %s=%u", calls[i].name, calls[i].waits);
            calls[i].waits = calls[i].count = 0;
        }
        printf("\n");
    }
}
