/* Collision traces the game repeats or that cannot touch anything.
 *
 * In a fight one sixth of the game thread goes into CM_BoxTrace (UO 0x41e190,
 * CoD 1 0x41cd60) and most of those calls are of two kinds:
 *   - the same question again: the client predicts a move that the server makes
 *     afterwards, parked vehicles look for the ground under each wheel, soldiers
 *     that stand still. The map never changes, so the previous answer is the answer;
 *   - against every solid object of the scene, near or not (CG_ClipMoveToEntities,
 *     CM_TransformedBoxTrace): a box test first says which ones cannot be touched.
 * The units call these functions before the translated code (tools/recomp/hle/trace.py).
 * They answer as the original does: same result bytes, same counters.
 *
 * LIBGL_CR_TRACE in profile/gl_env: 0 = off, 2 = run the original too, compare
 * and count (slow). */
#include "recomp_rt.h"
#include "guest_addresses.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

uint32_t guest_call(uint32_t fn, int n, const uint32_t *args);

#define RESULT 48u            /* trace_t: fraction, end, normal, flags, contents, material, entity, two flags */
#define WORLD_BYTES 0xc0u     /* clipMap_t up to its check count: name, sizes and arrays of the loaded map */
#define BOX_HANDLE 0x1ffu     /* temporary box of an entity; 0x1fe = as a capsule */
#define MARGIN 2.0            /* the original stops 1/8 before a surface; positions are binary32 */

enum { ENTRIES = 1024, KEY = 16 };
typedef struct { uint32_t key[KEY]; uint8_t result[RESULT]; uint32_t used, pad[3]; } entry;
static _Alignas(64) entry entries[ENTRIES];
static uint8_t world[WORLD_BYTES];
static uint32_t world_curves;
static struct { unsigned calls, hits, far_calls, far, solids, near, checked, bad; } stats;

static int mode(void) {
    static int m = -1;
    if (m < 0) { const char *v = getenv("LIBGL_CR_TRACE"); m = v && *v ? atoi(v) : 1; }
    return m;
}
static uint32_t mem16(uint32_t a) { uint16_t v; memcpy(&v, MEM + a, 2); return v; }
static float f32(uint32_t a) { float v; memcpy(&v, MEM + a, 4); return v; }
static uint32_t reg(const uint8_t *regs, int off) { uint32_t v; memcpy(&v, regs + off, 4); return v; }
static void set(uint8_t *regs, int off, uint32_t v) { memcpy(regs + off, &v, 4); }
static void leave(uint8_t *regs) {
    const uint32_t sp = reg(regs, 0x10), to = mem32(sp);
    set(regs, 0x284, to);
    set(regs, 0x10, sp + 4);
    PC = to;
}
static void report(void) {
    if (++stats.checked % 50000) return;
    printf("trace check: checked=%u bad=%u | same %u of %u, far %u of %u, near solids %u of %u\n", stats.checked, stats.bad,
           stats.hits, stats.calls, stats.far, stats.far_calls, stats.near, stats.solids);
}

/* ---- the same question to the map: CM_BoxTrace(eax = capsule or 0, ecx = maxs, edx = mins; stack) */

static struct { uint32_t key[KEY], result_at; entry *e; int compare; } pending;

/* Called at the entry: 1 = answered, the function has returned. */
int trace_world_begin(uint8_t *regs) {
    pending.e = NULL;
    const uint32_t sp = reg(regs, 0x10), result = mem32(sp + 4), start = mem32(sp + 8), end = mem32(sp + 12);
    const uint32_t handle = mem32(sp + 16), mins = reg(regs, 8), maxs = reg(regs, 4);
    if (handle >= 0x1feu || reg(regs, 0) || !mode()) return 0;
    const uint32_t curves = mem32(mem32(GAME_CM_NOCURVES) + 0x20);
    if (memcmp(world, MEM + GAME_CM, WORLD_BYTES) || curves != world_curves) {  // another map
        memset(entries, 0, sizeof entries);
        memcpy(world, MEM + GAME_CM, WORLD_BYTES);
        world_curves = curves;
    }
    uint32_t *k = pending.key;
    k[0] = mem32(result);  // starting fraction
    memcpy(k + 1, MEM + start, 12);
    memcpy(k + 4, MEM + end, 12);
    if (mins) memcpy(k + 7, MEM + mins, 12); else memset(k + 7, 0, 12);
    if (maxs) memcpy(k + 10, MEM + maxs, 12); else memset(k + 10, 0, 12);
    k[13] = handle;
    k[14] = mem32(sp + GAME_TRACE_MASK);
    k[15] = mem32(sp + GAME_TRACE_MASK + 4);  // capsule
    uint64_t h = 0;
    for (int i = 0; i < KEY; i += 2) h = (h ^ (k[i] | (uint64_t)k[i + 1] << 32)) * 0x9E3779B97F4A7C15u, h ^= h >> 29;
    entry *e = entries + (h >> 16) % ENTRIES;
    pending.e = e;
    pending.result_at = result;
    pending.compare = 0;
    stats.calls++;
    if (e->used && !memcmp(e->key, k, sizeof e->key)) {
        stats.hits++;
        if (mode() == 2) { pending.compare = 1; return 0; }
        memcpy(MEM + result, e->result, RESULT);
        const uint32_t count = mem32(GAME_CM + WORLD_BYTES) + 1;
        memcpy(MEM + GAME_CM + WORLD_BYTES, &count, 4);
        set(regs, 0, start);
        set(regs, 4, 0);
        leave(regs);
        return 1;
    }
    return 0;
}
/* Called when the original has returned to its caller. */
void trace_world_end(void) {
    entry *e = pending.e;
    if (!e) return;
    pending.e = NULL;
    if (pending.compare) {
        stats.bad += memcmp(e->result, MEM + pending.result_at, RESULT) != 0;
        report();
    }
    memcpy(e->key, pending.key, sizeof e->key);
    memcpy(e->result, MEM + pending.result_at, RESULT);
    e->used = 1;
}

/* ---- objects out of reach */

typedef struct { double lo[3], hi[3], radius; } sweep;  /* box of the whole movement; radius: of the moving box */

static void sweep_of(sweep *s, uint32_t start, uint32_t end, uint32_t a, uint32_t b, int capsule) {
    double lo[3], hi[3], r = 0, l = 0, h = 0;
    for (int i = 0; i < 3; i++) {
        const double u = a ? f32(a + 4 * i) : 0, v = b ? f32(b + 4 * i) : 0, m = fabs(u) > fabs(v) ? fabs(u) : fabs(v);
        lo[i] = u < v ? u : v;
        hi[i] = u < v ? v : u;
        r += m * m;
        l = lo[i] < l ? lo[i] : l;
        h = hi[i] > h ? hi[i] : h;
    }
    s->radius = sqrt(r);
    for (int i = 0; i < 3; i++) {
        const double p = f32(start + 4 * i), q = f32(end + 4 * i);
        s->lo[i] = (p < q ? p : q) + (capsule ? l : lo[i]);
        s->hi[i] = (p < q ? q : p) + (capsule ? h : hi[i]);
    }
}
/* The movement stays away from the object [lo, hi] at origin (turned: by any angle).
 * Every comparison is false with a NaN: then the original decides. */
static int apart(const sweep *s, const double lo[3], const double hi[3], uint32_t origin, int turned) {
    double grow = MARGIN, l[3], h[3];
    if (turned) {
        double r = 0;
        for (int i = 0; i < 3; i++) { const double a = fabs(lo[i]), b = fabs(hi[i]), m = a > b ? a : b; r += m * m; }
        for (int i = 0; i < 3; i++) { h[i] = sqrt(r); l[i] = -h[i]; }
        grow += 2 * s->radius;
    } else {
        for (int i = 0; i < 3; i++) { l[i] = lo[i]; h[i] = hi[i]; }
    }
    for (int i = 0; i < 3; i++) {
        const double o = f32(origin + 4 * i);
        if (s->lo[i] - (o + h[i]) > grow || (o + l[i]) - s->hi[i] > grow) return 1;
    }
    return 0;
}
static int model_bounds(uint32_t handle, double lo[3], double hi[3]) {
    uint32_t at = GAME_CM + 0xe0;  // the temporary box
    if (handle < 0x1feu) {
        if (handle >= mem32(GAME_CM + 0x80)) return 0;
        at = mem32(GAME_CM + 0x84) + handle * 0x28;
    } else if (handle > BOX_HANDLE) return 0;
    for (int i = 0; i < 3; i++) { lo[i] = f32(at + 4 * i); hi[i] = f32(at + 12 + 4 * i); }
    return 1;
}
static int turned(uint32_t angles) { return !(f32(angles) == 0 && f32(angles + 4) == 0 && f32(angles + 8) == 0); }

static struct { int on; uint32_t at; uint8_t result[RESULT]; } far_check, clip_check;

/* CM_TransformedBoxTrace(eax, ecx = box, edx = angles; stack: result, start, end, model, mask, origin, capsule) */
int trace_model_begin(uint8_t *regs) {
    far_check.on = 0;
    if (!mode()) return 0;
    const uint32_t sp = reg(regs, 0x10), result = mem32(sp + 4), start = mem32(sp + 8), end = mem32(sp + 12);
    const uint32_t handle = mem32(sp + 16), origin = mem32(sp + 24), capsule = mem32(sp + 28);
    double lo[3], hi[3];
    sweep s;
    stats.far_calls++;
    if (!handle || !model_bounds(handle, lo, hi)) return 0;
    sweep_of(&s, start, end, reg(regs, 0), reg(regs, 4), capsule != 0);
    if (!apart(&s, lo, hi, origin, handle != BOX_HANDLE && turned(reg(regs, 8)))) return 0;
    stats.far++;
    uint8_t out[RESULT] = {0};
    const float fraction = f32(result);
    memcpy(out, &fraction, 4);
    for (int i = 0; i < 3; i++) {
        const float a = f32(start + 4 * i), b = f32(end + 4 * i), v = (float)(((double)b - a) * fraction + a);
        memcpy(out + 4 + 4 * i, &v, 4);
    }
    if (mode() == 2) { far_check.on = 1; far_check.at = result; memcpy(far_check.result, out, RESULT); return 0; }
    memcpy(MEM + result, out, RESULT);
    const uint32_t count = mem32(GAME_CM + WORLD_BYTES) + 1;
    memcpy(MEM + GAME_CM + WORLD_BYTES, &count, 4);
    set(regs, 0, 0);
    set(regs, 4, 0);
    leave(regs);
    return 1;
}
void trace_model_end(void) {
    if (!far_check.on) return;
    far_check.on = 0;
    stats.bad += memcmp(far_check.result, MEM + far_check.at, RESULT) != 0;
    report();
}

/* CG_ClipMoveToEntities(start, mins, maxs, end, skip, mask, capsule, result): the original asks
 * about every solid object of the snapshot, some 70 in a fight, and two or three are near.
 * It runs here with a list of only those; the list is put back before returning. */
enum { SOLIDS = 1024 };
static int clipping;

static int near_solids(uint32_t sp, uint32_t count, uint32_t *near) {
    const uint32_t skip = mem32(sp + 20), mask = mem32(sp + 24);
    const int once = MEM[mem32(sp + 32) + 0x2e] != 0;  // already all solid: the original stops after the first one
    sweep s;
    int n = 0;
    sweep_of(&s, mem32(sp + 4), mem32(sp + 16), mem32(sp + 8), mem32(sp + 12), mem32(sp + 28) != 0);
    for (uint32_t i = 0; i < count; i++) {
        const uint32_t ent = mem32(GAME_CG_SOLIDS + 4 * i), solid = mem32(ent + 0x80);
        double lo[3], hi[3];
        int away;
        if (mem16(ent + 6) == skip) continue;
        if (solid == 0xffffffu) {  // a movable piece of the map: only known here while it rests
            away = !mem32(ent + 0x14) && !mem32(ent + 0x38) && model_bounds(mem16(ent + 12), lo, hi) &&
                apart(&s, lo, hi, ent + 0x20, turned(ent + 0x44));
        } else {
            const uint8_t type = MEM[ent];
            if (!(mask & (type == 1 ? 0x2000000u : type == 11 ? 0x4000u : type == 13 ? 0x4000000u : 1u))) continue;
            hi[0] = hi[1] = solid & 0xff;
            lo[0] = lo[1] = -hi[0];
            lo[2] = -(double)(solid >> 8 & 0xff);
            hi[2] = (double)(solid >> 16 & 0xff) - 32;
            away = apart(&s, lo, hi, ent + GAME_CENT_ORIGIN, 0);
        }
        stats.solids++;
        if (!away) near[n++] = ent;
        if (once) break;
    }
    stats.near += n;
    return n;
}
int trace_clip_begin(uint8_t *regs) {
    if (clipping) return 0;
    clip_check.on = 0;
    const uint32_t count = mem32(GAME_CG_SOLID_COUNT);
    if (!mode() || !count || count > SOLIDS) return 0;
    static uint32_t near[SOLIDS], all[SOLIDS];
    const uint32_t sp = reg(regs, 0x10), result = mem32(sp + 32);
    const uint32_t n = (uint32_t)near_solids(sp, count, near);
    uint8_t before[RESULT];
    memcpy(before, MEM + result, RESULT);
    if (n) {
        uint32_t args[8];
        memcpy(args, MEM + sp + 4, sizeof args);
        memcpy(all, MEM + GAME_CG_SOLIDS, 4 * count);
        memcpy(MEM + GAME_CG_SOLIDS, near, 4 * n);
        memcpy(MEM + GAME_CG_SOLID_COUNT, &n, 4);
        clipping = 1;
        guest_call(GAME_CG_CLIP, 8, args);
        clipping = 0;
        recomp_miss = 0;  // the units run with it clear
        memcpy(MEM + GAME_CG_SOLID_COUNT, &count, 4);
        memcpy(MEM + GAME_CG_SOLIDS, all, 4 * count);
    }
    if (mode() == 2) {
        clip_check.on = 1;
        clip_check.at = result;
        memcpy(clip_check.result, MEM + result, RESULT);
        memcpy(MEM + result, before, RESULT);
        PC = GAME_CG_CLIP;
        return 0;
    }
    leave(regs);
    return 1;
}
void trace_clip_end(void) {
    if (clipping || !clip_check.on) return;
    clip_check.on = 0;
    stats.bad += memcmp(clip_check.result, MEM + clip_check.at, RESULT) != 0;
    report();
}
