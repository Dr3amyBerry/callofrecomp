"""End-to-end host check and benchmark of CoDSP's zlib on real .pk3 entries.

Builds CoDSP's zlib 1.1.4 (inflateInit2_ 0x49af20, inflate 0x49b030 and
every function they call, plus crc32 0x497dc0) the way the production
build does: the production chunks that hold them (pcode2c.CHUNK
instructions, same boundaries), fnlevel units with unit calls, indirect
unit calls, thunk calls, ABI flags and --rep-string-fast, plus any HLE
units tools/recomp/hle/codsp.py has for these functions (--no-hle: none;
--reference: the plain pcode2c translation). Guest addressing is the
production GR over a reserved 4 GiB space (64 MiB usable) holding
CoDSP.exe's sections; zalloc/zfree are host thunks.

Each entry is inflated as the .pk3 reader does (raw deflate, windowBits
-15, input in 16 KiB pieces, then crc32 over the output) and compared byte
for byte with Python's zipfile/zlib output and the CRC in the zip
directory. Prints the inflate and crc32 throughput.

    python tools/recomp/hle_zlib_e2e.py [--no-hle] [--entries N] [--repeat K] [--cc clang] [--opt -O2]

Reads the game's .pk3 files from .local/private (never committed); the
generated C and the entry data stay in a temporary directory.
"""
from __future__ import annotations

import argparse
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fnlevel        # noqa: E402
import fnlevel_diff   # noqa: E402
import hle            # noqa: E402
import pcode2c        # noqa: E402

GAME = ROOT / '.local/private/Call of Duty Deluxe Edition'
PCODE = ROOT / '.local/private/recomp_out/codsp.pcode'
ROOTS = (0x49af20, 0x49b030, 0x497dc0)   # inflateInit2_, inflate, crc32
ZLIB_RANGE = (0x497000, 0x49c200)
PAKS = ('main/localized_spanish_pak1.pk3', 'main/pak2.pk3')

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
#define ZALLOC 0xfff00010u   /* host thunks: at and above GUEST_THUNK_BASE */
#define ZFREE 0xfff00020u
#define STACK_TOP 0x1a00000u
#define ZS 0x1a00100u
#define VERS 0x1a00080u
#define HEAP 0x1a10000u
#define INBUF 0x2000000u
#define OUTBUF 0x2800000u
static uint32_t heap;
/* 4 GiB of guest address space reserved, the low GSIZE bytes usable (as the runtime maps guest RAM) */
#ifdef _WIN32
__declspec(dllimport) void *__stdcall VirtualAlloc(void *, size_t, unsigned long, unsigned long);
static uint8_t *reserve_guest(void) {
  uint8_t *m = VirtualAlloc(0, (size_t)1 << 32, 0x2000, 0x04);   /* MEM_RESERVE, PAGE_READWRITE */
  if (!m || !VirtualAlloc(m, GSIZE, 0x1000, 0x04)) { fprintf(stderr, "no guest memory\n"); exit(8); }   /* MEM_COMMIT */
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
/* units run thunks in place (fnlevel --thunk-calls), as runtime/guest.c does */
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
    int i = in_module(PC);
    if (i < 0) { fprintf(stderr, "left the module at %%x\n", PC); exit(4); }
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
  MEM = reserve_guest();
  { long o = 0; uint8_t *p = img;
    for (;;) { uint32_t va, sz; memcpy(&va, p + o, 4); memcpy(&sz, p + o + 4, 4); o += 8; if (!sz) break;
               memcpy(MEM + va, p + o, sz); o += sz; } }
  memcpy(MEM + VERS, "1.1.4", 6);
  uint32_t count; memcpy(&count, job, 4); long o = 4;
  double t_inf = 0, t_crc = 0; double bytes = 0; int bad = 0;
  for (uint32_t e = 0; e < count; e++) {
    uint32_t clen, plen, crc; memcpy(&clen, job + o, 4); memcpy(&plen, job + o + 4, 4); memcpy(&crc, job + o + 8, 4); o += 12;
    const uint8_t *cdata = job + o, *plain = job + o + clen; o += clen + plen;
    for (int rep = 0; rep < repeat; rep++) {
      heap = HEAP;
      memset(MEM + ZS, 0, 0x38); st32(ZS + 0x20, ZALLOC); st32(ZS + 0x24, ZFREE);
      memcpy(MEM + INBUF, cdata, clen); MEM[INBUF + clen] = 0;   /* the dummy byte zlib 1.1.4 raw inflate wants */
      memset(MEM + OUTBUF, 0xcd, plen + 16);
      set_reg32(REG_EAX, VERS); set_reg32(REG_ECX, (uint32_t)-15); set_reg32(0x18, ZS);
      { uint32_t a[1] = {0x38}; call(0x49af20, 1, a); }
      if (reg32(REG_EAX)) { fprintf(stderr, "entry %%u: inflateInit2_ %%d\n", e, (int)reg32(REG_EAX)); bad++; break; }
      double t0 = now();
      uint32_t used = 0, rc = 0;
      st32(ZS + 0xc, OUTBUF); st32(ZS + 0x10, plen);
      for (int guard = 0; guard < 1000000; guard++) {
        uint32_t piece = clen + 1 - used; if (piece > 0x4000u) piece = 0x4000u;
        st32(ZS, INBUF + used); st32(ZS + 4, piece);
        set_reg32(REG_EAX, ZS); set_reg32(REG_EDX, 2);
        call(0x49b030, 0, 0);
        rc = reg32(REG_EAX);
        used = ld32(ZS) - INBUF;
        if (rc == 1 || (rc != 0 && rc != 0xfffffffbu)) break;
        if (ld32(ZS + 0x14) == plen && used >= clen) break;
      }
      double t1 = now();
      set_reg32(REG_EAX, 0); set_reg32(REG_ECX, OUTBUF); set_reg32(REG_EDX, ld32(ZS + 0x14));
      call(0x497dc0, 0, 0);
      double t2 = now();
      uint32_t got = reg32(REG_EAX), out = ld32(ZS + 0x14);
      if (out != plen || memcmp(MEM + OUTBUF, plain, plen) || got != crc || (rc != 1 && rc != 0)) {
        fprintf(stderr, "entry %%u: rc %%d out %%u/%%u crc %%08x/%%08x data %%s\n", e, (int)rc, out, plen, got, crc,
                memcmp(MEM + OUTBUF, plain, plen < out ? plen : out) ? "DIFFERENT" : "equal");
        bad++; break; }
      t_inf += t1 - t0; t_crc += t2 - t1; bytes += plen;
    }
  }
  printf("entries=%%u bad=%%d bytes=%%.0f inflate=%%.3fs (%%.1f MB/s) crc32=%%.3fs (%%.1f MB/s) hle_runs=%%lu hle_fast=%%lu\n",
         count, bad, bytes, t_inf, bytes / t_inf / 1e6, t_crc, bytes / t_crc / 1e6, hle_hits, hle_fast);
  return bad != 0;
}
"""


def closure(insns, funcs, bodies, roots=ROOTS):
    """{start: instructions} of the roots and every function they CALL inside ZLIB_RANGE."""
    out, todo = {}, list(roots)
    while todo:
        t = todo.pop()
        if t in out:
            continue
        fn = fnlevel.function_insns(insns, funcs, t, bodies)
        out[t] = fn
        for _, _, ops in fn:
            for mn, _, ins in ops:
                if mn == 'CALL' and ins[0][0] != 'c':
                    c = ins[0][1]
                    if ZLIB_RANGE[0] <= c < ZLIB_RANGE[1] and c not in out:
                        todo.append(c)
    return out


def build_c(use_hle, pcode=PCODE, reference=False):
    """C of the production chunks that hold the zlib functions, with their fnlevel units.

    The module is every instruction of the production chunks (pcode2c.CHUNK
    instructions each, same boundaries as the game build) from the one with
    crc32 to the one with inflate_flush; every function of
    analysis/fnlevel_main_codsp.txt in it is a unit, with unit calls,
    indirect unit calls, thunk calls, ABI flags and --rep-string-fast as in
    regenerate.py. Calls that leave the range go to stubs (none of the
    inflate path does). reference: the plain pcode2c translation (fast
    chunks, no units, no HLE) instead.
    """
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
        raise ValueError(f'zlib functions without a unit: {sorted(set(need) - set(fns))}')
    targets = sorted({ins[0][1] for _, _, ops in seg for mn, _, ins in ops
                      if mn == 'CALL' and ins[0][0] != 'c' and ins[0][1] not in inside})
    stub = {t: fnlevel_diff.STUB_BASE + 16 * i for i, t in enumerate(targets)}
    mod = [(a, n, [(mn, o, [('m', stub[ins[0][1]], ins[0][2])] + list(ins[1:])
                    if mn == 'CALL' and ins[0][0] != 'c' and ins[0][1] in stub else ins)
                   for mn, o, ins in ops]) for a, n, ops in seg]
    for i, t in enumerate(targets):   # pop the return address, EAX = 0, return (never reached on the inflate path)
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
    fns = need
    # production guest addressing: GR(a) = guest_mem + (uint32_t)a over a reserved 4 GiB space
    prelude = fnlevel_diff.PRELUDE.replace(
        'static inline uint32_t fnl_tick(void) { if (++fnl_ticks > 300000ul) longjmp(fnl_jmp, 1); return 0xffffffffu; }',
        'static inline uint32_t fnl_tick(void) { return 0xffffffffu; }').replace(
        '#define REP_SPAN(a, n) ((uint64_t)((uint32_t)(a) & 0xffffu) + (uint64_t)(n) <= 0x10000u)', '')
    side = 'ref' if reference else 'can'
    can = (srcs[0][len(fnlevel_diff.PRELUDE):] if reference else srcs[1]).replace(fnlevel_diff.GR_MASKED, fnlevel_diff.GR_DEF)
    chunks = [mod[k * size:(k + 1) * size] for k in range(n)]
    drv = DRIVER % dict(decls=''.join(f'void {side}_chunk_{k}(void);' for k in range(n)), n=n,
                        tab=','.join(f'{side}_chunk_{k}' for k in range(n)),
                        starts=','.join(f'{c[0][0]}u' for c in chunks),
                        ends=','.join(f'{c[-1][0] + c[-1][1]}u' for c in chunks))
    return prelude + '#include "recomp_rt.h"\n' + can + drv, sorted(fns), sorted(hle_units)


def image(exe):
    d = exe.read_bytes()
    pe = struct.unpack_from('<I', d, 0x3c)[0]
    nsec = struct.unpack_from('<H', d, pe + 6)[0]
    opt = struct.unpack_from('<H', d, pe + 20)[0]
    base = struct.unpack_from('<I', d, pe + 24 + 28)[0]
    out, o = bytearray(), pe + 24 + opt
    for _ in range(nsec):
        vs, va, rs, raw = struct.unpack_from('<IIII', d, o + 8)
        body = d[raw:raw + min(rs, vs or rs)]
        out += struct.pack('<II', base + va, len(body)) + body
        o += 40
    return bytes(out + struct.pack('<II', 0, 0))


def entries(limit, game=GAME):
    """[(name, raw deflate, plain, crc)] of wav/mp3/dds/str entries of the .pk3s, 64 KiB .. 4 MiB."""
    out = []
    for pak in PAKS:
        z = zipfile.ZipFile(game / pak)
        infos = sorted((i for i in z.infolist() if i.compress_type == zipfile.ZIP_DEFLATED
                        and 0x10000 <= i.file_size <= 0x400000), key=lambda i: i.filename.lower())
        step = max(1, len(infos) // max(1, limit // len(PAKS)))
        with open(game / pak, 'rb') as f:
            for i in infos[::step][:limit // len(PAKS)]:
                f.seek(i.header_offset)
                h = f.read(30)
                nlen, xlen = struct.unpack_from('<HH', h, 26)
                f.seek(i.header_offset + 30 + nlen + xlen)
                raw = f.read(i.compress_size)
                plain = z.read(i)
                assert zlib.decompress(raw, -15) == plain and zlib.crc32(plain) == i.CRC
                out.append((f'{pak}:{i.filename}', raw, plain, i.CRC))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--no-hle', action='store_true')
    ap.add_argument('--entries', type=int, default=12)
    ap.add_argument('--repeat', type=int, default=1)
    ap.add_argument('--cc', default=shutil.which('clang') or 'cc')
    ap.add_argument('--opt', default='-O2')
    ap.add_argument('--keep', type=Path, help='write the generated C here')
    ap.add_argument('--reference', action='store_true',
                    help='the plain pcode2c translation (no fnlevel units, no HLE) instead of the production units')
    a = ap.parse_args()
    text, fns, hle_fns = build_c(not a.no_hle and not a.reference, reference=a.reference)
    ents = entries(a.entries)
    job = bytearray(struct.pack('<I', len(ents)))
    for _, raw, plain, crc in ents:
        job += struct.pack('<III', len(raw), len(plain), crc) + raw + plain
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
        q = subprocess.run([str(d / 'e2e.exe'), str(d / 'img.bin'), str(d / 'job.bin'), str(a.repeat)],
                           capture_output=True, text=True, timeout=3600)
    print(f'functions: {" ".join(f"{t:x}" for t in fns)}')
    print(f'HLE: {" ".join(f"{t:x}" for t in hle_fns) or "none (--no-hle)"}')
    print(f'{len(ents)} entries, {sum(len(p) for _, _, p, _ in ents)} bytes: '
          + ', '.join(n.rsplit('/', 1)[-1] for n, *_ in ents[:6]) + (' ...' if len(ents) > 6 else ''))
    print(q.stdout.strip(), q.stderr.strip()[:2000])
    return q.returncode


if __name__ == '__main__':
    sys.exit(main())
