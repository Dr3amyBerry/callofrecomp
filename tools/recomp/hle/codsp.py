"""HLE units of CoDSP.exe (Call of Duty 1.5 single player).

Each body is the C equivalent of the x87 code at its entry, operation by
operation (see tools/recomp/hle/__init__.py for the contract). Verified
against the pcode2c translation with

    python tools/recomp/fnlevel_diff.py --pcode <codsp.pcode> --functions 5061b0 \\
        --x87-double-slots --abi-flags --hle codsp --also-default-fp
"""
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

UNITS = [
    HleUnit(0x5061b0, (XFORM_POINT_NORMAL,),
            'float matrix helpers [0x5061b0, 0x506310)'),
    HleUnit(0x5070e0, (SKIN_VERTICES_TAIL,), 'vertex transform, tail after the last call'),
]
