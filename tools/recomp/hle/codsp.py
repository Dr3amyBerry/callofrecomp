"""HLE units of CoDSP.exe (Call of Duty 1.5 single player).

Each body is the C equivalent of the x87 code at its entry, operation by
operation (see tools/recomp/hle/__init__.py for the contract). Verified
against the pcode2c translation with

    python tools/recomp/fnlevel_diff.py --pcode <codsp.pcode> --functions 5061b0 \\
        --x87-double-slots --abi-flags --hle codsp --also-default-fp
"""

from . import HleFunction, HleUnit, cull, smodel, trace

# Register-convention float matrix helpers, 4x4 row-major float matrix M at
# EAX (rows of 16 bytes, translation row at +0x30), row-vector convention.

# 0x5061b0: point P = [EDX] and normal N = [ECX];
# [EDI] = P*M (with translation), [ESI] = N*M (rotation only). Called by the
# tessellator/skinning code (0x5070b5, 0x507c47).
XFORM_POINT_NORMAL = HleFunction(0x5061b0, r'''
const uint32_t m = HLE_REG(0x0), n = HLE_REG(0x4), p = HLE_REG(0x8);
const uint32_t on = HLE_REG(0x18), op = HLE_REG(0x1c);
double a, b;
a = HLE_F(p + 4u) * HLE_F(m + 0x10u);
b = HLE_F(p) * HLE_F(m);
a = b + a;
b = HLE_F(m + 0x20u) * HLE_F(p + 8u);
a = b + a;
a = a + HLE_F(m + 0x30u);
HLE_STF(op, a);
a = HLE_F(p + 4u) * HLE_F(m + 0x14u);
b = HLE_F(m + 0x24u) * HLE_F(p + 8u);
a = b + a;
b = HLE_F(m + 4u) * HLE_F(p);
a = b + a;
a = a + HLE_F(m + 0x34u);
HLE_STF(op + 4u, a);
a = HLE_F(p + 4u) * HLE_F(m + 0x18u);
b = HLE_F(m + 0x28u) * HLE_F(p + 8u);
a = b + a;
b = HLE_F(m + 8u) * HLE_F(p);
a = b + a;
a = a + HLE_F(m + 0x38u);
HLE_STF(op + 8u, a);
a = HLE_F(n + 4u) * HLE_F(m + 0x10u);
b = HLE_F(n) * HLE_F(m);
a = b + a;
b = HLE_F(n + 8u) * HLE_F(m + 0x20u);
a = b + a;
HLE_STF(on, a);
a = HLE_F(m + 4u) * HLE_F(n);
b = HLE_F(m + 0x24u) * HLE_F(n + 8u);
a = b + a;
b = HLE_F(n + 4u) * HLE_F(m + 0x14u);
a = b + a;
HLE_STF(on + 4u, a);
a = HLE_F(m + 8u) * HLE_F(n);
b = HLE_F(m + 0x28u) * HLE_F(n + 8u);
a = b + a;
b = HLE_F(m + 0x18u) * HLE_F(n + 4u);
a = b + a;
HLE_STF(on + 8u, a);
HLE_FPU_IP(0x506242u);
HLE_RET(0u);
''', 2, '0x5061b0 point+normal times matrix')

# 0x506250 ([EDX] = [ECX]*M) and 0x5062a0 ([EDX] += ([ECX]*M) * float [ESP+4])
# follow in the same range but are dead code in CoDSP 1.5: no call, no stored
# pointer, and Ghidra never disassembled them (no p-code). Without a
# translation there is nothing to verify an HLE against, so they have none.

# 0x5070e0 (SSE vertex transform), entered at 0x50717b: the return site of
# its last call (0x42b0a0). From there to RET there is no call: pick the
# 4x4 matrix (16-byte rows at [[[EBX+0xc] + [EBP-8] + 0x50] * 64 + word
# [ESI+6] + [[EBP-8]+4] + 0x30]), then for ECX = [EBP-0xc] vertices of six
# floats at [EBP+8]: [EDI] = n*M (rows 0..2) and [ESI] = p*M + row 3, both
# stored as 16 bytes (movups) every 12 bytes; epilogue and RET. The lanes are
# the SSE lanes (mulps/addps in the same order and operand order), memory
# accesses in program order, every register written by the tail (EAX, ECX,
# EDX, EBX, EBP, ESI, EDI, ESP, XMM0..7, CF/PF/ZF/SF/OF) left as on x86.
SKIN_VERTICES_TAIL = HleFunction(0x50717b, r"""
const uint32_t esp = HLE_REG(0x10), ebp = HLE_REG(0x14), ebx = HLE_REG(0xc), esi0 = HLE_REG(0x18);
uint32_t eax = hle_ld32(GR(ebp - 8u));
uint32_t ecx = hle_ld32(GR(ebx + 0xcu));
uint32_t edx = hle_ld8(GR(ecx + eax + 0x50u));
ecx = (uint32_t)(int32_t)(int16_t)hle_ld16(GR(esi0 + 6u));
eax = hle_ld32(GR(eax + 4u));
edx = (edx << 6) + ecx;
ecx = edx + eax + 0x30u;
hle_st32(GR(ebp - 8u), ecx);
eax = hle_ld32(GR(ebp - 8u));
const hle_v4f r0 = hle_ldv(GR(eax)), r1 = hle_ldv(GR(eax + 0x10u));
const hle_v4f r2 = hle_ldv(GR(eax + 0x20u)), r3 = hle_ldv(GR(eax + 0x30u));
uint32_t esi = hle_ld32(GR(ebp - 0x10u)), edi = hle_ld32(GR(ebp - 4u));
ecx = hle_ld32(GR(ebp - 0xcu));
edx = hle_ld32(GR(ebp + 8u));
hle_v4f x0, x1, x2, x3;
uint32_t cf;
do {
  x0 = hle_splat(GR(edx + 0xcu));
  x1 = hle_splat(GR(edx));
  x0 = hle_mulps(x0, r0);
  x1 = hle_mulps(x1, r0);
  x2 = hle_splat(GR(edx + 0x10u));
  x3 = hle_splat(GR(edx + 4u));
  x2 = hle_mulps(x2, r1);
  x3 = hle_mulps(x3, r1);
  x0 = hle_addps(x0, x2);
  x1 = hle_addps(x1, x3);
  x2 = hle_splat(GR(edx + 0x14u));
  x3 = hle_splat(GR(edx + 8u));
  edx += 0x18u;
  x2 = hle_mulps(x2, r2);
  x3 = hle_mulps(x3, r2);
  x0 = hle_addps(x0, x2);
  x1 = hle_addps(x1, x3);
  hle_stv(GR(edi), x1);
  edi += 0xcu;
  x0 = hle_addps(x0, r3);
  hle_stv(GR(esi), x0);
  cf = esi > 0xfffffff3u;
  esi += 0xcu;
} while (--ecx);
HLE_SET(0x1c, hle_ld32(GR(esp + 0x14u)));
HLE_SET(0x18, hle_ld32(GR(esp + 0x18u)));
HLE_SET(0xc, hle_ld32(GR(esp + 0x1cu)));
HLE_SET(0x14, hle_ld32(GR(ebp)));
HLE_SET(0x10, ebp + 4u);
HLE_SET(0x0, eax);
HLE_SET(0x4, 0u);
HLE_SET(0x8, edx);
/* last flag writers: add esi,0xc (CF), dec ecx -> 0 (OF=SF=0, ZF=PF=1) */
guest_regs[0x200] = (uint8_t)cf; guest_regs[0x202] = 1; guest_regs[0x206] = 1;
guest_regs[0x207] = 0; guest_regs[0x20b] = 0;
hle_stv(guest_regs + 0x1200, x0); hle_stv(guest_regs + 0x1240, x1);
hle_stv(guest_regs + 0x1280, x2); hle_stv(guest_regs + 0x12c0, x3);
hle_stv(guest_regs + 0x1300, r0); hle_stv(guest_regs + 0x1340, r1);
hle_stv(guest_regs + 0x1380, r2); hle_stv(guest_regs + 0x13c0, r3);
HLE_RET(0u);
""", 0, '0x5070e0 tail: SSE vertex transform loop')

# The x87 vertex loops of the tessellator (0x506fe0 rigid, 0x507b80 weighted)
# call 0x5061b0 once per vertex. Their HLE runs the loop with the matrix and
# the vertex read once into doubles and host pointers with constant offsets,
# which is exact only when nothing the loop stores can change what it later
# reads: a fast path guarded by run-time checks (HLE_SPAN, hle_apart), and
# otherwise the translation (HLE_TRANSLATED). Arithmetic is that of
# XFORM_POINT_NORMAL and of the x87 code below, operation by operation.

# Pairs of doubles (y, z lanes) for the x87 vertex loops: the y and z
# coordinates of a point, a normal and a weighted point go through the same
# operations in the same operand order, so each pair is one 2-lane operation
# (binary64 per lane, as the scalar code); the x coordinate stays scalar
# (its sums run in another order). hle_ld2f widens two floats exactly,
# hle_cvt2f narrows two doubles with round to nearest (as FSTP m32).
_TESS_VEC = r"""
#ifndef HLE_TESS_VEC
#define HLE_TESS_VEC
typedef double hle_d2 __attribute__((vector_size(16)));
typedef float hle_f2 __attribute__((vector_size(8)));
static inline hle_d2 hle_ld2f(const uint8_t *p) { hle_f2 f; memcpy(&f, p, 8); return __builtin_convertvector(f, hle_d2); }
static inline void hle_st2f(uint8_t *p, hle_f2 f) { memcpy(p, &f, 8); }
static inline hle_f2 hle_cvt2f(hle_d2 d) { return __builtin_convertvector(d, hle_f2); }
static inline hle_d2 hle_wid2(hle_f2 f) { return __builtin_convertvector(f, hle_d2); }
static inline hle_d2 hle_dup2(double d) { return (hle_d2){d, d}; }
#endif
"""

# Matrix rows of 16 bytes at host pointer `mp` as doubles (float loads widen
# exactly): column 0 scalar, columns 1..2 as pairs mK = (mK1, mK2).
_MATRIX = r"""
m00 = hle_ldf(mp); m10 = hle_ldf(mp + 0x10); m20 = hle_ldf(mp + 0x20); m30 = hle_ldf(mp + 0x30);
m0 = hle_ld2f(mp + 4); m1 = hle_ld2f(mp + 0x14); m2 = hle_ld2f(mp + 0x24); m3 = hle_ld2f(mp + 0x34);"""

# XFORM_POINT_NORMAL's operations with P = (px, py, pz), N = (nx, ny, nz): the
# float point (ox, oyz) for EDI and normal (rx, ryz) for ESI, stored later.
# Per lane, oyz is `a = py * mK1; b = m2K * pz; a = b + a; b = m0K * px; a = b + a;
# a = a + m3K` (K = 1, 2) and ryz `a = m0K * nx; b = m2K * nz; a = b + a; b = ..;
# a = b + a` with b = ny * m11 for y but m12 * ny for z (the multiply of
# lanes (ny, m12) by (m11, ny) keeps each lane's operand order).
_POINT_NORMAL = r"""
a = py * m10; b = px * m00; a = b + a; b = m20 * pz; a = b + a; a = a + m30; ox = (float)a;
A = hle_dup2(py) * m1; B = m2 * hle_dup2(pz); A = B + A; B = m0 * hle_dup2(px); A = B + A; A = A + m3;
oyz = hle_cvt2f(A);
a = ny * m10; b = nx * m00; a = b + a; b = nz * m20; a = b + a; rx = (float)a;
A = m0 * hle_dup2(nx); B = m2 * hle_dup2(nz); A = B + A;
B = __builtin_shufflevector(hle_dup2(ny), m1, 0, 3) * __builtin_shufflevector(m1, hle_dup2(ny), 0, 3); A = B + A;
ryz = hle_cvt2f(A);"""

# Common epilogue of both loops (S = ESP after `add esp, 0x14`): pop edi, esi,
# ebp, ebx; add esp, 8 (its flags are the last ones); ret.
_EPILOGUE = r"""
HLE_SET(0x0, eax); HLE_SET(0x4, ecx); HLE_SET(0x8, edx);
HLE_SET(0x1c, hle_ld32(GR(s))); HLE_SET(0x18, hle_ld32(GR(s + 4u)));
HLE_SET(0x14, hle_ld32(GR(s + 8u))); HLE_SET(0xc, hle_ld32(GR(s + 0xcu)));
hle_flags_add(guest_regs, s + 0x10u, 8u);
HLE_SET(0x10, s + 0x18u);
HLE_RET(0u);"""

# 0x506fe0 (rigid vertices), entered at 0x507063: the return site of its
# last call (0x42b0a0). Matrix M = [[[ESP+0x30]+0xc] + [ESP+0x28] + 0x50] * 64
# + word [ESI+6] + [[ESP+0x28]+4] + 0x30; then for EBX vertices of six floats
# (N, P) at EBP, every 0x18 bytes: CALL 0x5061b0 with [EDI] = P*M (EDI =
# [ESP+0x10], +12 per vertex) and [EDI+0x68000] = N*M. The fast path needs
# the inputs (vertices, M), the outputs (both 12*EBX byte arrays) and the
# stack slots [S-4, S+0x20) contiguous and pairwise disjoint (outputs from
# inputs and stack, stack from inputs); then M is read once, the stack slots
# get their final values once, and the RET of every CALL returns to 0x5070ba.
RIGID_VERTICES_TAIL = HleFunction(0x507063, r"""
const uint32_t e = HLE_REG(0x10), cnt = HLE_REG(0xc), ebp0 = HLE_REG(0x14), esi0 = HLE_REG(0x18);
const uint32_t s = e + 0x14u;
uint32_t ecx = hle_ld32(GR(e + 0x30u));
uint32_t edx = hle_ld32(GR(ecx + 0xcu));
uint32_t eax = hle_ld32(GR(e + 0x28u));
ecx = hle_ld8(GR(edx + eax + 0x50u));
edx = (uint32_t)(int32_t)(int16_t)hle_ld16(GR(esi0 + 6u));
eax = hle_ld32(GR(eax + 4u));
const uint32_t m = (ecx << 6) + edx + eax + 0x30u;
if (cnt != 0u) {
  const uint32_t edi0 = hle_ld32(GR(s + 0x10u)), ni = cnt * 0x18u, no = cnt * 0xcu;
  if (cnt > 0x100000u || !HLE_SPAN(s - 4u, 0x24u) || !HLE_SPAN(ebp0, ni) || !HLE_SPAN(m, 0x3cu)
      || !HLE_SPAN(edi0, no) || !HLE_SPAN(edi0 + 0x68000u, no)) { HLE_TRANSLATED(0x507063u); return; }
  uint8_t *q1 = GR(edi0), *q2 = GR(edi0 + 0x68000u);
  const uint8_t *const k = GR(s - 4u), *const in = GR(ebp0), *const mp = GR(m);
  if (!hle_apart(q1, no, in, ni) || !hle_apart(q1, no, mp, 0x3cu) || !hle_apart(q1, no, k, 0x24u)
      || !hle_apart(q2, no, in, ni) || !hle_apart(q2, no, mp, 0x3cu) || !hle_apart(q2, no, k, 0x24u)
      || !hle_apart(k, 0x24u, in, ni) || !hle_apart(k, 0x24u, mp, 0x3cu) || !hle_apart(q1, no, q2, no)) {
    HLE_TRANSLATED(0x507063u); return; }
  HLE_FAST();
  hle_st32(GR(s + 0x14u), m);
  double m00, m10, m20, m30;
  hle_d2 m0, m1, m2, m3;
@MATRIX@
  const uint8_t *v = in;
  for (uint32_t i = cnt; i; i--, v += 0x18, q1 += 0xc, q2 += 0xc) {
    const double nx = hle_ldf(v), ny = hle_ldf(v + 4), nz = hle_ldf(v + 8);
    const double px = hle_ldf(v + 0xc), py = hle_ldf(v + 0x10), pz = hle_ldf(v + 0x14);
    double a, b;
    hle_d2 A, B;
    float ox, rx;
    hle_f2 oyz, ryz;
@POINT_NORMAL@
    hle_stf(q1, ox); hle_st2f(q1 + 4, oyz);
    hle_stf(q2, rx); hle_st2f(q2 + 4, ryz);
  }
  hle_st32(GR(s - 4u), 0x5070bau);
  hle_st32(GR(s + 0x10u), edi0 + no);
  hle_st32(GR(s + 0x1cu), 0u);
  eax = 0u; ecx = ebp0 + ni - 0x18u; edx = ecx + 0xcu;
  HLE_FPU_IP(0x506242u);
} else {
  hle_st32(GR(s + 0x14u), m);
  ecx = m;
}
@EPILOGUE@
""".replace('@MATRIX@', _MATRIX).replace('@POINT_NORMAL@', _POINT_NORMAL).replace('@EPILOGUE@', _EPILOGUE),
    2, '0x506fe0 tail: rigid x87 vertex loop (0x5061b0 per vertex)', support=_TESS_VEC)

# Amortized run-time checks of the weighted loop. HLE_TESS_IN: guest [a, a + n)
# lies inside the checked range [lo, lo + len) (len 0: nothing checked yet).
# hle_tess_ok: guest [a, a + n) is contiguous and disjoint from both output
# arrays (no bytes each) and the stack slots [S-4, S+0x20). hle_tess_mat: the
# 0x3c bytes of a matrix at guest mb pass hle_tess_ok, through the checked
# matrix range, widened to the hull of it and mb when that hull passes.
_TESS_SUPPORT = r"""
#ifndef HLE_TESS_CHECKS
#define HLE_TESS_CHECKS
#define HLE_TESS_IN(a, n, lo, len) ((uint64_t)(uint32_t)((a) - (lo)) + (n) <= (uint64_t)(len))
static inline __attribute__((always_inline)) int hle_tess_ok(uint8_t *restrict guest_mem, uint32_t a, uint32_t n,
    const uint8_t *o1, const uint8_t *o2, uint64_t no, const uint8_t *sk) {
  return n != 0u && HLE_SPAN(a, n) && hle_apart(o1, no, GR(a), n) && hle_apart(o2, no, GR(a), n)
         && hle_apart(sk, 0x24u, GR(a), n); }
static inline __attribute__((always_inline)) int hle_tess_mat(uint8_t *restrict guest_mem, uint32_t mb,
    uint32_t *lo, uint32_t *len, const uint8_t *o1, const uint8_t *o2, uint64_t no, const uint8_t *sk) {
  if (HLE_TESS_IN(mb, 0x3cu, *lo, *len)) return 1;
  const uint64_t a = *len && *lo < mb ? *lo : mb, b0 = (uint64_t)*lo + *len, b1 = (uint64_t)mb + 0x3cu;
  const uint64_t b = *len && b0 > b1 ? b0 : b1;
  if (b - a <= 0x10000u && b <= 0x100000000u && hle_tess_ok(guest_mem, (uint32_t)a, (uint32_t)(b - a), o1, o2, no, sk)) {
    *lo = (uint32_t)a; *len = (uint32_t)(b - a); return 1; }
  return hle_tess_ok(guest_mem, mb, 0x3cu, o1, o2, no, sk); }
#endif
"""

# 0x507b80 (weighted vertices), entered at 0x507c09: the return site of its
# last call (0x42b0a0). base = [[EBX+0xc] + [ESP+0x28] + 0x50] * 64 +
# [[ESP+0x28]+4] + 0x30; for EBP vertex records v ([ESP+0x30], then +0x20 or
# +0x24): CALL 0x5061b0 with N = v, P = v+0x10, M = base + [v+0x1c], outputs
# [EDI] (+12 per vertex) and [EDI+0x68000]; if k = [v+0xc] != 0, [EDI] =
# w0*[EDI] (w0 = [v+0x20]) and for k records of 20 bytes at EBX (x, y, z,
# matrix offset, weight w): [EDI] += ((x,y,z)*M' + row 3) * w, M' = base + offset.
# The fast path needs, once, the outputs (both 12*EBP byte arrays) and the
# stack slots [S-4, S+0x20) contiguous and disjoint; then everything a vertex
# reads (its record, M, its k weight records and their k matrices)
# contiguous and disjoint from the outputs and from the stack slots. Then
# the loop stores only the outputs: the stack slots ([S-4] = 0x507c4c, [S+0x1c]
# = v, [S+0x14] = vertices left) are written once, at the end or before a
# hand-off, and a matrix read once stays valid for the whole loop (M is
# converted to doubles only when it changes). The checks are amortized:
# hle_tess_ok checks a whole guest range ([v, v + 0x24 * left) for the
# records, [EBX, EBX + 0x14 * (k + left)) for the weights, the hull of the
# matrices seen so far), and a vertex only tests that it falls inside one
# (HLE_TESS_IN); when a wide range fails, the exact range of the vertex is
# checked instead. A vertex that fails its checks runs exactly from the
# CALL (stack slots stored, then XFORM_POINT_NORMAL's body, then the
# translation from 0x507c4c); everything of a vertex is computed before
# anything is stored.
WEIGHTED_VERTICES_TAIL = HleFunction(0x507c09, r"""
const uint32_t e = HLE_REG(0x10), ebx0 = HLE_REG(0xc), cnt = HLE_REG(0x14), esi0 = HLE_REG(0x18);
const uint32_t edi0 = HLE_REG(0x1c), s = e + 0x14u, no = cnt * 0xcu;
if (cnt != 0u && (cnt > 0x100000u || !HLE_SPAN(s - 4u, 0x24u) || !HLE_SPAN(edi0, no)
    || !HLE_SPAN(edi0 + 0x68000u, no) || !hle_apart(GR(edi0), no, GR(s - 4u), 0x24u)
    || !hle_apart(GR(edi0 + 0x68000u), no, GR(s - 4u), 0x24u)
    || !hle_apart(GR(edi0), no, GR(edi0 + 0x68000u), no))) { HLE_TRANSLATED(0x507c09u); return; }
uint32_t ecx = hle_ld32(GR(ebx0 + 0xcu));
uint32_t eax = hle_ld32(GR(e + 0x28u));
uint32_t edx = hle_ld8(GR(ecx + eax + 0x50u));
eax = hle_ld32(GR(eax + 4u));
uint32_t ebx = hle_ld32(GR(esi0 + 0x18u));
const uint32_t base = (edx << 6) + eax + 0x30u;
hle_st32(GR(s + 0x10u), base);
edx = base;
if (cnt != 0u) {
  hle_st32(GR(s + 0x14u), cnt);
  const uint8_t *const o1 = GR(edi0), *const o2 = GR(edi0 + 0x68000u), *const sk = GR(s - 4u);
  uint8_t *q1 = GR(edi0), *q2 = GR(edi0 + 0x68000u);
  uint32_t v = hle_ld32(GR(s + 0x1cu)), edi = edi0, left = cnt, fpu_ip = 0x506242u;
  /* checked guest ranges [lo, lo + len): vertex records, weight records, matrices */
  uint32_t vlo = 0u, vlen = 0u, wlo = 0u, wlen = 0u, mlo = 0u, mlen = 0u;
  int vwide = 1, wwide = 1;
  /* M of the last vertex and the matrix of the last weight record, as
     doubles (cmb, cwb: their guest address; 2^32 before the first) */
  uint64_t cmb = 0x100000000u, cwb = 0x100000000u;
  double m00 = 0, m10 = 0, m20 = 0, m30 = 0, n00 = 0, n10 = 0, n20 = 0, n30 = 0;
  hle_d2 m0 = {0, 0}, m1 = {0, 0}, m2 = {0, 0}, m3 = {0, 0}, n0 = {0, 0}, n1 = {0, 0}, n2 = {0, 0}, n3 = {0, 0};
  for (;;) {
    const uint8_t *const vp = GR(v);
    uint32_t k = 0u;
    float ox, rx;
    hle_f2 oyz, ryz;
    int ok = HLE_TESS_IN(v, 0x24u, vlo, vlen);
    if (!ok) {
      if (vwide && hle_tess_ok(guest_mem, v, 0x24u * left, o1, o2, no, sk)) { vlo = v; vlen = 0x24u * left; ok = 1; }
      else { vwide = 0; ok = hle_tess_ok(guest_mem, v, 0x24u, o1, o2, no, sk); }
    }
    if (ok) {
      const uint32_t mb = hle_ld32(vp + 0x1c) + base;
      if (mb != cmb) {
        ok = hle_tess_mat(guest_mem, mb, &mlo, &mlen, o1, o2, no, sk);
        if (ok) {
          const uint8_t *const mp = GR(mb);
@MATRIX@
          cmb = mb;
        }
      }
    }
    if (ok) {
      const double nx = hle_ldf(vp), ny = hle_ldf(vp + 4), nz = hle_ldf(vp + 8);
      const double px = hle_ldf(vp + 0x10), py = hle_ldf(vp + 0x14), pz = hle_ldf(vp + 0x18);
      double a, b;
      hle_d2 A, B;
@POINT_NORMAL@
      k = hle_ld32(vp + 0xc);
      if (k != 0u) {
        ok = k <= 0x100000u;
        if (ok && !HLE_TESS_IN(ebx, k * 0x14u, wlo, wlen)) {
          if (wwide && hle_tess_ok(guest_mem, ebx, (k + left) * 0x14u, o1, o2, no, sk)) {
            wlo = ebx; wlen = (k + left) * 0x14u; }
          else { wwide = 0; ok = hle_tess_ok(guest_mem, ebx, k * 0x14u, o1, o2, no, sk); }
        }
        const double w0 = hle_ldf(vp + 0x20);
        ox = (float)(w0 * ox); oyz = hle_cvt2f(hle_dup2(w0) * hle_wid2(oyz));
        const uint8_t *wp = GR(ebx);
        for (uint32_t j = k; ok && j; j--, wp += 0x14) {
          const uint32_t mo = hle_ld32(wp + 0xc) + base;
          if (mo != cwb) {
            if (!hle_tess_mat(guest_mem, mo, &mlo, &mlen, o1, o2, no, sk)) { ok = 0; break; }
            const uint8_t *const mj = GR(mo);
            n00 = hle_ldf(mj); n10 = hle_ldf(mj + 0x10); n20 = hle_ldf(mj + 0x20); n30 = hle_ldf(mj + 0x30);
            n0 = hle_ld2f(mj + 4); n1 = hle_ld2f(mj + 0x14); n2 = hle_ld2f(mj + 0x24); n3 = hle_ld2f(mj + 0x34);
            cwb = mo;
          }
          const double w = hle_ldf(wp + 0x10), x = hle_ldf(wp), y = hle_ldf(wp + 4), z = hle_ldf(wp + 8);
          a = n20 * z; b = n10 * y; a = b + a; b = x * n00; a = b + a;
          a = a + n30; a = a * w; a = a + ox; ox = (float)a;
          A = n0 * hle_dup2(x); B = n2 * hle_dup2(z); A = B + A; B = n1 * hle_dup2(y); A = B + A;
          A = A + n3; A = A * hle_dup2(w); A = A + hle_wid2(oyz); oyz = hle_cvt2f(A);
        }
      }
    }
    if (!ok) {
      /* the stack slots as the x86 code has them at the CALL, then registers after its push */
      hle_st32(GR(s - 4u), 0x507c4cu); hle_st32(GR(s + 0x1cu), v); hle_st32(GR(s + 0x14u), left);
      const uint32_t off = hle_ld32(GR(v + 0x1cu)), mb = off + base;
      HLE_SET(0x0, mb); HLE_SET(0x4, v); HLE_SET(0x8, v + 0x10u); HLE_SET(0xc, ebx);
      HLE_SET(0x10, s - 4u); HLE_SET(0x14, cnt); HLE_SET(0x18, edi + 0x68000u); HLE_SET(0x1c, edi);
      hle_flags_add(guest_regs, off, base);
      {
@XFORM@
      }
      if (PC == 0x507c4cu) HLE_TRANSLATED(0x507c4cu);
      return;
    }
    HLE_FAST();  /* one fast vertex */
    hle_stf(q2, rx); hle_st2f(q2 + 4, ryz);
    hle_stf(q1, ox); hle_st2f(q1 + 4, oyz);
    if (k == 0u) {
      v += 0x20u; fpu_ip = 0x506242u;
    } else {
      ebx += k * 0x14u; v += 0x24u; fpu_ip = 0x507cefu;
    }
    edi += 0xcu; q1 += 0xc; q2 += 0xc;
    if (!--left) break;
  }
  hle_st32(GR(s - 4u), 0x507c4cu); hle_st32(GR(s + 0x1cu), v); hle_st32(GR(s + 0x14u), 0u);
  eax = 0u; ecx = 0u;
  HLE_FPU_IP(fpu_ip);
}
@EPILOGUE@
""".replace('@MATRIX@', _MATRIX).replace('@POINT_NORMAL@', _POINT_NORMAL).replace('@EPILOGUE@', _EPILOGUE)
   .replace('@XFORM@', XFORM_POINT_NORMAL.body), 3, '0x507b80 tail: weighted x87 vertex loop (0x5061b0 per vertex)',
    support=_TESS_VEC + _TESS_SUPPORT,
    # fnlevel_diff: 1..8 vertex records at 0x4000 (k = 0..2 weights, matrix
    # offsets 0..3 * 64), weight records at 0x5000, matrices at 0x3000 + 64*b,
    # outputs at 0x1400.. (and 0x9400.. folded). Most trials bend the layout:
    # a vertex or weight matrix overlapping the outputs or the stack slots
    # (exact path), or below the outputs (the matrix hull spans the outputs:
    # single-matrix checks; with a later matrix inside the outputs, or
    # starting inside the checked matrix range and ending in the outputs), the
    # vertex or weight records right below the outputs (the wide range
    # fails: exact-range checks) or overlapping them (exact path; the
    # weight records of the second vertex over its own outputs).
    test_setup=r"""
const uint32_t s = esp + 0x14u, n = 1u + rng() % 8u, edi = 0x1400u + 4u * (rng() % 64u), b = rng() % 4u;
const uint32_t alias = rng() % 16u, base = 0x3000u + 64u * b;
uint32_t ks[8], vl = 0u, wl = 0u;
for (uint32_t i = 0; i < n; i++) { ks[i] = rng() % 3u; vl += ks[i] ? 0x24u : 0x20u; wl += 0x14u * ks[i]; }
const uint32_t vb = alias == 2u ? edi - vl - 4u * (rng() % 2u) : alias == 9u ? edi - 4u * (1u + rng() % 16u) : 0x4000u;
const uint32_t wb = alias == 3u ? edi - wl - 4u * (rng() % 2u) : alias == 10u ? edi - 0x14u * ks[0] - 4u * (rng() % 7u) : 0x5000u;
SETR(0x14, n); SETR(0x1c, edi); SETR(0xc, 0x2000u); SETR(0x18, 0x2300u);
st32(mem[0], 0x200cu, 0x100u); st32(mem[0], esp + 0x28u, 0x2100u); mem[0][0x2250] = (uint8_t)b;
st32(mem[0], 0x2104u, 0x3000u - 0x30u); st32(mem[0], 0x2318u, wb); st32(mem[0], s + 0x1cu, vb);
uint32_t v = vb, w = wb;
for (uint32_t i = 0; i < n; i++) {
  st32(mem[0], v + 0xcu, ks[i]); st32(mem[0], v + 0x1cu, 64u * (rng() % 4u));
  for (uint32_t j = 0; j < ks[i]; j++, w += 0x14u) st32(mem[0], w + 0xcu, 64u * (rng() % 4u));
  v += ks[i] ? 0x24u : 0x20u;
}
const uint32_t v1 = vb + (ks[0] ? 0x24u : 0x20u);  /* the second record (if n > 1) */
const uint32_t at_v = (rng() % 2u ? v1 : vb) + 0x1cu, at_w = wb + 0xcu + (rng() % 3u) * 0x14u;
if (alias == 0u) st32(mem[0], at_v, edi + 0xcu - base);
if (alias == 1u) st32(mem[0], at_w, edi - 8u - base);
if (alias == 4u) st32(mem[0], at_v, edi - 0x80u - base);
if (alias == 5u) st32(mem[0], at_w, edi - 0x80u - base);
if (alias == 6u || alias == 12u) st32(mem[0], at_v, s - 4u - 4u * (rng() % 15u) - base);
if (alias == 7u || alias == 13u) st32(mem[0], at_w, s - 0x20u - base);
if (alias == 11u) { st32(mem[0], vb + 0x1cu, edi - 0x4cu - base); st32(mem[0], v1 + 0x1cu, edi - 0x1cu - base); }
if (alias == 8u) { st32(mem[0], vb + 0x1cu, edi - 0x80u - base); st32(mem[0], at_w, edi - 8u - base); }
""")


# zlib 1.1.4 inflate_fast (0x49aaf0): tools/recomp/hle/codsp_sound.py.
from .codsp_sound import INFLATE_FAST  # noqa: E402


# zlib 1.1.4 crc32 (0x497dc0), register convention: EAX = crc, ECX = buf,
# EDX = len; returns EAX. The table is zlib's (.rdata 0x5373b0, read through
# guest memory). The x86 code: push esi; buf == 0 -> EAX = 0; else c = ~crc,
# (len >= 8: push ebx, edi; 8 bytes per iteration), the rest byte by byte,
# EAX = ~c, ECX = buf + len, EDX = the table word of the last byte (len > 0),
# pops, ret. Every path ends with ZF = PF = 1 and CF = SF = OF = 0 (test
# ecx,ecx / test esi,esi / dec -> 0 after an xor). The loop stores nothing,
# so after the pushes the result depends only on memory as it is then: the
# fast path (len >= 256, buf and the table contiguous, the guest table equal
# to zlib's word for word) runs the ARMv8 CRC32 instructions (the same
# reflected polynomial 0xedb88320 as the table) or slicing-by-8 elsewhere
# for len - 1 bytes and the last byte through the table, which gives EDX;
# otherwise it walks the guest table byte by byte as the x86 code does.
def _crc_tables():
    t = [[0] * 256 for _ in range(8)]
    for n in range(256):
        c = n
        for _ in range(8):
            c = (c >> 1) ^ 0xedb88320 if c & 1 else c >> 1
        t[0][n] = c
    for k in range(1, 8):
        for n in range(256):
            t[k][n] = (t[k - 1][n] >> 8) ^ t[0][t[k - 1][n] & 0xff]
    return ',\n'.join('{' + ','.join(f'0x{v:08x}u' for v in row) + '}' for row in t)


CRC_TABLE = 0x5373b0
CRC32 = HleFunction(0x497dc0, r"""
const uint32_t esp = HLE_REG(0x10), buf = HLE_REG(0x4), len = HLE_REG(0x8);
hle_st32(GR(esp - 4u), HLE_REG(0x18));
if (buf == 0u) {
  HLE_SET(0x0, 0u);
} else {
  if (len >= 8u) { hle_st32(GR(esp - 8u), HLE_REG(0xc)); hle_st32(GR(esp - 0xcu), HLE_REG(0x1c)); }
  uint32_t last = len;
  const uint32_t c = hle_crc32_run(guest_mem, buf, len, ~HLE_REG(0x0), &last);
  if (len >= 8u) { HLE_SET(0x1c, hle_ld32(GR(esp - 0xcu))); HLE_SET(0xc, hle_ld32(GR(esp - 8u))); }
  HLE_SET(0x0, ~c); HLE_SET(0x4, buf + len); HLE_SET(0x8, last);
}
HLE_SET(0x18, hle_ld32(GR(esp - 4u)));
guest_regs[0x200] = 0; guest_regs[0x202] = 1; guest_regs[0x206] = 1; guest_regs[0x207] = 0; guest_regs[0x20b] = 0;
HLE_RET(0u);
""", 0, '0x497dc0 zlib crc32 (EAX crc, ECX buf, EDX len)',
    # fnlevel_diff: zlib's table at 0x5373b0 (folded) in 3 trials of 4, a
    # buffer of 0..3000 bytes that does not wrap the window (may overlap the
    # table or the pushed words).
    test_setup=r"""
if (rng() % 4u) for (uint32_t n = 0; n < 256u; n++) st32(mem[0], 0x5373b0u + 4u * n, hle_crc32_tab[0][n]);
if (rng() % 5u) {
  const uint32_t len = rng() % 4u ? rng() % 3000u : rng() % 70u;
  uint32_t buf = rng() % 8u == 0 ? esp - 0xcu - rng() % 64u : 0x10000u * (1u + rng() % 4u) + rng() % (0x10000u - len);
  if (rng() % 8u == 0) buf = 0x5373b0u - 0x40u + rng() % 0x480u;
  if ((buf & 0xffffu) + len > 0x10000u) buf -= len;
  SETR(0x4, buf); SETR(0x8, len);
}
""",
    support=r"""
static const uint32_t hle_crc32_tab[8][256] = {
@TABLES@};
#if defined(__aarch64__)
#include <sys/auxv.h>
#ifndef HWCAP_CRC32
#define HWCAP_CRC32 (1 << 7)
#endif
/* c over n bytes at p with the CRC32 instructions (zlib's polynomial, no inversion) */
__attribute__((target("crc"), noinline)) static uint32_t hle_crc32_hw(uint32_t c, const uint8_t *p, size_t n) {
  for (; n && ((uintptr_t)p & 7u); n--) c = __builtin_arm_crc32b(c, *p++);
  for (; n >= 32u; n -= 32u, p += 32) {
    uint64_t a, b, d, e; memcpy(&a, p, 8); memcpy(&b, p + 8, 8); memcpy(&d, p + 16, 8); memcpy(&e, p + 24, 8);
    c = __builtin_arm_crc32d(c, a); c = __builtin_arm_crc32d(c, b);
    c = __builtin_arm_crc32d(c, d); c = __builtin_arm_crc32d(c, e); }
  for (; n >= 8u; n -= 8u, p += 8) { uint64_t a; memcpy(&a, p, 8); c = __builtin_arm_crc32d(c, a); }
  for (; n; n--) c = __builtin_arm_crc32b(c, *p++);
  return c; }
#endif
/* slicing-by-8 (little-endian host) */
static uint32_t hle_crc32_sw(uint32_t c, const uint8_t *p, size_t n) {
  for (; n >= 8u; n -= 8u, p += 8) {
    uint32_t a, b; memcpy(&a, p, 4); memcpy(&b, p + 4, 4); a ^= c;
    c = hle_crc32_tab[7][a & 0xff] ^ hle_crc32_tab[6][a >> 8 & 0xff] ^ hle_crc32_tab[5][a >> 16 & 0xff]
      ^ hle_crc32_tab[4][a >> 24] ^ hle_crc32_tab[3][b & 0xff] ^ hle_crc32_tab[2][b >> 8 & 0xff]
      ^ hle_crc32_tab[1][b >> 16 & 0xff] ^ hle_crc32_tab[0][b >> 24]; }
  for (; n; n--) c = hle_crc32_tab[0][(c ^ *p++) & 0xff] ^ (c >> 8);
  return c; }
/* zlib 1.1.4 crc32's loop from c (pre-inverted) over guest [buf, buf+len); *last = the
   table word of the last byte (len > 0), as EDX on x86. */
__attribute__((noinline, unused)) static uint32_t hle_crc32_run(uint8_t *guest_mem, uint32_t buf, uint32_t len,
                                                               uint32_t c, uint32_t *last) {
  if (len >= 256u && HLE_SPAN(buf, len) && HLE_SPAN(@TAB@u, 1024u)
      && !memcmp(GR(@TAB@u), hle_crc32_tab[0], 1024)) {
    HLE_FAST();
    const uint8_t *p = GR(buf);
#if defined(__aarch64__)
    static int hw = -1;
    if (hw < 0) hw = (getauxval(AT_HWCAP) & HWCAP_CRC32) != 0;
    c = hw ? hle_crc32_hw(c, p, len - 1u) : hle_crc32_sw(c, p, len - 1u);
#else
    c = hle_crc32_sw(c, p, len - 1u);
#endif
    const uint32_t e = hle_crc32_tab[0][(c ^ p[len - 1u]) & 0xff];
    *last = e;
    return e ^ (c >> 8);
  }
  uint32_t e = *last;
  for (uint32_t i = 0; i < len; i++) {
    e = hle_ld32(GR(@TAB@u + 4u * ((hle_ld8(GR(buf + i)) ^ c) & 0xffu)));
    c = e ^ (c >> 8);
  }
  *last = e;
  return c; }
""".replace('@TABLES@', _crc_tables()).replace('@TAB@', f'0x{CRC_TABLE:x}'))


# 0x42b0a0 Com_Memcpy(dst, src, count), cdecl (id's prefetching memcpy):
# push ebp/ebx/esi/edi, touch one byte per 32 of the first min(count, 4096)
# (reads only), push edi/esi again, then if count >= 32 (signed) copy
# count & ~31 bytes in 32-byte blocks from the last block down (eight
# dwords each, through EAX/ESI), then the tail forward: 16, 8, 4 bytes as
# dwords, then a word and a byte (3) or a byte (1); pops, ret. The fast
# path: 64 <= count < 2^31, dst and src ranges host-contiguous and disjoint,
# so the copy order does not matter: one memcpy between the pushes and the
# pops (both in program order, so a destination over the saved registers
# or the return address behaves as on x86). EAX ends as the last value the
# x86 loads (a dword, or a word / byte merged into it), ECX as the tail
# count, EDX as dst plus the bytes advanced, flags as the last cmp/and.
# Otherwise (shorter copies, where the checks cost more than they save;
# overlap, count >= 2^31, a wrapping range) the translation, from the
# entry with nothing written.
MEMCPY = HleFunction(0x42b0a0, r"""
const uint32_t E = HLE_REG(0x10);
if (!HLE_SPAN(E - 0x18u, 0x28u)) { HLE_TRANSLATED(0x42b0a0u); return; }
const uint32_t dst = hle_ld32(GR(E + 4u)), src = hle_ld32(GR(E + 8u)), n = hle_ld32(GR(E + 0xcu));
if (n - 0x40u >= 0x7fffffc0u || !HLE_SPAN(dst, n) || !HLE_SPAN(src, n) || !hle_apart(GR(dst), n, GR(src), n)) {
  HLE_TRANSLATED(0x42b0a0u); return; }
HLE_FAST();
const uint32_t edi0 = HLE_REG(0x1c), esi0 = HLE_REG(0x18);
hle_st32(GR(E - 4u), HLE_REG(0x14)); hle_st32(GR(E - 8u), HLE_REG(0xc));
hle_st32(GR(E - 0xcu), esi0); hle_st32(GR(E - 0x10u), edi0);
hle_st32(GR(E - 0x14u), edi0); hle_st32(GR(E - 0x18u), esi0);
memcpy(GR(dst), GR(src), n);
uint32_t eax = HLE_REG(0x0), ecx = n, ebx = src, edx = dst;
if (n >= 0x20u) {   /* blocks: block 0 is copied last, its dword at +0x18 is the last EAX */
  eax = hle_ld32(GR(src + 0x18u));
  ebx += n & ~0x1fu; edx += n & ~0x1fu; ecx = n & 0x1fu;
}
if (ecx >= 0x10u) { eax = hle_ld32(GR(ebx + 0xcu)); ecx -= 0x10u; ebx += 0x10u; edx += 0x10u; }
if (ecx >= 8u) { eax = hle_ld32(GR(ebx + 4u)); ecx -= 8u; ebx += 8u; edx += 8u; }
if (ecx >= 4u) { eax = hle_ld32(GR(ebx)); ecx -= 4u; ebx += 4u; edx += 4u; }
if (ecx >= 2u) {
  eax = (eax & 0xffff0000u) | hle_ld16(GR(ebx));
  if (ecx >= 3u) eax = (eax & 0xffffff00u) | hle_ld8(GR(ebx + 2u));
} else if (ecx == 1u) {
  eax = (eax & 0xffffff00u) | hle_ld8(GR(ebx));
}
/* last flag writer: `and ecx, 0x1f` -> 0 (n a multiple of 32), else cmp ecx, 3 (ecx >= 2) or cmp ecx, 1 */
{
  const int anded = n >= 0x20u && (n & 0x1fu) == 0u;
  const uint32_t b = ecx >= 2u ? 3u : 1u, r = anded ? 0u : ecx - b;
  const uint32_t cf = anded ? 0u : ecx < b;
  const uint32_t of = anded ? 0u : ((ecx ^ b) & (ecx ^ r)) >> 31;
  guest_regs[0x200] = (uint8_t)cf; guest_regs[0x202] = !(__builtin_popcount(r & 0xffu) & 1);
  guest_regs[0x206] = r == 0u; guest_regs[0x207] = r >> 31; guest_regs[0x20b] = (uint8_t)of;
}
HLE_SET(0x0, eax); HLE_SET(0x4, ecx); HLE_SET(0x8, edx);
HLE_SET(0x18, hle_ld32(GR(E - 0x18u)));
HLE_SET(0x1c, hle_ld32(GR(E - 0x14u)));
HLE_SET(0x1c, hle_ld32(GR(E - 0x10u)));
HLE_SET(0x18, hle_ld32(GR(E - 0xcu)));
HLE_SET(0xc, hle_ld32(GR(E - 8u)));
HLE_SET(0x14, hle_ld32(GR(E - 4u)));
HLE_SET(0x10, E);
HLE_RET(0u);
""", 0, '0x42b0a0 Com_Memcpy(dst, src, count)', callsite=False,
    # fnlevel_diff: count 0..600 in three trials of four, dst and src apart
    # one time in two (else anywhere, overlapping too)
    test_setup=r"""
if (rng() % 4u) {
  const uint32_t n = rng() % 4u ? rng() % 200u : rng() % 600u;
  uint32_t d = 0x1000u + rng() % 0x3000u, s2 = 0x5000u + rng() % 0x2000u;
  if (rng() % 2u) s2 = d + (rng() % 64u) - 32u;
  if (rng() % 8u == 0) d = esp - 0x18u - rng() % 64u;
  st32(mem[0], esp + 4u, d); st32(mem[0], esp + 8u, s2); st32(mem[0], esp + 0xcu, n);
}
""")


# 0x480820, register convention: EAX = dst, EDX = a surface (word count2 at
# +4, source indices at +0x1c), CX = base vertex. CX == 0: rep movsd/movsb
# copy (the translation). Otherwise n = (int16)[EDX+4] >> 1 iterations of
# three dwords dst[i] = src[i] + (CX << 16 | CX) (two 16-bit triangle
# indices per dword, carry from the low half included, as the x86 add).
# The fast path (8 <= n: below, the checks cost more than they save; dst
# and src host-contiguous and disjoint): pushes,
# the adds, pops; EAX/ECX end past the arrays, EDX = the addend, ZF = PF = 1,
# SF = OF = 0 (dec esi -> 0), CF from the last `add ecx, 4`.
SURF_INDICES = HleFunction(0x480820, r"""
const uint32_t E = HLE_REG(0x10), dst = HLE_REG(0x0), surf = HLE_REG(0x8), cx = HLE_REG(0x4) & 0xffffu;
/* the x86 reads the surface after its pushes: those must not overlap it */
if (cx == 0u || !HLE_SPAN(E - 8u, 8u) || !HLE_SPAN(surf + 4u, 0x1cu) || !hle_apart(GR(surf + 4u), 0x1cu, GR(E - 8u), 8u)) {
  HLE_TRANSLATED(0x480820u); return; }
const uint32_t src = hle_ld32(GR(surf + 0x1cu)), n = (uint32_t)((int32_t)(int16_t)hle_ld16(GR(surf + 4u)) >> 1);
if (n - 8u >= 0x3ff8u || !HLE_SPAN(dst, 12u * n) || !HLE_SPAN(src, 12u * n)
    || !hle_apart(GR(dst), 12u * n, GR(src), 12u * n) || !hle_apart(GR(dst), 12u * n, GR(E - 8u), 8u)) {
  HLE_TRANSLATED(0x480820u); return; }
HLE_FAST();
hle_st32(GR(E - 4u), HLE_REG(0x18)); hle_st32(GR(E - 8u), HLE_REG(0x1c));
const uint32_t add = cx << 16 | cx;
uint8_t *restrict o = GR(dst);
const uint8_t *restrict i = GR(src);
for (uint32_t j = 0; j < 3u * n; j++) { uint32_t w; memcpy(&w, i + 4u * j, 4); w += add; memcpy(o + 4u * j, &w, 4); }
const uint32_t ecx = src + 12u * n;
HLE_SET(0x0, dst + 12u * n); HLE_SET(0x4, ecx); HLE_SET(0x8, add);
HLE_SET(0x1c, hle_ld32(GR(E - 8u))); HLE_SET(0x18, hle_ld32(GR(E - 4u)));
guest_regs[0x200] = ecx - 4u > 0xfffffffbu; guest_regs[0x202] = 1; guest_regs[0x206] = 1;
guest_regs[0x207] = 0; guest_regs[0x20b] = 0;
HLE_RET(0u);
""", 0, '0x480820 surface indices plus base vertex', callsite=False,
    # fnlevel_diff: a surface at 0x3000 with 1..40 triangle pairs, indices at
    # 0x4000 (or near dst), dst at 0x6000 or over the pushed registers
    test_setup=r"""
if (rng() % 4u) {
  SETR(0x8, 0x3000u); SETR(0x0, rng() % 8u ? 0x6000u + 4u * (rng() % 16u) : esp - 8u - 4u * (rng() % 4u));
  mem[0][0x3004] = (uint8_t)(2u * (1u + rng() % 60u)); mem[0][0x3005] = rng() % 16u == 0 ? 0x80u : 0u;
  st32(mem[0], 0x301cu, rng() % 8u ? 0x4000u : 0x6000u + 4u * (rng() % 32u) - 64u);
  if (rng() % 8u == 0) {   /* the surface over the pushed EDI: the x86 reads the count from it */
    SETR(0x8, esp - 0xcu); SETR(0x1c, 2u * (8u + rng() % 30u)); st32(mem[0], esp + 0x10u, 0x4000u);
    st32(mem[0], esp - 8u, 2u * (8u + rng() % 30u));
  }
}
""")

# 0x429800 BoxOnPlaneSide(mins, maxs, plane) (Quake's x87 version): cdecl,
# mins [ESP+4], maxs [ESP+8], plane [ESP+0xc] (normal at +0, dist at +0xc,
# signbits byte at +0x11). The first call fills a jump table at 0x885e44
# (flag 0x885e40 = 1); then `jmp [signbits*4 + 0x885e44]` picks one of eight
# copies of the same x87 code that differ only in which box corner each
# product reads: component j of dist1 reads mins if signbits bit j is set,
# else maxs, and dist2 the other one. With A..F the six products in program
# order (n0*c0, n0*c0', n1*c1, n1*c1', n2*c2, n2*c2'):
# dist1 = E + (C + A), dist2 = (B + D) + F (FADDP ST(i): ST(i) = ST0 + ST(i)),
# then FCOMP dist1, FCOMP dist2 against the float dist; result
# (dist1 >= dist) + 2 * !(dist2 >= dist) (C0 is set on less or unordered).
# The body checks what the x86 relies on (flag set, signbits < 8, the table
# entry still the case address) and otherwise hands the entry state to the
# translation (the push it already did is redone with the same value).
BOX_ON_PLANE_SIDE = HleFunction(0x429800, r"""
const uint32_t esp = HLE_REG(0x10), ebx0 = HLE_REG(0xc);
hle_st32(GR(esp - 4u), ebx0);                                   /* push ebx */
if (hle_ld32(GR(0x885e40u)) != 1u) HLE_FALLBACK();              /* first call: the table set-up */
const uint32_t plane = hle_ld32(GR(esp + 0xcu)), mins = hle_ld32(GR(esp + 4u)), maxs = hle_ld32(GR(esp + 8u));
const uint32_t sb = hle_ld8(GR(plane + 0x11u));
if (sb >= 8u) HLE_FALLBACK();                                   /* int3 */
const double n0 = HLE_F(plane);
if (hle_ld32(GR(0x885e44u + 4u * sb)) != hle_bops_case[sb]) HLE_FALLBACK();
HLE_FAST();                                               /* the table no longer holds the case */
const uint32_t c0 = sb & 1u ? mins : maxs, c0x = sb & 1u ? maxs : mins;
const uint32_t c1 = sb & 2u ? mins : maxs, c1x = sb & 2u ? maxs : mins;
const uint32_t c2 = sb & 4u ? mins : maxs, c2x = sb & 4u ? maxs : mins;
const double a = n0 * HLE_F(c0);
const double n1 = HLE_F(plane + 4u);
const double b = n0 * HLE_F(c0x);
const double c = n1 * HLE_F(c1 + 4u);
const double n2 = HLE_F(plane + 8u);
const double d = n1 * HLE_F(c1x + 4u);
const double e = n2 * HLE_F(c2 + 8u);
const double bd = b + d;
const double f = n2 * HLE_F(c2x + 8u);
const double ca = c + a;
const double d1 = e + ca;
const double d2 = bd + f;
/* both FCOMPs read dist: no store in between, one load */
const double dist = HLE_F(plane + 0xcu);
const uint32_t ge1 = d1 >= dist;
const uint32_t ge2 = d2 >= dist, nan2 = d2 != d2 || dist != dist, eq2 = d2 == dist;
const uint32_t r = ge1 + 2u * !ge2;
/* last FCOMP: C0 = less or unordered, C2 = unordered, C3 = equal or unordered, C1 = 0 */
guest_regs[0x1090] = (uint8_t)!ge2; guest_regs[0x1091] = 0; guest_regs[0x1092] = (uint8_t)nan2;
guest_regs[0x1093] = (uint8_t)(eq2 | nan2);
{ const uint16_t sw = (uint16_t)(!ge2 << 8 | nan2 << 10 | (eq2 | nan2) << 14); memcpy(guest_regs + 0x10a2, &sw, 2); }
HLE_FPU_IP(0x429a1eu);
/* last flag writer: add cl, ah (0 or 1 plus 0 or 2) */
guest_regs[0x200] = 0; guest_regs[0x202] = r == 0u || r == 3u; guest_regs[0x206] = r == 0u;
guest_regs[0x207] = 0; guest_regs[0x20b] = 0;
HLE_SET(0x0, r); HLE_SET(0x4, r); HLE_SET(0x8, plane);
/* pop ebx reads back the pushed EBX (nothing stored in between): EBX unchanged */
HLE_RET(0u);
""", 6, '0x429800 BoxOnPlaneSide(mins, maxs, plane)',
    support='static const uint32_t hle_bops_case[8] = {0x429888u, 0x4298bbu, 0x4298eeu, 0x429921u, '
            '0x429954u, 0x429987u, 0x4299b7u, 0x4299e7u};',
    # fnlevel_diff: the table set up (15 times in 16) and, independently,
    # the flag (15 in 16); a plane at 0x3000..0x30ff with signbits 0..7 (one
    # in 16 random), its signbits byte over the pushed EBX one in 32;
    # mins/maxs at 0x4000/0x5000 or over the pushed EBX; one table entry in
    # 32 changed. One trial in 2: cancelling boxes (+-2^k components, normals
    # +-1, 0.5, a small dist) so the association of the sums decides sides.
    test_setup=r"""
if (rng() % 8u) {
  static const uint32_t cases[8] = {0x429888u, 0x4298bbu, 0x4298eeu, 0x429921u, 0x429954u, 0x429987u, 0x4299b7u, 0x4299e7u};
  if (rng() % 16u) st32(mem[0], 0x5e40u, 1u);
  if (rng() % 16u) {
    for (unsigned k = 0; k < 8; k++) st32(mem[0], 0x5e44u + 4u * k, cases[k]);
    if (rng() % 32u == 0) st32(mem[0], 0x5e44u + 4u * (rng() % 8u), cases[rng() % 8u]);
  }
  uint32_t plane = 0x3000u + 4u * (rng() % 64u), mn = 0x4000u + 4u * (rng() % 64u), mx = 0x5000u + 4u * (rng() % 64u);
  if (rng() % 16u == 0) mn = esp - 4u - 4u * (rng() % 3u);
  if (rng() % 16u == 0) mx = esp - 4u - 4u * (rng() % 3u);
  if (rng() % 32u == 0) plane = esp - 4u - 4u * (rng() % 4u);
  else if (rng() % 32u == 0) plane = esp - 0x14u - rng() % 4u;
  st32(mem[0], esp + 4u, mn); st32(mem[0], esp + 8u, mx); st32(mem[0], esp + 0xcu, plane);
  if (rng() % 16u && plane >= 0x3000u) mem[0][plane + 0x11u] = (uint8_t)(rng() % 8u);
  if (rng() % 2u == 0) {
    static const float nrm[4] = {1.0f, -1.0f, 1.0f, -0.5f}, small[6] = {0.001f, -0.001f, 0.0005f, 0.0f, 0.25f, -0.0f};
    const int big = 20 + (int)(rng() % 40u);
    for (unsigned j = 0; j < 3; j++) {
      float v = nrm[rng() % 4u]; memcpy(mem[0] + (plane & 0xffffu) + 4u * j, &v, 4);
      for (unsigned q = 0; q < 2; q++) {
        float w = rng() % 2u ? ldexpf(rng() % 2u ? 1.0f : -1.0f, big) : small[rng() % 6u];
        memcpy(mem[0] + ((q ? mx : mn) & 0xffffu) + 4u * j, &w, 4);
      }
    }
    float dd = small[rng() % 6u]; memcpy(mem[0] + (plane & 0xffffu) + 0xcu, &dd, 4);
  } else if (rng() % 4u == 0) memcpy(mem[0] + (plane & 0xffffu) + 0xcu, mem[0] + (mn & 0xffffu) + 4u * (rng() % 3u), 4);
}
""")


UNITS = [
    HleUnit(0x5061b0, (XFORM_POINT_NORMAL,),
            'float matrix helpers [0x5061b0, 0x506310)'),
    HleUnit(0x506dd0, (RIGID_VERTICES_TAIL,), 'rigid x87 vertex loop, tail after the last call'),
    HleUnit(0x5070e0, (SKIN_VERTICES_TAIL, WEIGHTED_VERTICES_TAIL),
            'vertex transforms (SSE; weighted x87), tails after the last call'),
    # The two x87 loops are functions of their own inside the ranges above, units with
    # regenerate.py --fnlevel-starts: the loop belongs to both units that hold it.
    HleUnit(0x506fe0, (RIGID_VERTICES_TAIL,), 'rigid x87 vertex loop, as its own unit'),
    HleUnit(0x507b80, (WEIGHTED_VERTICES_TAIL,), 'weighted x87 vertex loop, as its own unit'),
    HleUnit(0x497dc0, (CRC32,), 'zlib 1.1.4 crc32'),
    HleUnit(0x42b0a0, (MEMCPY,), 'Com_Memcpy'),
    HleUnit(0x480820, (SURF_INDICES,), 'surface indices plus base vertex'),
    HleUnit(0x49aaf0, (INFLATE_FAST,), 'zlib 1.1.4 inflate_fast'),
    HleUnit(0x429800, (BOX_ON_PLANE_SIDE,), 'BoxOnPlaneSide'),
    *cull.UNITS_SP,
    *trace.UNITS_COD1,
    *smodel.UNITS,
]
