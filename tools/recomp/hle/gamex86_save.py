"""HLE units of gamex86.dll, save-game file.

G_SaveGame writes every entity, client and level struct through
0x2002a510, which run-length encodes the struct bytes with 0x2002a440
before handing them to the save buffer. On the phone that encoder is the
hottest gamex86 function of the autosave hitch. The body is the x86 code
transcribed (contract in tools/recomp/hle/__init__.py).

Registered for the module 'gamex86' (extends gamex86.UNITS; imported by
tools/recomp/hle/__init__.py). Verified with tools/recomp/fnlevel_diff.py
--hle gamex86.
"""
import os

from . import HleFunction, HleUnit, gamex86

# 0x2002a440 rle(src, dst, n), cdecl, returns the output length in EAX.
# E = ESP at entry: push ecx (a local: the start of the current run),
# ebp, esi; n <= 0 (signed): EAX = EDX = 0, pops, flags of `test esi,esi`.
# Otherwise push ebx, edi and, from i = 0 while i < n: a run of up to 127
# bytes that are all zero or all nonzero starting at src[i]; dst[o] = count,
# then a zero run rewrites it as count | 0x80 (o += 1) and a nonzero run
# copies its bytes after it (rep movsd / rep movsb, o += 1 + count). Exit:
# EAX = o, ECX = [E-4] = src + the start of the last run (popped), EDX = n,
# EBX/EDI/ESI/EBP popped, flags of `cmp edx, esi` (equal).
# Fast path: DF = 0, 0 < n <= 2^24, src (n bytes), dst (2n: the largest
# output) and the frame [E-0x14, E+0x10) host-contiguous and pairwise
# disjoint, so the copies are memcpy and the runs can be found a word at a
# time. Otherwise the translation from the entry, nothing written.
RLE = HleFunction(0x2002a440, r"""
const uint32_t E = HLE_REG(0x10);
if (!HLE_SPAN(E - 0x14u, 0x24u)) { HLE_TRANSLATED(0x2002a440u); return; }
const uint32_t src = hle_ld32(GR(E + 4u)), dst = hle_ld32(GR(E + 8u)), n = hle_ld32(GR(E + 0xcu));
if ((int32_t)n <= 0) {
  hle_st32(GR(E - 4u), HLE_REG(0x4)); hle_st32(GR(E - 8u), HLE_REG(0x14)); hle_st32(GR(E - 0xcu), HLE_REG(0x18));
  HLE_SET(0x0, 0u); HLE_SET(0x8, 0u);
  guest_regs[0x200] = 0; guest_regs[0x202] = !(__builtin_popcount(n & 0xffu) & 1); guest_regs[0x206] = n == 0u;
  guest_regs[0x207] = n >> 31; guest_regs[0x20b] = 0;
  HLE_RET(0u); return;
}
if (guest_regs[0x20a] || n > 0x1000000u || !HLE_SPAN(src, n) || !HLE_SPAN(dst, 2u * n)
    || !hle_apart(GR(src), n, GR(dst), 2u * n) || !hle_apart(GR(src), n, GR(E - 0x14u), 0x24u)
    || !hle_apart(GR(dst), 2u * n, GR(E - 0x14u), 0x24u)) { HLE_TRANSLATED(0x2002a440u); return; }
HLE_FAST();
hle_st32(GR(E - 8u), HLE_REG(0x14)); hle_st32(GR(E - 0xcu), HLE_REG(0x18));
hle_st32(GR(E - 0x10u), HLE_REG(0xc)); hle_st32(GR(E - 0x14u), HLE_REG(0x1c));
const uint8_t *const S = GR(src);
uint8_t *const D = GR(dst);
uint32_t i = 0, o = 0, start = 0;
while (i < n) {
  const uint8_t *p = S + i;
  const uint32_t lim = n - i < 127u ? n - i : 127u;
  uint32_t c = 0;
  start = i;
  if (*p) {   /* nonzero run: up to the first zero byte */
    for (; c + 8u <= lim; c += 8u) {
      uint64_t v; memcpy(&v, p + c, 8);
      const uint64_t z = (v - 0x0101010101010101ull) & ~v & 0x8080808080808080ull;
      if (z) { c += (uint32_t)__builtin_ctzll(z) >> 3; goto run_done; }
    }
    while (c < lim && p[c]) c++;
  } else {    /* zero run: up to the first nonzero byte */
    for (; c + 8u <= lim; c += 8u) {
      uint64_t v; memcpy(&v, p + c, 8);
      if (v) { c += (uint32_t)__builtin_ctzll(v) >> 3; goto run_done; }
    }
    while (c < lim && !p[c]) c++;
  }
run_done:
  if (*p) { D[o] = (uint8_t)c; memcpy(D + o + 1u, p, c); o += 1u + c; }
  else { D[o] = (uint8_t)(c | 0x80u); o++; }
  i += c;
}
hle_st32(GR(E - 4u), src + start);
HLE_SET(0x0, o); HLE_SET(0x4, src + start); HLE_SET(0x8, n);
guest_regs[0x200] = 0; guest_regs[0x202] = 1; guest_regs[0x206] = 1; guest_regs[0x207] = 0; guest_regs[0x20b] = 0;
HLE_RET(0u);
""", 0, '0x2002a440 save-struct run-length encoder (src, dst, n)', callsite=False,
    # fnlevel_diff: a struct of 1..1500 bytes made of zero and nonzero runs
    # (lengths up to 300, so the 127 cap and the word scan both matter) in
    # 7 trials of 8, dst after it, inside it or over the frame now and then
    test_setup=r"""
if (rng() % 8u) {
  const uint32_t n = rng() % 16u ? 1u + rng() % 1500u : rng() % 4u, src = 0x1000u + rng() % 0x100u;
  uint32_t i = 0;
  while (i < n) {
    const int z = rng() % 2u; uint32_t len = rng() % 4u ? 1u + rng() % 20u : 1u + rng() % 300u;
    for (; len && i < n; len--, i++) mem[0][(src + i) & 0xffffu] = z ? 0u : (uint8_t)(1u + rng() % 255u);
  }
  uint32_t dst = 0x3000u + rng() % 0x100u;
  if (rng() % 16u == 0) dst = src + rng() % (n + 1u);
  if (rng() % 16u == 0) dst = esp - 0x14u - rng() % 64u;
  st32(mem[0], esp + 4u, src); st32(mem[0], esp + 8u, dst); st32(mem[0], esp + 0xcu, rng() % 32u ? n : rng());
  if (rng() % 16u == 0) regs[0][0x20a] = 1;
  else regs[0][0x20a] = 0;
}
""")

UNITS = [
    HleUnit(0x2002a440, (RLE,), 'save-struct run-length encoder'),
]

# Join the module's registry (hle.registry('gamex86') reads gamex86.UNITS).
# DEV GATE (removed once verified): off unless CODRECOMP_HLE_SAVE_DEV=1.
if os.environ.get('CODRECOMP_HLE_SAVE_DEV') == '1':
    gamex86.UNITS.extend(u for u in UNITS if u.lo not in {v.lo for v in gamex86.UNITS})
