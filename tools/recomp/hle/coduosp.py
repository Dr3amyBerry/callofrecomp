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

UNITS = [
    unit(0x50b790, XFORM_POINT_NORMAL),
    # same loop; the matrix index is one word further in the surface: byte [... + 0x54]
    unit(0x50c670, moved(codsp.SKIN_VERTICES_TAIL, 0x5070e0, 0x50c670, 0x1b0,
                         edits=[('GR(ecx + eax + 0x50u)', 'GR(ecx + eax + 0x54u)')])),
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
