"""HLE units of CoDSP.exe, save-game file: zlib 1.1.4 deflate at level 1.

G_SaveGame (gamex86) serializes the level state (~600 KB in Stalingrad) and
compresses it with CoDSP's compress2(level 1) (0x497d00): deflate_fast
(0x498fc0) with longest_match (0x498b70) and, per block, compress_block
(0x49d250). On the phone that is the biggest single part of the autosave
hitch. The output must stay byte for byte the stream the x86 game writes
(saves are exchanged both ways), so each body is the x86 code transcribed
(contract in tools/recomp/hle/__init__.py): same memory writes, same final
registers, flags and stack garbage, same exits.

Fast paths run on host pointers with the deflate_state fields in locals;
they are taken only when run-time checks prove that this cannot change what
the x86 code reads (every buffer host-contiguous and the written ones
disjoint from everything read); otherwise the unchanged entry state goes to
the translation (HLE_TRANSLATED). In the game they always hold (separate
zalloc blocks, the stack elsewhere).

Calls out of deflate_fast (fill_window, _tr_flush_block, flush_pending) are
emulated the way a CALL is everywhere in this runtime: the return address
pushed, PC = callee and a return to the dispatcher, which runs the callee
(its unit, with its own HLE if it has one); its RET lands on a return site
that is an HLE entry here (0x498fe1, 0x499240) or, for the rare ones, on
the translated code. The same happens when a longest_match candidate would
read outside the checked window: the x86 CALL to 0x498b70 is emulated and
0x499067 resumes.

Verified with tools/recomp/fnlevel_diff.py --hle codsp (structured deflate
states in the folded window, real callees) and end to end with
tools/recomp/hle_deflate_e2e.py (real save payloads: the game's own .svg
streams byte for byte).

Registered for the module 'codsp' (extends codsp.UNITS; imported by
tools/recomp/hle/__init__.py).
"""
from . import HleFunction, HleUnit, codsp

# deflate_state offsets (zlib 1.1.4, this build)
_S = dict(strm=0x0, pending_buf=0x8, pending=0x14, w_size=0x24, w_mask=0x2c, window=0x30, window_size=0x34,
          prev=0x38, head=0x3c, ins_h=0x40, hash_mask=0x4c, hash_shift=0x50, block_start=0x54,
          match_length=0x58, strstart=0x64, match_start=0x68, lookahead=0x6c, prev_length=0x70,
          max_chain=0x74, max_lazy=0x78, strategy=0x80, good_match=0x84, nice_match=0x88,
          l_buf=0x1690, lit_bufsize=0x1694, last_lit=0x1698, d_buf=0x169c)
DIST_CODE = 0x536c98    # _dist_code[512]
LENGTH_CODE = 0x536e98  # _length_code[256]

# longest_match (0x498b70), register convention: EAX = cur_match, ESI = s;
# returns EAX. Frame E = ESP at entry: sub esp,0x14; push ebx, ebp, edi
# (at E-0x18, E-0x1c, E-0x20); locals chain_length [E-0x10], nice_match
# [E-0xc], limit [E-8], lookahead [E-4], scan_end1/scan_end bytes [E-0x12],
# [E-0x11] ([E-0x14..0x13] untouched). Each candidate compares match[best],
# match[best-1], match[0], match[1] with the scan bytes, then bytes 3..258
# (never byte 2); a longer match stores s->match_start (before the nice_match
# test), the chain walks prev[cur & w_mask] while cur > limit and
# --chain_length. Returns min(best_len, lookahead). ECX = window + strstart,
# EDX = cur & w_mask of the last step (len after a nice_match break).
_CORE = r"""
#ifndef HLE_DEFLATE_CORE
#define HLE_DEFLATE_CORE
typedef struct { uint32_t res, chain, nice, limit, look, ms, edx; uint8_t se1, se; int ms_set; } hle_lm_t;
static inline void hle_dz_st8(uint8_t *p, uint32_t v) { *p = (uint8_t)v; }
static inline void hle_dz_st16(uint8_t *p, uint32_t v) { uint16_t w = (uint16_t)v; memcpy(p, &w, 2); }
static inline void hle_dz_inc16(uint8_t *p) { hle_dz_st16(p, hle_ld16(p) + 1u); }
/* x86 flags of a - b (cmp/sub), into the five p-code flag bytes */
static inline void hle_dz_flags_sub(uint8_t *r, uint32_t a, uint32_t b) {
  const uint32_t d = a - b;
  r[0x200] = a < b; r[0x202] = !(__builtin_popcount(d & 0xffu) & 1); r[0x206] = d == 0;
  r[0x207] = d >> 31; r[0x20b] = ((a ^ b) & (a ^ d)) >> 31; }
/* flags of a logical result (xor/and/test): CF = OF = 0 */
static inline void hle_dz_flags_logic(uint8_t *r, uint32_t v) {
  r[0x200] = 0; r[0x202] = !(__builtin_popcount(v & 0xffu) & 1); r[0x206] = v == 0; r[0x207] = v >> 31; r[0x20b] = 0; }
/* first index in 3..258 where scan and m differ, or 258 (the x86 loop never compares byte 2) */
static inline uint32_t hle_lm_len(const uint8_t *scan, const uint8_t *m) {
  for (uint32_t k = 3u; k < 259u; k += 8u) {
    uint64_t a, b; memcpy(&a, scan + k, 8); memcpy(&b, m + k, 8);
    if (a != b) return k + ((uint32_t)__builtin_ctzll(a ^ b) >> 3);
  }
  return 258u; }
/* longest_match from 0x498b85 on host pointers: window [win, win + wsz)
   readable, strstart + 0x103 <= wsz, 1 <= best <= 258, prev[0..w_mask]
   readable, no store of the caller can alias them. Returns 0 (nothing to
   commit) when a candidate would read past win + wsz. */
static inline int hle_lm_run(const uint8_t *win, const uint8_t *prev, uint32_t wsz, uint32_t cur,
                             uint32_t strstart, uint32_t w_size, uint32_t w_mask, uint32_t best,
                             uint32_t chain, uint32_t good, uint32_t nice, uint32_t look, hle_lm_t *o) {
  const uint8_t *scan = win + strstart;
  const uint32_t limit = strstart > w_size - 0x106u ? strstart - w_size + 0x106u : 0u;
  uint8_t se1 = scan[best - 1u], se = scan[best];
  if (best >= good) chain >>= 2;
  if (nice > look) nice = look;
  uint32_t ms = 0, edx;
  int ms_set = 0;
  for (;;) {
    if (cur > wsz - 0x103u) return 0;
    const uint8_t *m = win + cur;
    if (m[best] == se && m[best - 1u] == se1 && m[0] == scan[0] && m[1] == scan[1]) {
      const uint32_t len = hle_lm_len(scan, m);
      if ((int32_t)len > (int32_t)best) {
        ms = cur; ms_set = 1; best = len;
        if ((int32_t)len >= (int32_t)nice) { edx = len; break; }
        se1 = scan[best - 1u]; se = scan[best];
      }
    }
    edx = cur & w_mask;
    cur = hle_ld16(prev + 2u * edx);
    if (cur <= limit) break;
    if (--chain == 0u) break;
  }
  o->res = best > look ? look : best; o->chain = chain; o->nice = nice; o->limit = limit; o->look = look;
  o->ms = ms; o->ms_set = ms_set; o->edx = edx; o->se1 = se1; o->se = se;
  return 1; }
/* the frame longest_match leaves below its return address E (its pushes and locals) */
static inline void hle_lm_frame(uint8_t *guest_mem, uint32_t E, uint32_t ebx, uint32_t ebp, uint32_t edi,
                                const hle_lm_t *o) {
  hle_st32(GR(E - 0x20u), edi); hle_st32(GR(E - 0x1cu), ebp); hle_st32(GR(E - 0x18u), ebx);
  hle_dz_st8(GR(E - 0x12u), o->se1); hle_dz_st8(GR(E - 0x11u), o->se);
  hle_st32(GR(E - 0x10u), o->chain); hle_st32(GR(E - 0xcu), o->nice);
  hle_st32(GR(E - 8u), o->limit); hle_st32(GR(E - 4u), o->look); }
#endif
"""

# Standalone longest_match: checks, run, then the frame, s->match_start and
# the registers as the x86 leaves them (EBX/EBP/EDI popped, flags of
# `add esp, 0x14`).
LONGEST_MATCH = HleFunction(0x498b70, r"""
const uint32_t E = HLE_REG(0x10), s = HLE_REG(0x18), cur = HLE_REG(0x0);
if (!HLE_SPAN(s + 0x24u, 0x68u) || !HLE_SPAN(E - 0x20u, 0x24u) || !hle_apart(GR(s + 0x24u), 0x68u, GR(E - 0x20u), 0x24u)) {
  HLE_TRANSLATED(0x498b70u); return; }
const uint8_t *S = GR(s);
const uint32_t w_size = hle_ld32(S + 0x24), w_mask = hle_ld32(S + 0x2c), win = hle_ld32(S + 0x30);
const uint32_t wsz = hle_ld32(S + 0x34), prev = hle_ld32(S + 0x38), strstart = hle_ld32(S + 0x64);
const uint32_t best = hle_ld32(S + 0x70), look = hle_ld32(S + 0x6c);
if (wsz - 0x106u > 0xfffefau || strstart > wsz - 0x103u || best - 1u > 257u || w_mask > 0xffffu
    || !HLE_SPAN(win, wsz) || !HLE_SPAN(prev, 2u * w_mask + 2u)
    || !hle_apart(GR(win), wsz, GR(E - 0x20u), 0x24u) || !hle_apart(GR(prev), 2u * w_mask + 2u, GR(E - 0x20u), 0x24u)
    || !hle_apart(GR(win), wsz, GR(s + 0x68u), 4u) || !hle_apart(GR(prev), 2u * w_mask + 2u, GR(s + 0x68u), 4u)) {
  HLE_TRANSLATED(0x498b70u); return; }
hle_lm_t o;
if (!hle_lm_run(GR(win), GR(prev), wsz, cur, strstart, w_size, w_mask, best, hle_ld32(S + 0x74),
                hle_ld32(S + 0x84), hle_ld32(S + 0x88), look, &o)) { HLE_TRANSLATED(0x498b70u); return; }
HLE_FAST();
hle_lm_frame(guest_mem, E, HLE_REG(0xc), HLE_REG(0x14), HLE_REG(0x1c), &o);
if (o.ms_set) hle_st32(GR(s + 0x68u), o.ms);
HLE_SET(0x0, o.res); HLE_SET(0x4, win + strstart); HLE_SET(0x8, o.edx);
hle_flags_add(guest_regs, E - 0x14u, 0x14u);
HLE_RET(0u);
""", 0, '0x498b70 zlib longest_match (EAX cur_match, ESI s)', callsite=False, support=_CORE,
)


# deflate_fast (0x498fc0), cdecl (s, flush), returns block_state in EAX.
# Loop ESP L = entry ESP - 0x10 (pushes ebx, ebp, esi, edi), ESI = s,
# EBP = hash_head (kept across iterations, 0 at entry). One iteration
# (0x498fd0): lookahead < MIN_LOOKAHEAD -> CALL fill_window (EBX = s);
# lookahead >= 3: INSERT_STRING; hash_head != 0, strstart - hash_head <=
# MAX_DIST and strategy != Z_HUFFMAN_ONLY: CALL longest_match; then
# _tr_tally of a match (length code / distance code frequencies, d_buf,
# l_buf) with INSERT_STRING of the match when match_length <= max_lazy and
# lookahead >= 3, else strstart += match_length and the hash of the two next
# bytes; or of a literal. bflush (last_lit == lit_bufsize - 1): CALL
# _tr_flush_block(s, buf, len) then flush_pending(strm), and the loop goes
# on unless strm->avail_out == 0.
#
# Run-time checks of the fast path (all read-only, at every entry): s, the
# window (window_size bytes), prev (w_mask + 1 words), head (hash_mask + 1
# words), d_buf, l_buf (lit_bufsize), the frame [L - 0x24, L + 0x1c) and the
# two code tables host-contiguous and pairwise disjoint (the tables only from
# what is written); strstart + lookahead <= window_size and strstart +
# MIN_LOOKAHEAD <= window_size (strstart + lookahead is invariant in the
# loop, so every window read stays inside); 1 <= prev_length <= 258;
# match_length <= 2 (<= min(258, lookahead) for the longest_match result
# at 0x499067); last_lit + 1 < lit_bufsize. Then the scalar fields live in
# locals (stored back at every exit), the frequency counters are updated in
# place, and the registers are tracked as the x86 leaves them on each path,
# so every exit writes the exact x86 state, the frame of the last
# longest_match call included.
_DFAST = r"""
/* 0: entry 0x498fc0, 1: 0x498fe1 (fill_window returned), 2: 0x499067 (longest_match returned),
   3: 0x499240 (flush_pending returned). Returns 1 when a check fails (nothing written), 2 when the
   function returns (ESP at the return address: the caller does HLE_RET), 0 after an emulated CALL
   (PC = callee). */
__attribute__((noinline)) static int hle_dfast_run(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem, int mode) {
  const uint32_t esp = HLE_REG(0x10);
  uint32_t s, L;
  if (mode == 0) { s = hle_ld32(GR(esp + 4u)); L = esp - 0x10u; } else { s = HLE_REG(0x18); L = esp; }
  if (!HLE_SPAN(s, 0x16a0u) || !HLE_SPAN(L - 0x24u, 0x40u) || !hle_apart(GR(s), 0x16a0u, GR(L - 0x24u), 0x40u)) return 1;
  uint8_t *const S = GR(s);
  const uint32_t w_size = hle_ld32(S + 0x24), w_mask = hle_ld32(S + 0x2c), win32 = hle_ld32(S + 0x30);
  const uint32_t wsz = hle_ld32(S + 0x34), prev32 = hle_ld32(S + 0x38), head32 = hle_ld32(S + 0x3c);
  const uint32_t hash_mask = hle_ld32(S + 0x4c), hash_shift = hle_ld32(S + 0x50), block_start = hle_ld32(S + 0x54);
  const uint32_t prev_length = hle_ld32(S + 0x70), max_chain = hle_ld32(S + 0x74), max_lazy = hle_ld32(S + 0x78);
  const uint32_t strategy = hle_ld32(S + 0x80), good = hle_ld32(S + 0x84), nice0 = hle_ld32(S + 0x88);
  const uint32_t lb32 = hle_ld32(S + 0x1690), lit_bufsize = hle_ld32(S + 0x1694), db32 = hle_ld32(S + 0x169c);
  uint32_t ins_h = hle_ld32(S + 0x40), ml = hle_ld32(S + 0x58), strstart = hle_ld32(S + 0x64);
  uint32_t match_start = hle_ld32(S + 0x68), lookahead = hle_ld32(S + 0x6c), last_lit = hle_ld32(S + 0x1698);
  uint32_t eax = HLE_REG(0x0), ecx = HLE_REG(0x4), edx = HLE_REG(0x8), ebx = HLE_REG(0xc);
  uint32_t ebp = HLE_REG(0x14), edi = HLE_REG(0x1c);
  if (mode == 2 && (eax > 258u || eax > lookahead || lookahead == 0u)) return 1;
  if (mode != 2 && ml > 2u) return 1;
  if (wsz - 0x106u > 0xfffefau || (uint64_t)strstart + lookahead > wsz || strstart > wsz - 0x106u
      || prev_length - 1u > 257u || w_mask > 0xffffu || hash_mask > 0xffffu
      || lit_bufsize - 2u > 0xfffeu || last_lit + 1u >= lit_bufsize) return 1;
  const uint32_t np = 2u * w_mask + 2u, nh = 2u * hash_mask + 2u;
  if (!HLE_SPAN(win32, wsz) || !HLE_SPAN(prev32, np) || !HLE_SPAN(head32, nh) || !HLE_SPAN(db32, 2u * lit_bufsize)
      || !HLE_SPAN(lb32, lit_bufsize) || !HLE_SPAN(0x536c98u, 0x300u)) return 1;
  {
    const uint8_t *p[7] = {S, GR(L - 0x24u), GR(win32), GR(prev32), GR(head32), GR(db32), GR(lb32)};
    const uint32_t n[7] = {0x16a0u, 0x40u, wsz, np, nh, 2u * lit_bufsize, lit_bufsize};
    for (int i = 0; i < 7; i++) {
      for (int j = i + 1; j < 7; j++) if (!hle_apart(p[i], n[i], p[j], n[j])) return 1;
      if (i != 2 && !hle_apart(p[i], n[i], GR(0x536c98u), 0x300u)) return 1;
    }
  }
  HLE_FAST();
  const uint8_t *const W = GR(win32), *const T = GR(0x536c98u);
  uint8_t *const PREV = GR(prev32), *const HEAD = GR(head32), *const DB = GR(db32), *const LB = GR(lb32);
  const uint32_t E = L - 4u;   /* longest_match's return-address slot */
  hle_lm_t lmo; uint32_t f_ebx = 0, f_ebp = 0, f_edi = 0; int lm_ran = 0;
  uint32_t bflush = 0, pc = 0, sp, push1 = 0, push2 = 0;
  int ret = 0;
  if (mode == 0) {
    hle_st32(GR(esp - 4u), ebx); hle_st32(GR(esp - 8u), ebp); hle_st32(GR(esp - 0xcu), HLE_REG(0x18));
    hle_st32(GR(esp - 0x10u), edi);
    ebp = 0u;
    goto head;
  }
  if (mode == 1) goto after_fill;
  if (mode == 2) { ml = eax; goto after_lm; }
  /* mode 3, 0x499240: ecx = s->strm; eax = strm->avail_out; test; jne loop */
  ecx = hle_ld32(S); eax = hle_ld32(GR(ecx + 0x10u));
  if (eax == 0u) goto ret0;
head:  /* 0x498fd0 */
  eax = lookahead;
  if (lookahead < 0x106u) {   /* mov ebx, esi; call fill_window */
    hle_dz_flags_sub(guest_regs, eax, 0x106u);
    ebx = s; sp = L - 4u; push1 = 0x498fe1u; pc = 0x498ce0u;
    goto leave;
  }
  goto body;
after_fill:  /* 0x498fe1 */
  eax = lookahead; ebx = hle_ld32(GR(L + 0x18u));
  if (lookahead < 0x106u && ebx == 0u) goto ret0;
  if (lookahead == 0u) {   /* 0x499254: flush with eof, CALL _tr_flush_block -> 0x49927b */
    edi = block_start; ecx = (int32_t)edi < 0 ? 0u : win32 + edi;
    eax = strstart; edx = ebx == 4u;
    hle_dz_flags_sub(guest_regs, eax, edi); eax -= edi;
    push1 = ecx; ecx = s; edi = edx;
    sp = L - 8u; push2 = 0x49927bu; pc = 0x49cfd0u;
    goto leave;
  }
body:  /* 0x498fff */
  if (lookahead >= 3u) {   /* INSERT_STRING */
    edx = strstart; edi = hash_mask;
    eax = ((ins_h << (hash_shift & 31u)) ^ W[strstart + 2u]) & hash_mask;
    ins_h = eax;
    ebp = hle_ld16(HEAD + 2u * eax);
    hle_dz_st16(PREV + 2u * (w_mask & strstart), ebp);
    edx = ins_h; eax = head32; ecx = (prev32 & 0xffff0000u) | (strstart & 0xffffu);
    hle_dz_st16(HEAD + 2u * edx, strstart);
  }
  if (ebp != 0u) {
    edx = strstart - ebp; eax = w_size - 0x106u;
    if (edx <= eax && strategy != 2u) {   /* mov eax, ebp; call longest_match */
      eax = ebp;
      if (!hle_lm_run(W, PREV, wsz, ebp, strstart, w_size, w_mask, prev_length, max_chain, good, nice0,
                      lookahead, &lmo)) {   /* a candidate leaves the window: the x86 CALL, 0x499067 resumes */
        hle_dz_flags_sub(guest_regs, strategy, 2u);
        sp = L - 4u; push1 = 0x499067u; pc = 0x498b70u;
        goto leave;
      }
      lm_ran = 1; f_ebx = ebx; f_ebp = ebp; f_edi = edi;
      if (lmo.ms_set) match_start = lmo.ms;
      eax = lmo.res; ecx = win32 + strstart; edx = lmo.edx;
      ml = eax;   /* 0x499067 */
    }
  }
after_lm:  /* 0x49906a */
  if (ml >= 3u) {   /* _tr_tally match */
    const uint32_t dist = strstart - match_start;
    hle_dz_st16(DB + 2u * last_lit, dist);
    hle_dz_st8(LB + last_lit, ml - 3u);
    ecx = (ml - 3u) & 0xffu;
    last_lit++;
    edx = T[0x200u + ecx];
    eax = (ml & 0xffff0000u) | (dist & 0xffffu);
    eax += 0xffffu;
    hle_dz_inc16(S + 0x490u + 4u * edx);
    ecx = s + 4u * edx + 0x490u;
    if ((eax & 0xffffu) < 0x100u) { eax = T[eax & 0xffffu]; }
    else { ecx = (eax & 0xffffu) >> 7; eax = T[0x100u + ecx]; }
    hle_dz_inc16(S + 0x980u + 4u * eax);
    bflush = last_lit == lit_bufsize - 1u;
    edx = max_lazy; edi = bflush; eax = ml;
    lookahead -= ml; ebx = lookahead; ecx = lookahead;
    if (ml <= max_lazy && lookahead >= 3u) {
      ml--;
      do {   /* 0x499127 */
        strstart++; edx = strstart;
        ebx = ins_h << (hash_shift & 31u);
        eax = (W[strstart + 2u] ^ ebx) & hash_mask;
        ins_h = eax;
        ebp = hle_ld16(HEAD + 2u * eax);
        edx &= w_mask; hle_dz_st16(PREV + 2u * edx, ebp);
        eax = (prev32 & 0xffff0000u) | (strstart & 0xffffu); ecx = ins_h; edx = head32;
        hle_dz_st16(HEAD + 2u * ecx, strstart);
      } while (--ml != 0u);
      strstart++;
    } else {   /* 0x499173 */
      strstart += ml; edx = win32 + strstart; ml = 0u;
      eax = W[strstart];
      ecx = W[strstart + 1u];
      eax = ((eax << (hash_shift & 31u)) ^ ecx) & hash_mask;
      ins_h = eax;
    }
  } else {   /* 0x4991a0: _tr_tally literal */
    const uint32_t c = W[strstart];
    hle_dz_st16(DB + 2u * last_lit, 0u);
    hle_dz_st8(LB + last_lit, c);
    last_lit++;
    hle_dz_inc16(S + 0x8cu + 4u * c);
    eax = s + 4u * c + 0x8cu;
    bflush = last_lit == lit_bufsize - 1u;
    lookahead--; ecx = lookahead; edx = bflush; edi = bflush;
    strstart++;
  }
  if (!bflush) goto head;
  /* 0x499211: CALL _tr_flush_block(s = ECX, len = EAX, buf on the stack) -> 0x499230 */
  edx = block_start; ecx = (int32_t)edx < 0 ? 0u : win32 + edx;
  eax = strstart - edx; edi = 0u;
  hle_dz_flags_logic(guest_regs, 0u);
  push1 = ecx; ecx = s;
  sp = L - 8u; push2 = 0x499230u; pc = 0x49cfd0u;
  goto leave;
ret0:  /* pop edi, esi, ebp; xor eax, eax; pop ebx; then the caller's HLE_RET */
  hle_dz_flags_logic(guest_regs, 0u);
  edi = hle_ld32(GR(L)); ebp = hle_ld32(GR(L + 8u)); ebx = hle_ld32(GR(L + 0xcu)); eax = 0u;
  HLE_SET(0x18, hle_ld32(GR(L + 4u)));
  sp = L + 0x10u; ret = 2;
  goto done;
leave:   /* the frame of the last longest_match call, then the exit's pushes (x86 order) */
  if (lm_ran) { hle_lm_frame(guest_mem, E, f_ebx, f_ebp, f_edi, &lmo); hle_st32(GR(E), 0x499067u); HLE_SET(0x284, 0x499067u); }
  hle_st32(GR(L - 4u), push1);
  if (sp == L - 8u) hle_st32(GR(L - 8u), push2);
  HLE_SET(0x18, s);
done:
  hle_st32(S + 0x40, ins_h); hle_st32(S + 0x58, ml); hle_st32(S + 0x64, strstart);
  hle_st32(S + 0x68, match_start); hle_st32(S + 0x6c, lookahead); hle_st32(S + 0x1698, last_lit);
  HLE_SET(0x0, eax); HLE_SET(0x4, ecx); HLE_SET(0x8, edx); HLE_SET(0xc, ebx);
  HLE_SET(0x14, ebp); HLE_SET(0x1c, edi); HLE_SET(0x10, sp);
  if (!ret) PC = pc;
  return ret;
}
"""

# A deflate state in the folded window of fnlevel_diff (C, inside the
# harness's per-entry setup): s with a 256/512-byte w_size, 512-entry hash,
# lit_bufsize 128/256, low-entropy window bytes so that matches happen, head
# and prev chains mostly below strstart, last_lit often next to a flush,
# zlib's _dist_code/_length_code in 3 trials of 4, and the parameters of
# level 1 most of the time (sometimes others, or Z_HUFFMAN_ONLY). Defines s.
_DSTATE = r"""
const uint32_t s = 0x1000u + 4u * (rng() % 16u), wb = 8u + rng() % 2u, ws = 1u << wb, wsz = 2u * ws;
const uint32_t win = 0x2800u + 4u * (rng() % 16u), prv = 0x2d00u + 2u * (rng() % 32u), hd = 0x3200u + 2u * (rng() % 32u);
const uint32_t lbs = rng() % 2u ? 128u : 256u, pb = 0x3700u + 4u * (rng() % 16u), strm = 0x3c00u;
st32(mem[0], s, strm); st32(mem[0], s + 4u, 0x71u); st32(mem[0], s + 8u, pb); st32(mem[0], s + 0xcu, 4u * lbs);
st32(mem[0], s + 0x10u, pb); st32(mem[0], s + 0x14u, rng() % 16u); st32(mem[0], s + 0x18u, 0u);
st32(mem[0], s + 0x24u, ws); st32(mem[0], s + 0x28u, wb); st32(mem[0], s + 0x2cu, ws - 1u);
st32(mem[0], s + 0x30u, win); st32(mem[0], s + 0x34u, wsz); st32(mem[0], s + 0x38u, prv); st32(mem[0], s + 0x3cu, hd);
st32(mem[0], s + 0x40u, rng() % 512u); st32(mem[0], s + 0x44u, 512u); st32(mem[0], s + 0x48u, 9u);
st32(mem[0], s + 0x4cu, 511u); st32(mem[0], s + 0x50u, 3u);
const uint32_t ss = rng() % (wsz - 0x106u + 1u), la = rng() % 4u ? rng() % (wsz - ss + 1u) : rng() % 8u;
st32(mem[0], s + 0x54u, rng() % 8u ? rng() % (ss + 1u) : 0xffffffffu - rng() % 4u);
st32(mem[0], s + 0x58u, rng() % 3u); st32(mem[0], s + 0x64u, ss); st32(mem[0], s + 0x68u, rng() % (ss + 1u));
st32(mem[0], s + 0x6cu, la);
const int lvl1 = rng() % 4u != 0;
st32(mem[0], s + 0x70u, lvl1 ? 2u : 1u + rng() % 6u); st32(mem[0], s + 0x74u, lvl1 ? 4u : 1u + rng() % 9u);
st32(mem[0], s + 0x78u, lvl1 ? 4u : rng() % 300u); st32(mem[0], s + 0x7cu, 1u);
st32(mem[0], s + 0x80u, rng() % 10u ? 0u : 2u); st32(mem[0], s + 0x84u, lvl1 ? 4u : rng() % 12u);
st32(mem[0], s + 0x88u, lvl1 ? 8u : rng() % 300u);
st32(mem[0], s + 0x1690u, pb + 3u * lbs); st32(mem[0], s + 0x1694u, lbs);
st32(mem[0], s + 0x1698u, rng() % 2u ? lbs - 2u - rng() % 4u : rng() % (lbs - 1u)); st32(mem[0], s + 0x169cu, pb + lbs);
st32(mem[0], s + 0x16b0u, rng() & 0xffffu); st32(mem[0], s + 0x16b4u, rng() % 16u);
{ const uint32_t alpha = 1u + rng() % 6u;
  for (uint32_t i = 0; i < wsz + 8u; i++) mem[0][(win + i) & 0xffffu] = (uint8_t)(rng() % alpha);
  for (uint32_t k = rng() % 6u; k; k--) {   /* copied runs: long matches */
    const uint32_t a = rng() % wsz, b = rng() % wsz, n = rng() % 300u;
    for (uint32_t i = 0; i < n && a + i < wsz && b + i < wsz; i++) mem[0][(win + b + i) & 0xffffu] = mem[0][(win + a + i) & 0xffffu]; } }
for (uint32_t i = 0; i < ws; i++) {
  const uint32_t r = rng() % 8u; uint32_t v = r < 5u ? rng() % (ss + 1u) : r < 7u ? 0u : rng() & 0xffffu;
  mem[0][(prv + 2u * i) & 0xffffu] = (uint8_t)v; mem[0][(prv + 2u * i + 1u) & 0xffffu] = (uint8_t)(v >> 8); }
for (uint32_t i = 0; i < 512u; i++) {
  const uint32_t r = rng() % 8u; uint32_t v = r < 5u ? rng() % (ss + 1u) : r < 7u ? 0u : rng() & 0xffffu;
  mem[0][(hd + 2u * i) & 0xffffu] = (uint8_t)v; mem[0][(hd + 2u * i + 1u) & 0xffffu] = (uint8_t)(v >> 8); }
st32(mem[0], strm, 0x4000u); st32(mem[0], strm + 4u, rng() % 3u ? 0u : rng() % 2000u); st32(mem[0], strm + 8u, rng());
st32(mem[0], strm + 0xcu, 0x5000u); st32(mem[0], strm + 0x10u, rng() % 6u ? 0x800u + rng() % 0x800u : 0u);
st32(mem[0], strm + 0x1cu, s);
if (rng() % 4u) {   /* zlib's _dist_code and _length_code */
  static uint8_t dc[512], lc[256]; static int init;
  if (!init) { init = 1; uint32_t code = 0, len = 0, dist = 0;
    static const int ebl[29] = {0,0,0,0,0,0,0,0,1,1,1,1,2,2,2,2,3,3,3,3,4,4,4,4,5,5,5,5,0};
    static const int ebd[30] = {0,0,0,0,1,1,2,2,3,3,4,4,5,5,6,6,7,7,8,8,9,9,10,10,11,11,12,12,13,13};
    for (code = 0; code < 28; code++) for (uint32_t n = 0; n < (1u << ebl[code]); n++) lc[len++] = (uint8_t)code;
    lc[len - 1] = (uint8_t)code;
    for (code = 0; code < 16; code++) for (uint32_t n = 0; n < (1u << ebd[code]); n++) dc[dist++] = (uint8_t)code;
    dist >>= 7;
    for (; code < 30; code++) for (uint32_t n = 0; n < (1u << (ebd[code] - 7)); n++) dc[256 + dist++] = (uint8_t)code; }
  memcpy(mem[0] + 0x6c98u, dc, 512); memcpy(mem[0] + 0x6e98u, lc, 256); }
"""

# Mid-function entries: ESI = s, ESP = the loop's L, deflate_fast's return
# address [L+0x10] the trial's sentinel, flush [L+0x18].
_MID = r"""
SETR(0x18, s); st32(mem[0], esp + 0x10u, SENTINEL); st32(mem[0], esp + 0x18u, rng() % 3u ? 4u : rng() % 5u);
SETR(0x14, rng() % 4u ? rng() % (ss + 1u) : rng());
"""


def _setup(extra):
    return '\nif (rng() % 8u) {\n' + _DSTATE + extra + '}\n'


def _dfast(mode, entry):
    return HleFunction(entry, f"""
const int r = hle_dfast_run(guest_regs, guest_mem, {mode});
if (r == 1) {{ HLE_TRANSLATED(0x{entry:x}u); return; }}
if (r == 2) HLE_RET(0u);
""", 0, f'0x{entry:x} zlib deflate_fast ({("entry", "after fill_window", "after longest_match", "after flush_pending")[mode]})',
        callsite=False, support=_CORE + _DFAST if mode == 0 else '',
        test_setup=_setup((r"""
st32(mem[0], esp + 4u, s); st32(mem[0], esp + 8u, rng() % 3u ? 4u : rng() % 5u);
""", _MID, _MID + r"""
SETR(0x0, rng() % 4u ? rng() % (la + 1u < 259u ? la + 1u : 259u) : rng() % 300u);
""", _MID)[mode]))


LONGEST_MATCH = HleFunction(LONGEST_MATCH.entry, LONGEST_MATCH.body, 0, LONGEST_MATCH.doc, callsite=False,
                            support=_CORE, test_setup=_setup(r"""
SETR(0x18, s); SETR(0x0, rng() % 4u ? rng() % (ss + 1u) : rng() & 0xffffu);
"""))
DEFLATE_FAST = tuple(_dfast(m, e) for m, e in enumerate((0x498fc0, 0x498fe1, 0x499067, 0x499240)))

# compress_block (0x49d250): EAX = s, [E+4] = ltree, [E+8] = dtree (E = ESP
# at entry); sub esp,0xc; push ebx, ebp, esi, edi. For lx < last_lit:
# dist = d_buf[lx], lc = l_buf[lx], [E-4] = lx + 1; a literal sends
# ltree[lc]; a match sends ltree[_length_code[lc] + 257], the extra length
# bits (lc - base_length[code], extra_lbits[code] bits), dtree[d_code(dist - 1)]
# and the extra distance bits; then END_BLOCK (ltree[256]) and
# last_eob_len = its length. send_bits as the x86 does it, for any bi_valid:
# bi_buf |= (uint16)(v << (bi_valid & 31)); if (int)bi_valid > (int)(16 - len):
# put_short(bi_buf), bi_buf = (uint16)v >> ((16 - bi_valid) & 31),
# bi_valid += len - 16; else bi_valid += len. Locals [E-0xc], [E-8] as the
# paths leave them (ltree pointer, length-code length, code, dtree length).
#
# Fast path checks: d_buf, l_buf (last_lit entries), ltree (0x804 bytes:
# indices up to 255 + 257), dtree (0x400), the code tables
# [0x536650, 0x537410), the output [pending_buf + pending, +8 * last_lit + 2),
# the frame [E-0x1c, E+0xc) and the s fields it caches ([s+8, s+0x18),
# [s+0x1690, s+0x16b8)) host-contiguous; the output, the frame and the cached
# fields pairwise disjoint and the frame and the cached fields disjoint from
# every input. The output may overlap the inputs (zlib's pending_buf holds
# d_buf and l_buf): every input read and output byte is done in the x86
# order. Exit: EAX = s, ECX/EDX of the END_BLOCK path, EBX/EBP/ESI/EDI popped,
# flags of `add esp, 0xc`.
_CBLOCK = r"""
__attribute__((noinline)) static int hle_cblock_run(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {
  const uint32_t E = HLE_REG(0x10), s = HLE_REG(0x0);
  if (!HLE_SPAN(E - 0x1cu, 0x28u) || !HLE_SPAN(s + 8u, 0x10u) || !HLE_SPAN(s + 0x1690u, 0x28u)) return 1;
  const uint32_t lt = hle_ld32(GR(E + 4u)), dt = hle_ld32(GR(E + 8u));
  const uint32_t pb = hle_ld32(GR(s + 8u)), pending0 = hle_ld32(GR(s + 0x14u)), lb = hle_ld32(GR(s + 0x1690u));
  const uint32_t last_lit = hle_ld32(GR(s + 0x1698u)), db = hle_ld32(GR(s + 0x169cu));
  uint32_t bi_buf = hle_ld16(GR(s + 0x16b0u)), bi_valid = hle_ld32(GR(s + 0x16b4u));
  if (last_lit > 0x100000u) return 1;
  const uint32_t nout = 8u * last_lit + 2u, nl = last_lit ? last_lit : 1u;
  if (!HLE_SPAN(pb + pending0, nout) || !HLE_SPAN(db, 2u * nl) || !HLE_SPAN(lb, nl) || !HLE_SPAN(lt, 0x804u)
      || !HLE_SPAN(dt, 0x400u) || !HLE_SPAN(0x536650u, 0xdc0u)) return 1;
  {
    const uint8_t *const out = GR(pb + pending0), *const fr = GR(E - 0x1cu), *const c1 = GR(s + 8u), *const c2 = GR(s + 0x1690u);
    const uint8_t *in[5] = {GR(db), GR(lb), GR(lt), GR(dt), GR(0x536650u)};
    const uint32_t nin[5] = {2u * nl, nl, 0x804u, 0x400u, 0xdc0u};
    if (!hle_apart(out, nout, fr, 0x28u) || !hle_apart(out, nout, c1, 0x10u) || !hle_apart(out, nout, c2, 0x28u)
        || !hle_apart(fr, 0x28u, c1, 0x10u) || !hle_apart(fr, 0x28u, c2, 0x28u)) return 1;
    for (int i = 0; i < 5; i++)
      if (!hle_apart(in[i], nin[i], fr, 0x28u) || !hle_apart(in[i], nin[i], c1, 0x10u) || !hle_apart(in[i], nin[i], c2, 0x28u))
        return 1;
  }
  HLE_FAST();
  hle_st32(GR(E - 0x10u), HLE_REG(0xc)); hle_st32(GR(E - 0x14u), HLE_REG(0x14));
  hle_st32(GR(E - 0x18u), HLE_REG(0x18)); hle_st32(GR(E - 0x1cu), HLE_REG(0x1c));
  uint8_t *const O = GR(pb + pending0);
  const uint8_t *const DB = GR(db), *const LB = GR(lb), *const LT = GR(lt), *const DT = GR(dt), *const TB = GR(0x536650u);
  uint32_t k = 0, slot_c = 0, slot_8 = 0;
  int w_c = 0, w_8 = 0;
#define DZ_SEND(v, len) do { const uint32_t v_ = (v), n_ = (len); \
    bi_buf = (bi_buf | (v_ << (bi_valid & 31u))) & 0xffffu; \
    if ((int32_t)bi_valid > (int32_t)(16u - n_)) { \
      hle_dz_st8(O + k, bi_buf); hle_dz_st8(O + k + 1u, bi_buf >> 8); k += 2u; \
      bi_buf = (v_ & 0xffffu) >> ((16u - bi_valid) & 31u); bi_valid += n_ - 16u; \
      DZ_OVF; } \
    else bi_valid += n_; } while (0)
  for (uint32_t lx = 0; lx < last_lit; lx++) {
    const uint32_t dist = hle_ld16(DB + 2u * lx), lc = LB[lx];
    if (dist == 0u) {
#define DZ_OVF (slot_c = lt, w_c = 1)
      DZ_SEND(hle_ld16(LT + 4u * lc), hle_ld16(LT + 4u * lc + 2u));
#undef DZ_OVF
    } else {
      const uint32_t code = TB[0x848u + lc];                      /* _length_code */
      const uint32_t len = hle_ld16(LT + 4u * code + 0x406u);
      slot_c = len; w_c = 1; slot_8 = code; w_8 = 1;
#define DZ_OVF ((void)0)
      DZ_SEND(hle_ld16(LT + 4u * code + 0x404u), len);
      const uint32_t xl = hle_ld32(TB + 4u * code);                 /* extra_lbits */
      if (xl) DZ_SEND(lc - hle_ld32(TB + 0x948u + 4u * code), xl);   /* base_length */
      const uint32_t d1 = dist - 1u;
      const uint32_t dcode = d1 < 0x100u ? TB[0x648u + d1] : TB[0x748u + (d1 >> 7)];   /* _dist_code */
      const uint32_t dlen = hle_ld16(DT + 4u * dcode + 2u);
      slot_8 = dlen;
      DZ_SEND(hle_ld16(DT + 4u * dcode), dlen);
#undef DZ_OVF
      const uint32_t xd = hle_ld32(TB + 0x78u + 4u * dcode);        /* extra_dbits */
#define DZ_OVF (slot_8 = lt)
      if (xd) DZ_SEND(d1 - hle_ld32(TB + 0x9c0u + 4u * dcode), xd);  /* base_dist */
#undef DZ_OVF
    }
  }
  /* END_BLOCK */
  const uint32_t elen = hle_ld16(LT + 0x402u), ecode = hle_ld16(LT + 0x400u);
  uint32_t ecx, edx;
  bi_buf = (bi_buf | (ecode << (bi_valid & 31u))) & 0xffffu;
  if ((int32_t)bi_valid > (int32_t)(16u - elen)) {
    hle_dz_st8(O + k, bi_buf); hle_dz_st8(O + k + 1u, bi_buf >> 8); k += 2u;
    bi_buf = ecode >> ((16u - bi_valid) & 31u); bi_valid += elen - 16u;
    ecx = bi_valid; edx = elen;
  } else {
    edx = ((16u - elen) & 0xffff0000u) | ((ecode << (bi_valid & 31u)) & 0xffffu);
    bi_valid += elen; ecx = elen;
  }
#undef DZ_SEND
  hle_dz_st16(GR(s + 0x16b0u), bi_buf); hle_st32(GR(s + 0x16b4u), bi_valid);
  hle_st32(GR(s + 0x14u), pending0 + k); hle_st32(GR(s + 0x16acu), elen);
  if (last_lit) hle_st32(GR(E - 4u), last_lit);
  if (w_c) hle_st32(GR(E - 0xcu), slot_c);
  if (w_8) hle_st32(GR(E - 8u), slot_8);
  HLE_SET(0x4, ecx); HLE_SET(0x8, edx);
  hle_flags_add(guest_regs, E - 0xcu, 0xcu);
  return 0;
}
"""

COMPRESS_BLOCK = HleFunction(0x49d250, r"""
if (hle_cblock_run(guest_regs, guest_mem)) { HLE_TRANSLATED(0x49d250u); return; }
HLE_RET(0u);
""", 0, '0x49d250 zlib compress_block (EAX s, ltree, dtree)', callsite=False, support=_CORE + _CBLOCK,
    test_setup=_setup(r"""
{ /* trees: Code/Len words (Len 1..15 mostly), the code tables, d_buf/l_buf symbols, the args */
  const uint32_t lt = rng() % 4u ? s + 0x8cu : 0x6000u + 4u * (rng() % 64u), dt = rng() % 4u ? s + 0x980u : 0x6a00u;
  for (uint32_t i = 0; i < 0x201u; i++) { st32(mem[0], lt + 4u * i, (rng() & 0x7fffu) | ((rng() % 8u ? 1u + rng() % 15u : rng() % 40u) << 16)); }
  for (uint32_t i = 0; i < 0x100u; i++) { st32(mem[0], dt + 4u * i, (rng() & 0x7fffu) | ((rng() % 8u ? 1u + rng() % 15u : rng() % 40u) << 16)); }
  if (rng() % 4u) {
    static const uint32_t xl[29] = {0,0,0,0,0,0,0,0,1,1,1,1,2,2,2,2,3,3,3,3,4,4,4,4,5,5,5,5,0};
    static const uint32_t xd[30] = {0,0,0,0,1,1,2,2,3,3,4,4,5,5,6,6,7,7,8,8,9,9,10,10,11,11,12,12,13,13};
    uint32_t b = 0; for (uint32_t c = 0; c < 29; c++) { st32(mem[0], 0x6650u + 4u * c, xl[c]); st32(mem[0], 0x6f98u + 4u * c, b); b += 1u << xl[c]; }
    b = 0; for (uint32_t c = 0; c < 30; c++) { st32(mem[0], 0x66c8u + 4u * c, xd[c]); st32(mem[0], 0x7010u + 4u * c, b); b += 1u << xd[c]; }
  }
  const uint32_t pbuf = ld32(mem[0], s + 8u), lbs = ld32(mem[0], s + 0x1694u);
  const uint32_t nl = rng() % 8u ? rng() % (lbs - 1u) : 0u;
  st32(mem[0], s + 0x1698u, nl);
  for (uint32_t i = 0; i < nl; i++) {
    const uint32_t d = rng() % 2u ? 0u : 1u + (rng() % 4u ? rng() % 300u : rng() % 0x8000u);
    mem[0][(ld32(mem[0], s + 0x169cu) + 2u * i) & 0xffffu] = (uint8_t)d; mem[0][(ld32(mem[0], s + 0x169cu) + 2u * i + 1u) & 0xffffu] = (uint8_t)(d >> 8);
    mem[0][(ld32(mem[0], s + 0x1690u) + i) & 0xffffu] = (uint8_t)rng();
  }
  st32(mem[0], s + 0x14u, rng() % 4u ? rng() % (lbs / 2u) : rng() % 64u);   /* pending: output over d_buf too */
  if (rng() % 8u == 0) st32(mem[0], s + 0x16b4u, rng() % 40u - 8u);
  (void)pbuf;
  SETR(0x0, s); st32(mem[0], esp + 4u, lt); st32(mem[0], esp + 8u, dt);
}
"""))

# adler32 (0x497bd0), cdecl (adler, buf, len), returns EAX. E = ESP at
# entry: push esi, edi; s1 = adler & 0xffff (ECX), s2 = adler >> 16 (EDI);
# buf == 0: EAX = 1 (flags of `test esi,esi`). Else push ebx; len == 0:
# EAX = s2 << 16 | s1. Else push ebp and chunks of min(len, 5552) bytes:
# s1 += b, s2 += s1 per byte (32-bit wrap), then s1 %= 65521, s2 %= 65521.
# Exit: EAX = s2 << 16 | s1, ECX = s1, EDX = s2 (the last remainder),
# pops, flags of `or eax, ecx`. The sums are kept mod 2^32 exactly as the
# x86 does (16 bytes at a time: s2 += 16 s1 + sum (16 - i) b_i, which is the
# same value mod 2^32), with the same chunk boundaries, so any adler gives
# the x86 result. Fast path: buf host-contiguous and apart from the frame.
ADLER32 = HleFunction(0x497bd0, r"""
const uint32_t E = HLE_REG(0x10);
if (!HLE_SPAN(E - 0x10u, 0x1cu)) { HLE_TRANSLATED(0x497bd0u); return; }
const uint32_t adler = hle_ld32(GR(E + 4u)), buf = hle_ld32(GR(E + 8u)), len = hle_ld32(GR(E + 0xcu));
if (buf != 0u && len != 0u && (len > 0x40000000u || !HLE_SPAN(buf, len) || !hle_apart(GR(buf), len, GR(E - 0x10u), 0x1cu))) {
  HLE_TRANSLATED(0x497bd0u); return; }
uint32_t s1 = adler & 0xffffu, s2 = adler >> 16;
hle_st32(GR(E - 4u), HLE_REG(0x18)); hle_st32(GR(E - 8u), HLE_REG(0x1c));
if (buf == 0u) {
  HLE_SET(0x0, 1u); HLE_SET(0x4, s1); hle_dz_flags_logic(guest_regs, 0u);
  HLE_RET(0u); return;
}
hle_st32(GR(E - 0xcu), HLE_REG(0xc));
if (len != 0u) {
  HLE_FAST();
  hle_st32(GR(E - 0x10u), HLE_REG(0x14));
  const uint8_t *p = GR(buf);
  uint32_t left = len;
  while (left) {
    uint32_t k = left < 0x15b0u ? left : 0x15b0u;
    left -= k;
    for (; k >= 16u; k -= 16u, p += 16) {
      uint32_t sum = 0, wsum = 0;
      for (uint32_t i = 0; i < 16u; i++) { sum += p[i]; wsum += (16u - i) * p[i]; }
      s2 += 16u * s1 + wsum; s1 += sum;
    }
    for (; k; k--) { s1 += *p++; s2 += s1; }
    s1 %= 0xfff1u; s2 %= 0xfff1u;
  }
  HLE_SET(0x8, s2);
}
const uint32_t r = s2 << 16 | s1;
HLE_SET(0x0, r); HLE_SET(0x4, s1); hle_dz_flags_logic(guest_regs, r);
HLE_RET(0u);
""", 0, '0x497bd0 zlib adler32 (adler, buf, len)', callsite=False, support=_CORE,
    test_setup=r"""
if (rng() % 8u) {
  const uint32_t len = rng() % 4u ? rng() % 12000u : rng() % 40u, buf = 0x1000u + rng() % 0x400u;
  for (uint32_t i = 0; i < len && i < 0xa000u; i++) mem[0][(buf + i) & 0xffffu] = (uint8_t)(rng() % 3u ? rng() : 0xffu);
  st32(mem[0], esp + 4u, rng() % 4u ? (rng() % 0xfff1u) << 16 | rng() % 0xfff1u : rng());
  st32(mem[0], esp + 8u, rng() % 16u ? buf : 0u); st32(mem[0], esp + 0xcu, len < 0xa000u ? len : 0xa000u);
}
""")

# pqdownheap (0x49bf00): EAX = s, EDI = tree, [E+4] = k. E = ESP at entry:
# push ecx (the local v = heap[k] at [E-4]), ebx, ebp, esi. While
# j = 2k <= heap_len: pick the smaller child (Freq, then depth), stop when
# v is not larger, else heap[k] = heap[j] and k = j ([E+4] rewritten);
# heap[k] = v. Every guest access is done in the x86 order through GR (the
# heap, the tree, the depths and heap_len may alias: heap_len is read again
# after every move and v again from its stack slot, as on x86); the gain is the call it saves (the body is
# copied at its call sites in build_tree). Exit: ECX = v (pop ecx), EDX and
# the flags of the exit path (32-bit cmp of j and heap_len, 16-bit cmp of the
# two frequencies, or 8-bit cmp of the depths), EBX/EBP/ESI popped.
PQDOWNHEAP = HleFunction(0x49bf00, r"""
const uint32_t E = HLE_REG(0x10), s = HLE_REG(0x0), tree = HLE_REG(0x1c);
hle_st32(GR(E - 4u), HLE_REG(0x4));
uint32_t edx = hle_ld32(GR(s + 0x1448u));
hle_st32(GR(E - 8u), HLE_REG(0xc)); hle_st32(GR(E - 0xcu), HLE_REG(0x14)); hle_st32(GR(E - 0x10u), HLE_REG(0x18));
uint32_t k = hle_ld32(GR(E + 4u));
uint32_t v = hle_ld32(GR(s + 0xb54u + 4u * k));   /* EBP */
uint32_t j = k + k, a, b, esi;
hle_st32(GR(E - 4u), v);
if ((int32_t)j > (int32_t)edx) {   /* 0x49bfb9 */
  hle_dz_flags_sub(guest_regs, j, edx);
  hle_st32(GR(s + 0xb54u + 4u * k), v);
  esi = hle_ld32(GR(E - 0x10u));
  goto out;
}
for (;;) {
  if ((int32_t)j < (int32_t)edx) {
    const uint32_t r = hle_ld32(GR(s + 0xb58u + 4u * j)), l = hle_ld32(GR(s + 0xb54u + 4u * j));
    a = hle_ld16(GR(tree + 4u * r)); b = hle_ld16(GR(tree + 4u * l));
    edx = (edx & 0xffff0000u) | a;
    if (a < b) j++;
    else if (a == b) {
      const uint32_t dr = hle_ld8(GR(r + s + 0x1450u));
      edx = (edx & 0xffffff00u) | dr;
      if (!(dr > hle_ld8(GR(s + l + 0x1450u)))) j++;
    }
    v = hle_ld32(GR(E - 4u));   /* 0x49bf54: mov ebp, [esp+0xc] */
  }
  {
    const uint32_t c = hle_ld32(GR(s + 0xb54u + 4u * j));
    a = hle_ld16(GR(tree + 4u * v)); b = hle_ld16(GR(tree + 4u * c));
    edx = (edx & 0xffff0000u) | a;
    if (a < b) {   /* 0x49bf99 via jb */
      const uint32_t d = (a - b) & 0xffffu;
      guest_regs[0x200] = 1; guest_regs[0x202] = !(__builtin_popcount(d & 0xffu) & 1); guest_regs[0x206] = 0;
      guest_regs[0x207] = d >> 15; guest_regs[0x20b] = ((a ^ b) & (a ^ d) & 0x8000u) != 0;
      k = hle_ld32(GR(E + 4u)); esi = hle_ld32(GR(E - 0x10u)); hle_st32(GR(s + 0xb54u + 4u * k), v);
      goto out;
    }
    if (a == b) {
      const uint32_t dv = hle_ld8(GR(s + v + 0x1450u)), dc = hle_ld8(GR(c + s + 0x1450u));
      if (dv <= dc) {   /* 0x49bfa9 */
        const uint32_t d = (dv - dc) & 0xffu;
        guest_regs[0x200] = dv < dc; guest_regs[0x202] = !(__builtin_popcount(d) & 1); guest_regs[0x206] = d == 0u;
        guest_regs[0x207] = d >> 7; guest_regs[0x20b] = ((dv ^ dc) & (dv ^ d) & 0x80u) != 0;
        edx = hle_ld32(GR(E + 4u)); esi = hle_ld32(GR(E - 0x10u)); hle_st32(GR(s + 0xb54u + 4u * edx), v);
        goto out;
      }
    }
    /* 0x49bf7e: move the child up */
    hle_st32(GR(s + 0xb54u + 4u * hle_ld32(GR(E + 4u))), c);
    edx = hle_ld32(GR(s + 0x1448u));
    hle_st32(GR(E + 4u), j);
    j <<= 1;
    if ((int32_t)j > (int32_t)edx) {   /* 0x49bf99 via jle not taken */
      hle_dz_flags_sub(guest_regs, j, edx);
      k = hle_ld32(GR(E + 4u)); esi = hle_ld32(GR(E - 0x10u)); hle_st32(GR(s + 0xb54u + 4u * k), v);
      goto out;
    }
  }
}
out:
HLE_SET(0x4, hle_ld32(GR(E - 4u))); HLE_SET(0x8, edx);
HLE_SET(0x18, esi); HLE_SET(0x14, hle_ld32(GR(E - 0xcu))); HLE_SET(0xc, hle_ld32(GR(E - 8u)));
HLE_RET(0u);
""", 0, '0x49bf00 zlib pqdownheap (EAX s, EDI tree, k)', support=_CORE,
    test_setup=r"""
if (rng() % 8u) {   /* a heap of 1..300 entries over a 286-symbol tree, depths small */
  const uint32_t s = 0x1000u + 4u * (rng() % 16u), n = 1u + rng() % 300u, tree = rng() % 4u ? s + 0x8cu : 0x5000u;
  st32(mem[0], s + 0x1448u, rng() % 16u ? n : rng() % 700u);
  for (uint32_t i = 0; i <= n + 1u; i++) st32(mem[0], s + 0xb54u + 4u * i, rng() % 16u ? rng() % 286u : rng());
  for (uint32_t i = 0; i < 286u; i++) { mem[0][(tree + 4u * i) & 0xffffu] = (uint8_t)(rng() % 6u); mem[0][(tree + 4u * i + 1u) & 0xffffu] = (uint8_t)(rng() % 3u ? 0u : rng());
                                        mem[0][(s + 0x1450u + i) & 0xffffu] = (uint8_t)(rng() % 4u); }
  SETR(0x0, s); SETR(0x1c, tree); st32(mem[0], esp + 4u, 1u + rng() % (n / 2u + 1u));
}
""")

# 0x42af00, the save buffer's "room for ESI more bytes" helper, called before
# every write of the script-variable and game-state serialization (130 call
# sites): ECX = used [0x885e8c], [0x885e90] = used + ESI; if
# [0x885e78] + used + ESI > [0x885e64] (signed) it raises an error
# (0x42a510, 0x42e660): HLE_FALLBACK, nothing written yet. Else
# EAX = [0x13f9e38] + used, EDX = [0x13f9e38], flags of that cmp. The body
# is copied at the call sites (fnlevel.py --unit-calls), so the gain is the
# unit call it saves. Fixed global addresses: no aliasing to check beyond
# what the x86 order already gives (all reads happen as on x86, the one store
# goes to [0x885e90], which nothing here reads).
SAVE_ROOM = HleFunction(0x42af00, r"""
const uint32_t used = hle_ld32(GR(0x885e8cu)), extra = hle_ld32(GR(0x885e78u));
const uint32_t want = used + HLE_REG(0x18), end = extra + want, lim = hle_ld32(GR(0x885e64u));
if ((int32_t)end > (int32_t)lim) HLE_FALLBACK();
hle_st32(GR(0x885e90u), want);
const uint32_t base = hle_ld32(GR(0x13f9e38u));
HLE_SET(0x0, base + used); HLE_SET(0x4, used); HLE_SET(0x8, base);
hle_dz_flags_sub(guest_regs, end, lim);
HLE_RET(0u);
""", 0, '0x42af00 save buffer reserve (ESI bytes)', support=_CORE,
    test_setup=r"""
if (rng() % 4u) {   /* the four globals near each other, room mostly available */
  const uint32_t used = rng() % 0x8000u;
  st32(mem[0], 0x885e8cu, used); st32(mem[0], 0x885e78u, rng() % 0x100u);
  st32(mem[0], 0x885e64u, rng() % 8u ? used + 0x1000u + rng() % 0x1000u : used + rng() % 8u);
  SETR(0x18, rng() % 8u ? 1u + rng() % 8u : rng());
}
""")

UNITS = [
    HleUnit(0x498b70, (LONGEST_MATCH,), 'zlib longest_match'),
    HleUnit(0x498fc0, DEFLATE_FAST, 'zlib deflate_fast'),
    HleUnit(0x49d250, (COMPRESS_BLOCK,), 'zlib compress_block'),
    HleUnit(0x497bd0, (ADLER32,), 'zlib adler32'),
    HleUnit(0x49bf00, (PQDOWNHEAP,), 'zlib pqdownheap'),
    HleUnit(0x42af00, (SAVE_ROOM,), 'save buffer reserve'),
]

# Join the module's registry (hle.registry('codsp') reads codsp.UNITS).
codsp.UNITS.extend(u for u in UNITS if u.lo not in {v.lo for v in codsp.UNITS})
