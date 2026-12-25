"""HLE of CoDSP.exe's sound-loading path: zlib 1.1.4 inflate_fast (0x49aaf0).

Sounds and voices are read on demand from the .pk3 files, so a voice line
inflates 1.5-8 MB in one frame. The body keeps the exact contract of
tools/recomp/hle/__init__.py (guest-visible state equal to the x86 code's
at its RET) and runs three engines over the same state, fastest first:

* hle_zs_loop: whole symbols through flattened lookup tables built from the
  guest's own Huffman tables (cached, revalidated byte for byte on every
  call), a libdeflate-style 64-bit bit buffer, and zlib 1.1.4's input
  position derived from the bit position;
* hle_zf_loop (agent B3): one symbol at a time on the guest tables, for
  what the first one does not take;
* the x86 loop transcribed, for the end of a block and anything unbounded.

Verified with fnlevel_diff --hle codsp (unit 49aaf0), hle_zlib_e2e.py and
hle_zlib_all.py (every compressed .pk3 entry, byte for byte).
"""
from pathlib import Path

from . import HleFunction

# zlib 1.1.4 (CoDSP's copy: "inflate 1.1.4 Copyright 1995-2002 Mark Adler").
# The .pk3 reader (unzip, 0x49e7f0) inflates every compressed entry through
# inflate (0x49b030) -> inflate_blocks (0x4997a0) -> inflate_codes
# (0x49a3e0) -> inflate_fast (0x49aaf0), and runs crc32 over what it got.
#
# inflate_fast(bl, bd, tl, td, s, z), cdecl, at 0x49aaf0; leaf. E = ESP at
# entry. Frame after `sub esp,0x14` and four pushes: [E-0x24] EDI, [E-0x20]
# ESI, [E-0x1c] EBP, [E-0x18] EBX (saved), [E-0x14] n (avail_in),
# [E-0x10] m (window bytes free), [E-0xc] p (next_in), [E-8] ml
# (inflate_mask[bl]), [E-4] (written in the distance sub-table walk), the
# return address at E, then the argument slots: [E+4] bl (later the copy
# length c, or s->end while wrapping), [E+8] bd (then md = inflate_mask[bd]),
# [E+0xc] tl, [E+0x10] td, [E+0x14] s, [E+0x18] z. Registers in the loop:
# EAX k (bits in the bit buffer), EDX b (bit buffer), EBP p, EDI q (window
# write pointer). s (inflate_blocks_state): +0x1c bitk, +0x20 bitb,
# +0x28 window, +0x2c end, +0x30 read, +0x34 write. z (z_stream): +0
# next_in, +4 avail_in, +8 total_in, +0x18 msg. Table entries (inflate_huft,
# 8 bytes): +0 exop, +1 bits, +4 base (a literal, a length/distance base,
# or the entry offset of a sub-table, relative to the entry).
#
# The body (hle_inflate_fast_body, out of line) runs the prologue and the
# exits as the x86 does, and the loop over the same state with, fastest
# first: hle_zs_loop (whole symbols through lookup tables flattened from the
# guest's own tables, cached and compared byte for byte with the guest's on
# every call; see zs_tables and hle_zs_loop), hle_zf_loop (one symbol at a
# time on the guest tables, agent B3, for the symbols the first does not
# take and the last bytes of input), both inside hle_zf_engine (see its
# comment) from the top of the loop for as long as every symbol is bounded,
# then the x86 loop transcribed (_X: every guest memory access where the x86
# makes it, frame slots in guest memory) from the top of the loop where the
# engine stopped (an end-of-block code ends every deflate block there). The
# transcription and the exits are those of the 2026-12-24 attempt
# (.local/builds/agent-zlib), verified then.

INFLATE_MASK = 0x564be0  # inflate_mask[17]: (1 << n) - 1

_INFLATE_FAST_LOOP = r"""
L50@:
 if (eax < 0x14u) {
  do { ecx = R_N(); esi = hle_ld8(GR(ebp)); ecx--; W_N(ecx); ecx = eax; esi <<= ecx & 31u; eax += 8u; edx |= esi; ebp++; }
  while (eax < 0x14u);
  W_P(ebp);
 }
 ecx = R_ML() & edx;
 esi = R_TL() + ecx * 8u;
 ebx = hle_ld8(GR(esi)); ecx = hle_ld8(GR(esi + 1u));
 edx >>= ecx & 31u;
 if (ebx == 0u) goto LIT@;
 eax -= ecx;
 while (!(ebx & 0x10u)) {
LB@:
  if (ebx & 0x40u) goto LSPEC;
  ecx = (hle_ld32(GR(@MASK@u + ebx * 4u)) & edx) + hle_ld32(GR(esi + 4u));
  esi += ecx * 8u;
LL@:
  ebx = hle_ld8(GR(esi)); ecx = hle_ld8(GR(esi + 1u));
  edx >>= ecx & 31u;
  if (ebx == 0u) goto LIT@;
  eax -= ecx;
 }
 /* length: base + extra bits */
 ebx &= 0xfu;
 ecx = (hle_ld32(GR(@MASK@u + ebx * 4u)) & edx) + hle_ld32(GR(esi + 4u));
 eax -= ebx; W_A28(ecx); edx >>= ebx;
 if (eax < 0xfu) {
  do { ecx = R_N(); esi = hle_ld8(GR(ebp)); ecx--; W_N(ecx); ecx = eax; esi <<= ecx & 31u; eax += 8u; edx |= esi; ebp++; }
  while (eax < 0xfu);
  W_P(ebp);
 }
 /* distance code */
 ecx = R_MD() & edx;
 esi = R_TD() + ecx * 8u;
 ebx = hle_ld8(GR(esi)); ecx = hle_ld8(GR(esi + 1u));
 edx >>= ecx & 31u; eax -= ecx;
 while (!(ebx & 0x10u)) {
DB@:
  if (ebx & 0x40u) goto DSPEC;
  ecx = (hle_ld32(GR(@MASK@u + ebx * 4u)) & edx) + hle_ld32(GR(esi + 4u));
  esi += ecx * 8u;
DL@:
  ebx = hle_ld8(GR(esi)); ecx = hle_ld8(GR(esi + 1u));
  edx >>= ecx & 31u; eax -= ecx; W_X20(ecx);
 }
 ebx &= 0xfu;
 if (eax < ebx) {
  do { ecx = R_N(); ebp = hle_ld8(GR(ebp)); ecx--; W_N(ecx); ecx = eax; ebp <<= ecx & 31u; eax += 8u; edx |= ebp;
       ebp = R_P(); ebp++; W_P(ebp); }
  while (eax < ebx);
 }
C93@:
 /* copy c = [E+4] bytes from q - d */
 ecx = hle_ld32(GR(esi + 4u));
 ebp = (hle_ld32(GR(@MASK@u + ebx * 4u)) & edx) + ecx;
 esi = R_M(); edx >>= ebx; ecx = R_A28(); esi -= ecx; W_M(esi);
 esi = edi - ebp; ebp = R_S(); eax -= ebx;
 ebx = hle_ld32(GR(ebp + 0x28u));
 if (esi < ebx) {
  ebp = hle_ld32(GR(ebp + 0x2cu)); W_A28(ebp); ebp -= ebx;
  /* a goto loop: C may assume an iteration statement without side effects
     terminates, the x86 loop need not (s->end == s->window) */
WRAP@: esi += ebp; if (esi < ebx) goto WRAP@;
  ebp = R_A28() - esi;
  if (ecx > ebp) {
   ecx -= ebp;
   do { hle_st8(GR(edi), hle_ld8(GR(esi))); edi++; esi++; } while (--ebp);
   esi = hle_ld32(GR(R_S() + 0x28u));
   do { hle_st8(GR(edi), hle_ld8(GR(esi))); edi++; esi++; } while (--ecx);
   ebp = R_P(); goto D50@;
  }
 }
 hle_st8(GR(edi), hle_ld8(GR(esi))); hle_st8(GR(edi + 1u), hle_ld8(GR(esi + 1u)));
 edi += 2u; esi += 2u; ecx -= 2u;
 do { hle_st8(GR(edi), hle_ld8(GR(esi))); edi++; esi++; } while (--ecx);
 ebp = R_P(); goto D50@;
LIT@:
 eax -= ecx; ecx = hle_ld8(GR(esi + 4u)); hle_st8(GR(edi), ecx); ecx = R_M(); edi++; ecx--; W_M(ecx);
D50@:
 if (R_M() >= 0x102u && R_N() >= 0xau) goto L50@;
 goto DONE;
""".replace('@MASK@', f'0x{INFLATE_MASK:x}')

# frame slots relative to E
_SLOT = {'N': '- 0x14u', 'M': '- 0x10u', 'P': '- 0xcu', 'ML': '- 8u', 'X20': '- 4u', 'A28': '+ 4u',
         'MD': '+ 8u', 'TL': '+ 0xcu', 'TD': '+ 0x10u', 'S': '+ 0x14u', 'Z': '+ 0x18u'}


def _inflate_fast_exact():
    """The exact path: _INFLATE_FAST_LOOP with frame slots in guest memory."""
    d = [f'#define R_{k}() (hle_ld32(GR(E {_SLOT[k]})))' for k in ('N', 'M', 'P', 'ML', 'A28', 'MD', 'TL', 'TD', 'S')]
    d += [f'#define W_{k}(v) hle_st32(GR(E {_SLOT[k]}), (v))' for k in ('N', 'M', 'P', 'A28', 'X20')]
    undef = [f'#undef R_{k}' for k in ('N', 'M', 'P', 'ML', 'A28', 'MD', 'TL', 'TD', 'S')]
    undef += [f'#undef W_{k}' for k in ('N', 'M', 'P', 'A28', 'X20')]
    return '\n'.join(d) + _INFLATE_FAST_LOOP.replace('@', '_X') + '\n'.join(undef) + '\n'


_INFLATE_FAST_SUPPORT = r"""
static inline void hle_st8(uint8_t *p, uint32_t v) { *p = (uint8_t)v; }
/* n bytes q[i] = r[i] in increasing i, each read after the previous writes
   (the x86 byte loops), so an overlapping r < q repeats the pattern as LZ77
   copies need. Eight bytes at a time when no byte of a block is written
   before it is read (q - r >= 8 as an unsigned host difference, which
   includes r > q). */
static inline void hle_copy_seq(uint8_t *q, const uint8_t *r, uint32_t n) {
  if ((uintptr_t)q - (uintptr_t)r >= 8u)
    for (; n >= 8u; n -= 8u, q += 8, r += 8) { uint64_t t; memcpy(&t, r, 8); memcpy(q, &t, 8); }
  for (; n; n--) *q++ = *r++; }
/* inflate_fast's loop state between symbols, and the constants of a call. */
typedef struct { uint64_t bb; const uint8_t *p; uint8_t *q; uint32_t k, a28, x20; int a28w, x20w; } hle_zf_state;
typedef struct { const uint8_t *lt, *dt, *fr, *wh; uint8_t *W; uint32_t ml, md, tl, td, m0, win, end, zw, q0; } hle_zf_ctx;
/* The loop of hle_zf_engine (see there), a leaf so that its state stays in
   registers. From the top of a symbol (z->q <= qlim and z->p <= plim:
   m >= 258, n >= 10); returns 0 when the loop condition fails after a
   symbol, 1 when it stops before a symbol (z as at the top of that symbol;
   z->bb may hold more of the stream above k). Each symbol is decoded on
   locals and committed only when everything it does is bounded. */
static __attribute__((noinline)) int hle_zf_loop(uint8_t *restrict guest_mem, hle_zf_state *restrict z,
                                                 const hle_zf_ctx *restrict cx, const uint8_t *qlim, const uint8_t *plim) {
  const uint8_t *const lt = cx->lt, *const dt = cx->dt, *const wh = cx->wh, *const fr = cx->fr;
  const uint8_t *const W = cx->W, *const We = cx->W + cx->m0, *const fre = cx->fr + 0x40;
  const uint32_t ml = cx->ml, md = cx->md, zw = cx->zw;
  uint64_t bb = z->bb;
  uint32_t k = z->k, a28 = z->a28, x20 = z->x20;
  int a28w = z->a28w, x20w = z->x20w;
  const uint8_t *p = z->p;
  uint8_t *q = z->q;
  int rc;
/* a sub-table entry at guest t: host-contiguous, not among the bytes the
   loop writes, not in the frame */
#define ZF_SUB_OK(t) (HLE_SPAN((t), 8u) && (GR(t) + 8 <= W || GR(t) >= We) && (GR(t) + 8 <= fr || GR(t) >= fre))
  for (;;) {
    uint64_t v, ent;
    memcpy(&v, p, 8);
    bb |= v << k;
    const uint32_t idx = (uint32_t)bb & ml, nb = (27u - k) >> 3;
    memcpy(&ent, lt + 8u * idx, 8);
    if (!(ent & 0xf0ffu)) {   /* a literal (bits <= 15 <= k after GRABBITS(20)) */
      const uint32_t bits = (uint32_t)ent >> 8 & 0xfu;
      bb >>= bits; k = k + (nb << 3) - bits; p += nb;
      *q++ = (uint8_t)(ent >> 32);
    } else {
      uint32_t op = (uint32_t)ent & 0xffu, bits = (uint32_t)ent >> 8 & 0xffu, base = (uint32_t)(ent >> 32);
      if (bits > 15u) goto stop;
      uint32_t kk = k + (nb << 3) - bits, pulled = nb;
      uint64_t bt = bb >> bits;
      uint32_t t = cx->tl + 8u * idx;
      int lit = 0;
      while (!(op & 0x10u)) {   /* sub-table link: t += (b & mask[op]) + base entries */
        if ((op & 0x40u) || op > 16u || op > kk) goto stop;
        t += (((uint32_t)bt & ((1u << op) - 1u)) + base) * 8u;
        if (!ZF_SUB_OK(t)) goto stop;
        memcpy(&ent, GR(t), 8);
        op = (uint32_t)ent & 0xffu; bits = (uint32_t)ent >> 8 & 0xffu; base = (uint32_t)(ent >> 32);
        if (bits > kk) goto stop;
        bt >>= bits; kk -= bits;
        if (op == 0u) { lit = 1; break; }
      }
      if (lit) {   /* a literal from a sub-table */
        bb = bt; k = kk; p += pulled;
        *q++ = (uint8_t)base;
      } else {
        op &= 0xfu;
        if (op > kk) goto stop;
        const uint32_t c = ((uint32_t)bt & ((1u << op) - 1u)) + base;
        bt >>= op; kk -= op;
        if (kk < 15u) { const uint32_t n2 = (22u - kk) >> 3; pulled += n2; kk += n2 << 3; }   /* GRABBITS(15) */
        const uint32_t di = (uint32_t)bt & md;
        memcpy(&ent, dt + 8u * di, 8);
        op = (uint32_t)ent & 0xffu; bits = (uint32_t)ent >> 8 & 0xffu; base = (uint32_t)(ent >> 32);
        if (bits > kk) goto stop;
        bt >>= bits; kk -= bits;
        t = cx->td + 8u * di;
        uint32_t x = x20; int xw = x20w;
        while (!(op & 0x10u)) {
          if ((op & 0x40u) || op > 16u || op > kk) goto stop;
          t += (((uint32_t)bt & ((1u << op) - 1u)) + base) * 8u;
          if (!ZF_SUB_OK(t)) goto stop;
          memcpy(&ent, GR(t), 8);
          op = (uint32_t)ent & 0xffu; bits = (uint32_t)ent >> 8 & 0xffu; base = (uint32_t)(ent >> 32);
          if (bits > kk) goto stop;
          bt >>= bits; kk -= bits; x = bits; xw = 1;
        }
        op &= 0xfu;
        if (kk < op) { const uint32_t n3 = (op - kk + 7u) >> 3; pulled += n3; kk += n3 << 3; }   /* GRABBITS(e) */
        const uint32_t d = ((uint32_t)bt & ((1u << op) - 1u)) + base;
        if (k + 8u * pulled > 64u || c - 3u > 0xffu) goto stop;   /* a bit beyond the 64 loaded; c outside [3, 258] */
        const uint8_t *r;
        uint32_t n = c;
        if (d - 1u < (uint64_t)(q - wh)) {   /* source in the window before q: [E+4] = c */
          r = q - d; a28 = c;
          if (d >= 8u)
            for (; n >= 8u; n -= 8u, q += 8, r += 8) { uint64_t w8; memcpy(&w8, r, 8); memcpy(q, &w8, 8); }
        } else {   /* the source wraps to the end of the window (one step: d <= end - window): [E+4] = s->end */
          if (d - 1u >= zw) goto stop;   /* (d = 0, or more than one wrap) */
          r = q - d + zw;
          const uint32_t e = (uint32_t)(wh + zw - r);
          a28 = cx->end;
          if (c > e) { hle_copy_seq(q, r, e); q += e; n = c - e; r = wh; }
        }
        hle_copy_seq(q, r, n); q += n;
        bb = bt >> op; k = kk - op; p += pulled; a28w = 1; x20 = x; x20w = xw;
      }
    }
    if (q > qlim || p > plim) { rc = 0; break; }
    continue;
  stop:
    rc = 1; break;
  }
#undef ZF_SUB_OK
  z->bb = bb; z->k = k; z->p = p; z->q = q; z->a28 = a28; z->a28w = a28w; z->x20 = x20; z->x20w = x20w;
  return rc;
}
/* hle_zs: whole symbols through flattened lookup tables (see hle_zs_loop). */
#ifndef HLE_ZS_HIT
#define HLE_ZS_HIT() ((void)0)  /* tests count runs of the flattened-table loop */
#endif
#define ZS_LB 11u       /* bits of the literal/length lookup (at least the guest root's) */
#define ZS_DB 10u       /* bits of the distance lookup (at least the guest root's) */
#define ZS_SNAP 0x4000u /* guest table bytes a cache entry can hold */
#define ZS_LEN 0x8000u  /* lt entry: a length, not a literal */
#define ZS_SLOW 0x4000u /* lt entry: anything else (left to hle_zf_loop) */
#define ZS_DSLOW (1ull << 25)
/* lt[v]: what the x86 decodes from the literal/length tables when the next
   lb bits of b are v: a literal (used | lit << 16), a length (used | ZS_LEN
   | x << 8 | base << 16: the length is base plus the next x bits; the
   extra bits are folded in, x = 0, when they lie within v), or ZS_LEN |
   ZS_SLOW. dt[v]: the distance code (used | extra << 8 | s << 16 | sw << 24
   | base << 32; s is the bits of the last sub-table entry, which the x86
   stores at [E-4], sw whether it does) or ZS_DSLOW. used counts the bits of
   the code walk (root and sub-table entries). They are a function of the
   guest bytes in [llo, lhi) and [dlo, dhi) (every entry read), the table
   addresses and masks, and inflate_mask (checked equal to zlib's on every
   call), so a cached copy stands while those bytes are unchanged. */
typedef struct {
  uint32_t tl, ml, td, md, lb, ok;
  uint32_t llo, lhi, dlo, dhi;
  uint32_t lt[1u << ZS_LB];
  uint64_t dt[1u << ZS_DB];
  uint8_t lsnap[ZS_SNAP], dsnap[ZS_SNAP];
} hle_zs_tabs;
static hle_zs_tabs hle_zs_cache;   /* the guest runs on one thread */
static inline void zs_note(uint64_t *lo, uint64_t *hi, uint32_t t) {
  if (t < *lo) *lo = t;
  if ((uint64_t)t + 8u > *hi) *hi = (uint64_t)t + 8u; }
/* The x86 walk of the literal/length tables (the loop of _INFLATE_FAST_LOOP
   from L50 to LIT, or to the length's extra bits) on the bits v, from the
   root entry ent (already read), with the checks of hle_zf_loop. Every bit
   it uses, extra bits included, lies within the first 20 (k >= 20 at the
   top of a symbol, so no bit count can exceed k); the code walk within the
   lb bits of v. */
static uint32_t zs_flat_lit(uint8_t *guest_mem, uint32_t t, uint64_t ent, uint32_t v, uint32_t lb,
                            uint64_t *lo, uint64_t *hi) {
  uint32_t op = (uint32_t)ent & 0xffu, bits = (uint32_t)ent >> 8 & 0xffu, base = (uint32_t)(ent >> 32);
  uint32_t used = bits;
  if (bits > 15u || used > lb || used == 0u) return ZS_LEN | ZS_SLOW;
  if (op == 0u) return used | (base & 0xffu) << 16;
  for (int it = 0; !(op & 0x10u); it++) {
    if ((op & 0x40u) || op > 16u || used + op > lb || it > 15) return ZS_LEN | ZS_SLOW;
    t += (((v >> used) & ((1u << op) - 1u)) + base) * 8u;
    if (!HLE_SPAN(t, 8u)) return ZS_LEN | ZS_SLOW;
    zs_note(lo, hi, t);
    memcpy(&ent, GR(t), 8);
    op = (uint32_t)ent & 0xffu; bits = (uint32_t)ent >> 8 & 0xffu; base = (uint32_t)(ent >> 32);
    used += bits;
    if (used > lb) return ZS_LEN | ZS_SLOW;
    if (op == 0u) return used | (base & 0xffu) << 16;
  }
  op &= 0xfu;
  if (used + op > 20u || base > 0xffffu) return ZS_LEN | ZS_SLOW;
  if (used + op <= lb) {   /* fold the extra bits in */
    const uint32_t c = ((v >> used) & ((1u << op) - 1u)) + base;
    if (c - 3u > 0xffu) return ZS_LEN | ZS_SLOW;
    return (used + op) | ZS_LEN | c << 16;
  }
  return used | ZS_LEN | op << 8 | base << 16;
}
/* The x86 walk of the distance tables (after GRABBITS(15): k >= 15 >= ZS_DB). */
static uint64_t zs_flat_dist(uint8_t *guest_mem, uint32_t t, uint64_t ent, uint32_t v, uint64_t *lo, uint64_t *hi) {
  uint32_t op = (uint32_t)ent & 0xffu, bits = (uint32_t)ent >> 8 & 0xffu, base = (uint32_t)(ent >> 32);
  uint32_t used = bits, s = 0, sw = 0;
  if (used > ZS_DB) return ZS_DSLOW;
  for (int it = 0; !(op & 0x10u); it++) {
    if ((op & 0x40u) || op > 16u || used + op > ZS_DB || it > 15) return ZS_DSLOW;
    t += (((v >> used) & ((1u << op) - 1u)) + base) * 8u;
    if (!HLE_SPAN(t, 8u)) return ZS_DSLOW;
    zs_note(lo, hi, t);
    memcpy(&ent, GR(t), 8);
    op = (uint32_t)ent & 0xffu; bits = (uint32_t)ent >> 8 & 0xffu; base = (uint32_t)(ent >> 32);
    used += bits; s = bits; sw = 1;
    if (used > ZS_DB) return ZS_DSLOW;
  }
  return used | (uint64_t)(op & 0xfu) << 8 | (uint64_t)s << 16 | (uint64_t)sw << 24 | (uint64_t)base << 32;
}
/* The flattened tables of (tl, ml, td, md), from the cache when the guest
   bytes they were built from are unchanged; 0 when the fast loop cannot be
   used (root wider than the lookups, tables spread too far, or tables among
   the bytes the call writes: the window bytes [W, W+m0) and the frame). The
   root tables are host-contiguous (hle_zf_engine checked them). A root
   entry is read once and its value replicated over the lookup bits above
   the root's when it needs no more bits (a literal, or a length whose
   extra bits lie within the root's). */
static __attribute__((noinline)) const hle_zs_tabs *zs_tables(uint8_t *guest_mem, uint32_t tl, uint32_t ml, uint32_t td,
                                                            uint32_t md, const uint8_t *W, uint32_t m0, const uint8_t *fr) {
  hle_zs_tabs *const c = &hle_zs_cache;
  const uint32_t rb = (uint32_t)__builtin_popcount(ml), db = (uint32_t)__builtin_popcount(md);
  if (rb > ZS_LB || db > ZS_DB) return 0;
  const uint32_t lb = ZS_LB;
  if (!(c->ok && c->tl == tl && c->ml == ml && c->td == td && c->md == md && c->lb == lb
        && HLE_SPAN(c->llo, c->lhi - c->llo) && HLE_SPAN(c->dlo, c->dhi - c->dlo)
        && !memcmp(GR(c->llo), c->lsnap, c->lhi - c->llo) && !memcmp(GR(c->dlo), c->dsnap, c->dhi - c->dlo))) {
    uint64_t llo = tl, lhi = tl + 8ull * (ml + 1u), dlo = td, dhi = td + 8ull * (md + 1u);
    c->ok = 0;
    /* the root-sized part, then doubled up to the lookup size, then the entries that depend on
       the bits above the root's (sub-tables, folded extra bits beyond them) per v */
    uint16_t fix[1u << ZS_LB];
    uint32_t nfix = 0;
    const uint8_t *const root = GR(tl);
    for (uint32_t i = 0; i <= ml; i++) {
      uint64_t ent; memcpy(&ent, root + 8u * i, 8);
      const uint32_t op = (uint32_t)ent & 0xffu, bits = (uint32_t)ent >> 8 & 0xffu;
      if (op == 0u && bits - 1u < lb) { c->lt[i] = bits | ((uint32_t)(ent >> 32) & 0xffu) << 16; continue; }   /* zs_flat_lit's value */
      const uint32_t first = zs_flat_lit(guest_mem, tl + 8u * i, ent, i, lb, &llo, &lhi);
      c->lt[i] = first;
      /* the same for every v: a literal in the root, or a length in the root whose extra bits are
         read at run time or lie within the root's bits */
      if (!(op == 0u || ((op & 0x50u) == 0x10u && !(first & ZS_SLOW) && ((first & 0xf00u) || (first & 0xffu) <= rb))))
        fix[nfix++] = (uint16_t)i;
    }
    for (uint32_t n = ml + 1u; n < (1u << lb); n *= 2u) memcpy(c->lt + n, c->lt, 4u * n);
    for (uint32_t j = 0; j < nfix; j++) {
      const uint32_t i = fix[j];
      uint64_t ent; memcpy(&ent, root + 8u * i, 8);
      for (uint32_t v = i + ml + 1u; v < (1u << lb); v += ml + 1u) c->lt[v] = zs_flat_lit(guest_mem, tl + 8u * i, ent, v, lb, &llo, &lhi);
    }
    nfix = 0;
    const uint8_t *const droot = GR(td);
    for (uint32_t i = 0; i <= md; i++) {
      uint64_t ent; memcpy(&ent, droot + 8u * i, 8);
      c->dt[i] = zs_flat_dist(guest_mem, td + 8u * i, ent, i, &dlo, &dhi);
      if (!((uint32_t)ent & 0x50u)) fix[nfix++] = (uint16_t)i;   /* a code in the root, or an invalid one: the same for every v */
    }
    for (uint32_t n = md + 1u; n < (1u << ZS_DB); n *= 2u) memcpy(c->dt + n, c->dt, 8u * n);
    for (uint32_t j = 0; j < nfix; j++) {
      const uint32_t i = fix[j];
      uint64_t ent; memcpy(&ent, droot + 8u * i, 8);
      for (uint32_t v = i + md + 1u; v < (1u << ZS_DB); v += md + 1u) c->dt[v] = zs_flat_dist(guest_mem, td + 8u * i, ent, v, &dlo, &dhi);
    }
    if (lhi - llo > ZS_SNAP || dhi - dlo > ZS_SNAP
        || !HLE_SPAN((uint32_t)llo, (uint32_t)(lhi - llo)) || !HLE_SPAN((uint32_t)dlo, (uint32_t)(dhi - dlo)))
      return 0;
    c->tl = tl; c->ml = ml; c->td = td; c->md = md; c->lb = lb;
    c->llo = (uint32_t)llo; c->lhi = (uint32_t)lhi; c->dlo = (uint32_t)dlo; c->dhi = (uint32_t)dhi;
    memcpy(c->lsnap, GR(c->llo), c->lhi - c->llo); memcpy(c->dsnap, GR(c->dlo), c->dhi - c->dlo);
    c->ok = 1;
  }
  const uint8_t *const l = GR(c->llo), *const d = GR(c->dlo);
  const uint32_t ln = c->lhi - c->llo, dn = c->dhi - c->dlo;
  if (!(hle_apart(W, m0, l, ln) && hle_apart(W, m0, d, dn) && hle_apart(fr, 0x40u, l, ln) && hle_apart(fr, 0x40u, d, dn)))
    return 0;
  return c;
}
/* From the top of a symbol (z as hle_zf_loop takes it), decodes whole
   symbols through the flattened tables. Returns 0 when the loop condition
   fails after a symbol, 1 when it stops before a symbol it does not take
   (a slow table entry, a length outside [3, 258], a copy hle_zf_loop would
   not take either, or fewer than five bytes before qlim, where hle_zf_loop
   goes one symbol at a time), 2 when it stops before a symbol because the
   input is near its end; z is then the x86 state after the last symbol
   taken, as hle_zf_loop leaves it (z->x20 as well: hle_zf_loop's stays
   unchanged while z->x20w is 0).

   Bits: a 64-bit buffer refilled as libdeflate does (bb holds the stream
   from the bit position pos onwards: bl counted bits, 56 <= bl <= 63 after
   a refill, then the rest of the last 64 bits loaded, then zeros); at most
   11 bits per literal, so five literals per refill. zlib 1.1.4's input
   position p is not tracked per symbol. GRABBITS(j) pulls whole bytes
   while k < j, so after it p is the larger of p before and the least whole
   byte with 8p >= pos + j; k is at most 27 before the top's GRABBITS(20)
   (checked on entry; every symbol leaves it so), so p is a function of pos
   there. Hence after a symbol that starts at pos (u bits of length code
   and extra bits, then v bits of distance code and w extra bits),
   p = ceil((pos + M) / 8), M = 20 for a literal, max(20, u + 15, u + v + w)
   for a match. pos = 8 (ip - zp) - bl, so p <= ip - zp + ceil((M - bl) / 8):
   a literal starts with bl >= 56 - 44 = 12 (p <= ip - zp + 1), a match
   with bl >= 45 >= M (refills when fewer), so with ip <= iplim = plim - 1
   after every refill n >= 10 holds after every symbol; loads read
   [ip, ip + 8), inside the input. m >= 258 after a literal: the loop takes
   five literals only from q <= qlim - 4, and checks q after the fifth at
   the top; after a match, it checks q. */
static __attribute__((noinline)) int hle_zs_loop(uint8_t *restrict guest_mem, hle_zf_state *restrict z,
                                                 const hle_zf_ctx *restrict cx, const hle_zs_tabs *restrict T,
                                                 const uint8_t *qlim, const uint8_t *plim) {
  (void)guest_mem;
  const uint8_t *const zp = z->p, *const iplim = plim - 1, *const qlim4 = qlim - 4;
  if (z->k > 27u || zp > iplim) return 2;
  const uint32_t *const LT = T->lt;
  const uint64_t *const DT = T->dt;
  const uint8_t *const wh = cx->wh;
  const uint32_t zw = cx->zw;
  uint64_t bb = z->bb & ((1ull << z->k) - 1u);
  /* last: the lt entry of the last symbol (0: none yet), lastd its dt entry after a match;
     x20 = 0x100 while the x86 has not written [E-4] */
  uint32_t bl = z->k, last = 0, x20 = z->x20w ? z->x20 : 0x100u, e;
  uint64_t a28 = z->a28w ? z->a28 : 1ull << 32;   /* [E+4] once the x86 has written it */
  uint64_t lastd = 0;
  int rc;
  const uint8_t *ip = zp;
  uint8_t *q = z->q;
#define ZS_REFILL() do { uint64_t v_; memcpy(&v_, ip, 8); bb |= v_ << bl; ip += (63u - bl) >> 3; bl |= 56u; } while (0)
#define ZS_LIT(x) do { bb >>= (x) & 63u; bl -= (x) & 0xffu; *q++ = (uint8_t)((x) >> 16); } while (0)
#define ZS_LM ((1u << ZS_LB) - 1u)
  for (;;) {
    if (q > qlim4) { rc = q > qlim ? 0 : 1; break; }
    ZS_REFILL();
    if (ip > iplim) { rc = 2; break; }
    e = LT[bb & ZS_LM];
    if (e & ZS_LEN) goto nonlit;
    ZS_LIT(e);
    const uint32_t e2 = LT[bb & ZS_LM];
    if (e2 & ZS_LEN) { last = e; e = e2; goto nonlit; }
    ZS_LIT(e2);
    const uint32_t e3 = LT[bb & ZS_LM];
    if (e3 & ZS_LEN) { last = e2; e = e3; goto nonlit; }
    ZS_LIT(e3);
    const uint32_t e4 = LT[bb & ZS_LM];
    if (e4 & ZS_LEN) { last = e3; e = e4; goto nonlit; }
    ZS_LIT(e4);
    const uint32_t e5 = LT[bb & ZS_LM];
    if (e5 & ZS_LEN) { last = e4; e = e5; goto nonlit; }
    ZS_LIT(e5);
    last = e5;
    continue;
  nonlit:
    if (e & ZS_SLOW) { rc = 1; break; }
    if (bl < 45u) {   /* a match uses at most 20 + 10 + 15 bits */
      ZS_REFILL();
      if (ip > iplim) { rc = 2; break; }
    }
    {
      const uint32_t lx = e >> 8 & 0xfu;
      uint64_t bt = bb >> (e & 0xffu);
      const uint32_t c = (e >> 16) + ((uint32_t)bt & ((1u << lx) - 1u));
      if (c - 3u > 0xffu) { rc = 1; break; }
      bt >>= lx;
      const uint64_t de = DT[bt & ((1u << ZS_DB) - 1u)];
      if (de & ZS_DSLOW) { rc = 1; break; }
      const uint32_t dx = (uint32_t)(de >> 8) & 0xfu;
      bt >>= de & 0xffu;
      const uint32_t d = (uint32_t)(de >> 32) + ((uint32_t)bt & ((1u << dx) - 1u));
      /* the copy, byte for byte as the x86's sequential loops leave it */
      if (d - 1u < (uint64_t)(q - wh)) {   /* source in the window before q: [E+4] = c */
        const uint8_t *r = q - d;
        if (d >= 8u) {   /* every byte read is final before it is read (and re-read bytes are unchanged) */
          if (c <= 8u) {
            if (c >= 4u) { uint32_t a, b; memcpy(&a, r, 4); memcpy(&b, r + c - 4, 4); memcpy(q, &a, 4); memcpy(q + c - 4, &b, 4); }
            else { q[0] = r[0]; q[1] = r[1]; q[2] = r[2]; }
          } else {
            uint32_t n = 0;
            for (; n + 8u < c; n += 8u) { uint64_t w8; memcpy(&w8, r + n, 8); memcpy(q + n, &w8, 8); }
            uint64_t w8; memcpy(&w8, r + c - 8, 8); memcpy(q + c - 8, &w8, 8);
          }
        } else if (d == 1u) {
          memset(q, r[0], c);
        } else {
          for (uint32_t n = 0; n < c; n++) q[n] = r[n];
        }
        q += c;
        a28 = c;
      } else {   /* wraps to the end of the window (one step): [E+4] = s->end */
        if (d - 1u >= zw) { rc = 1; break; }
        const uint8_t *r = q - d + zw;
        const uint32_t w = (uint32_t)(wh + zw - r);
        uint32_t n = c;
        if (c > w) { hle_copy_seq(q, r, w); q += w; n = c - w; r = wh; }
        hle_copy_seq(q, r, n); q += n;
        a28 = cx->end;
      }
      if (de >> 24 & 1u) x20 = (uint32_t)(de >> 16) & 0xffu;
      bb = bt >> dx; bl -= (e & 0xffu) + lx + ((uint32_t)de & 0xffu) + dx;
      last = e; lastd = de;
      if (q > qlim) { rc = 0; break; }
    }
  }
#undef ZS_LIT
#undef ZS_LM
  if (q != z->q) {   /* every symbol writes at least one byte */
    const int32_t pos = 8 * (int32_t)(ip - zp) - (int32_t)bl;
    int32_t adj;   /* M minus the bits of the last symbol */
    if (!(last & ZS_LEN)) adj = 20 - (int32_t)(last & 0xffu);
    else {
      const uint32_t mu = (last & 0xffu) + (last >> 8 & 0xfu);
      const uint32_t muvw = mu + ((uint32_t)lastd & 0xffu) + ((uint32_t)(lastd >> 8) & 0xfu);
      uint32_t M = mu + 15u > 20u ? mu + 15u : 20u;
      M = muvw > M ? muvw : M;
      adj = (int32_t)(M - muvw);
    }
    const int32_t p = (pos + adj + 7) >> 3;
    const uint32_t k = (uint32_t)(8 * p - pos);
    if (bl < 56u) ZS_REFILL();   /* ip <= iplim here: the k <= 27 bits at pos at hand */
    z->bb = bb & ((1ull << k) - 1u); z->k = k; z->p = zp + p; z->q = q;
    z->a28 = (uint32_t)a28; z->a28w = a28 >> 32 == 0; z->x20 = x20 & 0xffu; z->x20w = x20 < 0x100u;
  }
#undef ZS_REFILL
  return rc;
}
/* The fast loop of inflate_fast, from L50 (the top of its do-while) with
   st = {k (EAX), b (EDX), p (EBP), q (EDI)} as the x86 has them there.
   hle_zs_loop runs the symbols it takes; hle_zf_loop (described here) one
   symbol where hle_zs_loop stops, and the rest when the input is near its
   end or the flattened tables do not apply.
   Returns 0 when the loop condition (m >= 258 && n >= 10) fails after a
   symbol (the x86 goes on at its exit, 0x49ad65), 1 when it stops at L50
   before a symbol it does not take (the transcription goes on from there);
   in both cases st and the frame slots n, m, p (and [E+4], [E-4] if the
   x86 has written them by then) hold the x86 values.

   Bits: 1.1.4 pulls whole input bytes into b only when it needs them
   (GRABBITS(20) at the top, GRABBITS(15) before the distance, GRABBITS(e)
   before its extra bits) and b holds no bits above k. Here bb holds the
   stream from the same position, 64 bits loaded at the top of each symbol
   (8 bytes at p: n >= 10 there), and k, p follow 1.1.4's rule exactly
   ((27 - k) >> 3 bytes for GRABBITS(20), k <= 27), so b = bb & ((1 << k)
   - 1) whenever the x86 state is needed. Every mask width used is <= k (as
   1.1.4's b is zero above k) and a symbol uses at most 64 bits (checked).

   A symbol is committed only when everything it does is bounded: root
   entries with bits <= 15, sub-table links with exop <= 16 whose entries
   are host-contiguous and apart from the bytes the loop writes and from
   the frame, every bit count <= k, 3 <= c <= 258, a source inside
   [s->window, s->end) with at most one wrap (d <= end - window). End of
   block (exop & 0x40) and anything else stop before it. Checked once on
   entry: nothing the loop writes (window bytes [q, q+m); the frame slots,
   deferred to the end) can reach what it reads. */
static __attribute__((noinline)) int hle_zf_engine(uint8_t *restrict guest_mem, const uint32_t E, uint32_t *restrict st) {
  uint32_t k = st[0];
  const uint32_t b0 = st[1], p0 = st[2], q0 = st[3];
  const uint32_t n0 = hle_ld32(GR(E - 0x14u)), m0 = hle_ld32(GR(E - 0x10u));
  const uint32_t s = hle_ld32(GR(E + 0x14u)), tl = hle_ld32(GR(E + 0xcu)), td = hle_ld32(GR(E + 0x10u));
  const uint32_t ml = hle_ld32(GR(E - 8u)), md = hle_ld32(GR(E + 8u));
  if (!(m0 >= 0x102u && n0 >= 10u && n0 < 0x40000000u && k <= 27u && (b0 >> k) == 0u
        && ml < 0x8000u && !(ml & (ml + 1u)) && md < 0x8000u && !(md & (md + 1u))
        && HLE_SPAN(E - 0x24u, 0x40u) && HLE_SPAN(s + 0x28u, 8u) && HLE_SPAN(@MASK@u, 0x44u)
        && HLE_SPAN(p0, n0) && HLE_SPAN(tl, 8u * ml + 8u) && HLE_SPAN(td, 8u * md + 8u)))
    return 1;
  const uint32_t win = hle_ld32(GR(s + 0x28u)), end = hle_ld32(GR(s + 0x2cu)), zw = end - win;
  if (!(win < end && q0 >= win && end - q0 >= m0 && HLE_SPAN(win, zw)))
    return 1;
  const uint8_t *const fr = GR(E - 0x24u), *const wh = GR(win), *const in = GR(p0), *const mk = GR(@MASK@u);
  const uint8_t *const sf = GR(s + 0x28u), *const lt = GR(tl), *const dt = GR(td);
  uint8_t *const W = GR(q0);
  const uint64_t ln = 8u * (uint64_t)ml + 8u, dn = 8u * (uint64_t)md + 8u;
  if (!(hle_apart(fr, 0x40u, wh, zw) && hle_apart(fr, 0x40u, in, n0) && hle_apart(fr, 0x40u, mk, 0x44u)
        && hle_apart(fr, 0x40u, sf, 8u) && hle_apart(fr, 0x40u, lt, ln) && hle_apart(fr, 0x40u, dt, dn)
        && hle_apart(W, m0, in, n0) && hle_apart(W, m0, mk, 0x44u) && hle_apart(W, m0, sf, 8u)
        && hle_apart(W, m0, lt, ln) && hle_apart(W, m0, dt, dn)))
    return 1;
  for (uint32_t j = 0; j < 17u; j++) if (hle_ld32(mk + 4u * j) != (1u << j) - 1u) return 1;
  HLE_FAST();
  const hle_zf_ctx cx = {lt, dt, fr, wh, W, ml, md, tl, td, m0, win, end, zw, q0};
  hle_zf_state z = {b0, in, W, k, 0, 0, 0, 0};
  const uint8_t *const qlim = W + (m0 - 0x102u), *const plim = in + (n0 - 10u);
  int rc;
  /* (n0 below 2^24: hle_zs_loop counts input bits in 32-bit ints) */
  const hle_zs_tabs *const T = n0 < 0x1000000u ? zs_tables(guest_mem, tl, ml, td, md, W, m0, fr) : 0;
  if (!T) rc = hle_zf_loop(guest_mem, &z, &cx, qlim, plim);
  else for (HLE_ZS_HIT();;) {
    rc = hle_zs_loop(guest_mem, &z, &cx, T, qlim, plim);
    if (rc == 0) break;
    if (rc == 2) { rc = hle_zf_loop(guest_mem, &z, &cx, qlim, plim); break; }   /* near the end of the input */
    rc = hle_zf_loop(guest_mem, &z, &cx, z.q, plim);   /* one symbol the fast loop does not take */
    if (rc == 1) break;
    if (z.q > qlim || z.p > plim) { rc = 0; break; }
  }
  const uint8_t *const p = z.p; uint8_t *const q = z.q; const uint64_t bb = z.bb; const uint32_t kf = z.k;
  const uint32_t pulled = (uint32_t)(p - in), wrote = (uint32_t)(q - W);
  hle_st32(GR(E - 0x14u), n0 - pulled); hle_st32(GR(E - 0x10u), m0 - wrote); hle_st32(GR(E - 0xcu), p0 + pulled);
  if (z.a28w) hle_st32(GR(E + 4u), z.a28);
  if (z.x20w) hle_st32(GR(E - 4u), z.x20);
  st[0] = kf; st[1] = (uint32_t)(bb & ((1ull << kf) - 1u)); st[2] = p0 + pulled; st[3] = q0 + wrote;
  return rc;
}
/* inflate_fast as a whole: prologue, engine, transcribed loop, exits. */
static __attribute__((noinline)) void hle_inflate_fast_body(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {

const uint32_t E = HLE_REG(0x10);
uint32_t eax, ebx = HLE_REG(0xc), ecx, edx, ebp = HLE_REG(0x14), esi = HLE_REG(0x18), edi = HLE_REG(0x1c), rc;
/* prologue, in x86 order */
eax = hle_ld32(GR(E + 0x18u));
hle_st32(GR(E - 0x18u), ebx); hle_st32(GR(E - 0x1cu), ebp);
ebp = hle_ld32(GR(eax)); eax = hle_ld32(GR(eax + 4u));
hle_st32(GR(E - 0x20u), esi);
esi = hle_ld32(GR(E + 0x14u));
ecx = hle_ld32(GR(esi + 0x30u)); edx = hle_ld32(GR(esi + 0x20u));
hle_st32(GR(E - 0x24u), edi);
edi = hle_ld32(GR(esi + 0x34u));
hle_st32(GR(E - 0x14u), eax);
eax = hle_ld32(GR(esi + 0x1cu));
hle_st32(GR(E - 0xcu), ebp);
if (edi < ecx) { ecx = ecx - edi - 1u; hle_st32(GR(E - 0x10u), ecx); }
else { esi = hle_ld32(GR(esi + 0x2cu)) - edi; hle_st32(GR(E - 0x10u), esi); }
ecx = hle_ld32(GR(@MASK@u + hle_ld32(GR(E + 4u)) * 4u)); hle_st32(GR(E - 8u), ecx);
ecx = hle_ld32(GR(@MASK@u + hle_ld32(GR(E + 8u)) * 4u)); hle_st32(GR(E + 8u), ecx);
{
  uint32_t zst[4] = {eax, edx, ebp, edi};
  const int zrc = hle_zf_engine(guest_mem, E, zst);
  eax = zst[0]; edx = zst[1]; ebp = zst[2]; edi = zst[3];
  if (zrc == 0) goto DONE;
}
goto L50_X;
@EXACT@
LSPEC: /* exop & 0x40 in the literal/length table: end of block (0x20) or an invalid code */
if (ebx & 0x20u) { ebx = hle_ld32(GR(E - 0x14u)); rc = 1u; esi = hle_ld32(GR(E + 0x18u)); goto DONE2; }
ebx = hle_ld32(GR(E - 0x14u)); ecx = hle_ld32(GR(E + 0x18u));
hle_st32(GR(ecx + 0x18u), 0x54ee6cu);  /* "invalid literal/length code" */
goto BAD;
DSPEC:
ecx = hle_ld32(GR(E + 0x18u)); ebx = hle_ld32(GR(E - 0x14u));
hle_st32(GR(ecx + 0x18u), 0x54ee54u);  /* "invalid distance code" */
goto BAD;
DONE:
rc = 0u; esi = hle_ld32(GR(E + 0x18u)); ebx = hle_ld32(GR(E - 0x14u));
DONE2: /* give back the whole bytes still in the bit buffer, update s and z */
ecx = hle_ld32(GR(esi + 4u)) - ebx;
ebx = eax >> 3; if (ebx < ecx) ecx = ebx;
ebx = hle_ld32(GR(E + 0x14u));
hle_st32(GR(ebx + 0x20u), edx); edx = ecx * 8u; eax -= edx; hle_st32(GR(ebx + 0x1cu), eax);
eax = hle_ld32(GR(E - 0x14u)); edx = hle_ld32(GR(esi)); ebp -= ecx; ecx += eax; eax = hle_ld32(GR(esi + 8u));
hle_st32(GR(esi + 4u), ecx); ecx = ebp - edx; eax += ecx; hle_st32(GR(esi + 8u), eax); hle_st32(GR(esi), ebp);
hle_st32(GR(ebx + 0x34u), edi);
goto EPI;
BAD: /* ecx = z, ebx = n */
esi = hle_ld32(GR(ecx + 4u)) - ebx; hle_st32(GR(E + 4u), esi); ebx = hle_ld32(GR(E + 4u));
esi = eax >> 3; if (esi >= ebx) esi = ebx;
ebx = hle_ld32(GR(E + 0x14u));
hle_st32(GR(ebx + 0x20u), edx); edx = esi * 8u; eax -= edx; hle_st32(GR(ebx + 0x1cu), eax);
eax = hle_ld32(GR(E - 0x14u)); ebp -= esi; esi += eax; eax = hle_ld32(GR(ecx + 8u));
hle_st32(GR(ecx + 4u), esi); esi = hle_ld32(GR(ecx)); edx = ebp - esi; eax += edx;
hle_st32(GR(ecx), ebp); hle_st32(GR(ecx + 8u), eax); hle_st32(GR(ebx + 0x34u), edi);
rc = 0xfffffffdu;
EPI: /* pop edi, esi, ebp; eax = rc; pop ebx; add esp, 0x14 (its flags); ret */
HLE_SET(0x0, rc); HLE_SET(0x4, ecx); HLE_SET(0x8, edx);
HLE_SET(0x1c, hle_ld32(GR(E - 0x24u))); HLE_SET(0x18, hle_ld32(GR(E - 0x20u)));
HLE_SET(0x14, hle_ld32(GR(E - 0x1cu))); HLE_SET(0xc, hle_ld32(GR(E - 0x18u)));
hle_flags_add(guest_regs, E - 0x14u, 0x14u);
HLE_SET(0x10, E);
HLE_RET(0u);
}
"""
_INFLATE_FAST_SUPPORT = _INFLATE_FAST_SUPPORT.replace('@EXACT@', _inflate_fast_exact()).replace('@MASK@', f'0x{INFLATE_MASK:x}')

_ZLIB_STATES = (Path(__file__).resolve().parents[3] / '.local/builds/hle-zlib/inflate_states.bin').as_posix()
_ZLIB_STATES_SETUP = r"""
static unsigned char *zs_blob; static long zs_off[4096]; static int zs_n = -1;
if (zs_n < 0) {
  long len = 0; FILE *f = fopen("@PATH@", "rb");
  zs_n = 0;
  if (f) { fseek(f, 0, SEEK_END); len = ftell(f); fseek(f, 0, SEEK_SET); zs_blob = malloc(len > 8 ? len : 8);
           if (fread(zs_blob, 1, len, f) != (size_t)len) len = 0; fclose(f); }
  if (len > 8 && !memcmp(zs_blob, "ZST1", 4)) {
    uint32_t cnt; memcpy(&cnt, zs_blob + 4, 4); long o = 8;
    for (uint32_t i = 0; i < cnt && i < 4096u; i++) {
      uint32_t nr; zs_off[zs_n++] = o; memcpy(&nr, zs_blob + o + 24, 4); o += 28;
      for (uint32_t k = 0; k < nr; k++) { uint32_t ln; memcpy(&ln, zs_blob + o + 4, 4); o += 8 + ln; } }
  } else fprintf(stderr, "no inflate states: python tools/recomp/hle_zlib_states.py" "%c", 10);
}
if (zs_n && rng() % 8u) {
  const unsigned char *r = zs_blob + zs_off[rng() % (uint32_t)zs_n];
  uint32_t a[7]; memcpy(a, r, 28); r += 28;
  for (uint32_t k = 0; k < a[6]; k++) { uint32_t ad, ln; memcpy(&ad, r, 4); memcpy(&ln, r + 4, 4); r += 8;
    for (uint32_t i = 0; i < ln; i++) mem[0][(ad + i) & 0xffffu] = r[i];
    r += ln; }
  const uint32_t s = a[4], z = a[5], v = rng() % 20u;
  const uint32_t q = ld32(mem[0], s + 0x34u), rd = ld32(mem[0], s + 0x30u), en = ld32(mem[0], s + 0x2cu);
  const uint32_t m = q < rd ? rd - q - 1u : en - q;
#define ZS_ESP(x) do { esp = (x) & ~3u; st32(mem[0], esp, SENTINEL); SETR(0x10, esp); } while (0)
  if (v == 0) st32(mem[0], z + 4u, rng() % 24u);
  if (v == 1) st32(mem[0], s + 0x30u, q + 1u + rng() % 600u);
  if (v == 2) for (int k = 0; k < 4; k++) mem[0][(a[2] + rng() % 4096u) & 0xffffu] ^= (uint8_t)(1u << rng() % 8u);
  if (v == 3) for (int k = 0; k < 4; k++) mem[0][(ld32(mem[0], z) + rng() % 64u) & 0xffffu] ^= (uint8_t)(1u << rng() % 8u);
  if (v == 4) st32(mem[0], z + 4u, ld32(mem[0], z + 4u) + rng() % 64u);
  if (v == 5) ZS_ESP(q + 0x24u + rng() % (m + 0x40u));          /* the frame inside the window bytes written */
  if (v == 6 || v == 7) {   /* copy lengths 259.. in the literal/length root table */
    for (uint32_t i = 0; i < 512u; i++) {
      const uint32_t t = a[2] + 8u * i, op = mem[0][t & 0xffffu];
      if ((op & 0x10u) && !(op & 0x40u) && rng() % 2u) st32(mem[0], t + 4u, 259u + rng() % 300u);
    }
    if (v == 6) ZS_ESP(en + 0x24u + rng() % 24u);                 /* and the frame right after the window */
  }
  if (v == 8) ZS_ESP(ld32(mem[0], z) + 0x10u + rng() % 0x30u);   /* the frame over the input */
  if (v == 9) { const uint32_t w = s + 0x2cu - 1u - rng() % 300u;  /* s->window, s->end inside the bytes written */
    st32(mem[0], s + 0x34u, w); st32(mem[0], s + 0x30u, w + 300u + rng() % 300u); }
#undef ZS_ESP
  for (uint32_t k = 0; k < 6u; k++) st32(mem[0], esp + 4u + 4u * k, a[k]);
}
""".replace('@PATH@', _ZLIB_STATES)

INFLATE_FAST = HleFunction(0x49aaf0, "hle_inflate_fast_body(guest_regs, guest_mem);", 0,
    '0x49aaf0 zlib 1.1.4 inflate_fast',
    # fnlevel_diff: seven trials in eight start from a real inflate_fast entry
    # state (.local/builds/agent-zlib/hle_zlib_states.py: CoDSP's own inflate
    # under Unicorn on synthetic fixed/dynamic/stored/RLE streams), loaded at
    # the same guest addresses, with the six arguments on the trial's stack;
    # one in two of those is then bent: little input left, the read pointer
    # just ahead of the write pointer (m < 258), a few table or input bits
    # flipped, avail_in larger than the input bytes recorded, copy lengths
    # over 258, or the stack frame (ESP moved), the input or s->window/end
    # where the loop writes or reads.
    test_setup=_ZLIB_STATES_SETUP, support=_INFLATE_FAST_SUPPORT)
