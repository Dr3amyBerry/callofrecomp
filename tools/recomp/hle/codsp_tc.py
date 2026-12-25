"""HLE units of CoDSP.exe, fourth file: ComputeTexCoords (0x4f5940) without the avoidable copy.

0x4f5940 fills the texture coordinates of each bundle of a shader stage
(EAX = stage; bundle k at stage + 0xc8 k: tcGen at +0xa0, numTexMods at
+0xbc, texMods at +0xc0). It first points svars.texcoordsPtr[k]
(0x16e8c40 + 4 k) at its scratch buffer svars.texcoords[k] (0x16e8c60 +
0x20000 k). For tcGen texture (2: tess.texCoords[0], 0x1670c40) and lightmap
(3: tess.texCoords[1], 0x1650c40) the game already avoids the copy when it
can: with no tcMod and DAT_011e075c == 0 it points texcoordsPtr[k] at the
tess array itself. It copies 2 N floats into the buffer (`rep movsd`) when
tcMods modify the copy in place (unavoidable), or on the fast path
DAT_011e075c == 1.

The fast path is set by RB_StageIteratorGeneric (0x4f60e0) for a shader
whose stage 0 has a single texture: it calls 0x4f4090 (client texture unit
0), registers qglTexCoordPointer(stage0 + 0x90, GL_FLOAT, 0, 0x16e8c60)
BEFORE the lock, and every stage drawn until it clears the flag
(0x4f6070 main pass, dlight loop, 0x4f5f50 fog passes; each through
0x4f5de0 -> 0x4f5940 -> draw) relies on that registration: 0x4f5de0 does not
register texcoords when the flag is set. In the whole binary 0x16e8c60 is
read only through that registration and through texcoordsPtr[0]; every other
reader (0x4f5de0 without the flag, the multitexture path 0x4f38b0, the VBO
iterators 0x503ab0/0x5042b0/0x504f20/0x5059b0, the vertex-program switches
0x4acb20...) goes through the pointer table, which the game itself aliases
to the tess arrays when it does not copy.

Transformation (fast path, bundle 0, tcGen 2 or 3, numTexMods == 0, stage
single-texture (+0xcc == 0), registration size stage0 + 0x90 == 2, client
unit shadow DAT_015345a4 == 0, qglTexCoordPointer a host thunk): no copy;
texcoordsPtr[0] = the tess array, and qglTexCoordPointer(2, GL_FLOAT, 0,
tess array) is called through the same thunk the game calls (indirect call
through [0x15349a0], run in place by fnl_tcall as a translated CALLIND
would). That is exactly the non-fast path of the game for bundle 0 (pointer
to the source, then registration of that pointer in 0x4f5de0), so the draw
reads the same 2 N floats from the source instead of from an identical copy;
the source does not change until the next tess, whose stages register their
texcoords again (0x4f60e0 on the fast path, 0x4f5de0 otherwise).
Everything else is the x86 result: the same registers (EAX = 0, ECX = 0,
EDX unchanged, EBX/EBP/ESI/EDI popped back, flags of `add esp, 8`), the same
frame words, texcoordsPtr[1] = 0x1708c60. Differences, all unobservable:
the 2 N floats of 0x16e8c60 keep their old contents (read by nobody before
the next write: every reader goes through the registration or the table,
which now name the source), texcoordsPtr[0] names the source (as the
game's own non-fast path leaves it), the GL texcoord pointer of unit 0
names the source (likewise), and the call leaves its 5 argument words in
dead stack below the frame ([E-44, E-24), E = ESP at entry).

The loop runs over up to 8 bundles until a tcGen 0; on the TECNO the
stages of the fast path carry tcGen lightmap without tcMod in bundles 1..7
too, so the x86 copies the lightmap array into svars.texcoords[1..7] (7 of
the 8 copies per call; texcoords 4f5940 counters, Stalingrad 2026-12-25).
When every bundle before the first tcGen 0 (or the loop bound) is tcGen 2/3
without tcMod, those copies go too: texcoordsPtr[k] = the tess array, as the
game's non-fast path sets it. No GL registration names svars.texcoords[k]
(0x16e8c60 + 0x20000 k: k >= 1 never appears as a constant in the PE; the
loop builds it), and texcoordsPtr[k] for k >= 1 is read only by 0x4f3d80
(multitexture, called by 0x4f5de0 after its own 0x4f5940 call) and by the
VBO iterators (0x503ab0/0x5042b0/0x504f20/0x5059b0, each after its own
0x4f5940 call), all for reading. Otherwise bundles 1..7 run translated from
0x4f5b96 after bundle 0.

Later calls in the same fast-path region that are not transformed (a
dlight or fog stage with another tcGen, tcMods) must find the registration
the game made: codsp_hle_tc_state remembers a redirect (1), and such a call
first re-registers qglTexCoordPointer(stage0 + 0x90, GL_FLOAT, 0,
0x16e8c60) (the very call of 0x4f60e0, on client unit 0 as there) and runs
the translation. In the region only 0x4f3d80 (multitexture stages, +0xcc !=
0) and 0x4f38b0 change texcoord pointers or the client unit (call graph of
the stage loop, 0x4f4fa0, 0x4f3330, 0x4cb3b0, 0x4cb710, 0x4f3a70, 0x4f3c70,
0x4f32c0, 0x4f4bd0, 0x4f4090: only 0x4f4090 and 0x4fce80 select a unit, unit
0 / the server unit, which is 0 there), so a multitexture stage under the
flag poisons the state (2: neither transform nor restore) until a call
without the flag (0x4f5de0 then registers texcoordsPtr[0] itself, and the
next region starts with 0x4f60e0's registration). A stale redirect at the
start of a new region only makes the restore redundant (the same pointer and
size 0x4f60e0 has just registered).

Every case not covered goes to the translation from the entry
(HLE_FALLBACK), including calls whose stage, frame, buffer and source
ranges are not provably disjoint (fnlevel_diff folds guest memory; the game
never fails these checks). If the thunk cannot run in place (CODRECOMP_TRACE
_FAULT), the transform is undone (pointer and copy as the x86 does them) and
disabled for good, so no restore is ever needed then.

Opt-in counters (`-DCODRECOMP_TC_STATS`, added to the generated sources by
build_android.py --memcpy-stats; printed with profile/frame_stats by
runtime/memcpy_stats.c): codsp_hle_tc_stats[], per bundle by tcGen kind x
fast path x tcMod present (bundles, bytes the x86 copies or fills), then
calls, transformed calls and bytes, restores, poisonings, avoidable copies
(fast path, any bundle, tcGen 2/3, no tcMod; avoidable_kept = calls with
bundle 0 such that were not transformed). Layout in CODSP_TC_STATS_LAYOUT below.

Verified by tools/recomp/hle_tc_diff.py (fnlevel_diff harness, realistic
stage/tess states, a recording qglTexCoordPointer thunk, memory compared bit
for bit except the buffer, texcoordsPtr[0] and the dead argument words, the
data behind texcoordsPtr[0] and behind the GL pointer each side has
registered compared byte for byte) and by fnlevel_diff --hle codsp (every
fall-back path bit-exact).
"""
from . import HleFunction, HleUnit, codsp

# Guest addresses (CoDSP.exe 1.5).
TC_PTR = 0x16e8c40      # svars.texcoordsPtr[8]
TC_BUF = 0x16e8c60      # svars.texcoords[0] (0x20000 bytes per bundle)
FASTPATH = 0x11e075c    # set by RB_StageIteratorGeneric for single-texture shaders
NUM_VERTS = 0x17f0c88   # tess.numVertexes
TESS_SHADER = 0x17f0c70
CLIENT_UNIT = 0x15345a4  # glState client active texture shadow
QGL_TEXCOORDPOINTER = 0x15349a0
JUMP_TABLE = 0x4f5ccc   # switch (tcGen)

# codsp_hle_tc_stats[] (uint64). Rows: kind 0 texture (tcGen 2, 2 floats from
# 0x1670c40), 1 lightmap (3, 0x1650c40), 2 normal (7, 3 floats from
# 0x1698c40 = tess.normal), 3 tangent (8, 0x16c8c40, built by 0x50abf0),
# 4 binormal (9, 0x16b0c40, idem), 5 zero fill (1, rep stosd), 6 other (computed
# into the buffer by code, or nothing). stats[((kind*2 + fast)*2 + tcmod)*2 + 0]
# = bundles, [+1] = bytes the x86 copies (kinds 0-4: memmove) or fills (kind 5).
CODSP_TC_STATS_LAYOUT = {
    'rows': 56, 'calls': 56, 'transformed': 57, 'transformed_bytes': 58, 'restores': 59,
    'poisoned': 60, 'avoidable': 61, 'avoidable_bytes': 62, 'avoidable_not_transformed': 63,
    'size': 64,
}

SUPPORT = r"""
#ifndef CODSP_TC_STATE
#define CODSP_TC_STATE
/* 0: the GL texcoord pointer is the game's; 1: this HLE redirected it to a
   tess array in the current fast-path region; 2: a multitexture stage ran
   under the fast path (unknown: neither transform nor restore). */
FNL_HIDDEN uint32_t codsp_hle_tc_state;
FNL_HIDDEN uint32_t codsp_hle_tc_off;   /* the thunk could not run in place */
#endif
#ifdef CODRECOMP_TC_STATS
FNL_HIDDEN unsigned long long codsp_hle_tc_stats[64];
#define CODSP_TC_STAT(i, v) (codsp_hle_tc_stats[(i)] += (v))
static void codsp_tc_count(const uint8_t *guest_mem, uint32_t s, uint32_t flag) {
  const unsigned long long n = hle_ld32(GR(0x17f0c88u));
  const unsigned fast = flag != 0u;
  codsp_hle_tc_stats[56]++;
  for (uint32_t k = 0; k < 8u; k++) {
    const uint32_t g = hle_ld32(GR(s + 0xa0u + 0xc8u * k)), mod = hle_ld32(GR(s + 0xbcu + 0xc8u * k)) != 0u;
    if (g == 0u) break;
    const unsigned kind = g == 2u ? 0u : g == 3u ? 1u : g == 7u ? 2u : g == 8u ? 3u : g == 9u ? 4u : g == 1u ? 5u : 6u;
    unsigned long long bytes = 0;
    if (kind <= 1u && (fast || mod)) bytes = 8u * n;
    else if (kind >= 2u && kind <= 4u && mod) bytes = 12u * n;
    else if (kind == 5u) bytes = 8u * n;
    const unsigned i = ((kind * 2u + fast) * 2u + mod) * 2u;
    codsp_hle_tc_stats[i]++; codsp_hle_tc_stats[i + 1u] += bytes;
    if (kind <= 1u && fast && !mod) { codsp_hle_tc_stats[61]++; codsp_hle_tc_stats[62] += 8u * n; }
  }
}
#define CODSP_TC_COUNT(s, flag) codsp_tc_count(guest_mem, (s), (flag))
#else
#define CODSP_TC_STAT(i, v) ((void)0)
#define CODSP_TC_COUNT(s, flag) ((void)0)
#endif
"""

# E = ESP at entry, S = EAX (stage). x86 path transformed: sub esp,8; push
# ebx/ebp/esi/edi ([E-12], [E-16], [E-20], [E-24]); [E-4] = 0x16e8c60,
# [E-8] = S+0xac; ptr[0] = 0x16e8c60; tcGen via jump table; flag != 0:
# rep movsd 2N dwords tess -> buffer (ECX = 0); ESI = [E-8]; at 0x4f5b96
# numTexMods <= 0 skips the tcMod loop; EBX = 0x1708c60, ESI = S+0x174, EBP =
# ptr+4, [E-4]/[E-8] updated, ptr[1] = 0x1708c60, EAX = bundle 1 tcGen = 0
# -> jump table[0] = 0x4f5cc2: pop edi/esi/ebp/ebx, add esp,8, ret.
BODY = r"""
const uint32_t S = HLE_REG(0x0), E = HLE_REG(0x10);
const uint32_t flag = hle_ld32(GR(0x11e075cu));
CODSP_TC_COUNT(S, flag);
const uint32_t st = codsp_hle_tc_state;
if (flag == 0u) { codsp_hle_tc_state = 0u; HLE_FALLBACK(); }
if (hle_ld32(GR(S + 0xccu)) != 0u) {   /* multitexture stage: 0x4f3d80 sets the pointers itself */
  codsp_hle_tc_state = 2u; CODSP_TC_STAT(60, 1u); HLE_FALLBACK(); }
if (st == 2u || codsp_hle_tc_off) HLE_FALLBACK();
const uint32_t g0 = hle_ld32(GR(S + 0xa0u)), m0 = hle_ld32(GR(S + 0xbcu)), n = hle_ld32(GR(0x17f0c88u));
const uint32_t size0 = hle_ld32(GR(hle_ld32(GR(hle_ld32(GR(0x17f0c70u)) + 0x154u)) + 0x90u));
const uint32_t fp = hle_ld32(GR(0x15349a0u));
const int gl_ok = hle_ld32(GR(0x15345a4u)) == 0u && fp >= GUEST_THUNK_BASE;
const uint32_t src = g0 == 2u ? 0x1670c40u : 0x1650c40u;
/* Bundles 1..K-1 that the x86 also copies on the fast path (tcGen 2/3, no tcMod) and K:
   the first bundle with tcGen 0, or 8 (the loop bound). multi: no other bundle before K. */
uint32_t K = 1u; int multi = 1;
for (; K < 8u; K++) {
  const uint32_t g = hle_ld32(GR(S + 0xa0u + 0xc8u * K));
  if (g == 0u) break;
  if ((g != 2u && g != 3u) || hle_ld32(GR(S + 0xbcu + 0xc8u * K)) != 0u) { multi = 0; break; }
}
const uint32_t tl = multi ? 0xc8u * (K < 8u ? K : 7u) + 0x20u : 0xccu;  /* stage words the x86 reads */
const uint32_t nb = multi ? K : 1u;                                    /* buffers the x86 fills */
int ok = (g0 == 2u || g0 == 3u) && m0 == 0u && size0 == 2u && gl_ok && guest_regs[0x20a] == 0u && n <= 0x4000u
         && hle_ld32(GR(0x4f5cccu + 8u)) == 0x4f59c0u && hle_ld32(GR(0x4f5cccu + 12u)) == 0x4f598au
         && hle_ld32(GR(0x4f5cccu)) == 0x4f5cc2u;
if (ok) {  /* ranges: frame+arguments F, stage T, table P, buffers B_k, sources, and the words read */
  const uint32_t n8 = 8u * n;
  const uint8_t *F = GR(E - 44u), *T = GR(S + 0xa0u), *P = GR(0x16e8c40u);
  ok = HLE_SPAN(E - 44u, 48u) && HLE_SPAN(S + 0xa0u, tl) && HLE_SPAN(0x16e8c40u, 0x20u)
       && hle_apart(T, tl, F, 48u) && hle_apart(T, tl, P, 0x20u) && hle_apart(F, 48u, P, 0x20u)
       && hle_apart(F, 48u, GR(0x11e075cu), 4u) && hle_apart(F, 48u, GR(0x17f0c88u), 4u)
       && hle_apart(F, 48u, GR(0x4f5cccu), 0x58u) && hle_apart(P, 0x20u, GR(0x11e075cu), 4u)
       && hle_apart(P, 0x20u, GR(0x17f0c88u), 4u) && hle_apart(P, 0x20u, GR(0x4f5cccu), 0x58u);
  for (uint32_t j = 0; ok && n8 && j < 2u; j++) {  /* both tess arrays (bundles may mix them) */
    const uint32_t xa = j ? 0x1650c40u : 0x1670c40u;
    const uint8_t *X = GR(xa);
    ok = HLE_SPAN(xa, n8) && hle_apart(X, n8, F, 48u) && hle_apart(X, n8, P, 0x20u);
    for (uint32_t k = 0; ok && k < nb; k++) {
      const uint32_t ba = 0x16e8c60u + 0x20000u * k;
      const uint8_t *B = GR(ba);
      ok = HLE_SPAN(ba, n8) && hle_apart(B, n8, T, tl) && hle_apart(B, n8, F, 48u) && hle_apart(B, n8, P, 0x20u)
           && hle_apart(B, n8, X, n8) && hle_apart(B, n8, GR(0x11e075cu), 4u)
           && hle_apart(B, n8, GR(0x17f0c88u), 4u) && hle_apart(B, n8, GR(0x4f5cccu), 0x58u);
    }
  }
}
if (!ok) {
  if ((g0 == 2u || g0 == 3u) && m0 == 0u) CODSP_TC_STAT(63, 1u);
  if (st == 1u) {  /* re-register 0x4f60e0's pointer before the translation draws from the buffer */
    if (!gl_ok || !HLE_SPAN(E - 20u, 20u)) { codsp_hle_tc_state = 0u; HLE_FALLBACK(); }
    /* qglTexCoordPointer(size0, GL_FLOAT, 0, 0x16e8c60) returning to the entry; the
       5 words are dead: the prologue rewrites [E-20, E) before reading memory */
    hle_st32(GR(E - 4u), 0x16e8c60u); hle_st32(GR(E - 8u), 0u); hle_st32(GR(E - 12u), 0x1406u);
    hle_st32(GR(E - 16u), size0); hle_st32(GR(E - 20u), 0x4f5940u);
    const uint32_t ecx0 = HLE_REG(0x4), edx0 = HLE_REG(0x8);
    HLE_SET(0x10, E - 20u); PC = fp;
    if (!fnl_tcall(guest_regs, guest_mem)) {  /* not in the runtime: the transform's call ran first */
      HLE_SET(0x10, E); codsp_hle_tc_off = 1u; codsp_hle_tc_state = 0u; HLE_FALLBACK(); }
    codsp_hle_tc_state = 0u; CODSP_TC_STAT(59, 1u);
    if (PC != 0x4f5940u) return;
    HLE_SET(0x0, S); HLE_SET(0x4, ecx0); HLE_SET(0x8, edx0);  /* the thunk returns EAX; ESP is E again */
  }
  HLE_FALLBACK();
}
const uint32_t ebx0 = HLE_REG(0xc), ebp0 = HLE_REG(0x14), esi0 = HLE_REG(0x18), edi0 = HLE_REG(0x1c), edx0 = HLE_REG(0x8);
hle_st32(GR(E - 12u), ebx0); hle_st32(GR(E - 16u), ebp0); hle_st32(GR(E - 20u), esi0); hle_st32(GR(E - 24u), edi0);
hle_st32(GR(E - 4u), 0x16e8c60u); hle_st32(GR(E - 8u), S + 0xacu);
hle_st32(GR(0x16e8c40u), src);  /* the x86 stores 0x16e8c60 and copies 2N dwords there */
/* qglTexCoordPointer(2, GL_FLOAT, 0, src), returning to 0x4f5b96 with the x86 state there */
hle_st32(GR(E - 28u), src); hle_st32(GR(E - 32u), 0u); hle_st32(GR(E - 36u), 0x1406u);
hle_st32(GR(E - 40u), 2u); hle_st32(GR(E - 44u), 0x4f5b96u);
HLE_SET(0x0, flag); HLE_SET(0x4, 0u); HLE_SET(0xc, 0x16e8c60u); HLE_SET(0x14, 0x16e8c40u);
HLE_SET(0x18, S + 0xacu); HLE_SET(0x1c, 0x16e8c60u + 8u * n); HLE_SET(0x10, E - 44u);
codsp_hle_tc_state = 1u;
PC = fp;
if (!fnl_tcall(guest_regs, guest_mem)) {
  /* CODRECOMP_TRACE_FAULT: undo (the x86 pointer and copy) and stop transforming */
  codsp_hle_tc_off = 1u; codsp_hle_tc_state = 0u;
  hle_st32(GR(0x16e8c40u), 0x16e8c60u);
  if (n) memmove(GR(0x16e8c60u), GR(src), 8u * (size_t)n);
  HLE_SET(0x10, E - 24u);
  HLE_TRANSLATED(0x4f5b96u); return;
}
CODSP_TC_STAT(57, 1u);
if (PC != 0x4f5b96u) { CODSP_TC_STAT(58, 8u * (unsigned long long)n); return; }
HLE_SET(0x0, flag); HLE_SET(0x4, 0u); HLE_SET(0x8, edx0);  /* the x86 state at 0x4f5b96 */
/* the same plan read again after the call (the runtime's thunks write no guest memory) */
uint32_t K2 = 1u; int multi2 = hle_ld32(GR(S + 0xbcu)) == 0u;
for (; multi2 && K2 < 8u; K2++) {
  const uint32_t g = hle_ld32(GR(S + 0xa0u + 0xc8u * K2));
  if (g == 0u) break;
  if ((g != 2u && g != 3u) || hle_ld32(GR(S + 0xbcu + 0xc8u * K2)) != 0u) multi2 = 0;
}
if (!multi || !multi2 || K2 != K) { CODSP_TC_STAT(58, 8u * (unsigned long long)n); HLE_TRANSLATED(0x4f5b96u); return; }
CODSP_TC_STAT(58, 8u * (unsigned long long)n * K);
/* 0x4f5b96 for bundles 0..K-1: no tcMod; bundles 1..K-1 as bundle 0, without the copy
   (texcoordsPtr[k] = the tess array, as the game's non-fast path; no GL registration
   names svars.texcoords[k]); then bundle K has tcGen 0 (0x4f5cc2) or the loop ends */
for (uint32_t k = 1u; k < K; k++)
  hle_st32(GR(0x16e8c40u + 4u * k), hle_ld32(GR(S + 0xa0u + 0xc8u * k)) == 2u ? 0x1670c40u : 0x1650c40u);
hle_st32(GR(E - 4u), 0x16e8c60u + 0x20000u * K); hle_st32(GR(E - 8u), S + 0xacu + 0xc8u * K);
if (K < 8u) hle_st32(GR(0x16e8c40u + 4u * K), 0x16e8c60u + 0x20000u * K);
HLE_SET(0x1c, hle_ld32(GR(E - 24u))); HLE_SET(0x18, hle_ld32(GR(E - 20u)));
HLE_SET(0x14, hle_ld32(GR(E - 16u))); HLE_SET(0xc, hle_ld32(GR(E - 12u)));
HLE_SET(0x0, 0u);
hle_flags_add(guest_regs, E - 8u, 8u);
HLE_SET(0x10, E);
HLE_RET(0u);
"""

COMPUTE_TEXCOORDS = HleFunction(
    0x4f5940, BODY, 0, '0x4f5940 ComputeTexCoords: fast-path texture/lightmap bundle without the copy',
    support=SUPPORT, callsite=False,
    # fnlevel_diff --hle (bit-exact memory): never transform or restore, so the
    # check covers every fall-back path; hle_tc_diff.py checks the transform.
    test_setup='codsp_hle_tc_state = 2u; codsp_hle_tc_off = 0u;')

UNITS = [
    HleUnit(0x4f5940, (COMPUTE_TEXCOORDS,), 'ComputeTexCoords (tess.texCoords -> svars.texcoords)'),
]

# Join the module's registry (hle.registry('codsp') reads codsp.UNITS).
codsp.UNITS.extend(u for u in UNITS if u.lo not in {v.lo for v in codsp.UNITS})
