"""Collision traces that need not run: entries that ask runtime/trace_cache.c first.

Not a rewrite of the function: when the runtime knows the answer (the same
question to the map, or an object out of reach) the unit returns with it;
otherwise the translated unit runs, and the runtime may note its answer. What
the runtime skips leaves no trace on the dead stack or in the scratch
registers, so fnlevel_diff cannot compare these entries (`runtime=True`);
LIBGL_CR_TRACE=2 compares every skipped call in the running game.
"""
from . import HleFunction, HleUnit

_SUPPORT = r"""
extern int trace_@N@_begin(uint8_t *);
extern void trace_@N@_end(void);
"""
_BODY = r"""
if (trace_@N@_begin(guest_regs)) return;
const uint32_t s = HLE_REG(0x10), ra = hle_ld32(GR(s));
HLE_TRANSLATED(0x@E@u);
if (PC == ra && HLE_REG(0x10) == s + 4u) trace_@N@_end();
"""


def unit(entry, name, doc):
    def text(t):
        return t.replace('@N@', name).replace('@E@', f'{entry:x}')
    return HleUnit(entry, (HleFunction(entry, text(_BODY), 0, f'0x{entry:x} {doc}', support=text(_SUPPORT),
                                       callsite=False, runtime=True),), doc)


WORLD, MODEL = 'CM_BoxTrace: same question again', 'CM_TransformedBoxTrace: object out of reach'
CLIP = 'CG_ClipMoveToEntities: nothing solid within reach'

UNITS_COD1 = [unit(0x41cd60, 'world', WORLD), unit(0x41d3b0, 'model', MODEL)]
UNITS_UO = [unit(0x41e190, 'world', WORLD), unit(0x41e860, 'model', MODEL)]
UNITS_COD1_CGAME = [unit(0x3001e960, 'clip', CLIP)]
UNITS_UO_CGAME = [unit(0x30026080, 'clip', CLIP)]
