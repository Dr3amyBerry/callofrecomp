"""HLE of ComputeTexCoords in CoDUOSP.exe (0x4faa00): codsp_tc.py with the addresses moved.

Same source code as 0x4f5940 of CoD 1.5, compiled with EBX and ESI exchanged,
the two frame locals likewise, and 0x100000 bytes per bundle instead of
0x20000. What codsp_tc.py relies on holds here too (2027-01-01): 0x3e59820 is
named only by this function and by the registration in RB_StageIteratorGeneric
(0x4fb29a), no later bundle's buffer is named anywhere, and the table 0x3e59800
has the same sixteen readers; 0x4faeb0 and the registration are instruction for
instruction those of CoD 1.5. Checked by hle_tc_diff.py --game uo.
"""
import dataclasses
import re

from . import HleUnit, codsp_tc

ENTRY = 0x4faa00
# CoD 1.5 address -> United Offensive
DATA = {
    0x11e075c: 0x26ff15c,  # fast path flag
    0x17f0c88: 0x4699848,  # tess.numVertexes
    0x17f0c70: 0x4699830,  # tess.shader
    0x15349a0: 0x47bce98,  # qglTexCoordPointer
    0x15345a4: 0x47bdee4,  # client active texture shadow
    0x1670c40: 0x3a99800, 0x1650c40: 0x3999800,  # tess.texCoords[0], [1]
    0x16e8c60: 0x3e59820, 0x16e8c40: 0x3e59800,  # svars.texcoords, svars.texcoordsPtr
}
CODE = {0x4f5940: 0x4faa00, 0x4f5b96: 0x4fac52, 0x4f5ccc: 0x4fad70,
        0x4f5cc2: 0x4fad67, 0x4f59c0: 0x4faa82, 0x4f598a: 0x4faa4a}
EDITS = [
    ('hle_st32(GR(E - 4u), 0x16e8c60u); hle_st32(GR(E - 8u), S + 0xacu);',
     'hle_st32(GR(E - 8u), 0x16e8c60u); hle_st32(GR(E - 4u), S + 0xacu);'),
    ('HLE_SET(0xc, 0x16e8c60u); HLE_SET(0x14, 0x16e8c40u);\nHLE_SET(0x18, S + 0xacu);',
     'HLE_SET(0x18, 0x16e8c60u); HLE_SET(0x14, 0x16e8c40u);\nHLE_SET(0xc, S + 0xacu);'),
    ('hle_st32(GR(E - 4u), 0x16e8c60u + 0x20000u * K); hle_st32(GR(E - 8u), S + 0xacu + 0xc8u * K);',
     'hle_st32(GR(E - 8u), 0x16e8c60u + 0x20000u * K); hle_st32(GR(E - 4u), S + 0xacu + 0xc8u * K);'),
]


def port(data=None):
    """COMPUTE_TEXCOORDS at 0x4faa00; `data` replaces DATA (hle_tc_diff.py folds other addresses)."""
    table = {**CODE, **(data or DATA)}

    def moved(text):
        def address(m):
            a = int(m[1], 16)
            return f'0x{table[a]:x}{m[2]}' if a >= 0x400000 else m[0]  # KeyError: no translation
        code = re.sub(r'/\*.*?\*/', '', text, flags=re.S)  # the comments name addresses of CoD 1.5
        return re.sub(r'\b0x([0-9a-f]+)(u?)\b', address, code).replace('0x20000u', '0x100000u')

    f, body = codsp_tc.COMPUTE_TEXCOORDS, codsp_tc.COMPUTE_TEXCOORDS.body
    for old, new in EDITS:
        if body.count(old) != 1:
            raise ValueError(f'not once in the CoD 1.5 body: {old}')
        body = body.replace(old, new)
    return dataclasses.replace(f, entry=ENTRY, body=moved(body), support=moved(f.support),
                               doc=f.doc.replace('0x4f5940', f'0x{ENTRY:x}'))


COMPUTE_TEXCOORDS = port()
UNITS = [HleUnit(ENTRY, (COMPUTE_TEXCOORDS,), 'ComputeTexCoords (tess.texCoords -> svars.texcoords)')]
