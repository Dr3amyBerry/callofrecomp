"""End-to-end host check and benchmark of CoDSP's zlib deflate on real save payloads.

G_SaveGame (gamex86) compresses the whole serialized level state with
CoDSP's zlib 1.1.4 compress2(level 1) (0x497d00, called from 0x44b2d3)
and writes the result to the .svg file. This builds that deflate path the
way the production build does (see hle_zlib_e2e.build_c: the production
chunks that hold it, fnlevel units with unit calls, indirect unit calls,
thunk calls, ABI flags and --rep-string-fast, plus the HLE units of
tools/recomp/hle for these functions; --no-hle: none; --reference: the
plain pcode2c translation) and runs compress2's sequence: deflateInit2_
(0x497f00: level 1, method 8, windowBits 15, memLevel 8, strategy 0),
deflate(Z_FINISH) (0x498590) and deflateEnd (0x498810), with zalloc/zfree
as host thunks.

Inputs are the uncompressed payloads of the .svg files under .local/
(fixtures and profile runs, read only), each with its original compressed
bytes: the output must be byte for byte the stream the game wrote (and, as
a cross-check, Python's zlib level 1 output when that agrees). Extra
synthetic inputs (--synthetic N) test other shapes: random, runs,
repeated structs, and the save payloads cut, mutated and concatenated.

    python tools/recomp/hle_deflate_e2e.py [--no-hle | --reference] [--repeat K] [--synthetic N]

Nothing it reads or generates is committed (game binary, saves, C).
"""
from __future__ import annotations

import argparse
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fnlevel        # noqa: E402
import fnlevel_diff   # noqa: E402
import hle            # noqa: E402
import pcode2c        # noqa: E402
from hle_zlib_e2e import GAME, PCODE, image   # noqa: E402

ROOTS = (0x497f00, 0x498590, 0x498810)   # deflateInit2_, deflate, deflateEnd
ZLIB_RANGE = (0x497000, 0x49e000)

DRIVER = r"""
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
uint8_t *MEM, R[0x2000], U[0x400000]; uint32_t PC; int recomp_miss, recomp_depth;
u128 rdtsc_val(void) { return 0; }
u128 cpuid_ptr(void) { return 0; }
void unsupported(const char *what) { fprintf(stderr, "unsupported %%s at %%x\n", what, PC); exit(3); }
%(decls)s
typedef void (*fn_t)(void);
#define NCHUNKS %(n)d
static fn_t tab[NCHUNKS] = {%(tab)s};
static const uint32_t starts[] = {%(starts)s}, ends[] = {%(ends)s};
#define GSIZE 0x4000000u
#define SENTINEL 0x3fe00000u
#define ZALLOC 0xfff00010u
#define ZFREE 0xfff00020u
#define COOKIE_CHECK 0x523cd9u
#define STACK_TOP 0x1a00000u
#define ZS 0x1a00100u
#define VERS 0x1a00080u
#define HEAP 0x1a10000u
#define INBUF 0x2000000u
#define OUTBUF 0x3000000u
static uint32_t heap;
static unsigned long dispatches;
#ifdef _WIN32
__declspec(dllimport) void *__stdcall VirtualAlloc(void *, size_t, unsigned long, unsigned long);
static uint8_t *reserve_guest(void) {
  uint8_t *m = VirtualAlloc(0, (size_t)1 << 32, 0x2000, 0x04);
  if (!m || !VirtualAlloc(m, GSIZE, 0x1000, 0x04)) { fprintf(stderr, "no guest memory\n"); exit(8); }
  return m; }
#else
#include <sys/mman.h>
static uint8_t *reserve_guest(void) {
  uint8_t *m = mmap(0, (size_t)1 << 32, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
  if (m == MAP_FAILED || mprotect(m, GSIZE, PROT_READ | PROT_WRITE)) { fprintf(stderr, "no guest memory\n"); exit(8); }
  return m; }
#endif
static uint32_t ld32(uint32_t a) { uint32_t v; memcpy(&v, MEM + a, 4); return v; }
static void st32(uint32_t a, uint32_t v) { memcpy(MEM + a, &v, 4); }
static int in_module(uint32_t pc) { for (int i = 0; i < NCHUNKS; i++) if (pc >= starts[i] && pc < ends[i]) return i; return -1; }
static void thunk(void) {
  uint32_t esp = reg32(REG_ESP), ret = ld32(esp), eax = 0;
  if (PC == ZALLOC) { uint32_t n = ld32(esp + 8) * ld32(esp + 12); eax = heap; memset(MEM + heap, 0, n); heap = (heap + n + 15u) & ~15u; }
  set_reg32(REG_EAX, eax); set_reg32(REG_ESP, esp + 4u); PC = ret;
}
__attribute__((noinline)) int guest_thunk_call(void) {
  if (PC != ZALLOC && PC != ZFREE) return 0;
  thunk(); recomp_miss = 0; return 1; }
static void call(uint32_t pc, int nargs, const uint32_t *args) {
  uint32_t esp = STACK_TOP - 0x100u;
  for (int i = nargs - 1; i >= 0; i--) { esp -= 4u; st32(esp, args[i]); }
  esp -= 4u; st32(esp, SENTINEL); set_reg32(REG_ESP, esp); PC = pc;
  for (;;) {
    if (PC == SENTINEL) return;
    if (PC == ZALLOC || PC == ZFREE) { thunk(); continue; }
    if (PC == COOKIE_CHECK) {   /* gen_codes tail-jumps to the CRT's __security_check_cookie: ret */
      uint32_t esp = reg32(REG_ESP);
      if (reg32(REG_ECX) != ld32(0x563940u)) { fprintf(stderr, "stack cookie mismatch" "%%c", 10); exit(9); }
      PC = ld32(esp); set_reg32(REG_ESP, esp + 4u); continue; }
    int i = in_module(PC);
    if (i < 0) { fprintf(stderr, "left the module at %%x\n", PC); exit(4); }
    dispatches++;
    recomp_miss = 0; recomp_depth = 0; tab[i]();
    if (recomp_miss && PC >= starts[i] && PC < ends[i]) { fprintf(stderr, "miss at %%x\n", PC); exit(5); }
  }
}
static double now(void) { struct timespec t;
#ifdef _WIN32
  timespec_get(&t, TIME_UTC);
#else
  clock_gettime(CLOCK_MONOTONIC, &t);
#endif
  return t.tv_sec + t.tv_nsec * 1e-9; }
static uint8_t *slurp(const char *p, long *n) {
  FILE *f = fopen(p, "rb"); if (!f) { perror(p); exit(6); }
  fseek(f, 0, SEEK_END); *n = ftell(f); fseek(f, 0, SEEK_SET);
  uint8_t *b = malloc(*n + 1); if (fread(b, 1, *n, f) != (size_t)*n) exit(7); fclose(f); return b; }
int main(int argc, char **argv) {
  long n; uint8_t *img = slurp(argv[1], &n), *job = slurp(argv[2], &n);
  int repeat = atoi(argv[3]);
  FILE *out = argc > 4 ? fopen(argv[4], "wb") : 0;
  MEM = reserve_guest();
  { long o = 0; uint8_t *p = img;
    for (;;) { uint32_t va, sz; memcpy(&va, p + o, 4); memcpy(&sz, p + o + 4, 4); o += 8; if (!sz) break;
               memcpy(MEM + va, p + o, sz); o += sz; } }
  memcpy(MEM + VERS, "1.1.4", 6);
  uint32_t count; memcpy(&count, job, 4); long o = 4;
  double t_def = 0, bytes = 0; int bad = 0;
  for (uint32_t e = 0; e < count; e++) {
    uint32_t plen, clen; memcpy(&plen, job + o, 4); memcpy(&clen, job + o + 4, 4); o += 8;
    const uint8_t *plain = job + o, *expect = job + o + plen; o += plen + clen;
    uint32_t got = 0, rc = 0;
    for (int rep = 0; rep < repeat; rep++) {
      heap = HEAP;
      memset(MEM + ZS, 0, 0x38); st32(ZS + 0x20, ZALLOC); st32(ZS + 0x24, ZFREE);
      memcpy(MEM + INBUF, plain, plen);
      const uint32_t cap = plen + plen / 1000u + 12u + 64u;
      memset(MEM + OUTBUF, 0xcd, cap + 16);
      st32(ZS, INBUF); st32(ZS + 4, plen); st32(ZS + 0xc, OUTBUF); st32(ZS + 0x10, cap);
      set_reg32(REG_EAX, VERS); set_reg32(REG_ECX, 15); set_reg32(REG_EDX, ZS);
      { uint32_t a[5] = {1, 8, 8, 0, 0x38}; call(0x497f00, 5, a); }
      if (reg32(REG_EAX)) { fprintf(stderr, "entry %%u: deflateInit2_ %%d\n", e, (int)reg32(REG_EAX)); bad++; break; }
      double t0 = now();
      set_reg32(0xc, ZS);
      { uint32_t a[1] = {4}; call(0x498590, 1, a); }
      double t1 = now();
      rc = reg32(REG_EAX); got = ld32(ZS + 0x14);
      set_reg32(0x18, ZS); call(0x498810, 0, 0);
      if (rc != 1 || (clen && (got != clen || memcmp(MEM + OUTBUF, expect, clen)))) {
        uint32_t k = 0; while (k < got && k < clen && MEM[OUTBUF + k] == expect[k]) k++;
        fprintf(stderr, "entry %%u: rc %%d out %%u/%%u first difference at %%u\n", e, (int)rc, got, clen, k);
        bad++; break; }
      t_def += t1 - t0; bytes += plen;
    }
    if (out) { fwrite(&got, 4, 1, out); fwrite(MEM + OUTBUF, 1, got, out); }
  }
  if (out) fclose(out);
  printf("entries=%%u bad=%%d bytes=%%.0f deflate=%%.3fs (%%.1f MB/s, %%.2f ns/byte) dispatches=%%lu hle_runs=%%lu hle_fast=%%lu\n",
         count, bad, bytes, t_def, bytes / t_def / 1e6, t_def / bytes * 1e9, dispatches, hle_hits, hle_fast);
  return bad != 0;
}
"""


def closure(insns, funcs, bodies, roots=ROOTS):
    """{start: instructions} of the roots and every function they CALL inside ZLIB_RANGE."""
    # deflate calls deflate_stored/fast/slow through configuration_table
    out, todo = {}, list(roots) + [0x498fc0, 0x4992c0]
    while todo:
        t = todo.pop()
        if t in out:
            continue
        fn = fnlevel.function_insns(insns, funcs, t, bodies)
        out[t] = fn
        for _, _, ops in fn:
            for mn, _, ins in ops:
                if mn in ('CALL', 'BRANCH') and ins[0][0] != 'c':
                    c = ins[0][1]
                    if ZLIB_RANGE[0] <= c < ZLIB_RANGE[1] and c in funcs and c not in out:
                        todo.append(c)
    return out


def build_c(use_hle, pcode=PCODE, reference=False, driver=None):
    """C of the production chunks that hold the deflate functions (see hle_zlib_e2e.build_c)."""
    fnlevel.DSLOTS = True
    pcode2c.Gen.x87_cfg_default = True
    insns, userops, funcs = pcode2c.parse(Path(pcode))
    bodies = fnlevel.parse_bodies(pcode)
    need = closure(insns, funcs, bodies)
    size = pcode2c.CHUNK
    index = {a: i for i, (a, _, _) in enumerate(insns)}
    first = min(index[t] for t in need) // size * size
    last = (max(index[x[0]] for f in need.values() for x in f) // size + 1) * size
    seg = insns[first:last]
    inside = {a for a, _, _ in seg}
    listed = {int(x, 16) for x in fnlevel.read_functions('@' + str(ROOT / 'analysis/fnlevel_main_codsp.txt'))}
    fns = {}
    for t in sorted(listed & inside):
        f = fnlevel.function_insns(insns, funcs, t, bodies)
        if all(x[0] in inside for x in f):
            fns[t] = f
    if set(need) - set(fns):
        print(f'note: functions without a unit (translated chunk code): {" ".join(f"{t:x}" for t in sorted(set(need) - set(fns)))}')
    targets = sorted({ins[0][1] for _, _, ops in seg for mn, _, ins in ops
                      if mn == 'CALL' and ins[0][0] != 'c' and ins[0][1] not in inside})
    stub = {t: fnlevel_diff.STUB_BASE + 16 * i for i, t in enumerate(targets)}
    mod = [(a, n, [(mn, o, [('m', stub[ins[0][1]], ins[0][2])] + list(ins[1:])
                    if mn == 'CALL' and ins[0][0] != 'c' and ins[0][1] in stub else ins)
                   for mn, o, ins in ops]) for a, n, ops in seg]
    for i, t in enumerate(targets):   # pop the return address, EAX = 0, return (never reached on this path)
        mod.append((stub[t], 1, [('LOAD', ('u', 0x10, 4), [('c', 0x1a1, 8), ('r', 0x10, 4)]),
                                 ('INT_ADD', ('r', 0x10, 4), [('r', 0x10, 4), ('c', 4, 4)]),
                                 ('COPY', ('r', 0x0, 4), [('c', 0, 4)]),
                                 ('RETURN', None, [('u', 0x10, 4)])]))
    starts = sorted({f for f in funcs if f in inside} | set(stub.values()))
    at = {x[0]: x for x in mod}
    units = [(t, [at[x[0]] for x in f]) for t, f in sorted(fns.items())]
    lo = ROOTS[0]
    registry = hle.registry('codsp') if use_hle else {}
    hle_units = {t: u for t, u in registry.items() if t in fns}
    srcs, info, n, _ = fnlevel_diff.sources(mod, lo, size, starts, userops=userops, abi_flags=True, units=units,
                                            unit_calls=True, hle_units={t: u for t, u in hle_units.items() if t != lo},
                                            hle_unit=hle_units.get(lo), rep_fast=True, indirect_calls=True,
                                            thunk_calls=True)
    prelude = fnlevel_diff.PRELUDE.replace(
        'static inline uint32_t fnl_tick(void) { if (++fnl_ticks > 300000ul) longjmp(fnl_jmp, 1); return 0xffffffffu; }',
        'static inline uint32_t fnl_tick(void) { return 0xffffffffu; }').replace(
        '#define REP_SPAN(a, n) ((uint64_t)((uint32_t)(a) & 0xffffu) + (uint64_t)(n) <= 0x10000u)', '')
    side = 'ref' if reference else 'can'
    can = (srcs[0][len(fnlevel_diff.PRELUDE):] if reference else srcs[1]).replace(fnlevel_diff.GR_MASKED, fnlevel_diff.GR_DEF)
    chunks = [mod[k * size:(k + 1) * size] for k in range(n)]
    drv = (driver or DRIVER) % dict(decls=''.join(f'void {side}_chunk_{k}(void);' for k in range(n)), n=n,
                        tab=','.join(f'{side}_chunk_{k}' for k in range(n)),
                        starts=','.join(f'{c[0][0]}u' for c in chunks),
                        ends=','.join(f'{c[-1][0] + c[-1][1]}u' for c in chunks))
    return prelude + '#include "recomp_rt.h"\n' + can + drv, sorted(need), sorted(hle_units)


def svg_payloads():
    """[(name, plain, compressed)] of every .svg under .local/fixtures and .local/profiles (deduplicated)."""
    out, seen = [], set()
    for base in (ROOT / '.local/fixtures', ROOT / '.local/profiles'):
        for f in sorted(base.rglob('*.svg')):
            d = f.read_bytes()
            for i in range(min(len(d) - 2, 4096)):
                if d[i] != 0x78 or (d[i] * 256 + d[i + 1]) % 31:
                    continue
                try:
                    o = zlib.decompressobj()
                    p = o.decompress(d[i:])
                except zlib.error:
                    continue
                if o.eof and len(p) > 1000:
                    c = d[i:len(d) - len(o.unused_data)]
                    if c not in seen:
                        seen.add(c)
                        out.append((str(f.relative_to(ROOT)), p, c))
                    break
    return out


def synthetic(n, saves, seed=1):
    """[(name, plain, b'')]: inputs of other shapes (no expected stream: compared across builds)."""
    rng = random.Random(seed)
    out = []
    for k in range(n):
        kind = k % 6
        if kind == 0:
            p = bytes(rng.getrandbits(8) for _ in range(rng.randrange(1, 70000)))
        elif kind == 1:
            p = b''.join(bytes([rng.randrange(4)]) * rng.randrange(1, 600) for _ in range(rng.randrange(1, 900)))
        elif kind == 2:
            rec = bytes(rng.getrandbits(8) for _ in range(rng.randrange(4, 400)))
            p = b''.join(bytes(b ^ (rng.randrange(256) if rng.random() < 0.03 else 0) for b in rec)
                         for _ in range(rng.randrange(1, 800)))
        elif kind == 3 and saves:
            s = saves[rng.randrange(len(saves))]
            a = rng.randrange(len(s)); p = s[a:a + rng.randrange(1, 300000)]
        elif kind == 4 and saves:
            s = bytearray(saves[rng.randrange(len(saves))])
            for _ in range(rng.randrange(1, 2000)):
                s[rng.randrange(len(s))] = rng.getrandbits(8)
            p = bytes(s)
        else:
            p = bytes(rng.randrange(3) for _ in range(rng.randrange(0, 5000))) + (saves[0][:rng.randrange(1, 90000)] if saves else b'')
        out.append((f'synthetic-{k}-{kind}', p, zlib.compress(p, 1)))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--no-hle', action='store_true')
    ap.add_argument('--reference', action='store_true',
                    help='the plain pcode2c translation (no fnlevel units, no HLE) instead of the production units')
    ap.add_argument('--repeat', type=int, default=1)
    ap.add_argument('--synthetic', type=int, default=0, help='extra inputs of other shapes')
    ap.add_argument('--saves-only', action='store_true', help='only the real save payloads')
    ap.add_argument('--cc', default=shutil.which('clang') or 'cc')
    ap.add_argument('--opt', default='-O2')
    ap.add_argument('--keep', type=Path, help='write the generated C here')
    ap.add_argument('--out', type=Path, help='write every compressed output here (to compare builds)')
    a = ap.parse_args()
    text, fns, hle_fns = build_c(not a.no_hle and not a.reference, reference=a.reference)
    ents = svg_payloads()
    syn = synthetic(a.synthetic, [p for _, p, _ in ents]) if a.synthetic else []
    for name, p, c in ents:
        if zlib.compress(p, 1) != c:
            print(f'note: {name}: Python zlib level 1 differs from the game stream')
    job = bytearray(struct.pack('<I', len(ents) + len(syn)))
    for _, p, c in ents + syn:
        job += struct.pack('<II', len(p), len(c)) + p + c
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / 'e2e.c').write_text(text)
        if a.keep:
            a.keep.write_text(text)
        (d / 'img.bin').write_bytes(image(GAME / 'CoDSP.exe'))
        (d / 'job.bin').write_bytes(bytes(job))
        cmd = [a.cc, a.opt, '-ffp-contract=off', '-DCODRECOMP_X87_DOUBLE_SLOTS', '-I' + str(ROOT / 'tools/recomp'),
               str(d / 'e2e.c'), '-lm', '-o', str(d / 'e2e.exe')]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode:
            print(p.stderr[-4000:])
            return 2
        args = [str(d / 'e2e.exe'), str(d / 'img.bin'), str(d / 'job.bin'), str(a.repeat)]
        if a.out:
            args.append(str(a.out))
        q = subprocess.run(args, capture_output=True, text=True, timeout=3600)
    print(f'functions: {" ".join(f"{t:x}" for t in fns)}')
    print(f'HLE: {" ".join(f"{t:x}" for t in hle_fns) or "none"}')
    print(f'{len(ents)} saves ({sum(len(p) for _, p, _ in ents)} bytes) + {len(syn)} synthetic: '
          + ', '.join(n.replace(chr(92), '/').rsplit('/', 1)[-1] for n, *_ in ents))
    print(q.stdout.strip(), q.stderr.strip()[:2000])
    return q.returncode


if __name__ == '__main__':
    sys.exit(main())
