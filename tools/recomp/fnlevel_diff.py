"""Compiled differential check: pcode2c fast chunk vs the same chunk entered through an fnlevel unit.

Both sides are the complete pcode2c translation of a small module (the
function in chunk 0, callees in later chunks). The candidate differs only in
that its fast chunk enters `fnlevel.build_unit`'s C function at the unit's
entries, exactly as `fnlevel.patch_fast_chunk` does in a real build.

The harness runs both from the same random guest state and compares all
guest registers (0x2000 bytes) and guest memory every time control leaves the
module. Leaving through a CALL/CALLIND whose return site is in the function
emulates the callee (pops the return address, random EAX; with --abi-flags
also random CF/PF/ZF/SF/OF, identical on both sides) and resumes both. With
abi_flags those five flag bytes are excluded from the comparison: the
assumption is that no caller or callee reads them across a call boundary.

Guest addresses are folded into a 64 KiB window (`GR` masked) on both sides,
so random pointers stay valid, and every guest memory access ticks a budget
so loops whose counts come from random memory end the trial (skipped, not
compared). A guest integer division trap (#DE) ends the run with status 4
and the trial (both sides must trap at the same point). A miss (a PC inside
the module the translation has no entry for) ends the trial after the state
comparison; both sides must miss at the same PC with equal state.
rdtsc_val() and cpuid_ptr() are deterministic harness stubs. Default checks: -O0 and -O2 -ffp-model=strict, both bitwise (see
bitwise_opts). Plain -O2 can only be compared up to NaN payloads.

    python tools/recomp/fnlevel_diff.py --pcode .local/builds/fnlevel/codsp.pcode \\
        --functions 5070e0,5061b0 --trials 300 [--abi-flags]

--hle MODULE checks the hand-written units of tools/recomp/hle/MODULE.py
instead (hle.apply on the candidate side): the HLE entries are also trial
starts, 30 % of the random words are binary32 special values (--special-fp),
`hle_runs=` counts HLE executions, and only the x87 slots the function
leaves empty are not compared (hle.excluded_reg_bytes). --ref-optnone
compiles the reference unoptimized at every level (the -O2 translation does
not pin which NaN survives a lane operation with two NaN operands);
--no-nan drops NaN/Inf input words.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pcode2c
import fnlevel
import hle

ROOT = Path(__file__).resolve().parents[2]
PE = SimpleNamespace(imports=lambda: [], exports=lambda: [], image_base=0x400000,
                     size_of_image=0x400000, entry_rva=0)
GR_DEF = '#define GR(a) (guest_mem + (uint32_t)(a))'
GR_MASKED = '#define GR(a) (guest_mem + (FNL_FOLD(a) & fnl_tick()))'
# Every guest memory access ticks a budget; a run that exceeds it (a loop whose
# count came from random memory) longjmps back to the harness and the trial is
# skipped on both sides. Same C semantics otherwise.
PRELUDE = r'''#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
/* guest address -> offset in the 64 KiB window. --fold-bit20: bit 20 also picks the
   other half, so arrays 0x340000 apart (1.51 tessellator) do not fall on each other. */
#ifdef FNL_FOLD20
#define FNL_FOLD(a) (((uint32_t)(a) ^ ((uint32_t)(a) >> 5 & 0x8000u)) & 0xffffu)
#else
#define FNL_FOLD(a) ((uint32_t)(a) & 0xffffu)
#endif
static jmp_buf fnl_jmp; static unsigned long fnl_ticks, hle_hits, hle_fast, icall_hits, thunk_hits, thunk_miss, switch_hits, chunk_hits;
#define HLE_HIT() (hle_hits++)
#define HLE_FAST() (hle_fast++)
#define FNL_ICALL_HIT() (icall_hits++)
#define FNL_SWITCH_HIT() (switch_hits++)
#define FNL_CHUNK_HIT() (chunk_hits++)
/* units run with recomp_miss 0: a thunk call must not leave it set (thunk_miss counts violations) */
#define FNL_THUNK_HIT() (thunk_hits++, thunk_miss += recomp_miss != 0)
static inline uint32_t fnl_tick(void) { if (++fnl_ticks > 300000ul) longjmp(fnl_jmp, 1); return 0xffffffffu; }
/* --rep-string-fast: a range is contiguous in the folded window */
#define REP_SPAN(a, n) ((uint64_t)FNL_FOLD(a) + (uint64_t)(n) <= 0x10000u)
/* A guest integer division by zero (#DE on x86) traps on the host too: the
   run ends with status 4, which both sides must reach at the same point. */
#ifdef _WIN32
/* no <windows.h>: its macros could clash with generated identifiers */
typedef struct { unsigned int code; } fnl_exc_rec;
typedef struct { fnl_exc_rec *rec; void *ctx; } fnl_exc_ptrs;
__declspec(dllimport) void *__stdcall AddVectoredExceptionHandler(unsigned long, long (__stdcall *)(fnl_exc_ptrs *));
static jmp_buf fnl_trap_jmp;
static long __stdcall fnl_veh(fnl_exc_ptrs *e) {
  unsigned int c = e->rec->code;  /* EXCEPTION_INT_DIVIDE_BY_ZERO, EXCEPTION_INT_OVERFLOW */
  if (c == 0xC0000094u || c == 0xC0000095u) __builtin_longjmp((void **)fnl_trap_jmp, 1);
  return 0;  /* EXCEPTION_CONTINUE_SEARCH */
}
#define FNL_TRAP_INIT() do { static int once; if (!once) { once = 1; AddVectoredExceptionHandler(1, fnl_veh); } } while (0)
#define FNL_TRAP_SET() __builtin_setjmp((void **)fnl_trap_jmp)
#define FNL_TRAP_JUMP() __builtin_longjmp((void **)fnl_trap_jmp, 1)
/* __builtin_longjmp out of the handler does not restore XMM6-15, which Win64
   callers keep across calls: main() must hold nothing in registers across run()
   (a trap otherwise corrupts the next trial's return-site search, seen in
   cgamex86 3001ef70 at -O2). */
#define FNL_MAIN_ATTR __attribute__((optnone, noinline))
#else
static jmp_buf fnl_trap_jmp;
static void fnl_fpe(int sig) { signal(sig, fnl_fpe); longjmp(fnl_trap_jmp, 1); }
#define FNL_TRAP_INIT() signal(SIGFPE, fnl_fpe)
#define FNL_TRAP_SET() setjmp(fnl_trap_jmp)
#define FNL_TRAP_JUMP() longjmp(fnl_trap_jmp, 1)
#define FNL_MAIN_ATTR
#endif
'''
SENTINEL = 0xfffe0000

HARNESS = r"""
#include "recomp_rt.h"
#include <stdio.h>
#include <stdlib.h>
uint8_t *MEM, R[0x2000], U[0x400000]; uint32_t PC; int recomp_miss, recomp_depth;
static uint64_t fnl_tsc;  /* rdtsc: same sequence on both sides of every run */
u128 rdtsc_val(void) { return fnl_tsc += 1000; }
u128 cpuid_ptr(void) { return 0x100; }
/* guest_fatal in the runtime (swi = INT n): the run ends like a #DE trap */
void unsupported(const char *what) { (void)what; FNL_TRAP_JUMP(); }
%(decls)s
typedef void (*fn_t)(void);
#define NCHUNKS %(n)d
static fn_t tab[2][NCHUNKS] = {{%(ref)s}, {%(can)s}};
static const uint32_t starts[] = {%(starts)s}, ends[] = {%(ends)s};
static const uint32_t rets[] = {%(rets)s 0}, entries[] = {%(entries)s};
#define NRETS %(nrets)d
#define NENTRIES %(nentries)d
#define ABI %(abi)d
#define SPECIAL_FP %(special)d
/* register bytes ignored after an HLE entry (hle.excluded_reg_bytes): dead x87 slots */
static const unsigned excl_lo[] = {%(excl_lo)s 0}, excl_hi[] = {%(excl_hi)s 0};
#define NEXCL %(nexcl)d
static int excluded(unsigned z) { for (int i = 0; i < NEXCL; i++) if (z >= excl_lo[i] && z < excl_hi[i]) return 1; return 0; }
#define MEMSZ 0x10000u
#define SENTINEL %(sentinel)du
static uint32_t seed = %(seed)du;
static uint32_t rng(void) { seed = seed * 1664525u + 1013904223u; return seed >> 8; }
static uint32_t rnd32(void) { return (rng() << 16) ^ rng(); }
static uint8_t mem[2][MEMSZ + 64], regs[2][0x2000];
static uint32_t pcs[2];
/* Host thunks at GUEST_THUNK_BASE + 16 k, run as runtime/guest.c runs them
   (thunk_invoke: EAX = fn(ESP), return address and `pop` bytes popped, PC =
   return address): by the run loop below on both sides (guest_run) and, on
   the candidate side, also by units through guest_thunk_call (--thunk-calls).
   Kinds: cdecl; stdcall writing guest memory; stdcall float return (ST0 push,
   x87_st_push as the audio thunk does); cdecl that clobbers ECX/EDX/EBX and
   leaves recomp_miss set (a nested guest_run under guest_call); stdcall
   reading its return address. ABI: a callee may leave any CF/PF/ZF/SF/OF. */
#define NTHUNKS 5
static uint32_t th_arg(uint32_t esp, int i) { uint32_t v; memcpy(&v, MEM + FNL_FOLD(esp + 4u + 4u * i), 4); return v; }
static uint32_t th_cdecl(uint32_t esp) { return th_arg(esp, 0) + 3u * th_arg(esp, 1); }
static uint32_t th_store(uint32_t esp) {
  uint32_t p = th_arg(esp, 0), v = th_arg(esp, 1) ^ 0x5a5a5a5au; memcpy(MEM + (p & 0xfffcu), &v, 4); return p ^ v; }
static uint32_t th_float(uint32_t esp) { x87_st_push(R, (double)(int32_t)th_arg(esp, 0) / 8.0); return 0x777u; }
static uint32_t th_clobber(uint32_t esp) {
  set_reg32(REG_ECX, th_arg(esp, 0) * 7u); set_reg32(REG_EDX, 0xdead0000u | (th_arg(esp, 1) & 0xffffu));
  wr(R + 0xc, 4, th_arg(esp, 2) + 1u); recomp_miss = 1; return th_arg(esp, 2); }
static uint32_t th_ret(uint32_t esp) { uint32_t v; memcpy(&v, MEM + FNL_FOLD(esp), 4); return v * 5u + th_arg(esp, 2); }
static uint32_t (*const th_fn[NTHUNKS])(uint32_t) = {th_cdecl, th_store, th_float, th_clobber, th_ret};
static const int th_pop[NTHUNKS] = {0, 8, 4, 0, 12};
static int th_pc(uint32_t pc) { return pc >= GUEST_THUNK_BASE && pc < GUEST_THUNK_BASE + 16u * NTHUNKS; }
static void th_invoke(void) {
  int k = (int)((PC - GUEST_THUNK_BASE) / 16u);
  uint32_t esp = reg32(REG_ESP), ret; memcpy(&ret, MEM + FNL_FOLD(esp), 4);
  uint32_t eax = th_fn[k](esp);
  set_reg32(REG_EAX, eax);
  set_reg32(REG_ESP, esp + 4u + (uint32_t)th_pop[k]);
  PC = ret;
  if (ABI) { R[0x200] = eax & 1; R[0x202] = eax >> 1 & 1; R[0x206] = eax >> 2 & 1; R[0x207] = eax >> 3 & 1; R[0x20b] = eax >> 4 & 1; }
}
/* Out of line, as the runtime's (guest.c, its own translation unit, no LTO):
   inlined into a unit, the thunk's writes through the globals R/MEM would
   alias the unit's restrict guest_regs/guest_mem (C undefined behaviour). */
__attribute__((noinline)) int guest_thunk_call(void) {
  if (!th_pc(PC)) return 0; th_invoke(); recomp_miss = 0; return 1; }
static int in_module(uint32_t pc) {
  for (int i = 0; i < NCHUNKS; i++) if (pc >= starts[i] && pc < ends[i]) return i;
  return -1;
}
/* --chunk-calls: the candidate's chunk for PC, nested, as runtime/guest.c's
   guest_chunk_call runs it (the run loop below is guest_run). */
/* entry hooks (pcode2c --entry-hook, as the UI aspect hooks of runtime/guest.c):
   rewrite the first stack argument from the registers and memory they see */
static unsigned long hook_hits;
void fnl_test_hook(uint8_t *r, uint8_t *m) {
  uint32_t esp, v; memcpy(&esp, r + 0x10, 4); hook_hits++;
  memcpy(&v, m + FNL_FOLD(esp + 4u), 4); v = v * 3u + (uint32_t)r[0x1];
  memcpy(m + FNL_FOLD(esp + 4u), &v, 4); }
__attribute__((noinline)) int guest_chunk_call(void) {
  int i = in_module(PC);
  if (i < 0 || th_pc(PC) || recomp_depth >= 200) return 0;
  recomp_depth++; recomp_miss = 0; tab[1][i](); recomp_depth--; recomp_miss = 0; return 1; }
static int steps;
static int run(int w) {  /* 0: left the module, 2: miss inside a chunk, 3: step or memory budget, 4: #DE */
  memcpy(R, regs[w], 0x2000); MEM = mem[w]; PC = pcs[w];
  steps = 0; fnl_ticks = 0; fnl_tsc = 0;
  FNL_TRAP_INIT();
  if (FNL_TRAP_SET()) return 4;
  if (setjmp(fnl_jmp)) return 3;
  int i;
  for (;;) {
    if (th_pc(PC)) { if (++steps > 20000) return 3; th_invoke(); continue; }
    if ((i = in_module(PC)) < 0) break;
    if (++steps > 20000) return 3;
    recomp_miss = 0; recomp_depth = 0; tab[w][i]();
    /* a thunk address inside the range of a chunk that mixes code and stubs (chunk_size below the
       function) is no miss: the loop runs the thunk first, as guest_run does */
    if (recomp_miss && !th_pc(PC) && PC >= starts[i] && PC < ends[i]) { memcpy(regs[w], R, 0x2000); pcs[w] = PC; return 2; }
  }
  memcpy(regs[w], R, 0x2000); pcs[w] = PC;
  return 0;
}
static uint32_t ld32(const uint8_t *m, uint32_t a) { uint32_t v; memcpy(&v, m + FNL_FOLD(a), 4); return v; }
static void st32(uint8_t *m, uint32_t a, uint32_t v) { memcpy(m + FNL_FOLD(a), &v, 4); }
static int is_flag(unsigned z) { return z == 0x200 || z == 0x202 || z == 0x206 || z == 0x207 || z == 0x20b; }
static int nan32(const uint8_t *p) { uint32_t b; memcpy(&b, p, 4); return (b & 0x7f800000u) == 0x7f800000u && (b & 0x7fffffu); }
static int nan64(const uint8_t *p) { uint64_t b; memcpy(&b, p, 8);
  return (b & 0x7ff0000000000000ull) == 0x7ff0000000000000ull && (b & 0xfffffffffffffull); }
static int nan80(const uint8_t *p) { uint64_t m; memcpy(&m, p, 8);
  return (((p[9] & 0x7f) << 8 | p[8]) == 0x7fff) && (m << 1); }
static int same(const uint8_t *x, const uint8_t *y, unsigned n, int regspace, unsigned *at) {
  for (unsigned z = 0; z < n; z++) {
    if (x[z] == y[z]) continue;
    if (regspace && ABI && is_flag(z)) continue;
    if (regspace && excluded(z)) continue;
#ifndef STRICT
    { int ok = 0;  /* binary32 NaNs at any byte offset (guest floats need not be aligned) */
      for (int w = (int)z - 3; w <= (int)z; w++)
        if (w >= 0 && w + 4 <= (int)n && nan32(x + w) && nan32(y + w)) ok = 1;
      if (ok) continue; }
    { int ok = 0; for (int w = (int)(z & ~3u) - 4; w <= (int)(z & ~3u); w += 4)
        if (w >= 0 && w + 8 <= (int)n && nan64(x + w) && nan64(y + w)) ok = 1;
      for (int w = (int)z - 9; w <= (int)z; w++)
        if (w >= 0 && w + 10 <= (int)n && nan80(x + w) && nan80(y + w)) ok = 1;
      if (ok) continue; }
#endif
    *at = z; return 0;
  }
  return 1;
}
static int small_mode;
static void dump(const char *what, const uint8_t *x, const uint8_t *y, unsigned at) {
  unsigned lo = at & ~7u;
  fprintf(stderr, "  %%s @%%x ref", what, lo); for (unsigned i = 0; i < 16; i++) fprintf(stderr, " %%02x", x[lo + i]);
  fprintf(stderr, "\n  %%s @%%x can", what, lo); for (unsigned i = 0; i < 16; i++) fprintf(stderr, " %%02x", y[lo + i]);
  fprintf(stderr, "\n");
}
static uint32_t word_raw(void);
static int word_is_target;  /* code addresses (thunks are NaN as binary32) stay as they are */
static uint32_t word(void) {
  uint32_t v = word_raw();
#ifdef NO_NAN
  if (!word_is_target && (v & 0x7f800000u) == 0x7f800000u) v &= ~0x40000000u;  /* no NaN/Inf input words */
#endif
  return v;
}
/* binary32 special values: zeros, denormals, min normal, max, infinities, quiet and signalling NaNs */
static const uint32_t specials[] = {0x00000000u, 0x80000000u, 0x00000001u, 0x807fffffu, 0x00400000u,
  0x00800000u, 0x80800000u, 0x7f7fffffu, 0xff7fffffu, 0x7f800000u, 0xff800000u, 0x7fc00000u,
  0xffc00000u, 0x7fc12345u, 0x7f800001u, 0xffbfffffu, 0x3f800000u, 0xbf800000u, 0x0000ffffu};
/* code addresses (unit starts and entries): CALLIND/BRANCHIND through random memory reach them */
static const uint32_t targets[] = {%(targets)s 0};
#define NTARGETS %(ntargets)d
#define TARGET_PCT %(target_pct)d
static uint32_t word_raw(void) {
  word_is_target = NTARGETS && rng() %% 100 < TARGET_PCT;
  if (word_is_target) return targets[rng() %% NTARGETS];
  unsigned r = rng() %% 100;
  if (SPECIAL_FP && rng() %% 100 < SPECIAL_FP) return specials[rng() %% (sizeof specials / sizeof specials[0])];
  if (small_mode) {  /* aligned pointers and small counts: loops terminate soon */
    if (r < 45) return 1 + rng() %% 6;
    if (r < 75) return rng() & 0xfff0u;
  }
  if (r < 40) return rng() %% 16;
  if (r < 70) { float f = (float)((int)(rng() %% 16000) - 8000) / 1000.0f; uint32_t b; memcpy(&b, &f, 4); return b; }
  if (r < 90) return (rng() & 0xfffcu) | (rng() %% 4 == 0 ? 0x01000000u : 0);
  if (r < 95) return 0;
  return rnd32();
}
FNL_MAIN_ATTR int main(void) {
  int mismatches = 0, miss = 0, capped = 0, trapped = 0, rounds = 0, resumed = 0, returned = 0, left = 0, distinct = 0;
  static unsigned char seen[NRETS + 1];
  for (int t = 0; t < %(trials)d; t++) {
    small_mode = t %% 3 != 0;
    for (unsigned i = 0; i < 0x2000; i++) regs[0][i] = (uint8_t)rng();
#ifdef NO_NAN
    for (unsigned i = 0; i < 0x2000; i += 4) if ((regs[0][i + 3] & 0x7f) == 0x7f && (regs[0][i + 2] & 0x80)) regs[0][i + 3] &= 0xbf;
#endif
    for (unsigned o = 0; o < 0x20; o += 4) { uint32_t v = word(); memcpy(regs[0] + o, &v, 4); }
    for (unsigned o = 0x200; o < 0x20c; o++) if (rng() %% 8) regs[0][o] &= 1;
    for (int k = 0; k < 8; k++) if (rng() %% 4) {
      double d = (double)((int)(rng() %% 20000) - 10000) / 64.0; u128 b = d2f(d, 10);
      memcpy(regs[0] + 0x1100 + 16 * k, &b, 10); }
    for (unsigned o = 0x1200; o < 0x1400; o += 4) { uint32_t v = word(); memcpy(regs[0] + o, &v, 4); }
    for (unsigned a = 0; a < MEMSZ + 64; a += 4) { uint32_t v = word(); memcpy(mem[0] + a, &v, 4); }
    uint32_t esp = 0x8000u + (rng() %% 0x400u) * 4u - 4u;
    st32(mem[0], esp, SENTINEL);
    memcpy(regs[0] + 0x10, &esp, 4);
    pcs[0] = (rng() %% 4) ? entries[0] : entries[rng() %% NENTRIES];
    /* --pe: the function's switch tables (pcode2c.jump_tables) in the folded window, 3 trials in 4 */
    if (rng() %% 4) {
%(jt_init)s    }
    /* hle.HleFunction.test_setup: shape the random state of a trial that starts at that entry */
#define SETR(o, v) do { uint32_t v_ = (v); memcpy(regs[0] + (o), &v_, 4); } while (0)
%(setups)s
    memcpy(regs[1], regs[0], 0x2000); memcpy(mem[1], mem[0], sizeof mem[0]); pcs[1] = pcs[0];
    for (int round = 0; round < 64; round++) {
      int s0 = run(0), s1 = run(1);
      unsigned at = 0;
      if (s0 == 3 || s1 == 3) { capped++; break; }
      if (s0 != s1 || pcs[0] != pcs[1]) {
        fprintf(stderr, "trial %%d round %%d: status %%d/%%d pc %%x/%%x\n", t, round, s0, s1, pcs[0], pcs[1]);
        mismatches++; break; }
      if (s0 == 4) { trapped++; break; }
      rounds++;
      if (!same(regs[0], regs[1], 0x2000, 1, &at)) {
        fprintf(stderr, "trial %%d round %%d pc %%x: register byte 0x%%x %%02x/%%02x\n", t, round, pcs[0], at,
                regs[0][at], regs[1][at]); dump("regs", regs[0], regs[1], at); mismatches++; break; }
      if (!same(mem[0], mem[1], MEMSZ + 64, 0, &at)) {
        fprintf(stderr, "trial %%d round %%d pc %%x: memory 0x%%x %%02x/%%02x\n", t, round, pcs[0], at,
                mem[0][at], mem[1][at]); dump("mem", mem[0], mem[1], at); mismatches++; break; }
      /* Both sides missed at the same PC (an address the translation has no
         entry for, as the real dispatcher would report) with equal state. */
      if (s0 == 2) { if (miss++ < 3) fprintf(stderr, "trial %%d: miss at %%x\n", t, pcs[0]); break; }
      if (pcs[0] == SENTINEL) { returned++; break; }
      uint32_t sp; memcpy(&sp, regs[0] + 0x10, 4);
      uint32_t ra = ld32(mem[0], sp);
      int k = -1;
      for (int i = 0; i < NRETS; i++) if (rets[i] == ra) k = i;
      if (k < 0) { if (left++ < 3) fprintf(stderr, "trial %%d: left the module at pc %%x ([esp]=%%x)\n", t, pcs[0], ra); break; }
      if (!seen[k]) { seen[k] = 1; distinct++; }
      resumed++;
      uint32_t eax = word(); sp += 4;
      uint8_t fl[5]; for (int f = 0; f < 5; f++) fl[f] = (uint8_t)(rng() & 1);
      for (int w = 0; w < 2; w++) {
        memcpy(regs[w] + 0x10, &sp, 4); memcpy(regs[w] + 0x0, &eax, 4); pcs[w] = ra;
        if (ABI) { regs[w][0x200] = fl[0]; regs[w][0x202] = fl[1]; regs[w][0x206] = fl[2];
                   regs[w][0x207] = fl[3]; regs[w][0x20b] = fl[4]; }
      }
    }
  }
  if (thunk_miss) { fprintf(stderr, "recomp_miss left set by %%lu thunk calls\n", thunk_miss); mismatches++; }
  printf("trials=%%d rounds=%%d resumed=%%d distinct_return_sites=%%d/%%d returned=%%d left=%%d capped=%%d trapped=%%d miss=%%d hle_runs=%%lu hle_fast=%%lu icall_hits=%%lu thunk_hits=%%lu switch_hits=%%lu chunk_hits=%%lu hook_hits=%%lu mismatches=%%d\n",
         %(trials)d, rounds, resumed, distinct, NRETS, returned, left, capped, trapped, miss, hle_hits, hle_fast, icall_hits, thunk_hits, switch_hits, chunk_hits, hook_hits, mismatches);
  return mismatches ? 1 : 0;
}
"""


def sources(insns, lo, chunk_size, function_entries, *, userops=None, abi_flags=False, values=True,
            direct_calls=True, hle_unit=None, ref_optnone=False, units=None, unit_calls=False,
            hle_units=None, rep_fast=False, unit_abi=None, indirect_calls=False, thunk_calls=False,
            pe=None, switch_dispatch=True, chunk_calls=False, entry_hooks=None, self_calls=False, stubs=None):
    """(reference C, candidate C, unit info) for function chunk 0 of a module.

    hle_unit (hle.HleUnit): the candidate's unit goes through hle.apply, as in
    `fnlevel.py patch` with the HLE registry on. ref_optnone: the reference is
    compiled without optimization whatever the options (clang), so an
    optimized candidate is compared with the translation's unoptimized
    semantics.

    units: [(start, instructions)] built as units and patched into the chunk
    of their start (default: the whole chunk of `lo` as one unit; [] patches
    none). unit_calls: the units call each other as `fnlevel.py --unit-calls`
    does (summaries, HLE bodies of hle_units {start: HleUnit} inlined).
    rep_fast: the candidate is translated with --rep-string-fast (chunks and
    units); the reference never is. unit_abi: {start: abi_flags} overrides per unit.
    indirect_calls (with unit_calls): `fnlevel.py --indirect-unit-calls`, the
    unit table of all units appended to the candidate. thunk_calls (with
    indirect_calls): `fnlevel.py --thunk-calls`, units run the harness thunks
    in place. chunk_calls (with indirect_calls): `fnlevel.py --chunk-calls`,
    a target that starts no unit runs its candidate chunk nested (the
    harness guest_chunk_call). With unit_calls, entries of a unit that lie
    in another chunk (a chunk size below the function size) enter the unit
    from that chunk's wrapper too, as `fnlevel.py patch` does (secondary_units).
    entry_hooks ({address: C function}): pcode2c --entry-hook on both sides
    and fnlevel.build_unit entry_hooks on the candidate (the harness defines
    fnl_test_hook: it rewrites the first stack argument and counts hook_hits).
    pe: a harness PE with the module's image bytes (harness_pe): both sides
    get the switch cases of its jump tables as entries, as in a real build,
    and the candidate units go straight to them (fnlevel.build_unit
    jump_tables) unless switch_dispatch is False.
    self_calls (with unit_calls): `fnlevel.py --self-calls`.
    """
    userops = userops or {}
    pe = pe or PE
    present = {a for a, _, _ in insns}
    entry_hooks = {a: f for a, f in (entry_hooks or {}).items() if a in present} or None
    tables = {a: t for a, t in pcode2c.jump_tables(insns, pe).items() if t}
    saved = pcode2c.CHUNK
    pcode2c.CHUNK = chunk_size
    try:
        out = []
        for ident in ('ref', 'can'):
            parts, _, unsupported = pcode2c.generate(
                insns, userops, pe, 'T.exe', ident, parts=1, x87_virtual_stack=True,
                x87_value_cache=values, fast_entry_chunks='all', function_entries=function_entries,
                fast_direct_calls=direct_calls, x87_double_slots=fnlevel.DSLOTS,
                rep_string_fast=rep_fast and ident == 'can', entry_hooks=entry_hooks)
            unsupported = {k: v for k, v in unsupported.items() if not fnlevel.unit_callother(k)}
            if unsupported:
                raise ValueError(f'unsupported ops {unsupported}')
            out.append(parts[0].split('\n'))
        chunk_of = {a: i // chunk_size for i, (a, _, _) in enumerate(insns)}
        entries = pcode2c.entry_points(insns, function_entries, [pe.image_base + pe.entry_rva], pe=pe)
        if units is None:
            units = [(lo, [x for x in insns if chunk_of[x[0]] == chunk_of[lo]])]
        hle_units = dict(hle_units or {})
        if hle_unit is not None:
            hle_units[lo] = hle_unit
        calls = table = indirect = None
        if unit_calls:
            fns = dict(units)
            calls = fnlevel.unit_callees('can', fns, fnlevel.CallSummaries(fns.__getitem__, fns), hle_units,
                                         pure_ops=frozenset(k for k, v in userops.items() if fnlevel.unit_callother(v)),
                                         no_abi=frozenset(u for u in fns if not (unit_abi or {}).get(u, abi_flags)),
                                         hooked=frozenset(entry_hooks or ()))
            if indirect_calls:
                table, indirect = fnlevel.unit_table('can', fns, thunks=thunk_calls, chunks=chunk_calls)
        info, unit_entries, infos, by_chunk = {}, [], {}, {}
        for ulo, fn in units:
            unit, ue, uinfo = fnlevel.build_unit(
                fn, entries, chunk_of, 'can', userops, values=values, abi_flags=(unit_abi or {}).get(ulo, abi_flags),
                direct_calls=direct_calls, unit_calls=calls, rep_fast=rep_fast, indirect=indirect,
                jump_tables=tables if switch_dispatch else None, entry_hooks=entry_hooks, self_calls=self_calls,
                hle_resume=frozenset(hle_units[ulo].entries()) if ulo in hle_units and calls is not None else ())
            if ulo in hle_units:
                unit, wired = hle.apply(unit, ue, 'can', hle_units[ulo], calls or (), stubs)
                uinfo['hle_entries'] = [f'{e:x}' for e in wired]
            by_chunk.setdefault(chunk_of[ulo], []).append((unit, ue, ulo, None))
            infos[ulo] = uinfo
            if ulo == lo:
                info, unit_entries = uinfo, ue
        second = (fnlevel.secondary_units([(ue, ulo, None) for g in by_chunk.values() for _, ue, ulo, _ in g],
                                          chunk_of, frozenset(u for u, _ in units)) if unit_calls else {})
        for ci in sorted(set(by_chunk) | set(second)):
            out[1], hits = fnlevel.patch_chunk_units(out[1], 'can', ci, by_chunk.get(ci, []),
                                                     chunk_range=fnlevel.chunk_range(insns, ci),
                                                     secondary=second.get(ci, ()))
            for ulo, hit in hits.items():
                if chunk_of[ulo] != ci:
                    infos[ulo]['secondary_entries'] = infos[ulo].get('secondary_entries', 0) + len(hit)
                else:
                    infos[ulo]['patched_entries'] = len(hit)
        if table:
            out[1] = fnlevel.put_unit_table(out[1], table)
        if len(units) > 1:
            info = dict(info, units={f'{u:x}': i for u, i in infos.items() if u != lo})
        n = (len(insns) + chunk_size - 1) // chunk_size
        texts = ['\n'.join(o).replace(GR_DEF, GR_MASKED) for o in out]
        texts[0] = f'#define GUEST_THUNK_BASE 0x{THUNK_BASE:x}u\n' + texts[0]
        if ref_optnone:
            texts[0] = '#pragma clang optimize off\n' + texts[0] + '\n#pragma clang optimize on\n'
        return [PRELUDE + texts[0], texts[1]], info, n, unit_entries
    finally:
        pcode2c.CHUNK = saved


def harness(insns, chunk_size, n, unit_entries, rets, *, trials, seed, abi_flags, starts_at=None,
            exclude=(), special_fp=0, targets=(), target_pct=0, setups=(), tables=None):
    chunks = [insns[k * chunk_size:(k + 1) * chunk_size] for k in range(n)]
    starts = [c[0][0] for c in chunks]
    ends = [c[-1][0] + c[-1][1] for c in chunks]
    entries = starts_at or unit_entries
    return HARNESS % dict(
        decls=''.join(f'void {i}_chunk_{k}(void);' for i in ('ref', 'can') for k in range(n)),
        n=n, ref=','.join(f'ref_chunk_{k}' for k in range(n)),
        can=','.join(f'can_chunk_{k}' for k in range(n)),
        starts=','.join(f'{s}u' for s in starts), ends=','.join(f'{e}u' for e in ends),
        rets=''.join(f'{r}u,' for r in rets), nrets=len(rets),
        entries=','.join(f'{e}u' for e in entries), nentries=len(entries),
        abi=int(abi_flags), sentinel=SENTINEL, seed=seed, trials=trials, special=int(special_fp),
        excl_lo=''.join(f'{a}u,' for a, _ in exclude), excl_hi=''.join(f'{b}u,' for _, b in exclude),
        nexcl=len(exclude), targets=''.join(f'{t}u,' for t in targets), ntargets=len(targets),
        target_pct=int(target_pct),
        setups=''.join(f'    if (pcs[0] == 0x{e:x}u) {{ {s} }}' + chr(10) for e, s in setups),
        jt_init=''.join(f'      {{ static const uint32_t t[] = {{{",".join(f"{v}u" for v in ts)}}}; '
                        f'for (unsigned k = 0; k < {len(ts)}u; k++) st32(mem[0], 0x{a:x}u + 4u * k, t[k]); }}' + chr(10)
                        for a, ts in sorted((tables or {}).items())))


def table_contents(insns, pe):
    """{table address: case targets} of the switches of `insns` (pcode2c.jump_tables)."""
    tables = pcode2c.jump_tables(insns, pe)
    return {pcode2c.jump_table_address(ops): tables[a] for a, _, ops in insns if tables.get(a)}


def harness_pe(path):
    """The harness PE (no imports or exports, entry at the image base) with the
    image bytes of the module at `path`, so pcode2c.jump_tables reads its switch tables."""
    from pe_inspect import PEFile
    real = PEFile(Path(path))
    return SimpleNamespace(imports=lambda: [], exports=lambda: [], image_base=real.image_base,
                           size_of_image=PE.size_of_image, entry_rva=0, data=real.data,
                           rva_to_offset=real.rva_to_offset)


def return_sites(fn_insns):
    lo, hi = fn_insns[0][0], fn_insns[-1][0] + fn_insns[-1][1]
    return sorted({a + n for a, n, ops in fn_insns
                   if any(mn in ('CALL', 'CALLIND') for mn, _, _ in ops) and lo <= a + n < hi})


def compile_and_run(cc, directory, name, text, opts=None, timeout=900):
    """Returns [(options, returncode, stdout+stderr)]."""
    opts = opts or bitwise_opts(cc)
    directory = Path(directory)
    src = directory / f'{name}.c'
    src.write_text(text)
    exe = directory / f'{name}.exe'
    results = []
    for opt, extra in opts:
        label = ' '.join([opt, *extra])
        p = subprocess.run([cc, opt, *extra, '-I' + str(ROOT / 'tools/recomp'), str(src), '-lm', *STACK, '-o', str(exe)],
                           capture_output=True, text=True, timeout=timeout)
        if p.returncode:
            results.append((label, p.returncode, 'compile failed: ' + p.stderr[:3000]))
            continue
        q = subprocess.run([str(exe)], capture_output=True, text=True, timeout=timeout)
        results.append((label, q.returncode, q.stdout + q.stderr[:3000]))
    return results


# Direct calls nest up to FNL_CALL_DEPTH units deep; at -O0 their frames
# overflow Windows' default 1 MiB main stack.
STACK = ['-Wl,--stack,0x10000000'] if os.name == 'nt' else []

STUB_BASE = 0x7f000000
# The harness thunks (HARNESS th_fn). The runtime's thunk addresses
# (0xfff000x0) are binary32 NaNs; as random words they reach the float code of
# the function, and the -O2 translation does not pin which NaN payload survives
# an operation with two NaN operands (see --ref-optnone), so reference and
# candidate can differ for reasons that have nothing to do with thunk calls
# (5070e0 does, with thunk calls off too). The harness is compiled with
# GUEST_THUNK_BASE at this ordinary value instead: the units test
# PC >= GUEST_THUNK_BASE and no unit starts above it.
THUNK_BASE, NTHUNKS = 0x3ff00000, 5


def call_stubs(fns):
    """{direct call target outside the functions `fns`: address of its stub (real_module)}."""
    merged = {x[0]: x for f in fns for x in f}
    return {t: STUB_BASE + 16 * i for i, t in enumerate(sorted(
        {ins[0][1] for _, _, ops in merged.values() for mn, _, ins in ops
         if mn == 'CALL' and ins[0][0] != 'c' and ins[0][1] not in merged}))}


def real_module(insns, funcs, lo, fn, *, abi_flags, callees=None):
    """The guest function `fn` (fnlevel.function_insns) plus one stub per direct call target.

    Calls are retargeted to stubs placed after the function (chunk 1) that pop
    the return address, set EAX and CF/PF/ZF/SF/OF, and return, so direct
    calls, flushes and reloads run for real. Returns (insns, chunk_size, entries).

    callees ({start: instructions}): real guest functions added to the module
    (address order, shared instructions once); calls to them stay real, calls
    from any of them to anything else go to stubs.
    """
    fns = [fn] + [callees[t] for t in sorted(callees or {})]
    merged = sorted({x[0]: x for f in fns for x in f}.values())
    inside = {x[0] for x in merged}
    stub = call_stubs(fns)
    targets = list(stub)
    out = [(a, n, [(mn, o, [('m', stub[ins[0][1]], ins[0][2])] + list(ins[1:])
                    if mn == 'CALL' and ins[0][0] != 'c' and ins[0][1] in stub else ins)
                   for mn, o, ins in ops]) for a, n, ops in merged]
    for i, t in enumerate(targets):
        ops = [('LOAD', ('u', 0x10, 4), [('c', 0x1a1, 8), ('r', 0x10, 4)]),
               ('INT_ADD', ('r', 0x10, 4), [('r', 0x10, 4), ('c', 4, 4)]),
               ('COPY', ('r', 0x0, 4), [('c', 0x100 + 4 * i, 4)])]
        ops += [('COPY', ('r', f, 1), [('c', (i >> b) & 1, 1)])
                for b, f in enumerate((0x200, 0x202, 0x206, 0x207, 0x20b))]
        ops.append(('RETURN', None, [('u', 0x10, 4)]))
        out.append((stub[t], 1, ops))
    starts = sorted({lo} | set(callees or ()) | {f for f in funcs if f in inside})
    return out, len(fn), starts + sorted(stub.values())


def bitwise_opts(cc):
    """-O0 and -O2, both compared bit for bit.

    At -O2 clang may commute FADD/FMUL operands differently in the two
    translations; with two NaN operands the surviving payload then differs and
    can flow into addresses (the reference translation does not pin NaN
    payloads either). -ffp-model=strict keeps FP operations in source order
    while integer, register and memory code is still fully optimized.
    """
    version = subprocess.run([cc, '--version'], capture_output=True, text=True).stdout.lower()
    if 'clang' in version:
        base = ['-DSTRICT'] + (['-DCODRECOMP_X87_DOUBLE_SLOTS'] if fnlevel.DSLOTS else [])
        return (('-O0', base), ('-O2', base + ['-ffp-model=strict']))
    return (('-O0', ['-DSTRICT']), ('-O2', []))


def verify_one(fn, funcs, lo, userops, *, trials=300, seed=1, abi_flags=False, cc, directory=None,
               opts=None, direct_calls=True, timeout=900, hle_unit=None, special_fp=None, ref_optnone=False,
               callees=None, hle_units=None, unit_calls=False, rep_fast=False, chunk_size=None,
               indirect_calls=False, target_pct=20, thunk_calls=False, hle_starts_only=False,
               pe=None, switch_dispatch=True, unit_abi=None, chunk_calls=False, entry_hooks=None,
               self_calls=False):
    """Differential check of the guest function `fn` (fnlevel.function_insns); (info, results).

    `funcs` needs only the function entries inside `fn`. Trials start at the
    function entry or at any other unit entry that is not a call return site
    (one Ghidra range often holds several functions).

    hle_unit: check hle.apply's unit instead. Its HLE entries become
    function entries of the test module (so entries the real build never
    dispatches are exercised too), the x87 slots it leaves empty are not
    compared (hle.excluded_reg_bytes) and SPECIAL_FP percent of the random
    words are binary32 special values (default 30 with an HLE unit, else 0;
    at that rate two NaN operands meet often enough to catch a swapped
    FADD/FMUL operand order).

    indirect_calls (with unit_calls): --indirect-unit-calls on the candidate;
    target_pct percent of the random words are then unit starts or entries,
    so indirect calls and jumps through random memory reach units.
    thunk_calls (with indirect_calls): --thunk-calls on the candidate; the
    harness thunk addresses (THUNK_BASE) join those target words.
    hle_starts_only (with hle_unit): every trial starts at an HLE entry.
    pe (harness_pe): switch tables of the real module (see sources); 3
    trials in 4 also hold the tables in the folded window, so the loaded
    targets are real cases.
    """
    import tempfile
    exclude = ()
    callees = dict(callees or {})
    hle_units = {t: u for t, u in (hle_units or {}).items() if t in callees}
    if hle_unit is not None:
        hle_units[lo] = hle_unit
    fns = {lo: fn, **callees}
    for t, u in hle_units.items():
        inside = {x[0] for x in fns[t]}
        missing = [e for e in u.entries() if e not in inside]
        if missing:
            raise ValueError(f'HLE entries {[hex(e) for e in missing]} are outside function {t:x}')
        funcs = sorted(set(funcs) | set(u.entries()))
    if hle_units:
        exclude = sorted({r for u in hle_units.values()
                          for r in hle.excluded_reg_bytes(u, 8 if fnlevel.DSLOTS else 10)})
    if special_fp is None:
        special_fp = 30 if hle_units else 0
    mod, size, starts = real_module(None, funcs, lo, fn, abi_flags=abi_flags, callees=callees)
    units = None
    if callees:
        at = {x[0]: x for x in mod}
        units = [(t, [at[x[0]] for x in f]) for t, f in sorted(fns.items())]
        size = chunk_size or len({x[0] for f in fns.values() for x in f})  # stubs in their own chunk
    elif chunk_size:
        size = chunk_size
    srcs, info, n, unit_entries = sources(mod, lo, size, starts, userops=userops, abi_flags=abi_flags,
                                          direct_calls=direct_calls, hle_unit=hle_unit, ref_optnone=ref_optnone,
                                          units=units, unit_calls=unit_calls,
                                          hle_units={t: u for t, u in hle_units.items() if t != lo},
                                          rep_fast=rep_fast, indirect_calls=indirect_calls,
                                          thunk_calls=thunk_calls, pe=pe, switch_dispatch=switch_dispatch,
                                          unit_abi=unit_abi, chunk_calls=chunk_calls, entry_hooks=entry_hooks,
                                          self_calls=self_calls, stubs=call_stubs(fns.values()))
    if units is None and not chunk_size:
        rets = return_sites(mod[:size])
    else:
        rets = sorted({r for f in fns.values() for r in return_sites(f)})
    starts_at = [lo] + [e for e in unit_entries if e != lo and e not in rets] + sorted(callees)
    if hle_unit is not None:  # HLE entries at call return sites are dispatcher entries too
        starts_at += [e for e in hle_unit.entries() if e in unit_entries and e not in starts_at]
        if hle_starts_only:
            starts_at = [e for e in hle_unit.entries() if e in unit_entries]
    info['trial_starts'] = len(starts_at)
    targets = sorted(set(fns) | set(unit_entries)) if indirect_calls else []
    if indirect_calls and thunk_calls:  # as often as unit targets: one per thunk kind, several times
        targets += [THUNK_BASE + 16 * k for k in range(NTHUNKS)] * max(1, len(targets) // NTHUNKS)
    text = '\n'.join(srcs) + harness(mod, size, n, unit_entries, rets, trials=trials,
                                      seed=seed, abi_flags=abi_flags, starts_at=starts_at,
                                      exclude=exclude, special_fp=special_fp, targets=targets,
                                      setups=[(f.entry, f.test_setup) for u in hle_units.values()
                                              for f in u.functions if f.test_setup],
                                      target_pct=target_pct if targets else 0,
                                      tables=table_contents(mod, pe) if pe is not None else None)
    info['excluded_reg_bytes'] = [f'{a:x}-{b:x}' for a, b in exclude]
    with tempfile.TemporaryDirectory(dir=directory) as d:
        opts = opts or bitwise_opts(cc)
        return info, compile_and_run(cc, d, f'fn_{lo:x}', text, opts, timeout)


def verify_functions(pcode, los, *, trials=300, seed=1, abi_flags=False, cc=None, directory=None,
                     opts=None, direct_calls=True, hle_module=None, special_fp=None, ref_optnone=False,
                     callees=(), unit_calls=False, rep_fast=False, chunk_size=None, indirect_calls=False,
                     thunk_calls=False, hle_starts_only=False, pe=None, switch_dispatch=True, chunk_calls=False,
                     hooked=(), rounding=(), self_calls=False):
    """Differential check of real guest functions; yields (function, info, results).

    callees: real functions added to each module (verify_one); with them
    `hle_module` supplies the HLE units of whichever functions have one.
    pe: path of the module's binary (switch tables, verify_one).
    rounding: FRNDINT addresses of pcode2c --x87-rounding-control (both sides).
    """
    import shutil
    cc = cc or shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
    opts = opts or bitwise_opts(cc)
    insns, userops, funcs = pcode2c.parse(Path(pcode))
    insns, userops = pcode2c.rounding_control(insns, userops, rounding)
    bodies = fnlevel.parse_bodies(pcode)
    units = hle.registry(hle_module) if hle_module else {}
    hpe = harness_pe(pe) if pe else None
    if hle_module and not units:
        raise ValueError(f'no HLE registry for {hle_module}')
    for lo in los:
        if hle_module and lo not in units and not callees:
            raise ValueError(f'{lo:x} has no HLE unit in {hle_module}')
        if lo in units and any(f.runtime for f in units[lo].functions):
            raise ValueError(f'{lo:x}: its HLE asks the runtime; compare it in the running game (hle/trace.py)')
        fn = fnlevel.function_insns(insns, funcs, lo, bodies)
        extra = {t: fnlevel.function_insns(insns, funcs, t, bodies) for t in callees if t != lo}
        info, results = verify_one(fn, funcs, lo, userops, trials=trials, seed=seed, abi_flags=abi_flags,
                                   cc=cc, directory=directory, opts=opts, direct_calls=direct_calls,
                                   hle_unit=units.get(lo), special_fp=special_fp, ref_optnone=ref_optnone,
                                   callees=extra, hle_units=units, unit_calls=unit_calls, rep_fast=rep_fast,
                                   chunk_size=chunk_size, indirect_calls=indirect_calls,
                                   thunk_calls=thunk_calls, hle_starts_only=hle_starts_only,
                                   pe=hpe, switch_dispatch=switch_dispatch, chunk_calls=chunk_calls,
                                   self_calls=self_calls,
                                   entry_hooks={t: 'fnl_test_hook' for t in hooked} or None)
        yield lo, info, results


def main():
    import argparse
    ap = argparse.ArgumentParser(description='fnlevel differential check on real guest functions')
    ap.add_argument('--pcode', type=Path, required=True)
    ap.add_argument('--functions', required=True)
    ap.add_argument('--trials', type=int, default=300)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--abi-flags', action='store_true')
    ap.add_argument('--x87-double-slots', action='store_true')
    ap.add_argument('--x87-vstack-cfg', action='store_true',
                    help='reference and units with pcode2c --x87-vstack-cfg (pcode2c.Gen.x87_cfg_default)')
    ap.add_argument('--no-direct-calls', action='store_true',
                    help='module translated without --fast-direct-calls (uix86)')
    ap.add_argument('--cc')
    ap.add_argument('--hle', metavar='MODULE',
                    help='check the HLE units of tools/recomp/hle/MODULE.py (e.g. codsp) against the translation')
    ap.add_argument('--ref-optnone', action='store_true',
                    help='compile the reference translation without optimization at every level (clang): '
                         'the -O2 translation does not pin which NaN survives a lane operation with two NaN operands')
    ap.add_argument('--fold-bit20', action='store_true',
                    help='bit 20 of an address picks the other half of the window (arrays 0x340000 apart)')
    ap.add_argument('--no-nan', action='store_true', help='no NaN/Inf input words (-DNO_NAN)')
    ap.add_argument('--special-fp', type=int, metavar='PERCENT',
                    help='percent of random words that are binary32 special values (default 30 with --hle, else 0)')
    ap.add_argument('--also-default-fp', action='store_true',
                    help='also run -O2 with the default FP model (NaN payloads tolerated where both '
                         'sides hold a NaN; payload differences that flow into addresses can still diverge)')
    ap.add_argument('--callees', default='',
                    help='real callee functions (hex list or @file) added to every module instead of stubs')
    ap.add_argument('--unit-calls', action='store_true',
                    help='the candidate units call each other as fnlevel.py --unit-calls does')
    ap.add_argument('--inline-callees', type=int, default=0, metavar='N',
                    help='with --unit-calls: candidate with fnlevel.py --inline-callees N (small callees '
                         'copied into their callers)')
    ap.add_argument('--rep-fast', action='store_true',
                    help='candidate translated with pcode2c --rep-string-fast (chunks and units)')
    ap.add_argument('--indirect-calls', action='store_true',
                    help='with --unit-calls: candidate with --indirect-unit-calls; 20 %% of the random words '
                         'are unit starts/entries')
    ap.add_argument('--thunk-calls', action='store_true',
                    help='with --indirect-calls: candidate with --thunk-calls; harness thunk addresses '
                         '(cdecl, stdcall, float return, register clobber) join the target words')
    ap.add_argument('--chunk-calls', action='store_true',
                    help='with --indirect-calls: candidate with --chunk-calls (a target that starts no unit '
                         'runs its chunk nested)')
    ap.add_argument('--self-calls', action='store_true',
                    help='with --unit-calls: candidate with --self-calls (a CALL to an entry of the unit itself '
                         'calls the unit again)')
    ap.add_argument('--hooked', default='',
                    help='functions (hex list) with an entry hook (the harness fnl_test_hook) on both sides')
    ap.add_argument('--hle-starts', action='store_true',
                    help='with --hle: every trial starts at an HLE entry of the function')
    ap.add_argument('--chunk-size', type=int, help='instructions per chunk (default: the function size)')
    ap.add_argument('--pe', type=Path,
                    help="the module's binary: its switch tables give both sides their case entries and the "
                         'candidate units go straight to them (fnlevel.py switch dispatch); 3 trials in 4 hold '
                         'the tables in the folded window')
    ap.add_argument('--x87-rounding-control', default='', metavar='ADDR[,ADDR]',
                    help='both sides with pcode2c --x87-rounding-control')
    ap.add_argument('--no-switch-dispatch', action='store_true',
                    help='with --pe: case entries on both sides, candidate units without the switch dispatch')
    args = ap.parse_args()
    fnlevel.DSLOTS = args.x87_double_slots
    fnlevel.INLINE_CALLEES = args.inline_callees
    pcode2c.Gen.x87_cfg_default = args.x87_vstack_cfg
    import shutil
    cc = args.cc or shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
    dslots = ['-DCODRECOMP_X87_DOUBLE_SLOTS'] if fnlevel.DSLOTS else []
    opts = bitwise_opts(cc) + ((('-O2', dslots),) if args.also_default_fp else ())
    if args.fold_bit20:
        opts = tuple((o, [*extra, '-DFNL_FOLD20']) for o, extra in opts)
    if args.no_nan:
        opts = tuple((o, [*extra, '-DNO_NAN']) for o, extra in opts)
    bad = 0
    for lo, info, results in verify_functions(args.pcode, [int(x, 16) for x in fnlevel.read_functions(args.functions)],
                                              trials=args.trials, seed=args.seed, abi_flags=args.abi_flags,
                                              cc=cc, opts=opts, direct_calls=not args.no_direct_calls,
                                              hle_module=args.hle, special_fp=args.special_fp,
                                              ref_optnone=args.ref_optnone,
                                              callees=[int(x, 16) for x in fnlevel.read_functions(args.callees)]
                                              if args.callees else (),
                                              unit_calls=args.unit_calls, rep_fast=args.rep_fast,
                                              chunk_size=args.chunk_size,
                                              indirect_calls=args.indirect_calls,
                                              thunk_calls=args.thunk_calls,
                                              hle_starts_only=args.hle_starts,
                                              pe=args.pe, switch_dispatch=not args.no_switch_dispatch,
                                              chunk_calls=args.chunk_calls, self_calls=args.self_calls,
                                              rounding=pcode2c.parse_addresses(args.x87_rounding_control),
                                              hooked=[int(x, 16) for x in fnlevel.read_functions(args.hooked)]
                                              if args.hooked else ()):
        print(f'{lo:x} {info}')
        for opt, rc, out in results:
            print(f'{lo:x} {opt} rc={rc} {out.strip()[:2000]}')
            bad |= rc != 0
    return 1 if bad else 0


if __name__ == '__main__':
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
