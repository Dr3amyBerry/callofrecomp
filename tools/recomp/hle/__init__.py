"""HLE: hand-written native C for hot guest functions, inside fnlevel units.

An HLE unit replaces the body of one fnlevel unit (`<ident>_fnl_<lo>`, same
name and signature, so `fnlevel.patch_chunk_units` and the chunk wrapper keep
working) by a small dispatcher:

    switch (PC) { case <HLE entry>: <hand-written C>; return;
                  default: <ident>_fnl_<lo>_translated(...); }

The translated unit is kept under `<name>_translated` and still runs for every
other entry PC. An HLE entry may also be the return site of a direct call
inside the unit (the code from that call to RET): the translated unit then
enters the HLE where that call resumes (see `apply`).

Contract of each hand-written body (checked by fnlevel_diff --hle against the
pcode2c translation of the same function, on random states):

* the same floating-point operations in the same order and with the same
  operand order as the p-code (x87 in pcode2c's binary64 model: float loads
  widen to double, every FADD/FMUL rounds to double, FSTP m32 rounds to float
  with the host's round-to-nearest; FADDP ST(1),ST0 is p-code
  `ST1 = ST0 + ST1`, FMUL m32 is `ST0 = ST0 * m32`);
  SSE ps lanes as binary32 operations, dst op src);
* guest memory reads and writes in program order, so aliasing between
  inputs and outputs behaves as on x86;
* the same final values of every register the translation writes (GPRs,
  EFLAGS bytes, the FPU last-instruction pointer, Ghidra's return-address
  register 0x284) except the x87 stack slots that the function leaves empty
  (see `excluded_reg_bytes`);
* RET: PC = mem32(ESP), ESP += 4 (+ imm16 for `ret n`).

HLE_FALLBACK() hands the *entry* state to the translation and leaves: in the
unit it runs the translated unit from the entry; in a call-site copy it
returns 0 with PC at the entry, which the calling unit treats as an
exhausted call depth (it writes back its registers and returns, and the
dispatcher runs the callee from its entry: the unit, whose body falls back
again). Exact when what the body did before it cannot change what the x86
code computes from the entry (stores of values the x86 stores again before
it reads anything).

A body may take a fast path guarded by run-time checks (HLE_SPAN,
hle_apart: the ranges it reads are contiguous and disjoint from the ranges
it writes, so loads can be hoisted and stores sunk); when a check fails it
hands the unchanged state, or the exact state at a dispatcher entry of the
unit, to the translation with HLE_TRANSLATED(pc) (in units only, not in
call-site copies).

C emitted here is generic (it names guest registers and offsets, not game
code) and is committed; the translated units it wraps are not.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, replace

# Ghidra x86 register space offsets.
REG = {'eax': 0x0, 'ecx': 0x4, 'edx': 0x8, 'ebx': 0xc, 'esp': 0x10, 'ebp': 0x14, 'esi': 0x18, 'edi': 0x1c}
RET_REG = 0x284     # p-code RET loads the return address into this register first
FPU_IP = 0x10ac     # x87 last-instruction pointer (every x87 instruction writes it)
X87_SLOT = 0x1100   # ST0..ST7 at 0x1100 + 16*k (Ghidra keeps no TOP: pushes rotate the slots)

GR_DEF = '#define GR(a) (guest_mem + (uint32_t)(a))'

# Shared helpers, emitted once per translation unit (guarded).
PRELUDE = r"""#ifndef CODRECOMP_HLE_RT
#define CODRECOMP_HLE_RT
/* HLE helpers (tools/recomp/hle). x87: a float load widens to double exactly
   as pcode2c's f2d(v,4), a float store narrows as d2f(d,4) (round to nearest).
   SSE: hle_v4f lanes are IEEE binary32 operations, which equal pcode2c's
   FLOAT_ADD/FLOAT_MULT on 4-byte operands (binary64 operation, then rounded:
   binary64 holds float products exactly and double rounding of a float sum
   is innocuous). */
/* Four binary32 lanes as plain scalars: GCC vector types let LLVM commute
   the operands of a lane multiply even under -ffp-model=strict, which
   changes the NaN that survives when both operands are NaN (seen with
   mulps at -O2). Scalar lanes keep x86's dst-op-src order; the
   vectorizer may still pack them in a default -O2 build. */
typedef struct { float l[4]; } hle_v4f;
static inline uint32_t hle_ld8(const uint8_t *p) { return *p; }
static inline uint32_t hle_ld16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static inline uint32_t hle_ld32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static inline void hle_st32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
static inline double hle_ldf(const uint8_t *p) { float f; memcpy(&f, p, 4); return (double)f; }
static inline void hle_stf(uint8_t *p, double d) { float f = (float)d; memcpy(p, &f, 4); }
static inline hle_v4f hle_ldv(const uint8_t *p) { hle_v4f v; memcpy(&v, p, 16); return v; }
static inline void hle_stv(uint8_t *p, hle_v4f v) { memcpy(p, &v, 16); }
static inline hle_v4f hle_splat(const uint8_t *p) { float f; memcpy(&f, p, 4); return (hle_v4f){{f, f, f, f}}; }
static inline hle_v4f hle_mulps(hle_v4f a, hle_v4f b) {
    return (hle_v4f){{a.l[0] * b.l[0], a.l[1] * b.l[1], a.l[2] * b.l[2], a.l[3] * b.l[3]}}; }
static inline hle_v4f hle_addps(hle_v4f a, hle_v4f b) {
    return (hle_v4f){{a.l[0] + b.l[0], a.l[1] + b.l[1], a.l[2] + b.l[2], a.l[3] + b.l[3]}}; }
#define HLE_REG(off) hle_ld32(guest_regs + (off))
#define HLE_SET(off, v) hle_st32(guest_regs + (off), (v))
#define HLE_F(a) hle_ldf(GR(a))
#define HLE_STF(a, v) hle_stf(GR(a), (v))
/* RET n: PC = [ESP], ESP += 4 + n, with the p-code return register 0x284. */
#define HLE_RET(n) do { const uint32_t hle_sp = HLE_REG(0x10); const uint32_t hle_ra = hle_ld32(GR(hle_sp)); \
    HLE_SET(0x284, hle_ra); HLE_SET(0x10, hle_sp + 4u + (n)); PC = hle_ra; } while (0)
/* x87 code: the FPU last-instruction pointer the translation leaves. */
#define HLE_FPU_IP(a) HLE_SET(0x10ac, (a))
/* Run-time alias checks of a fast path. HLE_SPAN: guest [a, a+n) is one
   contiguous host range (no 32-bit wrap; in fnlevel_diff, no wrap of the
   folded window), so GR(a + k) == GR(a) + k for k < n. hle_apart: two host
   ranges share no byte (n, m >= 1). */
#define HLE_SPAN(a, n) (GR((uint32_t)(a) + (uint32_t)(n) - 1u) == GR(a) + ((uint32_t)(n) - 1u))
static inline int hle_apart(const uint8_t *p, uint64_t n, const uint8_t *q, uint64_t m) {
    return (uint64_t)((uintptr_t)q - (uintptr_t)p) + (m - 1u) >= n + m - 1u; }
/* CF, PF, ZF, SF, OF of the 32-bit ADD a + b (p-code: AF is not modelled). */
static inline void hle_flags_add(uint8_t *r, uint32_t a, uint32_t b) {
    const uint32_t s = a + b;
    r[0x200] = s < a; r[0x202] = !(__builtin_popcount(s & 0xffu) & 1); r[0x206] = s == 0;
    r[0x207] = s >> 31; r[0x20b] = ((a ^ s) & (b ^ s)) >> 31; }
#endif
#ifndef HLE_FAST
#define HLE_FAST() ((void)0)  /* fnlevel_diff counts fast-path runs */
#endif
#ifndef HLE_HIT
#define HLE_HIT() ((void)0)  /* fnlevel_diff counts HLE runs */
#endif"""


@dataclass(frozen=True)
class HleFunction:
    entry: int
    body: str           # C statements; may use guest_regs, guest_mem, GR, HLE_* helpers; ends with HLE_RET
    x87_depth: int      # deepest x87 stack the code builds (balanced at RET); 0 without x87
    doc: str = ''
    # fnlevel_diff only: C run on the random state of a trial that starts at
    # this entry (regs[0], mem[0], esp, rng(), st32(), SETR(off, v)), so that
    # a guarded fast path sees valid structures and not only random words.
    test_setup: str = ''
    # File-scope C the body uses (helpers, tables), emitted once per
    # translation unit before the body's function (guarded by `name`); it may
    # use GR (defined around it as in the body) and the PRELUDE helpers.
    support: str = ''
    # False: no copy at call sites (fnlevel.py --unit-calls calls the unit
    # instead); needed when the body hands over with HLE_TRANSLATED.
    callsite: bool = True
    # True: the body asks the runtime (host functions), so fnlevel_diff cannot run it.
    runtime: bool = False


@dataclass(frozen=True)
class HleUnit:
    lo: int             # fnlevel unit (guest function) start
    functions: tuple    # HleFunction, entries inside the unit's instruction range
    doc: str = ''

    def entries(self):
        return [f.entry for f in self.functions]


def registry(module):
    """{unit start: HleUnit} of a module ('codsp' ...); {} when it has none."""
    try:
        mod = importlib.import_module(f'{__name__}.{module}')
    except ModuleNotFoundError:
        return {}
    return {u.lo: u for u in mod.UNITS}


def excluded_reg_bytes(unit, slot_bytes=8):
    """[(lo, hi)) register bytes a differential check may ignore after an HLE entry.

    Only x87 slots, and only those the real x86 function leaves *empty*: a
    function that pushes at most d values and pops them all before RET uses
    the physical registers TOP-1 .. TOP-d, which are tagged empty when it
    returns. Ghidra's p-code has no TOP: a push rotates ST0..ST7 down and a
    pop rotates them up, so the translation leaves copies of the caller's
    ST(7-d) in ST(8-d)..ST7, while the HLE leaves those slots untouched. The
    caller's own values ST0..ST(7-d) are the same on both sides and are
    compared. No code can read an empty x87 register without a stack
    underflow (which the translation does not model either), so these slots
    are dead. Nothing else is excluded: GPRs, EFLAGS bytes, FPU words, the
    FPU instruction pointer and memory are compared bit for bit.
    """
    d = max((f.x87_depth for f in unit.functions), default=0)
    return [(X87_SLOT + 16 * k, X87_SLOT + 16 * k + slot_bytes) for k in range(8 - d, 8)]


# The resume branch of a call inside a translated unit: fnl_call(chunk),
# fnl_ucall(unit, guest_regs, guest_mem) or an inlined HLE copy (fnlevel.py).
RESUME = r'if \((\w+\([^()]*\)) && PC == 0x{e:x}u\) \{{[^{{}}]*goto L_{e:x}; \}}'


def _support(ident, f):
    """File-scope lines of f.support, guarded (one copy per translation unit), or []."""
    if not f.support:
        return []
    guard = f'HLE_SUPPORT_{ident.upper()}_{f.entry:X}'
    return [f'#ifndef {guard}', f'#define {guard}', GR_DEF, f.support.strip(chr(10)), '#undef GR', '#endif']


def _function(name, f, head, tail=(), fallback=''):
    """Lines of the C function `name` holding HLE function f's body.

    fallback: the statements HLE_FALLBACK() stands for (hand the unchanged
    entry state to the translation and leave the function)."""
    lines = [f'/* HLE {f.doc} */',
             f'{head} {name}(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {{',
             GR_DEF, f'#define HLE_FALLBACK() do {{ {fallback} }} while (0)',
             '#ifdef __clang__', '#pragma clang fp contract(off)', '#endif', ' HLE_HIT();']
    lines += [' ' + l if l.strip() else l for l in f.body.strip('\n').split('\n')]
    return lines + list(tail) + ['#undef HLE_FALLBACK', '#undef GR', '}']


def callsite_copy(ident, unit, f):
    """(name, lines): HLE function f of `unit` as an inline function returning 1 (None: f.callsite off).

    fnlevel.py --unit-calls calls it where another unit CALLs f.entry (the
    unit's start) instead of calling the unit: it is the code the unit runs
    for that entry. The lines are guarded, so every unit that uses it can
    carry them and a translation unit holds one definition.
    """
    if not f.callsite:
        return None
    if 'HLE_TRANSLATED' in f.body + f.support:
        raise ValueError(f'HLE {f.entry:x}: a call-site copy cannot use HLE_TRANSLATED '
                         f'(callsite=False, or HLE_FALLBACK() with the entry state unchanged)')
    name = f'{ident}_fnl_{unit.lo:x}_hle_{f.entry:x}_cs'
    guard = f'FNL_CS_{name.upper()}'
    return name, [PRELUDE, *_support(ident, f), f'#ifndef {guard}', f'#define {guard}',
                  *_function(name, f, 'static inline __attribute__((always_inline, unused)) int',
                             (' return 1;',), f'PC = 0x{f.entry:x}u; return 0;'),
                  '#endif']


def _calls(ident, body, calls, stubs):
    """HLE_CALL(target, ret) of a body: CALL target with the return address `ret` already pushed and
    every register in guest_regs. The unit of `target` when units call each other (calls holds it), and
    the body goes on only if it came back to `ret`; otherwise PC = target and the function returns: the
    dispatcher runs the callee and resumes the translation at `ret`, as for a call that is too deep.
    HLE_LEAVE(target): always the second way. stubs: fnlevel_diff's {call target: stub} (the test
    module has no other callees)."""
    import re

    def leave(m):
        t = int(m[1], 16)
        return f'{{ PC = 0x{stubs.get(t, t):x}u; return; }}'

    def one(m):
        t, ret = int(m[1], 16), int(m[2], 16)
        if t not in calls:
            return leave(m)
        name = f'{ident}_fnl_{t:x}'
        return (f'{{ extern FNL_UNIT void {name}(uint8_t *restrict, uint8_t *restrict); PC = 0x{t:x}u; '
                f'if (!(fnl_ucall({name}, guest_regs, guest_mem) && PC == 0x{ret:x}u)) return; }}')
    body = re.sub(r'HLE_LEAVE\(0x([0-9a-f]+)\)', leave, body)
    return re.sub(r'HLE_CALL\(0x([0-9a-f]+), 0x([0-9a-f]+)\)', one, body)


def apply(unit_lines, unit_entries, ident, unit, calls=(), stubs=None):
    """(lines, HLE entries wired): the fnlevel unit text with its body behind an HLE dispatcher.

    unit_lines: fnlevel.build_unit's text (`#include`, then the function).
    Only HLE entries that are dispatcher entries of the unit are wired; the
    others can never reach the unit and are dropped.

    Each wired entry becomes `static inline void <name>_hle_<entry>(...)`,
    called from the dispatcher and, for an entry that is the return site of a
    direct call inside the translated unit, also where that call resumes
    (`if (fnl_call(chunk) && PC == entry) { reloads; goto L_entry; }`): there
    every register is in guest_regs (the unit flushes before a direct call),
    so the translated code after the call is replaced by the HLE and a
    return. Other jumps to that address stay translated.

    calls: starts of the units a body may call directly (HLE_CALL, see _calls);
    stubs: fnlevel_diff only.
    """
    import re
    name = f'{ident}_fnl_{unit.lo:x}'
    k = next(i for i, l in enumerate(unit_lines) if f' {name}(' in l and l.rstrip().endswith('{'))
    head = unit_lines[k]
    prefix = head[:head.index(f' {name}(')]
    lines = list(unit_lines)
    lines[k] = head.replace(f' {name}(', f' {name}_translated(', 1)
    wired = [f for f in unit.functions if f.entry in set(unit_entries)]
    # HLE_TRANSLATED(pc): run the translated unit from entry pc (a fast path
    # whose run-time checks fail hands the exact state over to it).
    fns = [PRELUDE, f'{prefix} {name}_translated(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem);',
           f'#define HLE_TRANSLATED(pc) do {{ PC = (pc); {name}_translated(guest_regs, guest_mem); }} while (0)']
    for f in wired:
        fn = f'{name}_hle_{f.entry:x}'
        fns += _support(ident, f)
        g = f if f.callsite else replace(f, body=_calls(ident, f.body, calls, stubs or {}))
        fns += _function(fn, g, 'static inline __attribute__((always_inline)) void', (),
                         f'HLE_TRANSLATED(0x{f.entry:x}u); return;')
        pat = re.compile(RESUME.format(e=f.entry))
        mark = f'PC == 0x{f.entry:x}u)'
        lines = [pat.sub(rf'if (\1 && PC == 0x{f.entry:x}u) {{ {fn}(guest_regs, guest_mem); return; }}', l)
                 if mark in l else l for l in lines]
    fns.append('#undef HLE_TRANSLATED')
    out = lines[:k] + fns + lines[k:] + [
        f'{prefix} {name}(uint8_t *restrict guest_regs, uint8_t *restrict guest_mem) {{', ' switch (PC) {']
    out += [f'  case 0x{f.entry:x}u: {name}_hle_{f.entry:x}(guest_regs, guest_mem); return;' for f in wired]
    out += [f'  default: {name}_translated(guest_regs, guest_mem); return;', ' }', '}', '']
    return out, [f.entry for f in wired]

from . import codsp_anim  # noqa: E402,F401  (skeleton helpers; extends codsp.UNITS)
from . import codsp_save, gamex86_save  # noqa: E402,F401  (save game: zlib deflate, struct RLE; extend codsp/gamex86.UNITS)
from . import codsp_sound  # noqa: E402,F401  (zlib inflate_fast; codsp.py imports INFLATE_FAST from it)
from . import codsp_tc  # noqa: E402,F401  (ComputeTexCoords 0x4f5940 without the avoidable texcoord copy; extends codsp.UNITS)
