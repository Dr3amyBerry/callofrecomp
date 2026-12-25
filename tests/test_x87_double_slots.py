"""pcode2c --x87-double-slots: compiled differential against binary80 slots.

The reference is the default translation (ST0..ST7 and 10-byte temporaries
hold Intel binary80). The candidate is the same p-code with
--x87-double-slots (binary64 slots). Both run from the same random guest
state; a candidate slot starts as f2d(<reference slot>, 10). At every exit
all guest registers and guest memory are compared bit for bit, the x87 slots
through the common representation d2f(f2d(slot)): what any later float read
returns. Raw binary80 that reaches guest memory (FSTP m80, FSAVE) is compared
exactly. Initial binary80 values are canonical (d2f of a quiet binary64), the
documented exactness domain: see test_documented_differences.

Real CoDSP functions (heavy renderer/skinning x87 code) use the
fnlevel_diff module construction (callees replaced by stubs), production
pcode2c flags, -O0 and -O2 -ffp-model=strict.
"""
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/recomp"))
sys.path.insert(0, str(ROOT / "tests"))
import pcode2c  # noqa: E402
from x87_virtual_stack import SLOTS  # noqa: E402
from test_module_flag_liveness import find_cc  # noqa: E402

PE = SimpleNamespace(imports=lambda: [], exports=lambda: [], image_base=0x400000,
                     size_of_image=0x400000, entry_rva=0)
USEROPS = {1: 'fsin', 2: 'fcos', 3: 'fpatan', 4: 'fscale', 5: 'f2xm1', 6: 'log2', 7: 'fptan'}
CODSP_PCODE = Path(os.environ.get("X87_DOUBLE_SLOTS_PCODE",
                                  ROOT / ".local/builds/x87dbl/codsp.pcode"))
# Heavy x87 renderer/skinning functions of the TECNO profile; 0x507c80 is the
# loop inside 0x5070e0's Ghidra range (its own function entry when split).
CODSP_FUNCTIONS = (0x5070e0, 0x5061b0, 0x5065e0, 0x4fcae0, 0x507c80)


def st(k):
    return ('r', SLOTS[k], 10)


def c(v, n=4):
    return ('c', v, n)


SPACE = ('c', 0x1a1, 8)
PUSH = [('COPY', ('u', 0x100, 10), [st(7)])] + [('COPY', st(k + 1), [st(k)]) for k in range(6, -1, -1)] + [
    ('COPY', st(0), [('u', 0x100, 10)])]
POP = [('COPY', st(k), [st(k + 1)]) for k in range(7)]
M32 = (0x100, 0x104, 0x108, 0x10c)
M64 = (0x200, 0x208, 0x210)
M80 = (0x300, 0x310, 0x320, 0x330)
SAVE = 0x400  # FSAVE image: ST(k) raw at SAVE + 0x1c + 10k
OUT = (0x600, 0x640, 0x680)  # scratch stores


def fxch(k):
    return [('COPY', ('u', 0x200, 10), [st(0)]), ('COPY', st(0), [st(k)]), ('COPY', st(k), [('u', 0x200, 10)])]


def build_program(rng, count=40, calls=True):
    """Random instructions in the exact p-code shapes Ghidra emits for x87."""
    base = 0x1000
    regs = [0x10, 0x18, 0x20, 0x28]
    insns = []

    def target(k):
        # Forward, rarely into an earlier chunk (the harness counts chunk
        # steps; a backward goto inside one chunk would spin), else leave.
        back = list(range(0, (k // 8) * 8))
        r = rng.random()
        if back and r < 0.08:
            return base + rng.choice(back)
        if k + 1 < count and r < 0.85:
            return base + rng.randrange(k + 1, count)
        return 0x7000

    for k in range(count):
        roll = rng.random()
        r4 = ('r', rng.choice(regs), 4)
        if roll < 0.08:    # FILD r32
            ops = PUSH + [('INT2FLOAT', st(0), [r4])]
        elif roll < 0.14:  # FLD m32
            ops = PUSH + [('LOAD', ('u', 0x300, 4), [SPACE, c(rng.choice(M32))]),
                          ('FLOAT2FLOAT', st(0), [('u', 0x300, 4)])]
        elif roll < 0.18:  # FLD m64
            ops = PUSH + [('LOAD', ('u', 0x308, 8), [SPACE, c(rng.choice(M64))]),
                          ('FLOAT2FLOAT', st(0), [('u', 0x308, 8)])]
        elif roll < 0.21:  # FLD m80 through a register pointer (LOAD u10; COPY)
            ops = PUSH + [('LOAD', ('u', 0x320, 10), [SPACE, c(rng.choice(M80))]),
                          ('COPY', st(0), [('u', 0x320, 10)])]
        elif roll < 0.23:  # FLD tbyte [abs] (COPY from a 10-byte RAM varnode)
            ops = PUSH + [('COPY', st(0), [('m', rng.choice(M80), 10)])]
        elif roll < 0.26:  # FSTP m80 (COPY u10; STORE; pop)
            ops = [('COPY', ('u', 0x330, 10), [st(0)]),
                   ('STORE', None, [SPACE, c(rng.choice(OUT)), ('u', 0x330, 10)])] + POP
        elif roll < 0.28:  # FST m32 / FSTP m64
            ops = [('FLOAT2FLOAT', ('u', 0x340, 4), [st(rng.randrange(2))]),
                   ('STORE', None, [SPACE, c(OUT[0] + 4 * rng.randrange(4)), ('u', 0x340, 4)]),
                   ('FLOAT2FLOAT', ('u', 0x348, 8), [st(0)]),
                   ('STORE', None, [SPACE, c(OUT[1] + 8 * rng.randrange(4)), ('u', 0x348, 8)])] + POP
        elif roll < 0.31:  # FISTP m32 (ROUND; pop; TRUNC; STORE) / FIST via TRUNC
            ops = [('ROUND', ('u', 0x350, 10), [st(0)])] + POP + [
                ('TRUNC', ('u', 0x360, 4), [('u', 0x350, 10)]),
                ('STORE', None, [SPACE, c(OUT[2]), ('u', 0x360, 4)]),
                ('TRUNC', ('r', rng.choice(regs), 4), [st(0)])]
        elif roll < 0.36:
            ops = fxch(rng.randrange(1, 8))
        elif roll < 0.48:  # arithmetic between stack slots
            a, b = rng.randrange(8), rng.randrange(8)
            mn = rng.choice(['FLOAT_ADD', 'FLOAT_MULT', 'FLOAT_SUB', 'FLOAT_DIV'])
            ops = [(mn, st(a), [st(a), st(b)])]
        elif roll < 0.53:  # FMUL/FADD/FSUBR m32 through a 10-byte temporary
            mn = rng.choice(['FLOAT_ADD', 'FLOAT_MULT', 'FLOAT_SUB', 'FLOAT_DIV'])
            t = ('u', 0x370, 10)
            ops = [('LOAD', ('u', 0x380, 4), [SPACE, c(rng.choice(M32))]),
                   ('FLOAT2FLOAT', t, [('u', 0x380, 4)]),
                   (mn, st(0), [st(0), t] if rng.random() < 0.7 else [t, st(0)])]
        elif roll < 0.56:  # FADD m64
            t = ('u', 0x390, 10)
            ops = [('LOAD', ('u', 0x3a0, 8), [SPACE, c(rng.choice(M64))]),
                   ('FLOAT2FLOAT', t, [('u', 0x3a0, 8)]),
                   ('FLOAT_ADD', st(0), [st(0), t])]
        elif roll < 0.59:  # FADDP
            ops = [('FLOAT_ADD', st(1), [st(1), st(0)])] + POP
        elif roll < 0.62:  # FCOMP m32 + FNSTSW-like flag use
            t = ('u', 0x3b0, 10)
            ops = [('LOAD', ('u', 0x3c0, 4), [SPACE, c(rng.choice(M32))]),
                   ('FLOAT2FLOAT', t, [('u', 0x3c0, 4)]),
                   ('FLOAT_NAN', ('u', 0x3d0, 1), [st(0)]), ('FLOAT_NAN', ('u', 0x3d1, 1), [t]),
                   ('BOOL_OR', ('r', 0x72, 1), [('u', 0x3d0, 1), ('u', 0x3d1, 1)]),
                   ('FLOAT_LESS', ('r', 0x73, 1), [st(0), t]),
                   ('FLOAT_EQUAL', ('r', 0x74, 1), [st(0), t])] + POP
        elif roll < 0.64:  # FUCOMI ST0, STk
            k2 = rng.randrange(1, 8)
            ops = [('FLOAT_NAN', ('r', 0x75, 1), [st(k2)]), ('FLOAT_LESS', ('r', 0x76, 1), [st(0), st(k2)]),
                   ('FLOAT_NOTEQUAL', ('r', 0x77, 1), [st(0), st(k2)]),
                   ('FLOAT_LESSEQUAL', ('r', 0x78, 1), [st(k2), st(0)])]
        elif roll < 0.67:  # FCHS / FABS / FSQRT / FRNDINT / FLOAT2FLOAT 10->10
            mn = rng.choice(['FLOAT_NEG', 'FLOAT_ABS', 'FLOAT_SQRT', 'ROUND', 'FLOAT_CEIL',
                             'FLOAT_FLOOR', 'FLOAT2FLOAT'])
            ops = [(mn, st(0), [st(rng.randrange(2))])]
        elif roll < 0.69:  # raw bits of a slot: exponent word into an integer register
            ops = [('SUBPIECE', ('u', 0x3e0, 2), [st(rng.randrange(8)), c(8)]),
                   ('COPY', ('r', 0x62, 2), [('u', 0x3e0, 2)]),
                   ('SUBPIECE', ('r', 0x80, 8), [st(rng.randrange(8)), c(0)])]
        elif roll < 0.71:  # 10-byte non-x87 register (keeps raw bits) both ways
            ops = ([('COPY', ('r', 0x30 + 16 * rng.randrange(2), 10), [st(0)])] + POP
                   if rng.random() < 0.5 else PUSH + [('COPY', st(0), [('r', 0x30 + 16 * rng.randrange(2), 10)])])
        elif roll < 0.73:  # FSAVE (+FINIT words) / FRSTOR: raw slots to and from RAM
            if rng.random() < 0.5:
                ops = [('STORE', None, [SPACE, c(SAVE + 0x1c + 10 * j), st(j)]) for j in range(8)]
                ops += [('COPY', ('r', 0x10a2, 2), [c(0, 2)])]
            else:
                ops = [('LOAD', st(j), [SPACE, c(SAVE + 0x1c + 10 * j)]) for j in range(8)]
        elif roll < 0.77 and calls:  # transcendental CALLOTHERs (not virtual-stack eligible)
            name = rng.choice(list(USEROPS))
            nargs = 2 if USEROPS[name] in ('fpatan', 'fscale') else 1
            outv = st(rng.randrange(2)) if rng.random() < 0.7 else ('u', 0x3f0, 10)
            ops = [('CALLOTHER', outv, [c(name)] + [st(j) for j in range(nargs)])]
            if outv[0] == 'u':
                ops.append(('COPY', st(1), [outv]))
        elif roll < 0.79:  # relative internal branch: not virtual-stack eligible
            ops = [('CBRANCH', None, [('c', 2, 4), ('r', 0x70, 1)]), ('COPY', st(0), [st(1)]),
                   ('COPY', ('r', 0x71, 1), [c(1, 1)])]
        elif roll < 0.86:
            ops = [('CBRANCH', None, [('m', target(k), 4), ('r', 0x70 + rng.randrange(4), 1)])]
        elif roll < 0.89:
            ops = [('BRANCH', None, [('m', target(k), 4)])]
        elif roll < 0.92:
            ops = [('CALL', None, [('m', target(k), 4)])]
        elif roll < 0.94:
            ops = [('COPY', ('r', 0x40, 4), [c(target(k))]), ('BRANCHIND', None, [('r', 0x40, 4)])]
        elif roll < 0.96:
            ops = [('RETURN', None, [('r', 0x44, 4)])]
        else:
            ops = [('INT_ADD', r4, [('r', rng.choice(regs), 4), c(3)])]
        insns.append((base + k, 1, ops))
    return insns


# Common prelude: canonical random binary64, slot conversion and normalization.
COMMON = r"""
#include "recomp_rt.h"
#include <stdio.h>
#include <stdlib.h>
static uint32_t seed = %(seed)du;
static uint32_t rng(void) { seed = seed * 1664525u + 1013904223u; return seed >> 8; }
static double qrand(void) {  /* quiet binary64: normal, tiny, huge, specials */
  unsigned r = rng() %% 32; double d;
  if (r == 0) return 0.0; if (r == 1) return -0.0;
  if (r == 2) return INFINITY; if (r == 3) return -INFINITY;
  if (r == 4) { uint64_t b = 0x7ff8000000000000ull | ((uint64_t)rng() << 20) | (rng() & 1ull ? 1ull << 63 : 0); memcpy(&d, &b, 8); return d; }
  if (r == 5) { uint64_t b = ((uint64_t)rng() << 24 ^ rng()) & 0x000fffffffffffffull; memcpy(&d, &b, 8); return d; }
  if (r == 6) { uint64_t b = ((uint64_t)(2040 + rng() %% 6) << 52) | ((uint64_t)rng() << 28); memcpy(&d, &b, 8); return rng() & 1 ? d : -d; }
  if (r < 16) return (double)((int)(rng() %% 20000) - 10000) / 64.0;
  { uint64_t b = (((uint64_t)rng() << 40) ^ ((uint64_t)rng() << 16) ^ rng()) & 0x7fffffffffffffffull;
    memcpy(&d, &b, 8); if (isnan(d)) d = 1.5; return rng() & 1 ? d : -d; }
}
static void put80(uint8_t *p, double d) { u128 b = d2f(d, 10); memcpy(p, &b, 10); }
static void to_double_slots(uint8_t *r) {  /* candidate state = f2d(reference slot) */
  for (int k = 0; k < 8; k++) { double d = f2d(rd(r + 0x1100 + 16 * k, 10), 10); wr(r + 0x1100 + 16 * k, 8, d2f(d, 8)); }
}
static void normalize(uint8_t *dst, const uint8_t *r, int dbl) {  /* d2f(f2d(slot)) */
  memcpy(dst, r, 0x2000);
  for (int k = 0; k < 8; k++) {
    const uint8_t *p = r + 0x1100 + 16 * k;
    double d = dbl ? f2d(rd(p, 8), 8) : f2d(rd(p, 10), 10);
    u128 b = d2f(d, 10); memcpy(dst + 0x1100 + 16 * k, &b, 10);
  }
}
/* -O0 (STRICT) is bitwise. At -O2 LLVM leaves the sign and payload of a NaN
   result unspecified even with -ffp-model=strict (it may commute or rewrite
   operations with two NaN operands), so there a byte may differ when both
   sides hold a NaN of the same format there; anything else is exact. */
static int nan32(const uint8_t *p) { uint32_t b; memcpy(&b, p, 4); return (b & 0x7f800000u) == 0x7f800000u && (b & 0x7fffffu); }
static int nan64(const uint8_t *p) { uint64_t b; memcpy(&b, p, 8);
  return (b & 0x7ff0000000000000ull) == 0x7ff0000000000000ull && (b & 0xfffffffffffffull); }
static int nan80(const uint8_t *p) { uint64_t m; memcpy(&m, p, 8);
  return (((p[9] & 0x7f) << 8 | p[8]) == 0x7fff) && (m << 1); }
static int first_diff(const uint8_t *x, const uint8_t *y, unsigned n) {
  for (unsigned z = 0; z < n; z++) {
    if (x[z] == y[z]) continue;
#ifndef STRICT
    { int ok = 0;
      for (int w = (int)z - 3; w <= (int)z; w++) if (w >= 0 && w + 4 <= (int)n && nan32(x + w) && nan32(y + w)) ok = 1;
      for (int w = (int)z - 7; w <= (int)z; w++) if (w >= 0 && w + 8 <= (int)n && nan64(x + w) && nan64(y + w)) ok = 1;
      for (int w = (int)z - 9; w <= (int)z; w++) if (w >= 0 && w + 10 <= (int)n && nan80(x + w) && nan80(y + w)) ok = 1;
      if (ok) continue; }
#endif
    return (int)z;
  }
  return -1;
}
"""

SYNTH_HARNESS = COMMON + r"""
uint8_t *MEM, R[0x2000], U[0x400000]; uint32_t PC; int recomp_miss, recomp_depth;
%(decls)s
typedef void (*fn_t)(void);
static fn_t base_fn[] = {%(base)s}, cand_fn[] = {%(cand)s};
static const uint32_t starts[] = {%(starts)s}, ends[] = {%(ends)s};
#define NCHUNKS %(n)d
#define MEMSZ 0x1000u
static int run(fn_t *table, int limit) {
  for (int step = 0; step < limit; step++) {
    int found = -1;
    for (int i = 0; i < NCHUNKS; i++) if (PC >= starts[i] && PC < ends[i]) found = i;
    if (found < 0) return 0;
    recomp_miss = 0; recomp_depth = 0; table[found]();
    if (recomp_miss) return 0;
  }
  return 1;
}
int main(void) {
  static uint8_t init[0x2000], a[0x2000], na[0x2000], nb[0x2000], mem_init[MEMSZ], mem0[MEMSZ];
  MEM = calloc(1, 1u << 16);
  int mismatched = 0, trials = %(trials)d, capped = 0, compared = 0;
  for (int t = 0; t < trials; t++) {
    for (int i = 0; i < 0x2000; i++) init[i] = (uint8_t)rng();
    for (int i = 0; i < 0x20c - 0x200; i++) if (rng() & 1) init[0x200 + i] &= 1;
    for (int i = 0x70; i < 0x80; i++) init[i] &= 1;
    for (int k = 0; k < 8; k++) put80(init + 0x1100 + 16 * k, qrand());
    put80(init + 0x30, qrand()); put80(init + 0x40, qrand());
    for (unsigned i = 0; i < MEMSZ; i++) mem_init[i] = (uint8_t)rng();
    for (unsigned o = 0x100; o < 0x110; o += 4) { float f = (float)qrand(); if (rng() %% 16 == 0) { uint32_t s = 0x7f800001u | (rng() & 0x3fffffu); memcpy(&f, &s, 4); } memcpy(mem_init + o, &f, 4); }
    for (unsigned o = 0x200; o < 0x218; o += 8) { double d = qrand(); memcpy(mem_init + o, &d, 8); }
    for (unsigned o = 0x300; o < 0x340; o += 16) put80(mem_init + o, qrand());
    for (unsigned k = 0; k < 8; k++) put80(mem_init + 0x41c + 10 * k, qrand());
    unsigned entry = %(first)d + (rng() %% %(count)d);
    int cap0 = 0; uint32_t pc0 = 0;
    for (int which = 0; which < 2; which++) {
      memcpy(R, init, sizeof R); if (which) to_double_slots(R);
      memset(U, 0x5a, sizeof U); memset(MEM, 0, 1u << 16); memcpy(MEM, mem_init, MEMSZ);
      PC = entry;
      int hit = run(which ? cand_fn : base_fn, 60);
      if (!which) { memcpy(a, R, sizeof a); memcpy(mem0, MEM, MEMSZ); cap0 = hit; pc0 = PC; continue; }
      if (hit != cap0 || PC != pc0) { fprintf(stderr, "trajectory differs: trial %%d entry %%x\n", t, entry); mismatched++; continue; }
      if (hit) { capped++; continue; }
      compared++;
      normalize(na, a, 0); normalize(nb, R, 1);
      int z = first_diff(na, nb, 0x2000), m = first_diff(mem0, MEM, MEMSZ);
      if (z >= 0 || m >= 0) {
        if (mismatched++ < 5) fprintf(stderr, "differs: trial %%d entry %%x reg@%%x mem@%%x\n", t, entry, z, m);
      }
    }
  }
  printf("trials=%%d compared_at_exit=%%d capped_skipped=%%d mismatches=%%d\n", trials, compared, capped, mismatched);
  return mismatched || compared < trials / 4 ? 1 : 0;
}
"""


def opts(cc, strict_o2):
    """-O0 bitwise; -O2 -ffp-model=strict bitwise or modulo NaN sign/payload."""
    version = subprocess.run([cc, '--version'], capture_output=True, text=True).stdout.lower()
    model = ['-ffp-model=strict'] if 'clang' in version else []
    return (('-O0', ['-DSTRICT']), ('-O2', model + (['-DSTRICT'] if strict_o2 else [])))


def compile_run(cc, directory, name, text, timeout=900, strict_o2=False):
    src = Path(directory) / f'{name}.c'
    src.write_text(text)
    exe = Path(directory) / f'{name}.exe'
    results = []
    for opt, extra in opts(cc, strict_o2):
        p = subprocess.run([cc, opt, *extra, '-DCODRECOMP_X87_DOUBLE_SLOTS', '-I' + str(ROOT / 'tools/recomp'),
                            str(src), '-lm', '-o', str(exe)], capture_output=True, text=True, timeout=timeout)
        if p.returncode:
            results.append((' '.join([opt, *extra]), p.returncode, 'compile failed: ' + p.stderr[:3000]))
            continue
        q = subprocess.run([str(exe)], capture_output=True, text=True, timeout=timeout)
        results.append((' '.join([opt, *extra]), q.returncode, q.stdout + q.stderr[:3000]))
    return results


VARIANTS = (  # (name, generate kwargs): every production combination and the plain one
    ('plain', {}),
    ('vstack', dict(x87_virtual_stack=True)),
    ('vcache', dict(x87_virtual_stack=True, x87_value_cache=True)),
    ('production', dict(x87_virtual_stack=True, x87_value_cache=True, fast_entry_chunks='all',
                        fast_direct_calls=True)),
)


def translate(insns, ident, kwargs, double, userops=USEROPS, function_entries=()):
    parts, _, unsupported = pcode2c.generate(insns, userops, PE, 'T.exe', ident, parts=1,
                                             function_entries=function_entries,
                                             x87_double_slots=double, **kwargs)
    if unsupported:
        raise AssertionError(f'unsupported {unsupported}')
    return parts[0]


class GenerationTests(unittest.TestCase):
    def test_fast_lane_moves_doubles_not_binary80(self):
        insns = []
        for k in range(32):
            r = k % 4
            ops = (PUSH + [('INT2FLOAT', st(0), [('r', 0x10, 4)])] if r in (0, 1) else
                   [('FLOAT_MULT', st(0), [st(0), st(1)])] if r == 2 else
                   [('FLOAT_ADD', st(1), [st(1), st(0)])] + POP)
            insns.append((0x1000 + k, 1, ops))
        insns.append((0x1000 + 32, 1, [('CBRANCH', None, [('m', 0x1000, 4), ('r', 0x70, 1)])]))
        insns.append((0x1000 + 33, 1, [('RETURN', None, [('r', 0x44, 4)])]))
        for name, kwargs in VARIANTS:
            src = translate(insns, 't', kwargs, True, function_entries=[0x1000])
            self.assertNotRegex(src, r'(rd|wr)\(guest_regs\+0x11[0-7]0,10', name)
            self.assertNotIn(',10)', src.split('#endif', 1)[1], name)  # no binary80 conversion at all
            self.assertIn('#error', src)
            self.assertRegex(src, r'wr\(guest_regs\+0x11[0-7]0,8,', name)

    def test_tbyte_memory_and_fsave_convert_at_the_boundary(self):
        insns = [(0x1000, 1, PUSH + [('LOAD', ('u', 0x320, 10), [SPACE, c(0x300)]),
                                     ('COPY', st(0), [('u', 0x320, 10)])]),
                 (0x1001, 1, [('STORE', None, [SPACE, c(0x400), st(3)])]),
                 (0x1002, 1, PUSH + [('COPY', st(0), [('m', 0x310, 10)])]),
                 (0x1003, 1, [('RETURN', None, [('r', 0x44, 4)])])]
        src = translate(insns, 't', VARIANTS[2][1], True)
        self.assertIn('f2d(rd(GR((uint32_t)(u128)0x300ULL),10),10)', src)
        self.assertIn('wr(GR((uint32_t)(u128)0x400ULL),10,d2f(f2d(rd(guest_regs+0x1130,8),8),10))', src)
        self.assertIn('f2d(rd(GR(0x310u),10),10)', src)

    def test_default_translation_unchanged(self):
        insns = build_program(random.Random(5))
        for name, kwargs in VARIANTS:
            a = translate(insns, 't', kwargs, False, function_entries=[0x1000])
            self.assertNotIn('CODRECOMP_X87_DOUBLE_SLOTS', a)
            self.assertNotRegex(a, r'(rd|wr)\(guest_regs\+0x11[0-7]0,8,')  # no double slot access

    def test_partial_slot_access_is_refused(self):
        bad = [(0x1000, 1, [('COPY', ('r', 0x60, 8), [('r', SLOTS[2], 8)])])]  # MMX view of ST2
        with self.assertRaises(ValueError):
            translate(bad, 't', {}, True)
        bad = [(0x1000, 1, [('COPY', ('u', 0x10, 10), [st(0)]), ('COPY', ('r', 0x60, 2), [('u', 0x18, 2)])])]
        with self.assertRaises(ValueError):
            translate(bad, 't', {}, True)

    def test_module_descriptor_references_the_runtime_abi(self):
        insns = [(0x1000, 1, [('RETURN', None, [('r', 0x44, 4)])])]
        for double in (False, True):
            _, main, _ = pcode2c.generate(insns, {}, PE, 'T.exe', 't', x87_double_slots=double)
            self.assertEqual('&recomp_x87_double_slots_abi' in main, double)


def synthetic_text(insns, kwargs, trials, seed):
    count = len(insns)
    n = (count + pcode2c.CHUNK - 1) // pcode2c.CHUNK
    srcs = [translate(insns, ident, kwargs, double, function_entries=[insns[0][0]])
            for ident, double in (('bas', False), ('can', True))]
    chunks = [insns[k * pcode2c.CHUNK:(k + 1) * pcode2c.CHUNK] for k in range(n)]
    return '\n'.join(srcs) + SYNTH_HARNESS % dict(
        seed=seed, decls=''.join(f'void {i}_chunk_{k}(void);' for i in ('bas', 'can') for k in range(n)),
        n=n, count=count, first=insns[0][0], trials=trials,
        base=','.join(f'bas_chunk_{k}' for k in range(n)), cand=','.join(f'can_chunk_{k}' for k in range(n)),
        starts=','.join(f'{ch[0][0]}u' for ch in chunks), ends=','.join(f'{ch[-1][0] + 1}u' for ch in chunks))


class SyntheticDifferentialTests(unittest.TestCase):
    def test_random_x87_programs(self):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        saved = pcode2c.CHUNK
        pcode2c.CHUNK = 8
        try:
            with tempfile.TemporaryDirectory() as directory:
                for seed in range(int(os.environ.get('X87_DOUBLE_SLOTS_SEEDS', 16))):
                    name, kwargs = VARIANTS[seed % len(VARIANTS)]
                    insns = build_program(random.Random(1000 + seed))
                    text = synthetic_text(insns, kwargs, trials=600, seed=0x2468ace1 + seed)
                    for opt, rc, out in compile_run(cc, directory, f's{seed}', text):
                        self.assertEqual(rc, 0, f'seed {seed} {name} {opt}: {out}')
        finally:
            pcode2c.CHUNK = saved


DOC_HARNESS = COMMON + r"""
uint8_t *MEM, R[0x2000], U[0x400000]; uint32_t PC; int recomp_miss, recomp_depth;
void bas_chunk_0(void); void can_chunk_0(void);
int main(void) {
  static uint8_t r0[0x2000], m0[0x1000];
  MEM = calloc(1, 1u << 16);
  /* binary80 with 64 significant bits (1 + 2^-63) and an F2XM1-free sNaN from FLD m64 */
  const uint64_t sig = 0x8000000000000001ull; const uint16_t se = 0x3fff;
  uint8_t m80[10]; memcpy(m80, &sig, 8); memcpy(m80 + 8, &se, 2);
  const uint64_t snan = 0x7ff0000000000001ull;
  for (int which = 0; which < 2; which++) {
    memset(R, 0, sizeof R); memset(MEM, 0, 1u << 16);
    memcpy(MEM + 0x300, m80, 10); memcpy(MEM + 0x200, &snan, 8);
    PC = 0x1000; recomp_miss = 0; recomp_depth = 0;
    (which ? can_chunk_0 : bas_chunk_0)();
    if (!which) { memcpy(r0, R, sizeof R); memcpy(m0, MEM, sizeof m0); }
  }
  /* m80 round trip: reference keeps all 64 bits, double slots round to 53 */
  int keep = !memcmp(m0 + 0x600, m80, 10), rounded = !memcmp(MEM + 0x600, m80, 10);
  u128 one = d2f(1.0, 10); int is_one = !memcmp(MEM + 0x600, &one, 10);
  /* sNaN loaded by FLD m64 then stored raw: reference signalling, double slots quiet */
  uint64_t ref_mant, can_mant; memcpy(&ref_mant, m0 + 0x610, 8); memcpy(&can_mant, MEM + 0x610, 8);
  int ref_snan = !(ref_mant & (1ull << 62)), can_qnan = !!(can_mant & (1ull << 62));
  int same_payload = (ref_mant | (1ull << 62)) == can_mant;
  /* any float read of the same values agrees */
  int f_same = !memcmp(m0 + 0x620, MEM + 0x620, 16);
  printf("m80_ref_exact=%%d m80_dbl_exact=%%d m80_dbl_is_1.0=%%d snan_ref=%%d snan_dbl_quiet=%%d payload=%%d float_reads_same=%%d\n",
         keep, rounded, is_one, ref_snan, can_qnan, same_payload, f_same);
  return keep && !rounded && is_one && ref_snan && can_qnan && same_payload && f_same ? 0 : 1;
}
"""


class DocumentedDifferenceTests(unittest.TestCase):
    def test_documented_differences(self):
        """The only divergences: raw binary80 that does not come from a quiet binary64.

        FLD m80 of a value with more than 53 significant bits followed by
        FSTP m80 without arithmetic rounds to binary64 (the reference keeps
        all 64 bits); an sNaN loaded by FLD m64 is quiet in a double slot
        (the reference keeps a signalling binary80, which real x87 hardware
        would quiet on load). Float reads of both values agree.
        """
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        ops = PUSH + [('LOAD', ('u', 0x320, 10), [SPACE, c(0x300)]), ('COPY', st(0), [('u', 0x320, 10)])]
        ops += [('COPY', ('u', 0x330, 10), [st(0)]), ('STORE', None, [SPACE, c(0x600), ('u', 0x330, 10)])]
        ops += PUSH + [('LOAD', ('u', 0x308, 8), [SPACE, c(0x200)]), ('FLOAT2FLOAT', st(0), [('u', 0x308, 8)])]
        ops += [('STORE', None, [SPACE, c(0x610), st(0)])]
        ops += [('FLOAT2FLOAT', ('u', 0x340, 8), [st(1)]), ('STORE', None, [SPACE, c(0x620), ('u', 0x340, 8)])]
        ops += [('FLOAT2FLOAT', ('u', 0x348, 8), [st(0)]), ('STORE', None, [SPACE, c(0x628), ('u', 0x348, 8)])]
        insns = [(0x1000, 1, ops), (0x1001, 1, [('RETURN', None, [('r', 0x44, 4)])])]
        with tempfile.TemporaryDirectory() as directory:
            for name, kwargs in VARIANTS[:3]:
                text = '\n'.join(translate(insns, i, kwargs, d) for i, d in (('bas', False), ('can', True)))
                for opt, rc, out in compile_run(cc, directory, f'doc_{name}', text + DOC_HARNESS % dict(seed=1)):
                    self.assertEqual(rc, 0, f'{name} {opt}: {out}')


# ---- real CoDSP functions -------------------------------------------------

def real_harness_text():
    import fnlevel_diff
    h = fnlevel_diff.HARNESS
    edits = [
        # every initial slot canonical (the reference may otherwise hold raw
        # binary80 garbage that no guest instruction could have produced)
        ('for (int k = 0; k < 8; k++) if (rng() %% 4) {', 'for (int k = 0; k < 8; k++) {'),
        ('memcpy(regs[1], regs[0], 0x2000);', 'memcpy(regs[1], regs[0], 0x2000); to_double_slots(regs[1]);'),
        ('if (!same(regs[0], regs[1], 0x2000, 1, &at)) {',
         'if (!same_x87(regs[0], regs[1], &at)) {'),
        ('int main(void) {', r'''static void to_double_slots(uint8_t *r) {
  for (int k = 0; k < 8; k++) { double d = f2d(rd(r + 0x1100 + 16 * k, 10), 10); wr(r + 0x1100 + 16 * k, 8, d2f(d, 8)); }
}
static int same_x87(const uint8_t *ref, const uint8_t *can, unsigned *at) {
  static uint8_t a[0x2000], b[0x2000];
  memcpy(a, ref, 0x2000); memcpy(b, can, 0x2000);
  for (int k = 0; k < 8; k++) {
    u128 x = d2f(f2d(rd(ref + 0x1100 + 16 * k, 10), 10), 10), y = d2f(f2d(rd(can + 0x1100 + 16 * k, 8), 8), 10);
    memcpy(a + 0x1100 + 16 * k, &x, 10); memcpy(b + 0x1100 + 16 * k, &y, 10);
  }
  return same(a, b, 0x2000, 1, at);
}
int main(void) {'''),
    ]
    for old, new in edits:
        if h.count(old) != 1:
            raise AssertionError(f'fnlevel_diff.HARNESS changed: {old!r}')
        h = h.replace(old, new)
    return h


def real_sources(insns, funcs, lo, hi, userops, kwargs):
    import fnlevel_diff
    fn = [x for x in insns if lo <= x[0] < hi]
    mod, size, starts = fnlevel_diff.real_module(None, funcs, lo, fn, abi_flags=False)
    saved = pcode2c.CHUNK
    pcode2c.CHUNK = size
    try:
        srcs = [translate(mod, ident, kwargs, double, userops=userops, function_entries=starts)
                for ident, double in (('ref', False), ('can', True))]
        n = (len(mod) + size - 1) // size
        entries = pcode2c.entry_points(mod, starts, [PE.image_base + PE.entry_rva])
    finally:
        pcode2c.CHUNK = saved
    srcs = [s.replace(fnlevel_diff.GR_DEF, fnlevel_diff.GR_MASKED) for s in srcs]
    fn = mod[:size]
    rets = fnlevel_diff.return_sites(fn)
    inside = {a for a, _, _ in fn}
    starts_at = [lo] + sorted(e for e in entries if e in inside and e != lo and e not in rets)
    return fnlevel_diff.PRELUDE + srcs[0], srcs[1], mod, size, n, rets, starts_at


def real_text(insns, funcs, lo, hi, userops, kwargs, trials, seed):
    ref, can, mod, size, n, rets, starts_at = real_sources(insns, funcs, lo, hi, userops, kwargs)
    chunks = [mod[k * size:(k + 1) * size] for k in range(n)]
    h = real_harness_text() % dict(
        decls=''.join(f'void {i}_chunk_{k}(void);' for i in ('ref', 'can') for k in range(n)),
        n=n, ref=','.join(f'ref_chunk_{k}' for k in range(n)), can=','.join(f'can_chunk_{k}' for k in range(n)),
        starts=','.join(f'{ch[0][0]}u' for ch in chunks),
        ends=','.join(f'{ch[-1][0] + ch[-1][1]}u' for ch in chunks),
        rets=''.join(f'{r}u,' for r in rets), nrets=len(rets),
        entries=','.join(f'{e}u' for e in starts_at), nentries=len(starts_at),
        abi=0, sentinel=0xfffe0000, seed=seed, trials=trials, special=0,
        excl_lo='', excl_hi='', nexcl=0,
        targets='', ntargets=0, target_pct=0, setups='', jt_init='')
    return ref + '\n' + can + h


def function_bounds(funcs, lo):
    import bisect
    starts = sorted(set(funcs))
    k = bisect.bisect_right(starts, lo)
    return lo, starts[k] if k < len(starts) else lo + 0x10000


@unittest.skipUnless(CODSP_PCODE.is_file(), 'private CoDSP p-code not available')
class RealFunctionTests(unittest.TestCase):
    def test_codsp_x87_functions(self):
        cc = find_cc()
        if not cc:
            self.skipTest("C compiler not available")
        insns, userops, funcs = pcode2c.parse(CODSP_PCODE)
        trials = int(os.environ.get('X87_DOUBLE_SLOTS_TRIALS', 400))
        kwargs = VARIANTS[3][1]
        with tempfile.TemporaryDirectory() as directory:
            for lo in CODSP_FUNCTIONS:
                lo, hi = function_bounds(funcs, lo)
                text = real_text(insns, funcs, lo, hi, userops, kwargs, trials, seed=7)
                for opt, rc, out in compile_run(cc, directory, f'fn_{lo:x}', text, strict_o2=True):
                    print(f'{lo:x} {opt}: {out.strip()[:300]}')
                    self.assertEqual(rc, 0, f'{lo:x} {opt}: {out}')
                    m = re.search(r'rounds=(\d+)', out)
                    # Random loop counts cap some trials (skipped on both sides).
                    self.assertTrue(m and int(m[1]) >= trials // 8, out)


if __name__ == "__main__":
    unittest.main()
