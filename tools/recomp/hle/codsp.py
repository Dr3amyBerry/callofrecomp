"""HLE units of CoDSP.exe (Call of Duty 1.5 single player).

Each body is the C equivalent of the x87 code at its entry, operation by
operation (see tools/recomp/hle/__init__.py for the contract). Verified
against the pcode2c translation with

    python tools/recomp/fnlevel_diff.py --pcode <codsp.pcode> --functions 5061b0 \\
        --x87-double-slots --abi-flags --hle codsp --also-default-fp
"""
from pathlib import Path

from . import HleFunction, HleUnit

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

# Matrix rows of 16 bytes at host pointer `mp`, as doubles (float loads widen exactly).
_MATRIX = r"""
const double m00 = hle_ldf(mp), m01 = hle_ldf(mp + 4), m02 = hle_ldf(mp + 8);
const double m10 = hle_ldf(mp + 0x10), m11 = hle_ldf(mp + 0x14), m12 = hle_ldf(mp + 0x18);
const double m20 = hle_ldf(mp + 0x20), m21 = hle_ldf(mp + 0x24), m22 = hle_ldf(mp + 0x28);
const double m30 = hle_ldf(mp + 0x30), m31 = hle_ldf(mp + 0x34), m32 = hle_ldf(mp + 0x38);"""

# XFORM_POINT_NORMAL's operations with P = (px, py, pz), N = (nx, ny, nz): the
# float point (ox, oy, oz) for EDI and normal (rx, ry, rz) for ESI, stored later.
_POINT_NORMAL = r"""
a = py * m10; b = px * m00; a = b + a; b = m20 * pz; a = b + a; a = a + m30; ox = (float)a;
a = py * m11; b = m21 * pz; a = b + a; b = m01 * px; a = b + a; a = a + m31; oy = (float)a;
a = py * m12; b = m22 * pz; a = b + a; b = m02 * px; a = b + a; a = a + m32; oz = (float)a;
a = ny * m10; b = nx * m00; a = b + a; b = nz * m20; a = b + a; rx = (float)a;
a = m01 * nx; b = m21 * nz; a = b + a; b = ny * m11; a = b + a; ry = (float)a;
a = m02 * nx; b = m22 * nz; a = b + a; b = m12 * ny; a = b + a; rz = (float)a;"""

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
@MATRIX@
  const uint8_t *v = in;
  for (uint32_t i = cnt; i; i--, v += 0x18, q1 += 0xc, q2 += 0xc) {
    const double nx = hle_ldf(v), ny = hle_ldf(v + 4), nz = hle_ldf(v + 8);
    const double px = hle_ldf(v + 0xc), py = hle_ldf(v + 0x10), pz = hle_ldf(v + 0x14);
    double a, b;
    float ox, oy, oz, rx, ry, rz;
@POINT_NORMAL@
    hle_stf(q1, ox); hle_stf(q1 + 4, oy); hle_stf(q1 + 8, oz);
    hle_stf(q2, rx); hle_stf(q2 + 4, ry); hle_stf(q2 + 8, rz);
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
    2, '0x506fe0 tail: rigid x87 vertex loop (0x5061b0 per vertex)')

# 0x507b80 (weighted vertices), entered at 0x507c09: the return site of its
# last call (0x42b0a0). base = [[EBX+0xc] + [ESP+0x28] + 0x50] * 64 +
# [[ESP+0x28]+4] + 0x30; for EBP vertex records v ([ESP+0x30], then +0x20 or
# +0x24): CALL 0x5061b0 with N = v, P = v+0x10, M = base + [v+0x1c], outputs
# [EDI] (+12 per vertex) and [EDI+0x68000]; if k = [v+0xc] != 0, [EDI] =
# w0*[EDI] (w0 = [v+0x20]) and for k records of 20 bytes at EBX (x, y, z,
# matrix offset, weight w): [EDI] += ((x,y,z)*M' + row 3) * w, M' = base + offset.
# The fast path needs, once, the outputs (both 12*EBP byte arrays) and the
# stack slots [S-4, S+0x20) contiguous and disjoint; then, per vertex, the
# record, M, the k weight records and their k matrices contiguous and
# disjoint from the outputs (stack stores stay in program order, so reads of
# the stack are exact). A vertex that fails its checks runs exactly from
# the CALL: XFORM_POINT_NORMAL's body, then the translation from 0x507c4c.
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
  const uint8_t *const o1 = GR(edi0), *const o2 = GR(edi0 + 0x68000u);
  uint8_t *q1 = GR(edi0), *q2 = GR(edi0 + 0x68000u);
  uint32_t v = hle_ld32(GR(s + 0x1cu)), edi = edi0, left = cnt, fpu_ip = 0x506242u;
  for (;;) {
    const uint32_t off = hle_ld32(GR(v + 0x1cu)), mb = off + base;
    hle_st32(GR(s - 4u), 0x507c4cu);
    const uint8_t *const vp = GR(v), *const mp = GR(mb);
    uint32_t k = 0u;
    float ox, oy, oz, rx, ry, rz;
    /* everything of the vertex is computed before anything is stored, so a
       failed check can still hand the vertex to the exact path */
    int ok = HLE_SPAN(v, 0x24u) && HLE_SPAN(mb, 0x3cu) && hle_apart(o1, no, vp, 0x24u)
             && hle_apart(o2, no, vp, 0x24u) && hle_apart(o1, no, mp, 0x3cu) && hle_apart(o2, no, mp, 0x3cu);
    if (ok) {
@MATRIX@
      const double nx = hle_ldf(vp), ny = hle_ldf(vp + 4), nz = hle_ldf(vp + 8);
      const double px = hle_ldf(vp + 0x10), py = hle_ldf(vp + 0x14), pz = hle_ldf(vp + 0x18);
      double a, b;
@POINT_NORMAL@
      k = hle_ld32(vp + 0xc);
      if (k != 0u) {
        ok = k <= 0x100000u && HLE_SPAN(ebx, k * 0x14u) && hle_apart(o1, no, GR(ebx), k * 0x14u)
             && hle_apart(o2, no, GR(ebx), k * 0x14u);
        const double w0 = hle_ldf(vp + 0x20);
        ox = (float)(w0 * ox); oy = (float)(w0 * oy); oz = (float)(w0 * oz);
        const uint8_t *wp = GR(ebx);
        for (uint32_t j = k; ok && j; j--, wp += 0x14) {
          const uint32_t mo = hle_ld32(wp + 0xc) + base;
          const uint8_t *const mj = GR(mo);
          if (!HLE_SPAN(mo, 0x3cu) || !hle_apart(o1, no, mj, 0x3cu) || !hle_apart(o2, no, mj, 0x3cu)) {
            ok = 0; break; }
          const double w = hle_ldf(wp + 0x10), x = hle_ldf(wp), y = hle_ldf(wp + 4), z = hle_ldf(wp + 8);
          a = hle_ldf(mj + 0x20) * z; b = hle_ldf(mj + 0x10) * y; a = b + a; b = x * hle_ldf(mj); a = b + a;
          a = a + hle_ldf(mj + 0x30); a = a * w; a = a + ox; ox = (float)a;
          a = hle_ldf(mj + 4) * x; b = hle_ldf(mj + 0x24) * z; a = b + a; b = hle_ldf(mj + 0x14) * y; a = b + a;
          a = a + hle_ldf(mj + 0x34); a = a * w; a = a + oy; oy = (float)a;
          a = hle_ldf(mj + 8) * x; b = hle_ldf(mj + 0x28) * z; a = b + a; b = hle_ldf(mj + 0x18) * y; a = b + a;
          a = a + hle_ldf(mj + 0x38); a = a * w; a = a + oz; oz = (float)a;
        }
      }
    }
    if (!ok) {
      /* registers at the CALL 0x5061b0 (0x507c47), after its push */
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
    hle_stf(q2, rx); hle_stf(q2 + 4, ry); hle_stf(q2 + 8, rz);
    hle_stf(q1, ox); hle_stf(q1 + 4, oy); hle_stf(q1 + 8, oz);
    if (k == 0u) {
      v += 0x20u; fpu_ip = 0x506242u;
    } else {
      ebx += k * 0x14u; v += 0x24u; fpu_ip = 0x507cefu;
    }
    edi += 0xcu; q1 += 0xc; q2 += 0xc;
    hle_st32(GR(s + 0x1cu), v);
    hle_st32(GR(s + 0x14u), --left);
    if (!left) break;
  }
  eax = 0u; ecx = 0u;
  HLE_FPU_IP(fpu_ip);
}
@EPILOGUE@
""".replace('@MATRIX@', _MATRIX).replace('@POINT_NORMAL@', _POINT_NORMAL).replace('@EPILOGUE@', _EPILOGUE)
   .replace('@XFORM@', XFORM_POINT_NORMAL.body), 3, '0x507b80 tail: weighted x87 vertex loop (0x5061b0 per vertex)',
    # fnlevel_diff: 1..6 vertex records at 0x4000 (k = 0..2 weights, matrix
    # offsets 0..3 * 64), weight records at 0x5000, matrices at 0x3000 + 64*b,
    # outputs at 0x1400.. (and 0x9400.. folded); one trial in four makes a
    # vertex or weight matrix overlap the outputs (the exact path).
    test_setup=r"""
const uint32_t s = esp + 0x14u, n = 1u + rng() % 6u, edi = 0x1400u + 4u * (rng() % 64u), b = rng() % 4u;
SETR(0x14, n); SETR(0x1c, edi); SETR(0xc, 0x2000u); SETR(0x18, 0x2300u);
st32(mem[0], 0x200cu, 0x100u); st32(mem[0], esp + 0x28u, 0x2100u); mem[0][0x2250] = (uint8_t)b;
st32(mem[0], 0x2104u, 0x3000u - 0x30u); st32(mem[0], 0x2318u, 0x5000u); st32(mem[0], s + 0x1cu, 0x4000u);
uint32_t v = 0x4000u, w = 0x5000u;
for (uint32_t i = 0; i < n; i++) {
  const uint32_t k = rng() % 3u;
  st32(mem[0], v + 0xcu, k); st32(mem[0], v + 0x1cu, 64u * (rng() % 4u));
  for (uint32_t j = 0; j < k; j++, w += 0x14u) st32(mem[0], w + 0xcu, 64u * (rng() % 4u));
  v += k ? 0x24u : 0x20u;
}
const uint32_t alias = rng() % 8u, base = 0x3000u + 64u * b;
if (alias == 0) st32(mem[0], 0x4000u + 0x1cu + (rng() % 2u) * 0x20u, edi + 0xcu - base);
if (alias == 1) st32(mem[0], 0x5000u + 0xcu + (rng() % 3u) * 0x14u, edi - 8u - base);
""")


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
# exits as the x86 does, and the loop in two ways over the same state:
# hle_zf_engine (fast: see its comment) from the top of the loop for as long
# as every symbol is bounded, then the x86 loop transcribed (_X: every guest
# memory access where the x86 makes it, frame slots in guest memory) from
# the top of the loop where the engine stopped (an end-of-block code ends
# every deflate block there). The transcription and the exits are those of
# the 2026-12-24 attempt (.local/builds/agent-zlib), verified then.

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
/* The fast loop of inflate_fast, from L50 (the top of its do-while) with
   st = {k (EAX), b (EDX), p (EBP), q (EDI)} as the x86 has them there.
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
  const int rc = hle_zf_loop(guest_mem, &z, &cx, qlim, plim);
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
    HleUnit(0x497dc0, (CRC32,), 'zlib 1.1.4 crc32'),
    HleUnit(0x42b0a0, (MEMCPY,), 'Com_Memcpy'),
    HleUnit(0x480820, (SURF_INDICES,), 'surface indices plus base vertex'),
    HleUnit(0x49aaf0, (INFLATE_FAST,), 'zlib 1.1.4 inflate_fast'),
    HleUnit(0x429800, (BOX_ON_PLANE_SIDE,), 'BoxOnPlaneSide'),
]
