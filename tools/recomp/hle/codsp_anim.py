"""HLE units of CoDSP.exe, second file: small leaf helpers of the skeleton code.

They are called many times per frame, mostly from other fnlevel units, so
the gain is the call-site copy (fnlevel.py --unit-calls inlines the body
where a unit CALLs the entry) more than the body itself: the call, the
callee's entry dispatch and the flush/reload of the caller's registers go
away. Each body is the x87 code operation by operation (contract in
tools/recomp/hle/__init__.py): every guest memory access in program order
(the outputs may alias the inputs and the stack locals), the x87 values in
doubles with pcode2c's operand order, the final registers, flags, FPU
status bytes and FPU instruction pointer the translation leaves.

Registered for the module 'codsp' (this file extends codsp.UNITS; imported
by tools/recomp/hle/__init__.py). Verified against the pcode2c translation with fnlevel_diff --hle codsp
(each entry and its callers 4826e0/4791c0/4766e0 with the call-site copy):
bit-exact at -O0 and at -O2 -ffp-model=strict -mavx2. Plain SSE -O2 may pick
the other NaN when both operands of a product or sum are NaNs (two-address
commutation by the x86 backend), as it does for the translation itself.
"""
from . import HleFunction, HleUnit, codsp

# 0x52e218 __ftol (MSVC CRT): ST0 -> EDX:EAX, truncated toward zero, ST0
# popped. E = ESP at entry, A = (E - 0x24) & ~0xf after `push ebp; mov
# ebp,esp; sub esp,0x20; and esp,-16`. The x86 stores float(x) at [A+0x18],
# FISTP the rounded value (round to nearest: pcode2c nearbyint + ftrunc) at
# [A+0x10], FILDs it back as y and reads EDX = [A+0x18] (the float bits, for
# the sign), EAX = [A+0x10]. If EAX = 0 and the high word has no bits but
# the sign, it returns that (two FSTPs to [A+0x18], float(y) then float(x)).
# Otherwise d = x - y goes to [A] as a float and the integer is corrected
# by one toward zero: x < 0 (EDX sign) adds the carry of
# (bits(d) ^ 0x80000000) + 0x7fffffff (set when d > 0), x >= 0 subtracts
# the carry of bits(d) + 0x7fffffff (set when d < 0), through adc/sbb into
# the high word read again from [A+0x14]. Every value read back from memory
# is read back here too (the folded memory of fnlevel_diff can alias).
# ECX is written only where the x86 writes it (not on the zero path): a
# call-site copy must leave alone what the caller did not flush (fnlevel's
# call summaries flush only the registers the translated callee reads).
# Net x87 effect: one pop (ST0..ST5 = ST1..ST6); ST6/ST7 are left empty by
# the x86 (the caller's ST7 must be empty for the FLD), x87_depth 2.
FTOL = HleFunction(0x52e218, r"""
const uint32_t e = HLE_REG(0x10), ebp0 = HLE_REG(0x14);
const uint32_t a = (e - 0x24u) & 0xfffffff0u;
double x; memcpy(&x, guest_regs + 0x1100, 8);
hle_st32(GR(e - 4u), ebp0);                                     /* push ebp */
hle_stf(GR(a + 0x18u), x);                                       /* fst dword [A+0x18] */
{ const uint64_t q = (uint64_t)ftrunc(nearbyint(x)); memcpy(GR(a + 0x10u), &q, 8); }   /* fistp qword */
uint64_t qi; memcpy(&qi, GR(a + 0x10u), 8);
const double y = (double)(int64_t)qi;                            /* fild qword */
uint32_t edx = hle_ld32(GR(a + 0x18u)), eax = hle_ld32(GR(a + 0x10u));
uint32_t res, cf, of;
if (eax == 0u && ((edx = hle_ld32(GR(a + 0x14u))) & 0x7fffffffu) == 0u) {
  hle_stf(GR(a + 0x18u), y); hle_stf(GR(a + 0x18u), x);          /* fstp, fstp */
  res = edx & 0x7fffffffu; cf = 0u; of = 0u;                     /* test edx, 0x7fffffff */
  HLE_FPU_IP(0x52e287u);
} else {
  const double d = x - y;                                        /* fsubp st(1): ST1 = ST1 - ST0 */
  hle_stf(GR(a), d);                                             /* fstp dword [A] */
  uint32_t ecx = hle_ld32(GR(a));
  if ((int32_t)edx < 0) {
    ecx ^= 0x80000000u;
    const uint32_t c1 = ecx + 0x7fffffffu < ecx; ecx += 0x7fffffffu;
    const uint32_t c2 = eax + c1 < eax; eax += c1;               /* adc eax, 0 */
    edx = hle_ld32(GR(a + 0x14u));
    res = edx + c2; cf = res < edx; of = (~edx & res) >> 31;     /* adc edx, 0 */
    HLE_FPU_IP(0x52e241u);
  } else {
    const uint32_t c1 = ecx + 0x7fffffffu < ecx; ecx += 0x7fffffffu;
    const uint32_t c2 = eax < c1; eax -= c1;                     /* sbb eax, 0 */
    edx = hle_ld32(GR(a + 0x14u));
    res = edx - c2; cf = edx < c2; of = (edx & ~res) >> 31;      /* sbb edx, 0 */
    HLE_FPU_IP(0x52e25fu);
  }
  edx = res;
  HLE_SET(0x4, ecx);
}
guest_regs[0x200] = (uint8_t)cf; guest_regs[0x202] = !(__builtin_popcount(res & 0xffu) & 1);
guest_regs[0x206] = res == 0u; guest_regs[0x207] = (uint8_t)(res >> 31); guest_regs[0x20b] = (uint8_t)of;
/* pop the argument: ST0..ST5 = ST1..ST6 */
memmove(guest_regs + 0x1100, guest_regs + 0x1110, 8); memmove(guest_regs + 0x1110, guest_regs + 0x1120, 8);
memmove(guest_regs + 0x1120, guest_regs + 0x1130, 8); memmove(guest_regs + 0x1130, guest_regs + 0x1140, 8);
memmove(guest_regs + 0x1140, guest_regs + 0x1150, 8); memmove(guest_regs + 0x1150, guest_regs + 0x1160, 8);
HLE_SET(0x0, eax); HLE_SET(0x8, edx);
HLE_SET(0x14, hle_ld32(GR(e - 4u)));                             /* leave */
HLE_SET(0x10, e);
HLE_RET(0u);
""", 2, '0x52e218 __ftol',
    # fnlevel_diff: ST0 a realistic double (ties at .5, negatives, |x| near
    # 2^31, 2^32, 2^63, integers, tiny, huge, NaN/Inf, low word all ones or
    # zero so the correction carries into the high word) 7 trials in 8.
    test_setup=r"""
if (rng() % 8u) {
  static const double sp[] = {0.5, -0.5, 1.5, -1.5, 2.5, -2.5, 0.0, -0.0, 2147483647.5, -2147483648.5,
    4294967295.5, 4294967296.0, -4294967296.0, 9.2e18, -9.2e18, 9.3e18, -9.3e18, 1e300, -1e300,
    1e-300, -1e-300, 0.49999999999999994, -0.49999999999999994, 1.0, -1.0};
  double d; const uint32_t k = rng() % 8u;
  if (k == 0) d = sp[rng() % (sizeof sp / sizeof sp[0])];
  else if (k == 1) d = ldexp((double)(int32_t)rng(), (int)(rng() % 64u) - 32);
  else if (k == 2) { const uint64_t b = ((uint64_t)rng() << 32) | rng(); memcpy(&d, &b, 8); }
  else if (k == 3) d = (double)(int32_t)rng() + (rng() % 2u ? 0.5 : -0.5);
  else if (k == 4) {  /* low word all ones or zero: carries into the high word, its overflow near 2^63 */
    static const double fr[] = {-1.7, -1.3, -0.7, -0.3, 0.3, 0.7, 1.3, 1.7, -1.0, 0.0, 1.0};  /* |hi| < 2^19: kept */
    const double hi = rng() % 4u ? (double)((int32_t)(rng() % 0x100000u) - 0x80000) : (rng() % 2u ? 2147483647.0 : -2147483648.0);
    d = hi * 4294967296.0 + fr[rng() % 11u];
    if (rng() % 4u == 0) d = (rng() % 2u ? 1.0 : -1.0) * (9223372036854775808.0 - ldexp(1.0, 10 + (int)(rng() % 20u)));
  }
  else d = (double)((int32_t)(rng() % 2000001u) - 1000000) / (double)(1u + rng() % 1000u);
  memcpy(regs[0] + 0x1100, &d, 8);
}
""")

# 0x475d80: quaternion [EDX] (x, y, z, w floats) -> 3x4 float matrix [ECX]
# (rows of 16 bytes, column 3 zero). S = ESP - 0x10 (locals). The squares
# go through float locals [S], [S+4], [S+8]; s = w*w + [S+8] + [S+4] + [S]
# compared with the float at 0x55b584 (0.0): equal -> identity rows with
# the integer words 0x3f800000/0 (EDX = 0x3f800000); otherwise r =
# [0x55b624] / s (2.0 / s) and the products and sums of the x87 code, with
# its float spills to the locals and the constant 1.0 read from 0x55b580 for
# each diagonal. Both paths end with `xor eax,eax` earlier and `add esp,0x10`
# (its flags), the FCOM's C0..C3 and status word stay.
QUAT_TO_AXIS = HleFunction(0x475d80, r"""
const uint32_t e = HLE_REG(0x10), q = HLE_REG(0x8), o = HLE_REG(0x4), s = e - 0x10u;
double t, u, sum;
t = HLE_F(q); t = t * t; HLE_STF(s, t);
t = HLE_F(q + 4u); t = t * t; HLE_STF(s + 4u, t);
t = HLE_F(q + 8u); t = t * t; HLE_STF(s + 8u, t);
t = HLE_F(q + 0xcu); sum = t * t;
sum = sum + HLE_F(s + 8u); sum = sum + HLE_F(s + 4u); sum = sum + HLE_F(s);
const double zero = HLE_F(0x55b584u);
const uint32_t lt = !(sum >= zero), un = sum != sum || zero != zero, eq = sum == zero;
guest_regs[0x1090] = (uint8_t)lt; guest_regs[0x1091] = 0; guest_regs[0x1092] = (uint8_t)un;
guest_regs[0x1093] = (uint8_t)(eq | un);
{ const uint16_t sw = (uint16_t)(lt << 8 | un << 10 | (eq | un) << 14); memcpy(guest_regs + 0x10a2, &sw, 2); }
if (eq) {
  hle_st32(GR(o), 0x3f800000u); hle_st32(GR(o + 4u), 0u); hle_st32(GR(o + 8u), 0u);
  hle_st32(GR(o + 0x10u), 0u); hle_st32(GR(o + 0x14u), 0x3f800000u); hle_st32(GR(o + 0x18u), 0u);
  hle_st32(GR(o + 0x20u), 0u); hle_st32(GR(o + 0x24u), 0u); hle_st32(GR(o + 0x28u), 0x3f800000u);
  hle_st32(GR(o + 0xcu), 0u); hle_st32(GR(o + 0x1cu), 0u); hle_st32(GR(o + 0x2cu), 0u);
  HLE_SET(0x8, 0x3f800000u);
  HLE_FPU_IP(0x475e90u);
} else {
  const double r = HLE_F(0x55b624u) / sum;                       /* fdivr: ST0 = m32 / ST0 */
  const double p0 = HLE_F(s) * r;                                /* fld [S]; fmul st(1) */
  const double p1 = r * HLE_F(s + 4u);
  const double p2 = r * HLE_F(s + 8u);
  t = r * HLE_F(q);                                              /* fld st(3); fmul [edx] */
  u = t * HLE_F(q + 4u);
  HLE_STF(s + 4u, t * HLE_F(q + 8u));
  HLE_STF(s + 0xcu, t * HLE_F(q + 0xcu));
  t = r * HLE_F(q + 4u);
  HLE_STF(s, t * HLE_F(q + 8u));
  HLE_STF(s + 8u, t * HLE_F(q + 0xcu));
  double k = HLE_F(q + 0xcu) * HLE_F(q + 8u);
  hle_st32(GR(o + 0xcu), 0u); hle_st32(GR(o + 0x1cu), 0u); hle_st32(GR(o + 0x2cu), 0u);
  k = k * r;                                                     /* fmul st(5) */
  t = p2 + p1;                                                   /* fld st(2); fadd st(4) */
  HLE_STF(o, HLE_F(0x55b580u) - t);                              /* fsubr: ST0 = m32 - ST0 */
  HLE_STF(o + 4u, k + u);                                        /* fld st0; fadd st(2) */
  t = HLE_F(s + 4u); t = t - HLE_F(s + 8u); HLE_STF(o + 8u, t);
  HLE_STF(o + 0x10u, u - k);                                     /* fxch; fsub st(1) */
  t = p2 + p0;                                                   /* fadd st(2) */
  HLE_STF(o + 0x14u, HLE_F(0x55b580u) - t);
  t = HLE_F(s); t = t + HLE_F(s + 0xcu); HLE_STF(o + 0x18u, t);
  t = HLE_F(s + 8u); t = t + HLE_F(s + 4u); HLE_STF(o + 0x20u, t);
  t = HLE_F(s); t = t - HLE_F(s + 0xcu); HLE_STF(o + 0x24u, t);
  t = p1 + p0;                                                   /* fadd st(1) */
  HLE_STF(o + 0x28u, HLE_F(0x55b580u) - t);
  HLE_FPU_IP(0x475e88u);
}
HLE_SET(0x0, 0u);
hle_flags_add(guest_regs, s, 0x10u);                             /* add esp, 0x10 */
HLE_SET(0x10, e);
HLE_RET(0u);
""", 7, '0x475d80 quaternion to 3x4 matrix',
    # fnlevel_diff: a quaternion at 0x3000.. (unit, scaled, zero, with
    # NaN/Inf, NaN with another payload than the one 2.0 gets one in 16) and the matrix at 0x4000.., over the quaternion,
    # over the locals [ESP-0x10, ESP) or over the constants; the constants
    # 0, 1, 2 at 0x55b584/0x55b580/0x55b624 (folded) 7 trials in 8.
    test_setup=r"""
if (rng() % 8u) {
  const float k0 = 0.0f, k1 = 1.0f, k2 = 2.0f;
  memcpy(mem[0] + 0xb584u, &k0, 4); memcpy(mem[0] + 0xb580u, &k1, 4); memcpy(mem[0] + 0xb624u, &k2, 4);
  if (rng() % 16u == 0) memcpy(mem[0] + 0xb584u, &k1, 4);
  if (rng() % 16u == 0) { const uint32_t nb = 0x7fc12345u; memcpy(mem[0] + 0xb624u, &nb, 4); }
  const uint32_t qa = 0x3000u + 4u * (rng() % 64u);
  float qv[4]; const uint32_t kind = rng() % 8u;
  for (unsigned j = 0; j < 4; j++) qv[j] = (float)((int)(rng() % 2001u) - 1000) / 1000.0f;
  if (kind == 0) for (unsigned j = 0; j < 4; j++) qv[j] = rng() % 2u ? 0.0f : -0.0f;
  if (kind == 1) { qv[rng() % 4u] = 1.0f; }
  if (kind == 2) { const uint32_t nb = rng() % 2u ? 0x7fc00000u : 0x7f800000u; memcpy(&qv[rng() % 4u], &nb, 4); }
  if (kind == 4) { const uint32_t nb = 0xffc00abcu; for (unsigned j = 0; j < 4; j++) if (rng() % 2u) memcpy(&qv[j], &nb, 4); }
  if (kind == 3) for (unsigned j = 0; j < 4; j++) qv[j] = ldexpf(qv[j], -70);
  memcpy(mem[0] + qa, qv, 16);
  uint32_t oa = 0x4000u + 4u * (rng() % 64u);
  const uint32_t al = rng() % 8u;
  if (al == 0) oa = qa - 4u * (rng() % 12u);
  if (al == 1) oa = esp - 0x10u - 4u * (rng() % 12u);
  if (al == 2) oa = 0xb580u - 4u * (rng() % 12u);
  SETR(0x8, qa); SETR(0x4, oa);
  if (rng() % 16u == 0) {   /* the quaternion over the locals */
    const uint32_t qs = esp - 0x20u + 4u * (rng() % 8u);
    memcpy(mem[0] + (qs & 0xffffu), qv, 16); SETR(0x8, qs);
  }
}
""")

# 0x476070: quaternion product in place, [EAX] = [EAX] * [ECX] (x, y, z, w
# floats; the x87 order of the products, FADDP ST1 = ST0 + ST1, FSUBP
# ST1 = ST1 - ST0). The z result is spilled to the local [ESP-4] (S + 8,
# S = ESP - 0xc) and copied to [EAX+8] through ECX (ECX = its bits) after
# the last product reads [EAX+8]; then w, x, y are stored. Flags of
# `add esp, 0xc`.
QUAT_MUL = HleFunction(0x476070, r"""
const uint32_t e = HLE_REG(0x10), pa = HLE_REG(0x0), pc = HLE_REG(0x4), s = e - 0xcu;
double t, x, y, z, w;
x = HLE_F(pa + 0xcu) * HLE_F(pc);
t = HLE_F(pc + 4u) * HLE_F(pa + 8u); x = t + x;
t = HLE_F(pc + 0xcu) * HLE_F(pa); x = t + x;
t = HLE_F(pc + 8u) * HLE_F(pa + 4u); x = x - t;
y = HLE_F(pc + 0xcu) * HLE_F(pa + 4u);
t = HLE_F(pc) * HLE_F(pa + 8u); y = y - t;
t = HLE_F(pa + 0xcu) * HLE_F(pc + 4u); y = t + y;
t = HLE_F(pc + 8u) * HLE_F(pa); y = t + y;
z = HLE_F(pc + 0xcu) * HLE_F(pa + 8u);
t = HLE_F(pa + 4u) * HLE_F(pc); z = t + z;
t = HLE_F(pc + 4u) * HLE_F(pa); z = z - t;
t = HLE_F(pa + 0xcu) * HLE_F(pc + 8u); z = t + z;
HLE_STF(s + 8u, z);
w = HLE_F(pc + 0xcu) * HLE_F(pa + 0xcu);
t = HLE_F(pa) * HLE_F(pc); w = w - t;
t = HLE_F(pa + 4u) * HLE_F(pc + 4u); w = w - t;
t = HLE_F(pc + 8u);
const uint32_t zb = hle_ld32(GR(s + 8u));                        /* mov ecx, [esp+8] */
t = t * HLE_F(pa + 8u);
hle_st32(GR(pa + 8u), zb);
w = w - t;
HLE_STF(pa + 0xcu, w);
HLE_STF(pa, x);
HLE_STF(pa + 4u, y);
HLE_SET(0x4, zb);
HLE_FPU_IP(0x4760f5u);
hle_flags_add(guest_regs, s, 0xcu);                              /* add esp, 0xc */
HLE_SET(0x10, e);
HLE_RET(0u);
""", 4, '0x476070 quaternion product in place',
    # fnlevel_diff: two quaternions at 0x3000../0x4000.., the same one, one
    # word apart, or over the local [ESP-4] (NaNs with two payloads one in
    # 8), 7 trials in 8.
    test_setup=r"""
if (rng() % 8u) {
  uint32_t pa = 0x3000u + 4u * (rng() % 64u), pc = 0x4000u + 4u * (rng() % 64u);
  const uint32_t al = rng() % 8u;
  if (al == 0) pc = pa;
  if (al == 1) pc = pa + 4u * (rng() % 7u) - 12u;
  if (al == 2) pa = esp - 4u - 4u * (rng() % 4u);
  if (al == 3) pc = esp - 4u - 4u * (rng() % 4u);
  for (unsigned j = 0; j < 4; j++) {
    float f = (float)((int)(rng() % 2001u) - 1000) / 1000.0f; memcpy(mem[0] + (pa & 0xffffu) + 4u * j, &f, 4);
    f = (float)((int)(rng() % 2001u) - 1000) / 1000.0f; memcpy(mem[0] + (pc & 0xffffu) + 4u * j, &f, 4);
  }
  if (rng() % 8u == 0) {  /* NaNs with two payloads: the operand order of every product and sum shows */
    const uint32_t na = 0x7fc11111u, nc = 0xffc22222u;
    for (unsigned j = 0; j < 4; j++) {
      if (rng() % 2u) memcpy(mem[0] + (pa & 0xffffu) + 4u * j, &na, 4);
      if (rng() % 2u) memcpy(mem[0] + (pc & 0xffffu) + 4u * j, &nc, 4);
    }
  }
  SETR(0x0, pa); SETR(0x4, pc);
}
""")

UNITS = [
    HleUnit(0x52e218, (FTOL,), '__ftol'),
    HleUnit(0x475d80, (QUAT_TO_AXIS,), 'quaternion to 3x4 matrix'),
    HleUnit(0x476070, (QUAT_MUL,), 'quaternion product in place'),
]

# Join the module's registry (hle.registry('codsp') reads codsp.UNITS).
codsp.UNITS.extend(u for u in UNITS if u.lo not in {v.lo for v in codsp.UNITS})
