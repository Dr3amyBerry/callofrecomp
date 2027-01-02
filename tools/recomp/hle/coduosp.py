"""HLE units of CoDUOSP.exe (United Offensive 1.51 single player).

These functions are the same machine code as in CoDSP.exe (assembler or library
objects the newer compiler did not touch), so their bodies are the ones of
codsp*.py with the addresses moved. `moved` refuses a body that names an
address of CoD 1.5 without a translation. Verified like any other HLE:

    python tools/recomp/fnlevel_diff.py --pcode <coduosp.pcode> --functions 49f7a0 \\
        --x87-double-slots --abi-flags --hle coduosp --also-default-fp
"""
import dataclasses
import re

from . import HleUnit
from . import coduosp_tc, cull, smodel, trace
from . import codsp, codsp_anim

IMAGE = range(0x400000, 0x1c00000)  # CoDSP.exe in memory: constants here are addresses unless kept


def moved(f, lo, new_lo, size, data=None, keep=(), edits=()):
    """HleFunction f with its code [lo, lo + size) at new_lo and `data` = {old: new} addresses.

    edits: (old text, new text) for the few instructions that differ, applied first."""
    data = data or {}

    def address(m):
        a = int(m[1], 16)
        if a not in IMAGE or a in keep or m[0] in done:
            return m[0]
        if lo <= a < lo + size:
            return f'0x{a - lo + new_lo:x}{m[2]}'
        return f'0x{data[a]:x}{m[2]}'  # KeyError: an address without a translation

    text, done = {}, set()
    for field in ('body', 'support', 'test_setup'):
        t = getattr(f, field)
        for old, new in edits:
            if old in t:
                t = t.replace(old, new)
                done |= {x for x in re.findall(r'0x[0-9a-fA-F]+u?', new)}
        text[field] = re.sub(r'\b0x([0-9a-fA-F]+)(u?)\b', address, t)
    entry = f.entry - lo + new_lo
    return dataclasses.replace(f, entry=entry, doc=re.sub('0x[0-9a-f]+', f'0x{entry:x}', f.doc, count=1), **text)


def unit(lo, *functions):
    return HleUnit(lo, functions, functions[0].doc)


# 0x5061b0 with one more instruction in front: P comes from the stack, `mov edx, [esp + 4]`.
XFORM_POINT_NORMAL = dataclasses.replace(
    moved(codsp.XFORM_POINT_NORMAL, 0x5061b0 - 4, 0x50b790, 0xa0,
          edits=[('p = HLE_REG(0x8);', 'p = hle_ld32(GR(HLE_REG(0x10) + 4u));'),
                 ('double a, b;', 'double a, b;\nHLE_SET(0x8, p);')]),
    entry=0x50b790, doc='0x50b790 point+normal times matrix')


def rewritten(text, *edits):
    """text with every (old, new) applied; old must occur (all its occurrences change)."""
    for old, new in edits:
        if old not in text:
            raise ValueError(f'not in the CoD 1.5 body: {old}')
        text = text.replace(old, new)
    return text


# 0x50c580 (rigid vertices), entered at 0x50c603, the return site of its last
# call: the loop of codsp.RIGID_VERTICES_TAIL with the newer compiler's
# registers and stack. The matrix stays in EAX; P is pushed for the CALL, so
# the slots are [S-8, S+0x20): [S-8] return address, [S-4] P, [S+0x10] output;
# [S+0x1c] keeps EDI * 12 (written before the loop). Normals 0x340000 further.
RIGID_VERTICES_TAIL = dataclasses.replace(
    codsp.RIGID_VERTICES_TAIL, entry=0x50c603,
    doc='0x50c580 tail: rigid x87 vertex loop (0x50b790 per vertex)',
    body=rewritten(
        codsp.RIGID_VERTICES_TAIL.body,
        ('0x50u', '0x54u'), ('0x68000u', '0x340000u'), ('0x507063u', '0x50c603u'), ('0x506242u', '0x50b826u'),
        ('HLE_SPAN(s - 4u, 0x24u)', 'HLE_SPAN(s - 8u, 0x28u)'), ('k = GR(s - 4u)', 'k = GR(s - 8u)'),
        ('k, 0x24u', 'k, 0x28u'),
        ('HLE_FAST();\n  hle_st32(GR(s + 0x14u), m);',
         'HLE_FAST();\n  hle_st32(GR(s + 0x1cu), HLE_REG(0x1c) * 12u);'),
        ('hle_st32(GR(s - 4u), 0x5070bau);',
         'hle_st32(GR(s - 8u), 0x50c64bu); hle_st32(GR(s - 4u), ebp0 + ni - 0xcu);'),
        ('  hle_st32(GR(s + 0x1cu), 0u);\n', ''),
        ('eax = 0u; ecx = ebp0', 'eax = m; ecx = ebp0'),
        ('  hle_st32(GR(s + 0x14u), m);\n  ecx = m;', '  ecx = (ecx << 6) + edx; eax = m;')))

# 0x50d150 (weighted vertices), entered at 0x50d1d7, the return site of its
# last call: the loop of codsp.WEIGHTED_VERTICES_TAIL. Differences: the count
# stays in EBP, P is pushed for the CALL, the slots are [S-8, S+0x1c) ([S-8]
# return address, [S-4] P, [S+0x10] base, [S+0x18] vertex record), a weight
# record adds y before z, EAX ends as the last matrix address, EDX as 0, the
# last pop loads ECX with the base and the flags are those of `dec ebp` after
# `add edi, 0xc`.
WEIGHTED_VERTICES_TAIL = dataclasses.replace(
    codsp.WEIGHTED_VERTICES_TAIL, entry=0x50d1d7,
    doc='0x50d150 tail: weighted x87 vertex loop (0x50b790 per vertex)',
    body=rewritten(
        codsp.WEIGHTED_VERTICES_TAIL.body,
        (codsp.XFORM_POINT_NORMAL.body, XFORM_POINT_NORMAL.body),
        ('0x50u', '0x54u'), ('0x68000u', '0x340000u'), ('0x507c09u', '0x50d1d7u'), ('0x506242u', '0x50b826u'),
        ('0x507cefu', '0x50d2b8u'), ('e + 0x28u', 'e + 0x24u'),
        ('HLE_SPAN(s - 4u, 0x24u)', 'HLE_SPAN(s - 8u, 0x24u)'), ('GR(s - 4u), 0x24u', 'GR(s - 8u), 0x24u'),
        ('sk = GR(s - 4u)', 'sk = GR(s - 8u)'),
        ('edx = base;\nif (cnt != 0u) {\n  hle_st32(GR(s + 0x14u), cnt);', 'edx <<= 6;\nuint32_t cf = 0u;\nif (cnt != 0u) {'),
        ('uint32_t v = hle_ld32(GR(s + 0x1cu)), edi', 'uint32_t v = hle_ld32(GR(s + 0x18u)), pv = v, edi'),
        ('if (mb != cmb) {', 'eax = mb;\n      if (mb != cmb) {'),
        ('if (mo != cwb) {', 'eax = mo;\n          if (mo != cwb) {'),
        ('a = n20 * z; b = n10 * y; a = b + a;', 'a = n10 * y; b = n20 * z; a = b + a;'),
        ('B = n2 * hle_dup2(z); A = B + A; B = n1 * hle_dup2(y);', 'B = n1 * hle_dup2(y); A = B + A; B = n2 * hle_dup2(z);'),
        ('hle_st32(GR(s - 4u), 0x507c4cu); hle_st32(GR(s + 0x1cu), v); hle_st32(GR(s + 0x14u), left);',
         'if (left != cnt) { hle_st32(GR(s - 4u), pv + 0x10u); hle_st32(GR(s - 8u), 0x50d21au); hle_st32(GR(s + 0x18u), v); }'),
        ('mb = off + base;\n', 'mb = off + base;\n      hle_st32(GR(s - 4u), v + 0x10u); hle_st32(GR(s - 8u), 0x50d21au);\n'),
        ('HLE_SET(0x10, s - 4u); HLE_SET(0x14, cnt);', 'HLE_SET(0x10, s - 8u); HLE_SET(0x14, left);'),
        ('0x507c4cu', '0x50d21au'),
        ('    if (k == 0u) {\n      v += 0x20u;', '    pv = v; cf = edi > 0xfffffff3u;\n    if (k == 0u) {\n      v += 0x20u;'),
        ('hle_st32(GR(s - 4u), 0x50d21au); hle_st32(GR(s + 0x1cu), v); hle_st32(GR(s + 0x14u), 0u);\n  eax = 0u; ecx = 0u;',
         'hle_st32(GR(s - 8u), 0x50d21au); hle_st32(GR(s - 4u), pv + 0x10u); hle_st32(GR(s + 0x18u), v);\n  edx = 0u;'),
        ('uint32_t ecx = hle_ld32(GR(ebx0', 'const uint32_t ecx = hle_ld32(GR(ebx0'),
        (codsp._EPILOGUE, """
HLE_SET(0x0, eax); HLE_SET(0x4, base); HLE_SET(0x8, edx);
HLE_SET(0x1c, hle_ld32(GR(s))); HLE_SET(0x18, hle_ld32(GR(s + 4u)));
HLE_SET(0x14, hle_ld32(GR(s + 8u))); HLE_SET(0xc, hle_ld32(GR(s + 0xcu)));
guest_regs[0x200] = (uint8_t)cf; guest_regs[0x202] = 1; guest_regs[0x206] = 1;
guest_regs[0x207] = 0; guest_regs[0x20b] = 0;
HLE_SET(0x10, s + 0x14u);
HLE_RET(0u);""")),
    test_setup=rewritten(codsp.WEIGHTED_VERTICES_TAIL.test_setup,
                         ('0x2250', '0x2254'), ('esp + 0x28u', 'esp + 0x24u'), ('s + 0x1cu', 's + 0x18u')))

UNITS = [
    *cull.UNITS_UO,
    *trace.UNITS_UO,
    *smodel.UNITS_UO,
    *coduosp_tc.UNITS,
    unit(0x50b790, XFORM_POINT_NORMAL),
    unit(0x50c580, RIGID_VERTICES_TAIL),
    unit(0x50d150, WEIGHTED_VERTICES_TAIL),
    # same loop; the matrix index is one word further in the surface: byte [... + 0x54]
    unit(0x50c670, moved(codsp.SKIN_VERTICES_TAIL, 0x5070e0, 0x50c670, 0x1b0,
                         edits=[('GR(ecx + eax + 0x50u)', 'GR(ecx + eax + 0x54u)')]),
         WEIGHTED_VERTICES_TAIL),  # 0x50d150 lies in its Ghidra body too
    unit(0x42c4f0, moved(codsp.MEMCPY, 0x42b0a0, 0x42c4f0, 0x130)),
    unit(0x42aa90, moved(codsp.BOX_ON_PLANE_SIDE, 0x429800, 0x42aa90, 0x250,
                         {0x885e40: 0x893480, 0x885e44: 0x893484})),
    unit(0x49f7a0, moved(codsp.INFLATE_FAST, 0x49aaf0, 0x49f7a0, 0x3b0,
                         {0x564be0: 0x57b390, 0x54ee54: 0x550f9c, 0x54ee6c: 0x550fb4}, keep=(0x1000000,))),
    unit(0x53ad78, moved(codsp_anim.FTOL, 0x52e218, 0x53ad78, 0x80)),
    # fcom became fld, fld st(1), fucompp: the code after it is 0x471e away, not 0x4720
    unit(0x47a4a0, dataclasses.replace(
        moved(codsp_anim.QUAT_TO_AXIS, 0x475d80, 0x475d80 + 0x471e, 0x120,
              {0x55b580: 0x568238, 0x55b584: 0x56823c, 0x55b624: 0x5682ec}),
        entry=0x47a4a0, doc='0x47a4a0 quaternion to 3x4 matrix')),
]
