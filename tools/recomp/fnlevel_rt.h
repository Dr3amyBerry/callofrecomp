// Runtime helpers for function units emitted by tools/recomp/fnlevel.py.
#pragma once
#include "recomp_rt.h"

// Exact binary80 conversions: the encodings that x87 code produces almost
// always (finite normal binary64 values and zeros) inline, every other
// encoding through recomp_rt.h's own f2d/d2f, out of line. Results are
// bit-identical to f2d/d2f for every input (tests/test_fnlevel.py).
__attribute__((noinline, unused)) static double fnl_f2d80_slow(u128 v) { return f2d(v, 10); }
__attribute__((noinline, unused)) static u128 fnl_d2f80_slow(double d) { return d2f(d, 10); }

__attribute__((unused)) static inline double fnl_f2d(u128 v, int n) {
    if (n == 10) {
        const uint64_t b = (uint64_t)v;
        const unsigned se = (unsigned)(v >> 64) & 0xffffu;
        const unsigned e = se & 0x7fffu;
        uint64_t bits;
        if ((unsigned)(e - 15361u) <= 2045u &&
            (b & UINT64_C(0x80000000000007ff)) == UINT64_C(0x8000000000000000)) {
            // J bit set, low 11 bits zero (53-bit rounding is exact), normal binary64 range.
            bits = ((uint64_t)(se & 0x8000u) << 48) | ((uint64_t)(e - 15360u) << 52) |
                   ((b >> 11) & UINT64_C(0x000fffffffffffff));
        } else if ((b | e) == 0) {
            bits = (uint64_t)(se & 0x8000u) << 48;  // +-0
        } else {
            return fnl_f2d80_slow(v);
        }
        double d;
        memcpy(&d, &bits, 8);
        return d;
    }
    return f2d(v, n);
}

__attribute__((unused)) static inline u128 fnl_d2f(double d, int n) {
    if (n == 10) {
        uint64_t b;
        memcpy(&b, &d, 8);
        const unsigned e = (unsigned)(b >> 52) & 0x7ffu;
        if ((unsigned)(e - 1u) < 0x7feu) {
            const unsigned se = (unsigned)((b >> 48) & 0x8000u) | (e + (16383u - 1023u));
            return ((u128)se << 64) |
                   (UINT64_C(0x8000000000000000) | ((b & UINT64_C(0x000fffffffffffff)) << 11));
        }
        if ((b << 1) == 0)
            return (u128)((b >> 48) & 0x8000u) << 64;  // +-0
        return fnl_d2f80_slow(d);
    }
    return d2f(d, n);
}

// Direct call of another chunk, as pcode2c --fast-direct-calls does inline:
// bounded depth; the callee's RET leaves recomp_miss set, which only belongs
// to the chunk the dispatcher called. Returns 0 when the depth is exhausted
// (the caller then returns to the dispatcher with PC at the callee).
#define FNL_CALL_DEPTH 200
// The callee reaches guest state through the globals R and MEM, not through
// the unit's restrict (LLVM noalias) parameters, so C lets the compiler assume
// the call leaves that memory alone and forward values stored before it to
// loads after it (ESP after the callee's RET, for instance). Escaping both
// pointers into an opaque asm with a memory clobber removes that licence.
// No miscompilation was observed without it (host clang, differential); it
// costs no instruction. pcode2c --fast-direct-calls has the same pattern.
#define FNL_ESCAPE(r, m) __asm__ __volatile__("" : : "r"(r), "r"(m) : "memory")
__attribute__((noinline, unused)) static int fnl_call(void (*fn)(void)) {
    if (recomp_depth >= FNL_CALL_DEPTH)
        return 0;
    recomp_depth++;
    recomp_miss = 0;
    fn();
    recomp_depth--;
    recomp_miss = 0;
    return 1;
}

// Unit calls (fnlevel.py --unit-calls): a CALL whose target starts another
// unit calls that unit's C function directly, without fnl_call, the callee
// chunk's wrapper switch or the dispatcher; same depth bound as fnl_call.
// recomp_miss is 0 whenever a unit runs (guest_run clears it before a chunk;
// whatever sets it returns straight to guest_run or to a direct call that
// clears it) and units never set it, so fnl_ucall leaves it 0 as fnl_call
// does without touching it. Units are then extern (hidden: a direct branch,
// no PLT) so units in other parts can call them.
#if defined(_WIN32)
#define FNL_UNIT __attribute__((noinline))
#else
#define FNL_UNIT __attribute__((noinline, visibility("hidden")))
#endif
typedef void (*fnl_unit_fn)(uint8_t *restrict, uint8_t *restrict);
__attribute__((always_inline, unused)) static inline int fnl_ucall(fnl_unit_fn fn, uint8_t *restrict r,
                                                                 uint8_t *restrict m) {
    if (recomp_depth >= FNL_CALL_DEPTH)
        return 0;
    recomp_depth++;
    fn(r, m);
    recomp_depth--;
    return 1;
}

// Indirect unit calls (fnlevel.py --indirect-unit-calls): a CALLIND, BRANCHIND
// or jump whose target PC starts a unit calls that unit through the module's
// unit table, an open-addressing hash (linear probing, key 0 = empty slot)
// generated once per module by `fnlevel.py patch` (fnlevel.unit_table).
// PC 0 never starts a unit: its lookup ends at an empty slot whose function
// is NULL. A PC that starts no unit returns 0 with PC unchanged, and the unit
// leaves through the dispatcher exactly as without the table.
#if defined(_WIN32)
#define FNL_HIDDEN
#else
#define FNL_HIDDEN __attribute__((visibility("hidden")))
#endif
#define FNL_UHASH(pc, bits) ((uint32_t)((uint32_t)(pc) * UINT32_C(0x9E3779B1)) >> (32u - (bits)))
__attribute__((always_inline, unused)) static inline fnl_unit_fn fnl_ufind(const uint32_t *keys,
                                                                         const fnl_unit_fn *fns,
                                                                         unsigned bits, uint32_t pc) {
    const uint32_t mask = (UINT32_C(1) << bits) - 1u;
    uint32_t h = FNL_UHASH(pc, bits);
    for (;;) {
        const uint32_t k = keys[h];
        if (k == pc)
            return fns[h];
        if (k == 0)
            return 0;
        h = (h + 1u) & mask;
    }
}
#ifndef FNL_ICALL_HIT
#define FNL_ICALL_HIT() ((void)0)  // fnlevel_diff counts table hits
#endif
#ifndef FNL_SWITCH_HIT
#define FNL_SWITCH_HIT() ((void)0)  // fnlevel_diff counts switch jumps that stay in the unit
#endif
// Call the unit that starts at PC, if any (same depth bound as fnl_ucall).
__attribute__((always_inline, unused)) static inline int fnl_icall(const uint32_t *keys, const fnl_unit_fn *fns,
                                                                 unsigned bits, uint8_t *restrict r,
                                                                 uint8_t *restrict m) {
    const fnl_unit_fn fn = fnl_ufind(keys, fns, bits, PC);
    if (!fn)
        return 0;
    FNL_ICALL_HIT();
    return fnl_ucall(fn, r, m);
}

// Chunk calls (fnlevel.py --chunk-calls, with --indirect-unit-calls): a
// CALLIND, BRANCHIND or jump whose target starts no unit of this module (code
// of another module: game/cgame imports and exports; library code of this
// module) runs the chunk that guest_run would run for PC, nested, through
// guest_chunk_call (runtime/guest.c: same page index, same depth bound as
// fnl_call), instead of leaving the unit; afterwards PC tells, exactly as
// after fnl_call, whether the caller continues at its return site or leaves.
// 0 (PC unchanged, nothing run) when guest_run would not take its page
// shortcut for PC (exit PC, thunks, hooked entries, unknown PC) or at the
// depth bound: the unit then leaves through the dispatcher as before.
int guest_chunk_call(void);
#ifndef FNL_CHUNK_HIT
#define FNL_CHUNK_HIT() ((void)0)  // fnlevel_diff counts chunk calls
#endif
__attribute__((always_inline, unused)) static inline int fnl_icall_chunk(const uint32_t *keys,
                                                                       const fnl_unit_fn *fns, unsigned bits,
                                                                       uint8_t *restrict r, uint8_t *restrict m) {
    const fnl_unit_fn fn = fnl_ufind(keys, fns, bits, PC);
    if (fn) {
        FNL_ICALL_HIT();
        return fnl_ucall(fn, r, m);
    }
    FNL_ESCAPE(r, m);
    if (!guest_chunk_call())
        return 0;
    FNL_CHUNK_HIT();
    return 1;
}

// Thunk calls (fnlevel.py --thunk-calls, with --indirect-unit-calls): a
// CALLIND/BRANCHIND whose target PC is a host thunk (imports: OpenGL, msvcrt,
// kernel32 ...) runs it in place through guest_thunk_call (runtime/guest.c),
// the code guest_run itself uses; the unit has written back first everything
// a plain exit writes back and reloads every live register afterwards, as
// after any unknown callee. 0 (PC unchanged) for any other PC.
#ifndef FNL_THUNK_HIT
#define FNL_THUNK_HIT() ((void)0)  // fnlevel_diff counts thunk calls
#endif
__attribute__((always_inline, unused)) static inline int fnl_tcall(uint8_t *restrict r, uint8_t *restrict m) {
    FNL_ESCAPE(r, m);
    if (!guest_thunk_call())
        return 0;
    FNL_THUNK_HIT();
    return 1;
}

// pcode2c --rep-string-fast: [a, a + n) is one contiguous host range of guest
// RAM (no 32-bit wrap). The differential harness folds addresses into a
// window and defines its own.
#ifndef REP_SPAN
#define REP_SPAN(a, n) ((uint64_t)(uint32_t)(a) + (uint64_t)(n) <= UINT64_C(0x100000000))
#endif
