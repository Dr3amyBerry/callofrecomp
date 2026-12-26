"""Visibility walk of the renderer: boxes against the plane lists of the portals.

The BSP node walk (recursive), the surface test and the static model test:
0x4d8420, 0x4d8280 and 0x4d94c0 in CoDSP.exe 1.5; 0x4e3670, 0x4e34d0 and
0x4e4720 in CoDUOSP.exe 1.51. Same source and compiler family: only addresses
and, in the surface test, the order of the pushes differ. A plane is
{n0, n1, n2, dist, b0, b1, b2}: bj is the byte offset in the box (mins,
maxs) of the coordinate product j reads, so one product sum decides a side.
The x87 code adds the products in two orders (_SUM 0: ((0+1)+2), 1:
((2+1)+0)); every sum is binary64 as in pcode2c's model, products are exact.

Each body does the whole test phase and keeps the guest's stack slots, plane
list depths and register results; calls go through HLE_CALL (the unit when
unit calls are on, else back to the dispatcher with PC at the callee), and
the debug drawing calls always go through the dispatcher.
"""
import re

from . import HleFunction, HleUnit

SUPPORT = r"""
#ifndef HLE_CULL_RT
#define HLE_CULL_RT
/* Product sum of box corner and plane p, and its FCOMP against the distance. */
typedef struct { double s, d; uint32_t ip, b0, b1, b2; } hle_cull_cmp;
static inline __attribute__((always_inline)) hle_cull_cmp hle_cull_near(const uint8_t *restrict guest_mem,
    uint32_t box, uint32_t p, int order, uint32_t ip) {
  hle_cull_cmp r;
  r.b0 = hle_ld8(GR(p + 0x10u)); r.b1 = hle_ld8(GR(p + 0x11u)); r.b2 = hle_ld8(GR(p + 0x12u));
  const double a = HLE_F(box + r.b0) * HLE_F(p), b = HLE_F(box + r.b1) * HLE_F(p + 4u), c = HLE_F(box + r.b2) * HLE_F(p + 8u);
  r.s = order ? (c + b) + a : (a + b) + c;
  r.d = HLE_F(p + 0xcu);
  r.ip = ip;
  return r;
}
/* The opposite corner: mins/maxs swapped (offsets counted from the end). */
static inline __attribute__((always_inline)) hle_cull_cmp hle_cull_far(const uint8_t *restrict guest_mem,
    uint32_t box, uint32_t p, int order, uint32_t ip) {
  hle_cull_cmp r;
  r.b0 = hle_ld8(GR(p + 0x10u)); r.b1 = hle_ld8(GR(p + 0x11u)); r.b2 = hle_ld8(GR(p + 0x12u));
  const double a = HLE_F(box - r.b0 + 0xcu) * HLE_F(p), b = HLE_F(box - r.b1 + 0x14u) * HLE_F(p + 4u),
               c = HLE_F(box - r.b2 + 0x1cu) * HLE_F(p + 8u);
  r.s = order ? (c + b) + a : (a + b) + c;
  r.d = HLE_F(p + 0xcu);
  r.ip = ip;
  return r;
}
/* x87 condition codes, status word and last-instruction pointer of the FCOMP. */
static inline uint32_t hle_cull_sw(uint8_t *restrict guest_regs, const hle_cull_cmp *c) {
  const uint32_t un = c->s != c->s || c->d != c->d, lt = un | (c->s < c->d), eq = un | (c->s == c->d);
  const uint32_t sw = lt << 8 | un << 10 | eq << 14;
  const uint16_t w = (uint16_t)sw;
  guest_regs[0x1090] = (uint8_t)lt; guest_regs[0x1091] = 0; guest_regs[0x1092] = (uint8_t)un; guest_regs[0x1093] = (uint8_t)eq;
  memcpy(guest_regs + 0x10a2, &w, 2);
  HLE_FPU_IP(c->ip);
  return sw;
}
/* TEST a, b: v = a & b as a sign-extended result; CMP a, b. */
static inline void hle_cull_ftest(uint8_t *r, uint32_t v) {
  r[0x200] = 0; r[0x202] = !(__builtin_popcount(v & 0xffu) & 1); r[0x206] = v == 0u; r[0x207] = v >> 31; r[0x20b] = 0; }
static inline void hle_cull_fcmp(uint8_t *r, uint32_t a, uint32_t b) {
  const uint32_t s = a - b;
  r[0x200] = a < b; r[0x202] = !(__builtin_popcount(s & 0xffu) & 1); r[0x206] = s == 0u;
  r[0x207] = s >> 31; r[0x20b] = ((a ^ b) & (a ^ s)) >> 31; }
#endif
"""

# Globals of CoDUOSP.exe: depth from which the frustum planes no longer need
# a test, the two single planes, the list of plane lists.
_UO = {'DEPTH': '0x26e1938u', 'P1': '0x26e1894u', 'P2': '0x26e1898u', 'NL': '0x26e1928u', 'LISTS': '0x26e192cu',
       'SEEN': '0x47a9088u', 'DBG': '0x47bde28u', 'DBG2': '0x47be120u'}


def _sub(text, names):
    for k, v in names.items():
        text = text.replace(f'@{k}@', v)
    if '@' in text:
        raise ValueError('unnamed address in a culling body: ' + text[text.index('@'):][:20])
    return text


# Shared by the three tests: the frustum planes (from depth on), the two single
# planes and the plane lists, against the box at `box`. The @..@ names are the
# register the compiler used for each value; `c` is the last FCOMP.
NODE_BODY = r"""
uint32_t S = HLE_REG(0x10);
hle_cull_cmp c;
hle_st32(GR(S - 4u), HLE_REG(0x4));
uint32_t eax = hle_ld32(GR(@DEPTH@));
hle_st32(GR(S - 8u), HLE_REG(0x14));
uint32_t depth = hle_ld32(GR(S + 0x14u));
hle_st32(GR(S - 0xcu), HLE_REG(0x18));
uint32_t cnt = hle_ld32(GR(S + 0xcu));
hle_st32(GR(S - 0x10u), HLE_REG(0x1c));
uint32_t node = hle_ld32(GR(S + 4u));
uint32_t ecx, edx = HLE_REG(0x8), ebx, esi, p;
if ((int32_t)depth < (int32_t)eax) {
  edx = 0u;
  hle_st32(GR(@DEPTH@), 0x7fffffffu);
  if ((int32_t)cnt > 0) {
    p = hle_ld32(GR(S + 8u));
    do {
      c = hle_cull_near(guest_mem, node, p, 0, 0x4e36c1u);
      if (c.s < c.d) { eax = hle_cull_sw(guest_regs, &c); goto out; }
      edx++; p += 0x14u;
    } while ((int32_t)edx < (int32_t)cnt);
  }
}
p = hle_ld32(GR(@P1@));
c = hle_cull_near(guest_mem, node, p, 1, 0x4e36fdu);
ecx = c.b0; edx = c.b1;
if (c.s < c.d) { eax = (p & 0xffff0000u) | hle_cull_sw(guest_regs, &c); goto out; }
p = hle_ld32(GR(@P2@));
if (p != 0u) {
  c = hle_cull_near(guest_mem, node, p, 1, 0x4e3735u);
  ecx = c.b1; edx = c.b0;
  if (c.s < c.d) { eax = (p & 0xffff0000u) | hle_cull_sw(guest_regs, &c); goto out; }
}
eax = hle_ld32(GR(@NL@));
hle_st32(GR(S - 0x14u), HLE_REG(0xc));
ebx = 0u;
if ((int32_t)eax > 0) {
  do {
    eax = hle_ld32(GR(hle_ld32(GR(@LISTS@)) + ebx * 4u));
    if ((int32_t)depth < (int32_t)hle_ld32(GR(eax + 0x18u))) {
      hle_st32(GR(eax + 0x18u), 0x7fffffffu);
      edx = hle_ld32(GR(hle_ld32(GR(@LISTS@)) + ebx * 4u));
      uint32_t i = 0u;
      ecx = 0u;
      for (;;) {
        const uint32_t n = hle_ld32(GR(edx + 0x1cu));
        if ((int32_t)i >= (int32_t)n) {
          const uint32_t sw = hle_cull_sw(guest_regs, &c);
          if (i != 0u) eax = (eax & 0xffff0000u) | sw;
          hle_cull_fcmp(guest_regs, i, n);
          goto out_ebx;
        }
        eax = hle_ld32(GR(edx + 0x20u)) + ecx;
        c = hle_cull_near(guest_mem, node, eax, 1, 0x4e37a1u);
        if (!(c.s < c.d)) break;
        i++; ecx += 0x14u;
      }
    }
    eax = hle_ld32(GR(@NL@));
    ebx++;
  } while ((int32_t)ebx < (int32_t)eax);
}
hle_cull_sw(guest_regs, &c);
c.ip = 0u;
eax = hle_ld32(GR(S + 0x10u));
if (eax != 0u) {
  hle_cull_ftest(guest_regs, eax);
  HLE_SET(0x0, eax); HLE_SET(0x4, ecx); HLE_SET(0x8, edx); HLE_SET(0xc, node + 0xcu);
  HLE_SET(0x14, depth); HLE_SET(0x18, cnt); HLE_SET(0x1c, node);
  hle_st32(GR(S - 0x18u), 0x4e37d3u);
  HLE_SET(0x10, S - 0x18u);
  HLE_CALL(0x4e17b0, 0x4e37d3)
  S = HLE_REG(0x10) + 0x14u;
  hle_st32(GR(S + 0x10u), HLE_REG(0x0));
  edx = HLE_REG(0x8); ebx = HLE_REG(0xc); depth = HLE_REG(0x14); cnt = HLE_REG(0x18); node = HLE_REG(0x1c);
}
/* wholly inside every plane? */
esi = cnt;
if ((int32_t)depth < (int32_t)hle_ld32(GR(@DEPTH@))) {
  edx = 0u;
  if ((int32_t)cnt > 0) {
    p = hle_ld32(GR(S + 8u));
    do {
      c = hle_cull_far(guest_mem, node, p, 0, 0x4e381du);
      ebx = node - c.b2;
      if (!(c.s > c.d)) goto straddle;
      edx++; p += 0x14u;
    } while ((int32_t)edx < (int32_t)cnt);
  }
  hle_st32(GR(@DEPTH@), depth + 1u);
}
ecx = hle_ld32(GR(@NL@));
eax = 0u;
hle_st32(GR(S - 4u), 0u);
if ((int32_t)ecx > 0) {
  do {
    edx = hle_ld32(GR(@LISTS@));
    ecx = hle_ld32(GR(edx + eax * 4u));
    if ((int32_t)depth < (int32_t)hle_ld32(GR(ecx + 0x18u))) {
      esi = 0u; edx = 0u;
      for (;;) {
        if ((int32_t)esi >= (int32_t)hle_ld32(GR(ecx + 0x1cu))) goto straddle;
        c = hle_cull_far(guest_mem, node, hle_ld32(GR(ecx + 0x20u)) + edx, 1, 0x4e38a2u);
        ebx = c.b0;
        depth = hle_ld32(GR(S + 0x14u));
        if (c.s > c.d) break;
        esi++; edx += 0x14u;
      }
      hle_st32(GR(ecx + 0x18u), depth + 1u);
      eax = hle_ld32(GR(S - 4u));
    }
    ecx = hle_ld32(GR(@NL@));
    eax++;
    hle_st32(GR(S - 4u), eax);
  } while ((int32_t)eax < (int32_t)ecx);
}
if (c.ip) hle_cull_sw(guest_regs, &c);
eax = hle_ld32(GR(@DBG@));
ecx = hle_ld32(GR(eax + 0x20u));
hle_cull_ftest(guest_regs, ecx);
HLE_SET(0xc, ebx); HLE_SET(0x14, depth); HLE_SET(0x18, esi); HLE_SET(0x1c, node);
if (ecx != 0u) {
  HLE_SET(0x0, 0x542590u); HLE_SET(0x4, node); HLE_SET(0x8, node + 0xcu);
  hle_st32(GR(S - 0x18u), 0x4e38e6u); HLE_SET(0x10, S - 0x18u);
  HLE_LEAVE(0x4b2370)
}
HLE_SET(0x0, eax); HLE_SET(0x4, 0u); HLE_SET(0x8, edx); HLE_SET(0x10, S - 0x14u);
HLE_TRANSLATED(0x4e38e6u);
return;
straddle:
if (c.ip) hle_cull_sw(guest_regs, &c);
eax = hle_ld32(GR(node + 0x24u));
if (eax != 0u) {
  if ((int32_t)eax < 0) { hle_cull_ftest(guest_regs, eax); goto out_ebx; }
  depth++; ebx = 0u; esi = 0u;
  do {
    ecx = hle_ld32(GR(S + 0x10u)); edx = hle_ld32(GR(S + 0xcu)); eax = hle_ld32(GR(S + 8u));
    hle_st32(GR(S - 0x18u), depth); hle_st32(GR(S - 0x1cu), ecx);
    ecx = hle_ld32(GR(node + 0x20u));
    hle_st32(GR(S - 0x20u), edx); hle_st32(GR(S - 0x24u), eax);
    hle_flags_add(guest_regs, ecx, esi);
    ecx += esi;
    hle_st32(GR(S - 0x28u), ecx); hle_st32(GR(S - 0x2cu), 0x4e394bu);
    HLE_SET(0x0, eax); HLE_SET(0x4, ecx); HLE_SET(0x8, edx); HLE_SET(0xc, ebx);
    HLE_SET(0x10, S - 0x2cu); HLE_SET(0x14, depth); HLE_SET(0x18, esi); HLE_SET(0x1c, node);
    HLE_CALL(0x4e3670, 0x4e394b)
    S = HLE_REG(0x10) + 0x28u;
    depth = HLE_REG(0x14); node = HLE_REG(0x1c); ebx = HLE_REG(0xc) + 1u; esi = HLE_REG(0x18) + 0x28u;
    eax = hle_ld32(GR(node + 0x24u));
  } while ((int32_t)ebx < (int32_t)eax);
  edx = HLE_REG(0x8);
  hle_cull_fcmp(guest_regs, ebx, eax);
  goto out_ebx;
}
edx = hle_ld32(GR(@DBG@));
eax = hle_ld32(GR(edx + 0x20u));
if (eax != 0u) {
  hle_cull_ftest(guest_regs, eax);
  HLE_SET(0x0, 0x542650u); HLE_SET(0x4, node); HLE_SET(0x8, node + 0xcu); HLE_SET(0xc, ebx);
  HLE_SET(0x14, depth); HLE_SET(0x18, esi); HLE_SET(0x1c, node);
  hle_st32(GR(S - 0x18u), 0x4e397bu); HLE_SET(0x10, S - 0x18u);
  HLE_LEAVE(0x4b2370)
}
eax = hle_ld32(GR(node + 0x1cu));
if ((int32_t)eax <= 0) { hle_cull_ftest(guest_regs, eax); goto out_ebx; }
depth++; ebx = 0u; esi = 0u;
do {
  eax = hle_ld32(GR(S + 8u)); ecx = hle_ld32(GR(S + 0x10u)); edx = hle_ld32(GR(node + 0x18u));
  hle_st32(GR(S - 0x18u), depth); hle_st32(GR(S - 0x1cu), eax);
  eax = hle_ld32(GR(S + 0xcu));
  hle_st32(GR(S - 0x20u), ecx);
  hle_flags_add(guest_regs, edx, esi);
  edx += esi;
  hle_st32(GR(S - 0x24u), edx); hle_st32(GR(S - 0x28u), 0x4e39aau);
  HLE_SET(0x0, eax); HLE_SET(0x4, ecx); HLE_SET(0x8, edx); HLE_SET(0xc, ebx);
  HLE_SET(0x10, S - 0x28u); HLE_SET(0x14, depth); HLE_SET(0x18, esi); HLE_SET(0x1c, node);
  HLE_CALL(0x4e34d0, 0x4e39aa)
  S = HLE_REG(0x10) + 0x24u;
  depth = HLE_REG(0x14); node = HLE_REG(0x1c); ebx = HLE_REG(0xc) + 1u; esi = HLE_REG(0x18) + 0xcu;
  eax = hle_ld32(GR(node + 0x1cu));
} while ((int32_t)ebx < (int32_t)eax);
edx = HLE_REG(0x8);
hle_cull_fcmp(guest_regs, ebx, eax);
out_ebx:
HLE_SET(0xc, hle_ld32(GR(S - 0x14u)));
goto pops;
out:
hle_cull_ftest(guest_regs, 1u);
pops:
HLE_SET(0x0, eax); HLE_SET(0x8, edx);
HLE_SET(0x1c, hle_ld32(GR(S - 0x10u))); HLE_SET(0x18, hle_ld32(GR(S - 0xcu)));
HLE_SET(0x14, hle_ld32(GR(S - 8u))); HLE_SET(0x4, hle_ld32(GR(S - 4u)));
HLE_SET(0x10, S);
HLE_RET(0u);
"""

# The leaf tests share everything but the frame. After the tests the surface
# (or model) is added by the translated code from the return site of the debug
# call on (@NEXT@).
LEAF_TESTS = r"""
if (@SKIP@) {
  esi = 0u;
  hle_st32(GR(@DEPTH@), 0x7fffffffu);
  if ((int32_t)edi > 0) {
    edx = @PLANES@ + 8u;
    do {
      c = hle_cull_near(guest_mem, box, edx - 8u, 0, @IP0@);
      if (c.s < c.d) { eax = hle_cull_sw(guest_regs, &c); goto out; }
      esi++; edx += 0x14u;
    } while ((int32_t)esi < (int32_t)edi);
  }
}
eax = hle_ld32(GR(@P1@));
c = hle_cull_near(guest_mem, box, eax, 1, @IP1@);
edx = c.b0;
if (c.s < c.d) { eax = (eax & 0xffff0000u) | hle_cull_sw(guest_regs, &c); goto out; }
eax = hle_ld32(GR(@P2@));
if (eax != 0u) {
  c = hle_cull_near(guest_mem, box, eax, 1, @IP2@);
  edx = c.b0;
  if (c.s < c.d) { eax = (eax & 0xffff0000u) | hle_cull_sw(guest_regs, &c); goto out; }
}
eax = hle_ld32(GR(@NL@));
@PUSH_EBX@
ebx = 0u;
if ((int32_t)eax > 0) {
  do {
    eax = hle_ld32(GR(hle_ld32(GR(@LISTS@)) + ebx * 4u));
    if (@VISIT@) {
      hle_st32(GR(eax + 0x18u), 0x7fffffffu);
      @RELOAD@
      edi = 0u; edx = 0u;
      for (;;) {
        const uint32_t n = hle_ld32(GR(esi + 0x1cu));
        if ((int32_t)edi >= (int32_t)n) {
          const uint32_t sw = hle_cull_sw(guest_regs, &c);
          if (edi != 0u) eax = (eax & 0xffff0000u) | sw;
          hle_cull_fcmp(guest_regs, edi, n);
          HLE_SET(0xc, hle_ld32(GR(S - @EBX@)));
          goto pops;
        }
        eax = hle_ld32(GR(esi + 0x20u)) + edx;
        c = hle_cull_near(guest_mem, box, eax, 1, @IP3@);
        if (!(c.s < c.d)) break;
        edi++; edx += 0x14u;
      }
    }
    eax = hle_ld32(GR(@NL@));
    ebx++;
  } while ((int32_t)ebx < (int32_t)eax);
}
hle_cull_sw(guest_regs, &c);
"""

SURFACE_BODY = r"""
const uint32_t S = HLE_REG(0x10);
uint32_t edi = HLE_REG(0x0), eax, ebx, esi = HLE_REG(0x18);
hle_cull_cmp c;
hle_st32(GR(S - 4u), HLE_REG(0x4));
uint32_t edx = hle_ld32(GR(@SEEN@));
hle_st32(GR(S - 8u), HLE_REG(0x1c));
eax = hle_ld32(GR(S + 4u));
if (hle_ld32(GR(eax)) == edx) {
  hle_cull_ftest(guest_regs, 0u);
  HLE_SET(0x0, eax); HLE_SET(0x8, edx);
  HLE_SET(0x1c, hle_ld32(GR(S - 8u))); HLE_SET(0x4, hle_ld32(GR(S - 4u)));
  HLE_SET(0x10, S);
  HLE_RET(0u);
  return;
}
edx = hle_ld32(GR(S + 0x10u));
@PUSH_FIRST@
hle_st32(GR(S - @EBP@), HLE_REG(0x14));
const uint32_t bounds = hle_ld32(GR(eax + 8u)), box = bounds + 0xcu;
const uint32_t seen = hle_ld32(GR(@DEPTH@));
hle_st32(GR(S - @ESI@), esi);
hle_st32(GR(S - 4u), bounds);
""" + LEAF_TESTS + r"""
edx = hle_ld32(GR(@DBG@));
{
  const uint32_t ebp = (int32_t)ebx > 0 ? hle_ld32(GR(S - 4u)) : bounds, dbg = hle_ld8(GR(edx + 0x20u)) & 2u;
  hle_cull_ftest(guest_regs, dbg);
  HLE_SET(0x4, box); HLE_SET(0xc, ebx); HLE_SET(0x14, ebp); HLE_SET(0x18, esi); HLE_SET(0x1c, edi);
  if (dbg) {
    HLE_SET(0x0, 0x542560u); HLE_SET(0x8, ebp + 0x18u);
    hle_st32(GR(S - 0x18u), 0x4e3657u); HLE_SET(0x10, S - 0x18u);
    HLE_LEAVE(0x4b2370)
  }
}
HLE_SET(0x0, eax); HLE_SET(0x8, edx); HLE_SET(0x10, S - 0x14u);
HLE_TRANSLATED(0x4e3657u);
return;
out:
hle_cull_ftest(guest_regs, 1u);
pops:
HLE_SET(0x0, eax); HLE_SET(0x8, edx);
HLE_SET(0x18, hle_ld32(GR(S - @ESI@))); HLE_SET(0x14, hle_ld32(GR(S - @EBP@)));
@POP_EBX@
HLE_SET(0x1c, hle_ld32(GR(S - 8u))); HLE_SET(0x4, hle_ld32(GR(S - 4u)));
HLE_SET(0x10, S);
HLE_RET(0u);
"""

MODEL_BODY = r"""
const uint32_t S = HLE_REG(0x10);
uint32_t edi = HLE_REG(0x0), eax, ebx, esi = HLE_REG(0x18), edx = HLE_REG(0x8);
hle_cull_cmp c;
hle_st32(GR(S - 4u), HLE_REG(0x14));
const uint32_t obj = hle_ld32(GR(S + 4u)), box = obj + 0x9cu;
hle_st32(GR(S - 8u), esi);
hle_st32(GR(S - 0xcu), HLE_REG(0x1c));
""" + LEAF_TESTS + r"""
eax = hle_ld32(GR(@DBG2@));
edx = hle_ld32(GR(eax + 0x20u));
hle_cull_ftest(guest_regs, edx);
{
  const uint32_t ebp = (int32_t)ebx > 0 ? hle_ld32(GR(S + 4u)) : obj;
  HLE_SET(0x4, box); HLE_SET(0xc, ebx); HLE_SET(0x14, ebp); HLE_SET(0x18, esi); HLE_SET(0x1c, edi);
  if (edx != 0u) {
    HLE_SET(0x0, 0x542620u); HLE_SET(0x8, ebp + 0xa8u);
    hle_st32(GR(S - 0x14u), 0x4e4889u); HLE_SET(0x10, S - 0x14u);
    HLE_LEAVE(0x4b2370)
  }
}
HLE_SET(0x0, eax); HLE_SET(0x8, edx); HLE_SET(0x10, S - 0x10u);
HLE_TRANSLATED(0x4e4889u);
return;
out:
hle_cull_ftest(guest_regs, 1u);
pops:
HLE_SET(0x0, eax); HLE_SET(0x4, box); HLE_SET(0x8, edx);
HLE_SET(0x1c, hle_ld32(GR(S - 0xcu))); HLE_SET(0x18, hle_ld32(GR(S - 8u)));
HLE_SET(0x14, hle_ld32(GR(S - 4u)));
HLE_SET(0x10, S);
HLE_RET(0u);
"""

# fnlevel_diff: a box, 1..4 frustum planes, the single planes and 0..2 lists of
# 0..3 planes with small coordinates (so every outcome is common), valid byte
# offsets, small depths; one structure word in 64 stays random.
_SETUP = r"""
if (rng() % 8u) {
#define CU(a, v) do { if (rng() % 64u) st32(mem[0], (a), (v)); } while (0)
/* mode 1: small integers (sums equal to the distance); 2: cancelling powers of two (the order of the
   sums decides); one value in 64 is a NaN */
#define CUF(a, scale) do { float f_ = mode == 1u ? (float)((int)(rng() % 5u) - 2) \
      : mode == 2u && rng() % 2u ? ldexpf(rng() % 2u ? 1.0f : -1.0f, 56) : (float)((int)(rng() % 33u) - (scale)) / 8.0f; \
    uint32_t b_; memcpy(&b_, &f_, 4); if (rng() % 64u == 0) b_ = 0x7fc00000u; CU(a, b_); } while (0)
  static const uint32_t off[6] = {0x0u, 0x4u, 0x8u, 0xcu, 0x10u, 0x14u};
  const uint32_t np = rng() % 5u, nl = rng() % 3u, mode = rng() % 4u;
  const int bias = rng() % 2u ? 16 : 4 + (int)(rng() % 24u);
  for (unsigned k = 0; k < 16u; k++) {        /* planes: 0..3 frustum, 4 and 5 single, 6.. lists */
    const uint32_t q = 0x3000u + 0x14u * k;
    for (unsigned j = 0; j < 3; j++) { if (mode == 2u) CU(q + 4u * j, rng() % 2u ? 0x3f800000u : 0xbf800000u); else CUF(q + 4u * j, 16); }
    CUF(q + 0xcu, 32 - (rng() % 4u ? 0 : 16));
    CU(q + 0x10u, (off[3u * (rng() % 2u)]) | (off[3u * (rng() % 2u) + 1u]) << 8 | (off[3u * (rng() % 2u) + 2u]) << 16);
  }
  CU(@DEPTH@, rng() % 2u ? 0x7fffffffu : rng() % 6u);
  CU(@P1@, 0x3050u); CU(@P2@, rng() % 2u ? 0x3064u : 0u);
  CU(@NL@, nl); CU(@LISTS@, 0x3200u);
  for (unsigned k = 0; k < 2u; k++) {
    CU(0x3200u + 4u * k, 0x3240u + 0x30u * k);
    CU(0x3240u + 0x30u * k + 0x18u, rng() % 2u ? 0x7fffffffu : rng() % 6u);
    CU(0x3240u + 0x30u * k + 0x1cu, rng() % 4u); CU(0x3240u + 0x30u * k + 0x20u, 0x3078u + 0x3cu * k);
  }
  for (unsigned k = 0; k < 4u; k++) CU(0xe000u + 4u * k, rng());
  if (rng() % 4u) { CU(@DBG@, 0x3300u); CU(@DBG2@, 0x3300u); CU(0x3320u, rng() % 4u ? 0u : rng() % 4u); }
@OBJECT@
#undef CU
#undef CUF
}
"""


def _setup(names, obj):
    return _sub(_SETUP, {**names, 'OBJECT': obj})


_SP = {'DEPTH': '0x11bec20u', 'P1': '0x11beb7cu', 'P2': '0x11beb80u', 'NL': '0x11bec10u', 'LISTS': '0x11bec14u',
       'SEEN': '0x1535a28u', 'DBG': '0x15344dcu', 'DBG2': '0x15347e0u'}
# Code addresses of the bodies: United Offensive -> CoD 1.5 (FCOMPs, callees, return sites, debug colours).
_SP_CODE = {
    # node
    0x4e36c1: 0x4d8471, 0x4e36fd: 0x4d84ad, 0x4e3735: 0x4d84e5, 0x4e37a1: 0x4d8551, 0x4e17b0: 0x4d68e0,
    0x4e37d3: 0x4d8583, 0x4e381d: 0x4d85cd, 0x4e38a2: 0x4d8652, 0x542590: 0x537850, 0x4e38e6: 0x4d8696,
    0x4e3670: 0x4d8420, 0x4e394b: 0x4d86fb, 0x542650: 0x537910, 0x4e397b: 0x4d872b, 0x4e34d0: 0x4d8280,
    0x4e39aa: 0x4d875a, 0x4b2370: 0x4ad7e0,
    # surface
    0x4e3541: 0x4d82f1, 0x4e357d: 0x4d832d, 0x4e35b5: 0x4d8365, 0x4e3620: 0x4d83d0, 0x542560: 0x537820,
    0x4e3657: 0x4d8407,
    # model
    0x4e4720: 0x4d94c0, 0x4e4771: 0x4d9511, 0x4e47ad: 0x4d954d, 0x4e47e5: 0x4d9585, 0x4e484f: 0x4d95ef, 0x542620: 0x5378e0,
    0x4e4889: 0x4d9629}

_NODE_OBJECT = r"""
  for (unsigned n = 0; n < 4u; n++) {      /* a node and up to 3 children (box at +0), 0..2 surfaces each */
    const uint32_t q = 0x3400u + 0x28u * n;
    for (unsigned j = 0; j < 6u; j++) CUF(q + 4u * j, bias);
    CU(q + 0x18u, 0x3600u); CU(q + 0x1cu, rng() % 3u); CU(q + 0x20u, 0x3428u); CU(q + 0x24u, n || rng() % 2u ? 0u : rng() % 4u);
  }
  CU(esp + 4u, 0x3400u); CU(esp + 8u, 0x3000u); CU(esp + 0xcu, np); CU(esp + 0x10u, rng() % 4u); CU(esp + 0x14u, rng() % 4u);"""
_SURFACE_OBJECT = r"""
  for (unsigned j = 0; j < 6u; j++) CUF(0x350cu + 4u * j, bias);
  CU(0x3480u, rng() % 8u ? 0x1234u : 0x77u); CU(0x3488u, 0x3500u); CU(@SEEN@, 0x77u);
  SETR(0x0, np);
  CU(esp + 4u, 0x3480u); CU(esp + 8u, rng() % 4u); CU(esp + 0xcu, 0x3000u); CU(esp + 0x10u, rng() % 4u);"""
_MODEL_OBJECT = r"""
  for (unsigned j = 0; j < 6u; j++) CUF(0x359cu + 4u * j, bias);
  SETR(0x0, np); SETR(0x8, 0x3000u);
  CU(esp + 4u, 0x3500u);"""


def _units(names, code, frame):
    """The three units of one game. names: globals; code: {UO address: this game's}; frame: slots of
    EBX, EBP and ESI below the surface test's ESP."""
    def body(text, **more):
        text = _sub(text, {**more, **names})
        if not code:
            return text
        # every six-digit constant is a code address: a missing one is a KeyError here
        return re.sub(r'\b0x[0-9a-f]{6}(?=u?\b)', lambda m: f'0x{code[int(m[0], 16)]:x}', text)

    def function(entry, text, obj, doc, **more):
        entry = code[entry] if code else entry
        return HleUnit(entry, (HleFunction(entry, body(text, **more), 3, f'0x{entry:x} {doc}', support=SUPPORT,
                                           callsite=False, test_setup=_setup(names, obj.replace('@SEEN@', names['SEEN']))),),
                       'visibility: ' + doc)

    ebx, ebp, esi = frame
    first = ebx < ebp       # CoD 1.5 pushes EBX before the tests, United Offensive after the single planes
    push = f'hle_st32(GR(S - {ebx}), HLE_REG(0xc));'
    return [
        function(0x4e3670, NODE_BODY, _NODE_OBJECT, 'BSP node against the plane lists'),
        function(0x4e34d0, SURFACE_BODY, _SURFACE_OBJECT, 'surface against the plane lists',
                 SKIP='(int32_t)edx < (int32_t)seen', PLANES='hle_ld32(GR(S + 0xcu))',
                 PUSH_FIRST=push if first else '', PUSH_EBX='' if first else push,
                 POP_EBX=f'HLE_SET(0xc, hle_ld32(GR(S - {ebx})));' if first else '', EBX=ebx, EBP=ebp, ESI=esi,
                 VISIT='(int32_t)(edx = hle_ld32(GR(S + 0x10u))) < (int32_t)hle_ld32(GR(eax + 0x18u))',
                 RELOAD=f'eax = hle_ld32(GR({names["LISTS"]})); esi = hle_ld32(GR(eax + ebx * 4u));',
                 IP0='0x4e3541u', IP1='0x4e357du', IP2='0x4e35b5u', IP3='0x4e3620u'),
        function(0x4e4720, MODEL_BODY, _MODEL_OBJECT, 'static model against the plane lists',
                 SKIP=f'(int32_t)(eax = hle_ld32(GR({names["DEPTH"]}))) > 0', PLANES='edx',
                 PUSH_EBX='hle_st32(GR(S - 0x10u), HLE_REG(0xc));', EBX='0x10u',
                 VISIT='(int32_t)(edx = hle_ld32(GR(eax + 0x18u))) > 0',
                 RELOAD=f'edx = hle_ld32(GR({names["LISTS"]})); esi = hle_ld32(GR(edx + ebx * 4u));',
                 IP0='0x4e4771u', IP1='0x4e47adu', IP2='0x4e47e5u', IP3='0x4e484fu'),
    ]


UNITS_UO = _units(_UO, {}, ('0x14u', '0x0cu', '0x10u'))
UNITS_SP = _units(_SP, _SP_CODE, ('0x0cu', '0x10u', '0x14u'))
