"""Differential oracle of the ComputeTexCoords HLE (tools/recomp/hle/codsp_tc.py, CoDSP 0x4f5940).

The HLE skips a copy on purpose, so fnlevel_diff's bit-for-bit memory check
cannot judge it (fnlevel_diff --hle codsp still checks every fall-back path:
its test_setup forbids the transform). This harness is fnlevel_diff's (same
reference and candidate C: pcode2c translation vs the fnlevel unit with the
HLE, real switch tables, callee stubs, -O0 and -O2 -ffp-model=strict) with:

* realistic states: a stage (tcGen 2/3 mostly, tcMods, a second bundle,
  multitexture), tess.numVertexes 0..63, the fast-path flag, the shader ->
  stage 0 -> registration size chain, the client-unit shadow, and the
  qglTexCoordPointer pointer at a recording harness thunk (stdcall, 4
  arguments); the HLE's state (0 game pointer, 1 redirected, 2 poisoned)
  starts at random, with a GL texcoord pointer per side that is legal for it
  (reference: the pointer 0x4f60e0 registers, (stage0 size, 0x16e8c60); the
  candidate after a redirect may still name a tess array);
* the comparison: registers bit for bit; memory bit for bit except
  (a) bytes of the 2N-float buffer 0x16e8c60 that the candidate left as they
  were (untouched), (b) texcoordsPtr[0] when the reference holds 0x16e8c60
  and the candidate the tess array of the bundle's tcGen, (c) the 5 dead
  argument words below the frame ([E-44, E-24)); at the return, the 8N bytes
  behind texcoordsPtr[0] on each side must be equal, and with the fast-path
  flag on a single-texture stage the GL pointer each side has registered for
  client unit 0 (the last recorded call, or the initial one) must have the
  same size/type/stride and point to identical size*4*N bytes; the
  reference never calls the thunk; calls on another unit fail; and the
  candidate's state must match its GL pointer (0: the reference's pointer,
  1: (2, texcoordsPtr[0]), 2: untouched), 0 after a call without the flag,
  2 after a multitexture stage with it.

--mutants: the HLE with each of a list of deliberate bugs must fail.

    python tools/recomp/hle_tc_diff.py --pcode recomp_out/codsp.pcode \\
        --pe ".local/private/Call of Duty Deluxe Edition/CoDSP.exe" --trials 3000 [--abi-flags] [--mutants]
"""
from __future__ import annotations

import argparse
import dataclasses
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fnlevel  # noqa: E402
import fnlevel_diff  # noqa: E402
import hle  # noqa: E402
import pcode2c  # noqa: E402
from hle import codsp_tc, coduosp_tc  # noqa: E402

LO = 0x4f5940
# --game uo: the harness folds addresses to 16 bits and is laid out for CoDSP.exe, so the
# data of CoDUOSP.exe moves, in the p-code and in the HLE alike, to addresses with the same
# low halves as in CoDSP.exe.
UO_DATA = {a: u & 0xffff0000 | a & 0xffff for a, u in coduosp_tc.DATA.items()}
UO_PCODE = {**{u: UO_DATA[a] for a, u in coduosp_tc.DATA.items()},
            0x4659820: UO_DATA[0x16e8c60] + 8 * 0x100000}  # the loop bound


def uo_text(text):
    """Harness or mutant text of CoDSP.exe with the moved addresses of United Offensive."""
    for a, u in {**UO_DATA, **coduosp_tc.CODE}.items():
        text = text.replace(f'0x{a:x}', f'0x{u:x}')
    return text.replace('0x20000u', '0x100000u')


def uo_mutant(old):
    return uo_text(old.replace('hle_st32(GR(E - 8u), S + 0xacu + 0xc8u * K);', 'hle_st32(GR(E - 4u), S + 0xacu + 0xc8u * K);'))


def uo_pcode(path, out):
    data = Path(path).read_text(encoding='utf-8', errors='surrogateescape')
    names = '|'.join(f'{u:x}' for u in UO_PCODE)
    moved = re.sub(rf':({names})\b', lambda m: f':{UO_PCODE[int(m[1], 16)]:x}', data)
    Path(out).write_text(moved, encoding='utf-8', errors='surrogateescape')
    return Path(out)

TCP = fnlevel_diff.THUNK_BASE + 16 * fnlevel_diff.NTHUNKS   # the recording thunk (6th kind)

SETUP = r"""{
  /* frame, stage, globals (folded: flag 0x075c, N 0x0c88, shader 0x0c70, unit 0x45a4,
     qglTexCoordPointer 0x49a0, texcoordsPtr 0x8c40, buffer 0x8c60, tess arrays 0x0c40) */
  uint32_t E = 0xd000u + 4u * (rng() %% 0x400u);
  st32(mem[0], E, SENTINEL); SETR(0x10, E);
  uint32_t S = 0x2000u + 4u * (rng() %% 0x100u); SETR(0x0, S);
  uint32_t r = rng() %% 100u;
  uint32_t g0 = r < 40u ? 2u : r < 65u ? 3u : r < 75u ? 7u + rng() %% 3u : r < 80u ? 1u : r < 83u ? 0u : rng() %% 24u;
  st32(mem[0], S + 0xa0u, g0);
  st32(mem[0], S + 0xbcu, rng() %% 4u ? 0u : rng() %% 8u ? 1u + rng() %% 2u : word());
  st32(mem[0], S + 0xc0u, 0x3000u + 4u * (rng() %% 64u));
  st32(mem[0], S + 0xccu, rng() %% 6u ? 0u : 1u + rng() %% 0x100u);
  /* bundles 1..7 (the game: 1..7 lightmap without tcMod, the loop runs to its bound): mostly
     tcGen 2/3 without tcMod, ending at a random bundle with tcGen 0 or at the bound; sometimes a
     tcGen that leaves the buffers alone or a tcMod. Every buffer and both tess arrays fold onto
     0x8c60 / 0x0c40, so the copies of the reference land on the same bytes. */
  { const uint32_t end = rng() %% 3u ? 1u + rng() %% 8u : 1u; const uint32_t odd[] = {5u, 0x16u, 0x40u};
    for (uint32_t k = 1u; k < 8u; k++) {
      uint32_t g = k < end ? 2u + rng() %% 2u : 0u, m = 0u;
      if (k < end && rng() %% 12u == 0u) g = odd[rng() %% 3u];
      if (k < end && rng() %% 12u == 0u) m = 1u;
      if (k == end && rng() %% 8u == 0u) g = odd[rng() %% 3u];
      st32(mem[0], S + 0xa0u + 0xc8u * k, g); st32(mem[0], S + 0xbcu + 0xc8u * k, m);
      st32(mem[0], S + 0xc0u + 0xc8u * k, 0x3000u + 4u * (rng() %% 64u));
    } }
  st32(mem[0], S + 0x90u, 2u);
  const uint32_t flag = rng() %% 10u < 7u ? 1u : rng() %% 2u ? 0u : word();
  st32(mem[0], 0x11e075cu, flag);
  const uint32_t n = rng() %% 8u ? rng() %% 7u : rng() %% 64u;
  st32(mem[0], 0x17f0c88u, n);
  const uint32_t SH = 0x3800u + 4u * (rng() %% 32u), ST0 = rng() %% 4u ? S : 0x3a00u + 4u * (rng() %% 32u);
  st32(mem[0], 0x17f0c70u, SH); st32(mem[0], SH + 0x154u, ST0);
  if (ST0 != S) st32(mem[0], ST0 + 0x90u, rng() %% 8u ? 2u : 3u);
  else if (rng() %% 8u == 0u) st32(mem[0], S + 0x90u, 3u);
  st32(mem[0], 0x15345a4u, rng() %% 10u ? 0u : 1u);
  /* qglTexCoordPointer: the glTexCoordPointer thunk, or (1 in 10) not a thunk / not a valid thunk */
  st32(mem[0], 0x15349a0u, rng() %% 10u ? %(tcp)du : rng() %% 2u ? 0x%(base)xu + 16u * 64u : word() & 0x3fffffffu);
  if (rng() %% 10u) regs[0][0x20a] = 0;
  const uint32_t st0 = rng() %% 3u;
  codsp_hle_tc_state = st0; codsp_hle_tc_off = 0u;
  const uint32_t size0 = ld32(mem[0], ld32(mem[0], SH + 0x154u) + 0x90u);
  tc_gl[0] = st0 == 2u ? (tc_reg){1u + rng() %% 4u, 0x1406u, 0u, word()} : (tc_reg){size0, 0x1406u, 0u, 0x16e8c60u};
  /* after a redirect the candidate's pointer may still name a tess array; a redirect
     cannot survive a change of qglTexCoordPointer or of the client unit (0x4f60e0 and
     0x4f4090 run first in every region), so then it is stale and the pointer is the game's */
  const int fresh = ld32(mem[0], 0x15349a0u) == %(tcp)du && ld32(mem[0], 0x15345a4u) == 0u;
  tc_gl[1] = (st0 == 1u && fresh && rng() %% 2u) ? (tc_reg){2u, 0x1406u, 0u, rng() %% 2u ? 0x1670c40u : 0x1650c40u} : tc_gl[0];
  tc_calls[0] = tc_calls[1] = tc_other[0] = tc_other[1] = 0;
  tc_S = S; tc_E = E; tc_n = n; tc_flag = flag; tc_mt = ld32(mem[0], S + 0xccu); tc_st0 = st0;
  tc_src = g0 == 2u ? 0x1670c40u : 0x1650c40u;
  memcpy(tc_init, mem[0], sizeof tc_init);
}"""

HELPERS = r"""
/* hle_tc_diff: the recording qglTexCoordPointer thunk and the comparison */
typedef struct { uint32_t size, type, stride, ptr; } tc_reg;
static tc_reg tc_gl[2];
static int tc_calls[2], tc_other[2];
static uint8_t tc_init[MEMSZ + 64];
static uint32_t tc_S, tc_E, tc_n, tc_flag, tc_mt, tc_src, tc_st0;
static unsigned long tc_more, tc_transformed, tc_restored, tc_poisoned, tc_untouched, tc_fast_single;
static uint32_t th_tcp(uint32_t esp) {
  const int w = MEM == mem[1];
  uint32_t unit; memcpy(&unit, MEM + (0x15345a4u & 0xffffu), 4);
  if (unit != 0u) { tc_other[w]++; return 0; }
  tc_gl[w] = (tc_reg){th_arg(esp, 0), th_arg(esp, 1), th_arg(esp, 2), th_arg(esp, 3)}; tc_calls[w]++;
  /* stricter than the runtime's thunks (EAX only): the HLE must not rely on ECX/EDX surviving */
  set_reg32(REG_ECX, 0xc1c1c1c1u); set_reg32(REG_EDX, 0xd2d2d2d2u);
  return 0x5a5a5a5au; }
static int tc_allowed(unsigned z) {
  const uint32_t n8 = 8u * tc_n;
  if (n8 < 0x4000u && ((z - 0x8c60u) & 0xffffu) < n8)          /* buffer: untouched by the candidate */
    return mem[1][z] == tc_init[z];
  if (((z - ((tc_E - 44u) & 0xffffu)) & 0xffffu) < 20u) return 1;   /* dead argument words */
  if (z >= 0x8c40u && z < 0x8c60u) {                             /* texcoordsPtr[k] */
    const uint32_t k = (z - 0x8c40u) / 4u, w = 0x8c40u + 4u * k;
    const uint32_t g = ld32(tc_init, tc_S + 0xa0u + 0xc8u * k), src = g == 2u ? 0x1670c40u : 0x1650c40u;
    return (g == 2u || g == 3u) && ld32(mem[0], w) == 0x16e8c60u + 0x20000u * k && ld32(mem[1], w) == src; }
  return 0; }
static int tc_same_mem(unsigned *at) {
  for (unsigned z = 0; z < MEMSZ + 64; z++)
    if (mem[0][z] != mem[1][z] && !tc_allowed(z)) { *at = z; return 0; }
  return 1; }
static int tc_eq(uint32_t a, uint32_t b, uint32_t len) {
  for (uint32_t i = 0; i < len; i++) if (mem[0][(a + i) & 0xffffu] != mem[1][(b + i) & 0xffffu]) return 0;
  return 1; }
static int tc_final(int t) {
  const uint32_t rp = ld32(mem[0], 0x8c40u), cp = ld32(mem[1], 0x8c40u), st = codsp_hle_tc_state;
  const uint32_t n8 = 8u * tc_n;
  const char *why = 0;
  if (tc_calls[0] || tc_other[0]) why = "reference called the thunk";
  else if (tc_other[1]) why = "candidate registered on another client unit";
  else if (n8 < 0x4000u && !tc_eq(rp, cp, n8)) why = "data behind texcoordsPtr[0] differ";
  else { for (uint32_t k = 0u; k < 8u && !why && tc_flag != 0u; k++) {  /* bundles the reference copied */
      const uint32_t g = ld32(tc_init, tc_S + 0xa0u + 0xc8u * k);
      if (g == 0u) break;
      if ((g == 2u || g == 3u) && ld32(mem[0], 0x8c40u + 4u * k) == 0x16e8c60u + 0x20000u * k && n8 < 0x4000u
          && !tc_eq(0x16e8c60u + 0x20000u * k, ld32(mem[1], 0x8c40u + 4u * k), n8)) why = "data of a copied bundle differ"; }
    for (uint32_t k = 1u; k < 8u && !why; k++) {
      const uint32_t a = ld32(mem[0], 0x8c40u + 4u * k), b = ld32(mem[1], 0x8c40u + 4u * k);
      if (a != b) { tc_more++; if (n8 < 0x4000u && !tc_eq(a, b, n8)) why = "data behind texcoordsPtr[k] differ"; } } }
  if (why) {}  /* the remaining checks only without an earlier failure */
  else if (tc_flag == 0u) { if (st != 0u || tc_calls[1]) why = "no fast path: state must be 0 and no GL call"; }
  else if (tc_mt != 0u) { if (st != 2u || tc_calls[1]) why = "multitexture: state must be 2 and no GL call"; }
  else {
    tc_fast_single++;
    const tc_reg a = tc_gl[0], b = tc_gl[1];
    if (a.size != b.size || a.type != b.type || a.stride != b.stride) why = "GL pointer size/type/stride differ";
    else if (n8 < 0x4000u && a.size <= 4u && !tc_eq(a.ptr, b.ptr, 4u * a.size * tc_n)) why = "GL draw data differ";
    else if (st == 0u && b.ptr != a.ptr) why = "state 0 but the GL pointer is not the game's";
    else if (st == 1u && (b.ptr != cp || b.size != 2u)) why = "state 1 but the GL pointer is not texcoordsPtr[0]";
    else if (st == 2u && (tc_st0 != 2u || tc_calls[1])) why = "state 2 without a multitexture stage";
    if (tc_calls[1] && b.ptr == 0x16e8c60u) tc_restored++;
    if (cp != rp) tc_transformed++;
  }
  if (st == 2u && tc_mt != 0u && tc_flag != 0u) tc_poisoned++;
  if (cp == rp && tc_flag != 0u && tc_mt == 0u && !tc_calls[1]) tc_untouched++;
  if (why) fprintf(stderr, "trial %d: %s (state %u->%u flag %x n %u ptr0 %x/%x gl %x/%x size %u/%u calls %d)\n",
                   t, why, tc_st0, st, tc_flag, tc_n, rp, cp, tc_gl[0].ptr, tc_gl[1].ptr, tc_gl[0].size,
                   tc_gl[1].size, tc_calls[1]);
  return why == 0; }
"""

# (name, old, new): deliberate bugs in the HLE body; each must be detected.
MUTANTS = [
    ('size 3 registered', 'hle_st32(GR(E - 40u), 2u)', 'hle_st32(GR(E - 40u), 3u)'),
    ('lightmap from texture array', "g0 == 2u ? 0x1670c40u : 0x1650c40u", '0x1670c40u'),
    ('tcMods ignored', '&& m0 == 0u && size0', '&& size0'),
    ('no restore', 'if (st == 1u) {', 'if (0) {'),
    ('no poison', 'codsp_hle_tc_state = 2u; CODSP_TC_STAT(60, 1u);', 'CODSP_TC_STAT(60, 1u);'),
    ('EDX left by the thunk (restore)', 'HLE_SET(0x0, S); HLE_SET(0x4, ecx0); HLE_SET(0x8, edx0);', 'HLE_SET(0x0, S); HLE_SET(0x4, ecx0);'),
    ('ECX left by the thunk', 'HLE_SET(0x0, flag); HLE_SET(0x4, 0u); HLE_SET(0x8, edx0);',
     'HLE_SET(0x0, flag); HLE_SET(0x8, edx0);'),
    ('flags of add from E', 'hle_flags_add(guest_regs, E - 8u, 8u);', 'hle_flags_add(guest_regs, E, 8u);'),
    ('redirect not remembered', 'codsp_hle_tc_state = 1u;', 'codsp_hle_tc_state = 0u;'),
    ('fast-path flag ignored', 'if (flag == 0u) { codsp_hle_tc_state = 0u; HLE_FALLBACK(); }',
     'if (flag == 0u) { codsp_hle_tc_state = 0u; }'),
    ('client unit not checked', 'hle_ld32(GR(0x15345a4u)) == 0u && fp', 'fp'),
    ('registration size not checked', '&& size0 == 2u && gl_ok', '&& gl_ok'),
    ('frame local [E-8] not updated', 'hle_st32(GR(E - 8u), S + 0xacu + 0xc8u * K);', ''),
    ('bundle k: texture array for every tcGen', "hle_ld32(GR(S + 0xa0u + 0xc8u * k)) == 2u ? 0x1670c40u : 0x1650c40u)",
     '0x1670c40u)'),
    # (the plan is read before and after the call: these change both readings)
    ('bundle k: tcMod not checked', "(g != 2u && g != 3u) || hle_ld32(GR(S + 0xbcu + 0xc8u * K", "(g != 2u && g != 3u) || 0 && (GR(S + 0xbcu + 0xc8u * K"),
    ('bundle k: other tcGen accepted', "(g != 2u && g != 3u) || hle_ld32(GR(S + 0xbcu + 0xc8u * K", "hle_ld32(GR(S + 0xbcu + 0xc8u * K"),
    ('bundle k: pointer left at the (uncopied) buffer',
     "hle_ld32(GR(S + 0xa0u + 0xc8u * k)) == 2u ? 0x1670c40u : 0x1650c40u)", '0x16e8c60u + 0x20000u * k)'),
    ('texcoordsPtr[K] not written', 'if (K < 8u) hle_st32(GR(0x16e8c40u + 4u * K), 0x16e8c60u + 0x20000u * K);', ''),
    ('loop bound 7', '< 8u; K', '< 7u; K'),
    ('restore with the wrong size', 'hle_st32(GR(E - 16u), size0);', 'hle_st32(GR(E - 16u), 2u);'),
]


def patch_harness(text, moved=str):
    reps = [
        ('#define NTHUNKS 5', '#define NTHUNKS 6'),
        ('static uint32_t (*const th_fn[NTHUNKS])(uint32_t) = {th_cdecl, th_store, th_float, th_clobber, th_ret};',
         'static uint32_t th_tcp(uint32_t esp);\n'
         'static uint32_t (*const th_fn[NTHUNKS])(uint32_t) = {th_cdecl, th_store, th_float, th_clobber, th_ret, th_tcp};'),
        ('static const int th_pop[NTHUNKS] = {0, 8, 4, 0, 12};', 'static const int th_pop[NTHUNKS] = {0, 8, 4, 0, 12, 16};'),
        ('FNL_MAIN_ATTR int main(void) {', moved(HELPERS) + 'FNL_MAIN_ATTR int main(void) {'),
        ('if (!same(mem[0], mem[1], MEMSZ + 64, 0, &at)) {', 'if (!tc_same_mem(&at)) {'),
        ('if (pcs[0] == SENTINEL) { returned++; break; }',
         'if (pcs[0] == SENTINEL) { if (!tc_final(t)) { mismatches++; break; } returned++; break; }'),
        ('  return mismatches ? 1 : 0;\n}',
         '  printf("tc: fast_single=%lu transformed=%lu more_bundles=%lu restored=%lu poisoned=%lu untouched=%lu\\n",'
         ' tc_fast_single, tc_transformed, tc_more, tc_restored, tc_poisoned, tc_untouched);\n'
         '  return mismatches ? 1 : 0;\n}'),
    ]
    for old, new in reps:
        if text.count(old) != 1:
            raise SystemExit(f'harness patch point not found once: {old[:60]!r}')
        text = text.replace(old, new)
    return text


def run(pcode, pe, *, trials, seed, abi_flags, cc, body=None, opts=None, label='', uo=False):
    insns, userops, funcs = pcode2c.parse(Path(pcode))
    bodies = fnlevel.parse_bodies(pcode)
    lo, text = (coduosp_tc.ENTRY, uo_text) if uo else (LO, str)
    fn = fnlevel.function_insns(insns, funcs, lo, bodies)
    f = coduosp_tc.port(UO_DATA) if uo else codsp_tc.COMPUTE_TEXCOORDS
    f = dataclasses.replace(f, body=body if body is not None else f.body,
                            test_setup=text(SETUP % dict(tcp=TCP, base=fnlevel_diff.THUNK_BASE)))
    unit = dataclasses.replace((coduosp_tc if uo else codsp_tc).UNITS[0], functions=(f,))
    saved = fnlevel_diff.harness
    fnlevel_diff.harness = lambda *a, **k: patch_harness(saved(*a, **k), text)
    try:
        info, results = fnlevel_diff.verify_one(
            fn, funcs, lo, userops, trials=trials, seed=seed, abi_flags=abi_flags, cc=cc, opts=opts,
            hle_unit=unit, pe=fnlevel_diff.harness_pe(pe), hle_starts_only=True, special_fp=0)
    finally:
        fnlevel_diff.harness = saved
    return info, results


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--game', choices=('cod1', 'uo'), default='cod1')
    ap.add_argument('--pcode', type=Path, help='default recomp_out/<module>.pcode')
    ap.add_argument('--pe', type=Path, help='default: the executable in .local/private')
    ap.add_argument('--trials', type=int, default=3000)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--abi-flags', action='store_true')
    ap.add_argument('--x87-double-slots', action='store_true', default=True)
    ap.add_argument('--stats', action='store_true', help='also compile the counters (-DCODRECOMP_TC_STATS)')
    ap.add_argument('--mutants', action='store_true', help='each deliberate bug in MUTANTS must be detected')
    ap.add_argument('--cc')
    args = ap.parse_args()
    uo = args.game == 'uo'
    args.pcode = args.pcode or Path('recomp_out/coduosp.pcode' if uo else 'recomp_out/codsp.pcode')
    args.pe = args.pe or Path('.local/private/Call of Duty Deluxe Edition') / ('CoDUOSP.exe' if uo else 'CoDSP.exe')
    with tempfile.TemporaryDirectory() as folder:
        if uo:
            args.pcode = uo_pcode(args.pcode, Path(folder) / 'moved.pcode')
        return check(args, uo)


def check(args, uo):
    fnlevel.DSLOTS = args.x87_double_slots
    cc = args.cc or shutil.which('clang') or shutil.which('cc')
    opts = fnlevel_diff.bitwise_opts(cc)
    if args.stats:
        opts = tuple((o, [*e, '-DCODRECOMP_TC_STATS']) for o, e in opts)
    bad = 0
    if args.mutants:
        base = (coduosp_tc.port(UO_DATA) if uo else codsp_tc.COMPUTE_TEXCOORDS).body
        for name, old, new in MUTANTS:
            if uo:
                old, new = uo_mutant(old), uo_text(new)
            if not base.count(old):
                print(f'mutant {name!r}: pattern not found'); bad = 1; continue
            _, results = run(args.pcode, args.pe, trials=args.trials, seed=args.seed, abi_flags=False, cc=cc,
                             body=base.replace(old, new), opts=opts[:1], uo=uo)
            caught = all(rc != 0 and 'compile failed' not in out for _, rc, out in results)
            print(f'mutant {name!r}: {"detected" if caught else "NOT DETECTED"} '
                  f'{results[0][2].strip().splitlines()[-1][:200] if results[0][2].strip() else ""}')
            bad |= not caught
        return 1 if bad else 0
    info, results = run(args.pcode, args.pe, trials=args.trials, seed=args.seed, abi_flags=args.abi_flags,
                        cc=cc, opts=opts, uo=uo)
    lo = coduosp_tc.ENTRY if uo else LO
    print(f'{lo:x} {info}')
    for opt, rc, out in results:
        print(f'{lo:x} {opt} rc={rc} {out.strip()[:3000]}')
        bad |= rc != 0
    return 1 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main())
