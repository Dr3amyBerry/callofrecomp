// runtime/gl_mt.c with a pretend OpenGL whose only output is a hash of what it
// was asked and of every byte it read from client memory. The same random
// program runs straight on the thunks and through the recorder; the "game"
// scribbles over its buffers after each call, so a late or missing copy shows.
// Usage: gl_mt_smoke MODE SEED ROUNDS   (MODE = LIBGL_CR_THREAD: 1, 2 or 3)
#define CODRECOMP_GL_MT_TEST
#include "../tools/recomp/runtime/gl_mt.c"
#include <stdarg.h>
#ifdef _WIN32  // gl_mt.c declares what it needs itself: windows.h would clash
__declspec(dllimport) void *__stdcall VirtualAlloc(void *, size_t, unsigned long, unsigned long);
#define MEM_COMMIT 0x1000
#define MEM_RESERVE 0x2000
#define PAGE_NOACCESS 1
#define PAGE_READWRITE 4
#else
#include <sys/mman.h>
#endif

uint8_t *MEM;
static int slot_now;
static uint64_t hash;
static SDL_threadID gl_owner;          // thread the pretend context is current on
static SDL_EventFilter watch;
static unsigned wrong_thread, frames_out;

void guest_fatal(const char *fmt, ...) {
    va_list ap; va_start(ap, fmt); vprintf(fmt, ap); va_end(ap); printf("\n"); fflush(stdout); _Exit(3);
}
void guest_commit(uint32_t a, uint32_t n) {
#ifdef _WIN32
    if (!VirtualAlloc(MEM + a, n, MEM_COMMIT, PAGE_READWRITE)) _Exit(4);
#else
    (void)a; (void)n;
#endif
}
int guest_committed(uint32_t a) { return (a >= 0x100000u && a < 0x1000000u) || a >= ARENA; }
int gl_mt_slot_now(void) { return slot_now; }
int SDL_GL_MakeCurrent(SDL_Window *w, SDL_GLContext c) { (void)w; gl_owner = c ? SDL_ThreadID() : 0; return 0; }
SDL_GLContext SDL_GL_GetCurrentContext(void) { return gl_owner == SDL_ThreadID() ? (SDL_GLContext)&hash : NULL; }
void SDL_AddEventWatch(SDL_EventFilter f, void *u) { (void)u; watch = f; }

static void mix(uint64_t v) { hash = (hash ^ v) * 0x100000001b3ull; hash ^= hash >> 29; }
static void mix_bytes(uint32_t a, uint32_t n) { for (uint32_t i = 0; i < n; i++) mix(MEM[a + i]); }
static void here(void) { if (gl_owner != SDL_ThreadID()) wrong_thread++; }

static struct { uint32_t size, type, stride, ptr, on; } ga[11];
static uint32_t gunit;
static void fold(uint32_t esp, int n, uint32_t id) { here(); mix(id); for (int i = 0; i < n; i++) mix(ARG(esp, i)); }
static void vertex(uint32_t v) {
    for (int i = 0; i < 11; i++) if (ga[i].on) {
        const uint32_t e = (ga[i].type == 0x1401 ? 1 : 4) * ga[i].size;
        mix((uint64_t)i); mix_bytes(ga[i].ptr + v * (ga[i].stride ? ga[i].stride : e), e);
    }
}
static uint32_t index_at(uint32_t p, uint32_t type, uint32_t i) {
    uint16_t s; uint32_t w;
    if (type == 0x1401) return MEM[p + i];
    if (type == 0x1403) { memcpy(&s, MEM + p + 2 * i, 2); return s; }
    memcpy(&w, MEM + p + 4 * i, 4); return w;
}
#define T(n) static uint32_t t_##n(uint32_t esp)
static void setp(int i, uint32_t s, uint32_t t, uint32_t d, uint32_t p) { here(); ga[i].size = s; ga[i].type = t; ga[i].stride = d; ga[i].ptr = p; }
T(glVertexPointer) { setp(0, ARG(esp, 0), ARG(esp, 1), ARG(esp, 2), ARG(esp, 3)); return 0; }
T(glNormalPointer) { setp(1, 3, ARG(esp, 0), ARG(esp, 1), ARG(esp, 2)); return 0; }
T(glColorPointer) { setp(2, ARG(esp, 0), ARG(esp, 1), ARG(esp, 2), ARG(esp, 3)); return 0; }
T(glTexCoordPointer) { setp(3 + (int)gunit, ARG(esp, 0), ARG(esp, 1), ARG(esp, 2), ARG(esp, 3)); return 0; }
T(glClientActiveTextureARB) { here(); gunit = ARG(esp, 0) - 0x84C0u; return 0; }
static void on(uint32_t cap, uint32_t v) { cap -= 0x8074u; ga[cap < 3 ? cap : 3 + gunit].on = v; mix(cap * 2 + v); here(); }
T(glEnableClientState) { on(ARG(esp, 0), 1); return 0; }
T(glDisableClientState) { on(ARG(esp, 0), 0); return 0; }
T(glDrawElements) {
    fold(esp, 3, 100);
    for (uint32_t i = 0; i < ARG(esp, 1); i++) vertex(index_at(ARG(esp, 3), ARG(esp, 2), i));
    return 0;
}
T(glDrawRangeElements) {
    fold(esp, 5, 101);
    for (uint32_t v = ARG(esp, 1); v <= ARG(esp, 2); v++) vertex(v);   // a driver that reads the declared range
    for (uint32_t i = 0; i < ARG(esp, 3); i++) vertex(index_at(ARG(esp, 5), ARG(esp, 4), i));
    return 0;
}
T(glDrawArrays) { fold(esp, 3, 102); for (uint32_t i = 0; i < ARG(esp, 2); i++) vertex(ARG(esp, 1) + i); return 0; }
T(glBindTexture) { fold(esp, 2, 1); return 0; }
T(glColor4f) { fold(esp, 4, 2); return 0; }
T(glLoadMatrixf) { here(); mix(3); mix_bytes(ARG(esp, 0), 64); return 0; }
T(glTexEnvfv) { fold(esp, 2, 4); mix_bytes(ARG(esp, 2), ARG(esp, 1) == 0x2201 ? 16 : 4); return 0; }
T(glGetError) { (void)esp; here(); mix(5); return (uint32_t)hash; }                          // a result
T(glTexImage2D) { fold(esp, 1, 6); mix_bytes(ARG(esp, 1), 4096); return 0; }                 // a big read
T(glGetIntegerv) { here(); const uint32_t v = (uint32_t)(hash >> 7); memcpy(MEM + ARG(esp, 1), &v, 4); return 0; }
#define D(n, args) {"opengl32.dll", #n, t_##n, 4 * args}
const thunk_def gl_thunks[] = {  // sorted by name
    D(glBindTexture, 2), D(glClientActiveTextureARB, 1), D(glColor4f, 4), D(glColorPointer, 4), D(glDisableClientState, 1),
    D(glDrawArrays, 3), D(glDrawElements, 4), D(glDrawRangeElements, 6), D(glEnableClientState, 1), D(glGetError, 0),
    D(glGetIntegerv, 2), D(glLoadMatrixf, 1), D(glNormalPointer, 3), D(glTexCoordPointer, 4), D(glTexEnvfv, 3),
    D(glTexImage2D, 2), D(glVertexPointer, 4), {0}};
enum { BIND, UNIT, COLOR, CPTR, DISABLE, ARRAYS, ELEMENTS, RANGE, ENABLE, ERROR_, GETINT, MATRIX, NPTR, TPTR, ENVFV, IMAGE, VPTR };

static int recorded;
#define STACK 0x100000u
#define DATA 0x200000u
#define INDEX 0x600000u
#define CACHE 0x800000u
#define MAP 0xA00000u                  // geometry that only changes with the map
#define MAP_VERTICES 60000u
static uint32_t seed;
static uint32_t rnd(uint32_t n) { seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5; return seed % n; }
static uint32_t gl(int fn, int n, ...) {
    uint32_t a[8] = {0};
    va_list ap; va_start(ap, n); for (int i = 0; i < n; i++) a[i] = va_arg(ap, uint32_t); va_end(ap);
    memcpy(MEM + STACK + 4, a, sizeof a);
    slot_now = fn;
    const uint32_t v = recorded ? gl_mt_call(STACK) : gl_thunks[fn].fn(STACK);
    memset(MEM + STACK, 0xAA, 64);
    return v;
}
static void scribble(uint32_t at_, uint32_t n) { for (uint32_t i = 0; i < n; i += 4) { const uint32_t v = seed * 2654435761u + i * 40503u; memcpy(MEM + at_ + i, &v, 4); } rnd(2); }
static void out(void *arg) { here(); mix(77); mix((uint64_t)(uintptr_t)arg); frames_out++; }
static void cache_put(uint32_t offset, uint32_t n) { scribble(CACHE + offset, n); if (recorded) gl_mt_smc_written(offset, n, NULL); }

static uint32_t map_base;              // of the draw being made, 0 = not the map
static uint32_t map_now(void) { return map_base; }
static void new_map(void) { if (recorded) gl_mt_fixed_start(map_now); scribble(MAP, 32 * MAP_VERTICES); }

static uint64_t program(uint32_t s, int rounds) {
    seed = s; hash = 1469598103934665603ull;
    memset(ga, 0, sizeof ga); gunit = 0;
    uint64_t returned = 0;
    scribble(DATA, 0x300000); scribble(CACHE, GL_MT_SMC_BYTES);
    if (recorded) { gl_mt_smc_set(CACHE, NULL); cache_put(0, GL_MT_SMC_BYTES); } else cache_put(0, GL_MT_SMC_BYTES);
    new_map();
    for (int c = 0; c < 3; c++) gl(DISABLE, 1, 0x8074u + (uint32_t)c);
    for (uint32_t u = 0; u < 8; u++) { gl(UNIT, 1, 0x84C0u + u); gl(DISABLE, 1, 0x8078u); }
    gl(UNIT, 1, 0x84C0u);
    for (int r = 0; r < rounds; r++) {
        const uint32_t k = rnd(64);
        if (k < 14) gl(BIND, 2, 0xDE1u, rnd(500));
        else if (k < 20) gl(COLOR, 4, rnd(99), rnd(99), rnd(99), rnd(99));
        else if (k < 24) { scribble(DATA, 64); gl(MATRIX, 1, DATA); scribble(DATA, 64); }
        else if (k < 27) { gl(ENVFV, 3, 0x2300u, rnd(2) ? 0x2201u : 0x2200u, DATA + 128); scribble(DATA + 128, 16); }
        else if (k == 27) returned = returned * 31 + gl(ERROR_, 0);
        else if (k == 28) { gl(GETINT, 2, 1u, DATA + 256); returned = returned * 31 + mem32(DATA + 256); }
        else if (k == 29) { gl(IMAGE, 2, 9u, DATA + 4096); scribble(DATA + 4096, 4096); }
        else if (k == 30) cache_put(rnd(0x17000u) * 16, 16 * (1 + rnd(200)));
        else if (k == 31) { if (recorded) gl_mt_swap(out, (void *)(uintptr_t)r); else out((void *)(uintptr_t)r); }
        else if (k == 32) {   // the app goes to the background and returns
            if (rnd(4)) continue;
            const int leave = recorded && watch;
            SDL_Event e;
            e.type = SDL_APP_DIDENTERBACKGROUND;
            if (leave) { watch(NULL, &e); if (gl_owner != SDL_ThreadID()) wrong_thread++; }
            gl(BIND, 2, 1u, 1u);
            e.type = SDL_APP_DIDENTERFOREGROUND;
            if (leave) watch(NULL, &e);
        }
        else if (k < 36) { const uint32_t u = rnd(3); gl(UNIT, 1, 0x84C0u + u); gl(rnd(2) ? ENABLE : DISABLE, 1, 0x8078u); }
        else if (k == 36 && rnd(20) == 0) new_map();
        else if (k < 38) gl(rnd(2) ? ENABLE : DISABLE, 1, 0x8074u + 1 + rnd(2));
        else {   // set arrays and draw
            const uint32_t verts = 1 + rnd(rnd(20) ? 300 : 4000), base = DATA + 0x10000u + 16 * rnd(1000);
            const int cache = rnd(4) == 0, map = !cache && rnd(3) == 0, soa = !map && rnd(3) == 0;
            map_base = map ? MAP + 32 * rnd(MAP_VERTICES - 4000u) : 0;
            const uint32_t st = map ? 32 : 40, p = cache ? CACHE + 40 * rnd(500) : map ? map_base : base;
            gl(ENABLE, 1, 0x8074u);
            gl(VPTR, 4, 3u, 0x1406u, soa && !cache ? 16u : st, p + (soa ? 0 : 12u));
            gl(NPTR, 3, 0x1406u, st, p + (soa && !cache ? 0x40000u : 0u));
            if (map && rnd(4) == 0) gl(CPTR, 4, 4u, 0x1401u, 40u, base);  // one array that is not the map's
            else gl(CPTR, 4, 4u, 0x1401u, soa && !cache ? 0u : st, p + (soa && !cache ? 0x90000u : 24u));
            for (uint32_t u = 0; u < 3; u++) { gl(UNIT, 1, 0x84C0u + u); gl(TPTR, 4, 2u, 0x1406u, st, p + (map ? 24u : 28u + (u == 1 ? 4 : 0))); }
            if (rnd(2)) gl(UNIT, 1, 0x84C0u);
            const uint32_t n = 3 * (1 + rnd(200)), kind = rnd(5), first = rnd(verts), wide = rnd(2);
            for (uint32_t i = 0; i < n; i++) {
                const uint32_t v = first + rnd(verts - first); const uint16_t v16 = (uint16_t)v;
                if (wide) memcpy(MEM + INDEX + 4 * i, &v, 4); else memcpy(MEM + INDEX + 2 * i, &v16, 2);
            }
            if (kind == 0) gl(ARRAYS, 3, 4u, first, verts - first);
            else if (kind < 3) gl(ELEMENTS, 4, 4u, n, wide ? 0x1405u : 0x1403u, INDEX);
            else gl(RANGE, 6, 4u, rnd(2) ? first : 0u, verts - 1, n, wide ? 0x1405u : 0x1403u, INDEX);
            scribble(INDEX, 4 * n); scribble(base, 40 * 8);
            if (soa) { scribble(base + 0x40000u, 640); scribble(base + 0x90000u, 640); }
        }
    }
    if (recorded) { gl_mt_smc_set(0, NULL); gl_mt_run(out, NULL); } else out(NULL);
    return hash ^ returned;
}

int main(int argc, char **argv) {
    if (argc < 4) return 2;
#ifdef _WIN32
    _putenv_s("LIBGL_CR_THREAD", argv[1]);
    MEM = VirtualAlloc(NULL, 0x80000000u, MEM_RESERVE, PAGE_NOACCESS);
#else
    setenv("LIBGL_CR_THREAD", argv[1], 1);
    MEM = mmap(NULL, 0x80000000u, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
#endif
    guest_commit(0x100000u, 0xF00000u);
    const uint32_t s = (uint32_t)strtoul(argv[2], NULL, 10) * 2654435761u | 1u;
    const int rounds = atoi(argv[3]);
    gl_owner = SDL_ThreadID();
    const uint64_t direct = program(s, rounds);
    for (int i = 0; gl_thunks[i].name; i++) gl_mt_bind(i, gl_thunks[i].name, gl_thunks[i].fn, gl_thunks[i].pop);
    gl_mt_start(&hash, &hash);
    recorded = 1;
    const uint64_t through = program(s, rounds);
    printf("mode %s seed %s: direct %016llx recorded %016llx frames %u draws %u waits %u wrong thread %u\n", argv[1], argv[2],
           (unsigned long long)direct, (unsigned long long)through, frames_out, stats.draws, stats.syncs, wrong_thread);
    fflush(stdout);
    return !(gl_mt_on && direct == through && !wrong_thread && stats.draws > 100);
}
