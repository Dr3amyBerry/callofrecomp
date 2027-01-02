"""HLE of RB_SurfaceStaticModelCached: 0x4fabd0 in CoDSP.exe, 0x4ffda0 in CoDUOSP.exe.

A static model whose vertices are already in the cache only adds its indices to
the batch: index + first vertex, two 16-bit indices per 32-bit addition, in
groups of three additions. Both compilers produced the same operations with
other registers, and both restore EBX, ESI and EDI, so one body serves both.
"""
from . import HleFunction, HleUnit

BODY = r"""
if (hle_ld32(GR(hle_ld32(GR(@CVAR@u)) + 0x20u)) != 0u) HLE_FALLBACK();  /* r_logFile */
const uint32_t E = HLE_REG(0x10), arg = hle_ld32(GR(E + 4u));
const uint32_t hi = hle_ld32(GR(@MAX@u));
hle_st32(GR(E - 4u), HLE_REG(0xc)); hle_st32(GR(E - 8u), HLE_REG(0x18)); hle_st32(GR(E - 12u), HLE_REG(0x1c));
if (hi == 0u) {
  hle_st32(GR(@MIN@u), hle_ld32(GR(arg + 8u)));
  const uint32_t n = hle_ld16(GR(hle_ld32(GR(arg + 4u)) + 0x12u));
  hle_st32(GR(@MAX@u), n + hle_ld32(GR(arg + 8u)));
} else {
  const uint32_t first = hle_ld32(GR(arg + 8u));
  if ((int32_t)hle_ld32(GR(@MIN@u)) > (int32_t)first) hle_st32(GR(@MIN@u), first);
  const uint32_t n = hle_ld16(GR(hle_ld32(GR(arg + 4u)) + 0x12u)), last = n + hle_ld32(GR(arg + 8u));
  if ((int32_t)hi < (int32_t)last) hle_st32(GR(@MAX@u), last);
}
const uint32_t surf = hle_ld32(GR(arg + 4u)), count = hle_ld16(GR(surf + 0x10u));
const uint32_t base = hle_ld32(GR(arg + 8u)), total = hle_ld32(GR(@COUNT@u)), add = base << 16 | base;
uint32_t src = hle_ld32(GR(surf + 0x20u)), dst = total * 2u + @INDEXES@u, k = count / 6u;
hle_st32(GR(@COUNT@u), total + count);
const uint32_t bytes = k * 12u;
if (k != 0u && HLE_SPAN(src, bytes) && HLE_SPAN(dst, bytes) && hle_apart(GR(dst), bytes, GR(src), bytes)) {
  HLE_FAST();
  const uint8_t *restrict s = GR(src);
  uint8_t *restrict d = GR(dst);
  for (uint32_t i = 0; i < k * 3u; i++) hle_st32(d + 4u * i, hle_ld32(s + 4u * i) + add);
  src += bytes; dst += bytes;
} else {
  do {
    for (uint32_t i = 0; i < 3u; i++, src += 4u, dst += 4u) hle_st32(GR(dst), hle_ld32(GR(src)) + add);
  } while (--k != 0u);
}
HLE_SET(0x0, add); HLE_SET(0x4, dst); HLE_SET(0x8, src);
HLE_SET(0x1c, hle_ld32(GR(E - 12u))); HLE_SET(0x18, hle_ld32(GR(E - 8u))); HLE_SET(0xc, hle_ld32(GR(E - 4u)));
/* `add edx, 4` leaves CF, `dec` to 0 the rest */
guest_regs[0x200] = src < 4u; guest_regs[0x202] = 1; guest_regs[0x206] = 1; guest_regs[0x207] = 0; guest_regs[0x20b] = 0;
HLE_RET(0u);
"""

SETUP = r"""
const uint32_t A = 0x3000u + 4u * (rng() % 64u), M = 0x3200u + 4u * (rng() % 64u), C = 0x3400u;
st32(mem[0], esp + 4u, A);
st32(mem[0], @CVAR@u, C); st32(mem[0], C + 0x20u, rng() % 16u ? 0u : 1u);
st32(mem[0], A + 4u, M); st32(mem[0], A + 8u, rng() % 4u ? rng() % 0x4000u : rng());
st32(mem[0], M + 0x10u, (6u + rng() % 200u) | (rng() % 0x800u) << 16);
/* mostly apart from the batch; sometimes over it */
st32(mem[0], @COUNT@u, rng() % 0x100u);
st32(mem[0], M + 0x20u, rng() % 8u ? 0x4000u + rng() % 0x400u : @INDEXES@u + 2u * (rng() % 0x200u) - 0x100u);
st32(mem[0], @MAX@u, rng() % 3u ? rng() % 0x8000u : 0u); st32(mem[0], @MIN@u, rng() % 0x8000u);
"""


def function(entry, **addresses):
    def fill(text):
        for name, a in addresses.items():
            text = text.replace(f'@{name}@', f'0x{a:x}')
        return text
    return HleFunction(entry, fill(BODY), 0, f'0x{entry:x} RB_SurfaceStaticModelCached: indices of a cached model',
                       test_setup=fill(SETUP), callsite=False)


CODSP = function(0x4fabd0, CVAR=0x1534704, MIN=0x17f0c8c, MAX=0x17f0c90, COUNT=0x1830c94, INDEXES=0x17f0c94)
CODUOSP = function(0x4ffda0, CVAR=0x47be044, MIN=0x469984c, MAX=0x4699850, COUNT=0x46d9854, INDEXES=0x4699854)
# The second unit of each: its Ghidra body also holds this function (tail of RB_SurfaceStaticModel).
UNITS = [HleUnit(lo, (CODSP,), CODSP.doc) for lo in (0x4fabd0, 0x4fa790)]
UNITS_UO = [HleUnit(lo, (CODUOSP,), CODUOSP.doc) for lo in (0x4ffda0, 0x4ff970)]
