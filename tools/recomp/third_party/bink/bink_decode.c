/*
 * Bink 1 video (revisions f to i) and DCT audio, from a file in memory.
 *
 * Reduced from FFmpeg n7.1: libavcodec/bink.c, binkdsp.c, binkaudio.c,
 * wma_freqs.c and libavformat/bink.c.
 * Copyright (c) 2009 Konstantin Shishkov
 * Copyright (C) 2011 Peter Ross <pross@xvid.org>
 * Copyright (c) 2007-2011 Peter Ross (pross@xvid.org), 2009 Daniel Verkamp (audio)
 *
 * This library is free software; you can redistribute it and/or modify it under
 * the terms of the GNU Lesser General Public License as published by the Free
 * Software Foundation; either version 2.1 of the License, or (at your option)
 * any later version. It is distributed WITHOUT ANY WARRANTY; see the licence.
 *
 * Changes: no FFmpeg dependencies (own bit reader, code tables and DCT), no
 * alpha, no revisions b and k, no RDFT audio, one audio track.
 */
#include "bink_decode.h"
#include "binkdata.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

/* ---- bits, least significant first; past the end they read as zero ---- */
typedef struct { const uint8_t *p; size_t size, pos; } bits;   /* size, pos in bits */
static inline uint32_t peek(const bits *b) {
    const size_t at = b->pos >> 3, end = b->size >> 3;
    uint64_t v = 0;
    if (at + 8 <= end) memcpy(&v, b->p + at, 8);
    else for (size_t i = at; i < end; i++) v |= (uint64_t)b->p[i] << (8 * (i - at));
    return (uint32_t)(v >> (b->pos & 7));
}
static inline uint32_t take(bits *b, int n) {
    if (!n) return 0;
    const uint32_t v = peek(b) & (0xFFFFFFFFu >> (32 - n));
    b->pos += (size_t)n;
    return v;
}
static inline int bit(bits *b) { return (int)take(b, 1); }
static inline int left(const bits *b) { return b->pos >= b->size ? 0 : (int)(b->size - b->pos); }
static inline int signed_value(bits *b, int v) { return bit(b) ? -v : v; }
static inline void align32(bits *b) { b->pos = (b->pos + 31) & ~(size_t)31; }

/* ---- 4-bit symbols: 16 fixed code tables plus a permutation per use ---- */
static uint8_t code_table[16][128];   /* length << 4 | leaf */
typedef struct { int table; uint8_t syms[16]; } tree;
static void init_codes(void) {
    if (code_table[0][0]) return;
    for (int t = 15; t >= 0; t--)
        for (int s = 0; s < 16; s++) {
            const int len = bink_tree_lens[t][s];
            for (int c = bink_tree_bits[t][s]; c < 128; c += 1 << len) code_table[t][c] = (uint8_t)(len << 4 | s);
        }
}
static inline int symbol(bits *b, const tree *t) {
    const uint8_t e = code_table[t->table][peek(b) & 127];
    b->pos += e >> 4;
    return t->syms[e & 15];
}
static void merge(bits *b, uint8_t *dst, const uint8_t *src, int size) {
    const uint8_t *src2 = src + size;
    int size2 = size;
    do {
        if (!bit(b)) { *dst++ = *src++; size--; }
        else { *dst++ = *src2++; size2--; }
    } while (size && size2);
    while (size--) *dst++ = *src++;
    while (size2--) *dst++ = *src2++;
}
static int read_tree(bits *b, tree *t) {
    uint8_t tmp1[16] = {0}, tmp2[16], *in = tmp1, *out = tmp2;
    if (left(b) < 4) return -1;
    t->table = (int)take(b, 4);
    if (!t->table) {
        for (int i = 0; i < 16; i++) t->syms[i] = (uint8_t)i;
        return 0;
    }
    if (bit(b)) {
        int len = (int)take(b, 3);
        for (int i = 0; i <= len; i++) { t->syms[i] = (uint8_t)take(b, 4); tmp1[t->syms[i]] = 1; }
        for (int i = 0; i < 16 && len < 15; i++) if (!tmp1[i]) t->syms[++len] = (uint8_t)i;
    } else {
        const int len = (int)take(b, 2);
        for (int i = 0; i < 16; i++) in[i] = (uint8_t)i;
        for (int i = 0; i <= len; i++) {
            const int size = 1 << i;
            for (int k = 0; k < 16; k += size << 1) merge(b, out + k, in + k, size);
            uint8_t *swap = in; in = out; out = swap;
        }
        memcpy(t->syms, in, 16);
    }
    return 0;
}

/* ---- state ---- */
enum { BLOCK_TYPES, SUB_BLOCK_TYPES, COLORS, PATTERN, X_OFF, Y_OFF, INTRA_DC, INTER_DC, RUN, SOURCES };
enum { SKIP_BLOCK, SCALED_BLOCK, MOTION_BLOCK, RUN_BLOCK, RESIDUE_BLOCK, INTRA_BLOCK, FILL_BLOCK, INTER_BLOCK, PATTERN_BLOCK, RAW_BLOCK };
typedef struct {
    int len;
    tree t;
    uint8_t *data, *end, *dec, *ptr;   /* dec: next to decode, NULL when finished; ptr: next to use */
} bundle;
#define AUDIO_MAX 2048
struct bink_file {
    const uint8_t *data;
    size_t size;
    bink_info info;
    uint32_t index_at, tracks;
    int version;
    /* video */
    uint8_t *planes[2][3];
    int stride[3], cur;
    bundle bundles[SOURCES];
    uint8_t *bundle_memory;
    tree col_high[16];
    int col_last;
    /* audio */
    int frame_len, overlap, bands_count, first;
    unsigned bands[26];
    float quant_table[96], previous[2][AUDIO_MAX / 16];
    float root, twiddle[AUDIO_MAX][2], fft_twiddle[AUDIO_MAX / 2][2];
};

/* ---- video ---- */
static int log2i(unsigned v) { int n = 0; while (v >>= 1) n++; return n; }
static int read_bundles(bink_file *c, bits *b, int width, int bw) {
    const int types = log2i((unsigned)(width >> 3) + 511) + 1;
    bundle *s = c->bundles;
    s[BLOCK_TYPES].len = s[INTRA_DC].len = s[INTER_DC].len = s[X_OFF].len = s[Y_OFF].len = types;
    s[SUB_BLOCK_TYPES].len = log2i((unsigned)(width >> 4) + 511) + 1;
    s[COLORS].len = log2i((unsigned)bw * 64 + 511) + 1;
    s[PATTERN].len = log2i(((unsigned)bw << 3) + 511) + 1;
    s[RUN].len = log2i((unsigned)bw * 48 + 511) + 1;
    for (int i = 0; i < SOURCES; i++) {
        if (i == COLORS) {
            for (int k = 0; k < 16; k++) if (read_tree(b, &c->col_high[k])) return -1;
            c->col_last = 0;
        }
        if (i != INTRA_DC && i != INTER_DC && read_tree(b, &s[i].t)) return -1;
        s[i].dec = s[i].ptr = s[i].data;
    }
    return 0;
}
/* Number of values that follow, 0 when this row has none. */
static int row_count(bits *b, bundle *s) {
    if (!s->dec || s->dec > s->ptr) return 0;
    const int n = (int)take(b, s->len);
    if (!n) s->dec = NULL;
    return n;
}
#define ROW(size) \
    const int n = row_count(b, s); \
    if (!n) return 0; \
    if (n > (s->end - s->dec) / (size) || left(b) < 1) return -1; \
    uint8_t *const end = s->dec + n; (void)end
static int read_runs(bits *b, bundle *s) {
    ROW(1);
    if (bit(b)) { memset(s->dec, (int)take(b, 4), (size_t)n); s->dec = end; }
    else while (s->dec < end) *s->dec++ = (uint8_t)symbol(b, &s->t);
    return 0;
}
static int read_motion(bits *b, bundle *s) {
    ROW(1);
    if (bit(b)) {
        int v = (int)take(b, 4);
        if (v) v = signed_value(b, v);
        memset(s->dec, v, (size_t)n); s->dec = end;
    } else while (s->dec < end) {
        int v = symbol(b, &s->t);
        if (v) v = signed_value(b, v);
        *s->dec++ = (uint8_t)v;
    }
    return 0;
}
static int read_types(bits *b, bundle *s) {
    static const uint8_t runs[4] = {4, 8, 12, 32};
    int last = 0;
    ROW(1);
    if (bit(b)) { memset(s->dec, (int)take(b, 4), (size_t)n); s->dec = end; }
    else while (s->dec < end) {
        const int v = symbol(b, &s->t);
        if (v < 12) { last = v; *s->dec++ = (uint8_t)v; continue; }
        const int run = runs[v - 12];
        if (end - s->dec < run) return -1;
        memset(s->dec, last, (size_t)run);
        s->dec += run;
    }
    return 0;
}
static int read_patterns(bits *b, bundle *s) {
    ROW(1);
    while (s->dec < end) {
        if (left(b) < 2) return -1;
        const int v = symbol(b, &s->t);
        *s->dec++ = (uint8_t)(v | symbol(b, &s->t) << 4);
    }
    return 0;
}
static int read_color(bink_file *c, bits *b, const bundle *s) {
    c->col_last = symbol(b, &c->col_high[c->col_last]);
    int v = c->col_last << 4;
    v |= symbol(b, &s->t);
    if (c->version < 'i') {
        const int sign = -(v >> 7);
        v = (((v & 0x7F) ^ sign) - sign) + 0x80;
    }
    return v;
}
static int read_colors(bink_file *c, bits *b, bundle *s) {
    ROW(1);
    if (bit(b)) { memset(s->dec, read_color(c, b, s), (size_t)n); s->dec = end; }
    else while (s->dec < end) {
        if (left(b) < 2) return -1;
        *s->dec++ = (uint8_t)read_color(c, b, s);
    }
    return 0;
}
static int read_dcs(bits *b, bundle *s, int has_sign) {
    ROW(2);
    int16_t *dst = (int16_t *)s->dec;
    int v = (int)take(b, 11 - has_sign);
    if (v && has_sign) v = signed_value(b, v);
    *dst++ = (int16_t)v;
    for (int i = 0; i < n - 1; i += 8) {
        const int count = n - 1 - i < 8 ? n - 1 - i : 8, size = (int)take(b, 4);
        for (int j = 0; j < count; j++) {
            if (size) {
                int d = (int)take(b, size);
                if (d) d = signed_value(b, d);
                v += d;
                if (v < -32768 || v > 32767) return -1;
            }
            *dst++ = (int16_t)v;
        }
    }
    s->dec = (uint8_t *)dst;
    return 0;
}
static inline int next8(bink_file *c, int i) { return *c->bundles[i].ptr++; }
static inline int next16(bink_file *c, int i) {
    int16_t v; memcpy(&v, c->bundles[i].ptr, 2); c->bundles[i].ptr += 2; return v;
}

/* Coefficients come in bit planes over a tree of groups of four. */
typedef struct { int coef[128], mode[128], start, end; } coef_lists;
static inline void push(coef_lists *l, int coef, int mode) { l->coef[l->end] = coef; l->mode[l->end++] = mode; }
static inline int coefficient(bits *b, int plane) {
    if (!plane) return 1 - (bit(b) << 1);
    const int v = (int)take(b, plane) | 1 << plane;
    return signed_value(b, v);
}
static void read_dct(bits *b, int32_t block[64], const int32_t quants[16][64]) {
    coef_lists l; l.start = l.end = 64;
    int idx[64], count = 0;
    push(&l, 4, 0); push(&l, 24, 0); push(&l, 44, 0); push(&l, 1, 3); push(&l, 2, 3); push(&l, 3, 3);
    for (int plane = (int)take(b, 4) - 1; plane >= 0; plane--) {
        int p = l.start;
        while (p < l.end) {
            if (!(l.mode[p] | l.coef[p]) || !bit(b)) { p++; continue; }
            int coef = l.coef[p];
            const int mode = l.mode[p];
            if (mode == 1) {
                l.mode[p] = 2;
                for (int i = 0; i < 3; i++) push(&l, coef += 4, 2);
            } else if (mode == 3) {
                block[bink_scan[coef]] = coefficient(b, plane);
                idx[count++] = coef;
                l.coef[p] = l.mode[p] = 0; p++;
            } else {
                if (mode == 0) { l.coef[p] = coef + 4; l.mode[p] = 1; }
                else { l.coef[p] = l.mode[p] = 0; p++; }
                for (int i = 0; i < 4; i++, coef++) {
                    if (bit(b)) { l.coef[--l.start] = coef; l.mode[l.start] = 3; }
                    else { block[bink_scan[coef]] = coefficient(b, plane); idx[count++] = coef; }
                }
            }
        }
    }
    const int32_t *quant = quants[take(b, 4)];
    block[0] = (int32_t)((uint32_t)block[0] * (uint32_t)quant[0]) >> 11;
    for (int i = 0; i < count; i++) {
        int32_t *v = &block[bink_scan[idx[i]]];
        *v = (int32_t)((uint32_t)*v * (uint32_t)quant[idx[i]]) >> 11;
    }
}
static void read_residue(bits *b, int16_t block[64], int masks) {
    coef_lists l; l.start = l.end = 64;
    int nz[64], count = 0;
    push(&l, 4, 0); push(&l, 24, 0); push(&l, 44, 0); push(&l, 0, 2);
    for (int mask = 1 << take(b, 3); mask; mask >>= 1) {
        for (int i = 0; i < count; i++) {
            if (!bit(b)) continue;
            block[nz[i]] = (int16_t)(block[nz[i]] < 0 ? block[nz[i]] - mask : block[nz[i]] + mask);
            if (--masks < 0) return;
        }
        int p = l.start;
        while (p < l.end) {
            if (!(l.coef[p] | l.mode[p]) || !bit(b)) { p++; continue; }
            int coef = l.coef[p];
            const int mode = l.mode[p];
            if (mode == 1) {
                l.mode[p] = 2;
                for (int i = 0; i < 3; i++) push(&l, coef += 4, 2);
            } else if (mode == 3) {
                nz[count++] = bink_scan[coef];
                block[bink_scan[coef]] = (int16_t)signed_value(b, mask);
                l.coef[p] = l.mode[p] = 0; p++;
                if (--masks < 0) return;
            } else {
                if (mode == 0) { l.coef[p] = coef + 4; l.mode[p] = 1; }
                else { l.coef[p] = l.mode[p] = 0; p++; }
                for (int i = 0; i < 4; i++, coef++) {
                    if (bit(b)) { l.coef[--l.start] = coef; l.mode[l.start] = 3; continue; }
                    nz[count++] = bink_scan[coef];
                    block[bink_scan[coef]] = (int16_t)signed_value(b, mask);
                    if (--masks < 0) return;
                }
            }
        }
    }
}

#define MUL(x, y) ((int)((unsigned)(x) * (unsigned)(y)) >> 11)
static inline void idct8(int out[8], const int *s, int step) {
    const int a0 = s[0] + s[4 * step], a1 = s[0] - s[4 * step];
    const int a2 = s[2 * step] + s[6 * step], a3 = MUL(2896, s[2 * step] - s[6 * step]);
    const int a4 = s[5 * step] + s[3 * step], a5 = s[5 * step] - s[3 * step];
    const int a6 = s[step] + s[7 * step], a7 = s[step] - s[7 * step];
    const int b0 = a4 + a6, b1 = MUL(3784, a5 + a7), b2 = MUL(-5352, a5) - b0 + b1;
    const int b3 = MUL(2896, a6 - a4) - b2, b4 = MUL(2217, a7) + b3 - b1;
    out[0] = a0 + a2 + b0; out[1] = a1 + a3 - a2 + b2; out[2] = a1 - a3 + a2 + b3; out[3] = a0 - a2 - b4;
    out[4] = a0 - a2 + b4; out[5] = a1 - a3 + a2 - b3; out[6] = a1 + a3 - a2 - b2; out[7] = a0 + a2 - b0;
}
/* The result replaces (add = 0) or is added to dst; both wrap at 8 bits. */
static void idct(uint8_t *dst, int stride, const int32_t *block, int add) {
    int temp[64], out[8];
    for (int i = 0; i < 8; i++) {
        const int32_t *s = block + i;
        if (s[8] | s[16] | s[24] | s[32] | s[40] | s[48] | s[56]) idct8(out, s, 8);
        else for (int j = 0; j < 8; j++) out[j] = s[0];
        for (int j = 0; j < 8; j++) temp[i + 8 * j] = out[j];
    }
    for (int i = 0; i < 8; i++, dst += stride) {
        idct8(out, temp + 8 * i, 1);
        for (int j = 0; j < 8; j++) dst[j] = (uint8_t)((add ? dst[j] : 0) + ((out[j] + 0x7F) >> 8));
    }
}
static inline void copy8(uint8_t *dst, const uint8_t *src, int stride) {
    for (int i = 0; i < 8; i++, dst += stride, src += stride) memcpy(dst, src, 8);
}
static inline void fill(uint8_t *dst, int stride, int size, int v) {
    for (int i = 0; i < size; i++, dst += stride) memset(dst, v, (size_t)size);
}
/* Block kinds that do not need the previous picture, into any 8x8 destination. */
static int plain_block(bink_file *c, bits *b, int kind, uint8_t *dst, int stride) {
    if (kind == RUN_BLOCK) {
        const uint8_t *scan = bink_patterns[take(b, 4)];
        int i = 0;
        #define PUT(v) do { const int at = *scan++; dst[(at >> 3) * stride + (at & 7)] = (uint8_t)(v); } while (0)
        do {
            const int run = next8(c, RUN) + 1;
            i += run;
            if (i > 64) return -1;
            if (bit(b)) { const int v = next8(c, COLORS); for (int j = 0; j < run; j++) PUT(v); }
            else for (int j = 0; j < run; j++) PUT(next8(c, COLORS));
        } while (i < 63);
        if (i == 63) PUT(next8(c, COLORS));
        #undef PUT
    } else if (kind == INTRA_BLOCK) {
        int32_t block[64] = {next16(c, INTRA_DC)};
        read_dct(b, block, bink_intra_quant);
        idct(dst, stride, block, 0);
    } else if (kind == PATTERN_BLOCK) {
        uint8_t col[2];
        col[0] = (uint8_t)next8(c, COLORS); col[1] = (uint8_t)next8(c, COLORS);
        for (int i = 0; i < 8; i++, dst += stride)
            for (int j = 0, v = next8(c, PATTERN); j < 8; j++, v >>= 1) dst[j] = col[v & 1];
    } else if (kind == RAW_BLOCK) {
        for (int i = 0; i < 8; i++, dst += stride, c->bundles[COLORS].ptr += 8) memcpy(dst, c->bundles[COLORS].ptr, 8);
    } else return -1;
    return 0;
}
static int decode_plane(bink_file *c, bits *b, int plane) {
    const int chroma = plane != 0, stride = c->stride[plane];
    const int bw = stride >> 3, bh = (int)(chroma ? (c->info.height + 15) >> 4 : (c->info.height + 7) >> 3);
    const int width = (int)(c->info.width >> chroma);
    bundle *s = c->bundles;
    if (read_bundles(c, b, width < 8 ? 8 : (width + 7) & ~7, bw)) return -1;
    const uint8_t *const last = c->planes[!c->cur][plane];
    const ptrdiff_t limit = (ptrdiff_t)(bw - 1 + stride * (bh - 1)) * 8;
    for (int by = 0; by < bh; by++) {
        if (read_types(b, &s[BLOCK_TYPES]) || read_types(b, &s[SUB_BLOCK_TYPES]) || read_colors(c, b, &s[COLORS])
                || read_patterns(b, &s[PATTERN]) || read_motion(b, &s[X_OFF]) || read_motion(b, &s[Y_OFF])
                || read_dcs(b, &s[INTRA_DC], 0) || read_dcs(b, &s[INTER_DC], 1) || read_runs(b, &s[RUN])) return -1;
        for (int bx = 0; bx < bw; bx++) {
            const ptrdiff_t at = (ptrdiff_t)8 * by * stride + 8 * bx;
            uint8_t *dst = c->planes[c->cur][plane] + at;
            int kind = next8(c, BLOCK_TYPES);
            if (kind == SCALED_BLOCK) {
                /* 16x16: on odd rows and columns it is the rest of one already drawn */
                if ((by | bx) & 1) { bx++; continue; }
                if (by + 1 >= bh || bx + 1 >= bw) return -1;
                kind = next8(c, SUB_BLOCK_TYPES);
                if (kind == FILL_BLOCK) fill(dst, stride, 16, next8(c, COLORS));
                else {
                    uint8_t small[64];
                    if (plain_block(c, b, kind, small, 8)) return -1;
                    for (int y = 0; y < 16; y++, dst += stride)
                        for (int x = 0; x < 16; x++) dst[x] = small[(y >> 1) * 8 + (x >> 1)];
                }
                bx++;
            } else if (kind == SKIP_BLOCK) copy8(dst, last + at, stride);
            else if (kind == FILL_BLOCK) fill(dst, stride, 8, next8(c, COLORS));
            else if (kind == MOTION_BLOCK || kind == RESIDUE_BLOCK || kind == INTER_BLOCK) {
                const int x = (int8_t)next8(c, X_OFF), y = (int8_t)next8(c, Y_OFF);
                const ptrdiff_t from = at + x + (ptrdiff_t)y * stride;
                if (from < 0 || from > limit) return -1;
                copy8(dst, last + from, stride);
                if (kind == RESIDUE_BLOCK) {
                    int16_t block[64] = {0};
                    read_residue(b, block, (int)take(b, 7));
                    for (int i = 0; i < 64; i++) dst[(i >> 3) * stride + (i & 7)] += (uint8_t)block[i];
                } else if (kind == INTER_BLOCK) {
                    int32_t block[64] = {next16(c, INTER_DC)};
                    read_dct(b, block, bink_inter_quant);
                    idct(dst, stride, block, 1);
                }
            } else if (plain_block(c, b, kind, dst, stride)) return -1;
        }
    }
    align32(b);
    return 0;
}
static int decode_video(bink_file *c, const uint8_t *data, size_t size) {
    bits b = {data, size * 8, 0};
    if (c->version >= 'i') b.pos = 32;
    c->cur ^= 1;
    for (int p = 0; p < 3; p++) {
        if (decode_plane(c, &b, !p || c->version < 'h' ? p : p ^ 3)) return -1;
        if (b.pos >= b.size) break;
    }
    return 0;
}

/* ---- audio ---- */
static const uint16_t critical_freqs[25] = {
    100, 200, 300, 400, 510, 630, 770, 920, 1080, 1270, 1480, 1720, 2000, 2320, 2700,
    3150, 3700, 4400, 5300, 6400, 7700, 9500, 12000, 15500, 24500};
static void init_audio(bink_file *c) {
    const int rate = (int)c->info.audio_rate, half = (rate + 1) / 2, n = rate < 22050 ? 512 : rate < 44100 ? 1024 : 2048;
    const double pi = 3.14159265358979323846;
    c->frame_len = n; c->overlap = n / 16; c->first = 1;
    c->root = (float)(n / (sqrt(n) * 32768.0));
    for (int i = 0; i < 96; i++) c->quant_table[i] = expf(i * 0.15289164787221953823f) * c->root;
    for (c->bands_count = 1; c->bands_count < 25; c->bands_count++)
        if (half <= critical_freqs[c->bands_count - 1]) break;
    c->bands[0] = 2;
    for (int i = 1; i < c->bands_count; i++) c->bands[i] = (unsigned)(critical_freqs[i - 1] * n / half) & ~1u;
    c->bands[c->bands_count] = (unsigned)n;
    for (int i = 0; i < n; i++) {
        c->twiddle[i][0] = (float)cos(pi * i / (2 * n)); c->twiddle[i][1] = (float)sin(pi * i / (2 * n));
        if (i < n / 2) { c->fft_twiddle[i][0] = (float)cos(2 * pi * i / n); c->fft_twiddle[i][1] = (float)sin(2 * pi * i / n); }
    }
}
/* out[i] = 2 (x[0] + sum x[k] cos(pi k (2i + 1) / 2n)) / n, through one complex FFT of n points */
static void dct3(const bink_file *c, float *out, const float *x) {
    const int n = c->frame_len;
    float re[AUDIO_MAX], im[AUDIO_MAX];
    int bits_n = log2i((unsigned)n);
    for (int k = 0; k < n; k++) {
        const float a = k ? 0.5f * x[k] : x[0], d = k ? -0.5f * x[n - k] : 0.0f;
        const float cs = c->twiddle[k][0], sn = c->twiddle[k][1];
        int r = 0;
        for (int i = 0; i < bits_n; i++) r |= (k >> i & 1) << (bits_n - 1 - i);
        re[r] = a * cs - d * sn; im[r] = a * sn + d * cs;
    }
    for (int size = 2; size <= n; size <<= 1) {
        const int half = size >> 1, step = n / size;
        for (int i = 0; i < n; i += size)
            for (int j = 0; j < half; j++) {
                const float wr = c->fft_twiddle[j * step][0], wi = c->fft_twiddle[j * step][1];
                const int p = i + j, q = p + half;
                const float tr = re[q] * wr - im[q] * wi, ti = re[q] * wi + im[q] * wr;
                re[q] = re[p] - tr; im[q] = im[p] - ti; re[p] += tr; im[p] += ti;
            }
    }
    const float scale = 2.0f / (float)n;
    for (int i = 0; i < n / 2; i++) { out[2 * i] = re[i] * scale; out[2 * i + 1] = re[n - 1 - i] * scale; }
}
static float read_float(bits *b) {
    const int power = (int)take(b, 5);
    const float f = ldexpf((float)take(b, 23), power - 23);
    return bit(b) ? -f : f;
}
static int decode_audio(bink_file *c, const uint8_t *data, size_t size, bink_audio_fn audio, void *user) {
    static const uint8_t runs[16] = {2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 32, 64};
    const int channels = (int)c->info.audio_channels, n = c->frame_len;
    bits b = {data, size * 8, 32};   /* starts with the decoded size in bytes */
    while (left(&b) > 0) {
        float out[2][AUDIO_MAX], coeffs[AUDIO_MAX], mixed[2 * AUDIO_MAX];
        b.pos += 2;
        for (int ch = 0; ch < channels; ch++) {
            float quant[25];
            if (left(&b) < 58 + c->bands_count * 8) return -1;
            coeffs[0] = read_float(&b) * c->root; coeffs[1] = read_float(&b) * c->root;
            for (int i = 0; i < c->bands_count; i++) { const int v = (int)take(&b, 8); quant[i] = c->quant_table[v < 95 ? v : 95]; }
            int k = 0, i = 2;
            float q = quant[0];
            while (i < n) {
                int j = bit(&b) ? i + runs[take(&b, 4)] * 8 : i + 8;
                if (j > n) j = n;
                const int width = (int)take(&b, 4);
                if (!width) {
                    memset(coeffs + i, 0, (size_t)(j - i) * sizeof *coeffs);
                    i = j;
                    while (k < c->bands_count && c->bands[k] < (unsigned)i) q = quant[k++];
                } else for (; i < j; i++) {
                    if (k < c->bands_count && c->bands[k] == (unsigned)i) q = quant[k++];
                    const int v = (int)take(&b, width);
                    coeffs[i] = !v ? 0.0f : bit(&b) ? -q * (float)v : q * (float)v;
                }
            }
            dct3(c, out[ch], coeffs);
        }
        const int count = c->overlap * channels;
        for (int ch = 0; ch < channels; ch++) {
            if (!c->first)
                for (int i = 0, j = ch; i < c->overlap; i++, j += channels)
                    out[ch][i] = (c->previous[ch][i] * (float)(count - j) + out[ch][i] * (float)j) / (float)count;
            memcpy(c->previous[ch], &out[ch][n - c->overlap], (size_t)c->overlap * sizeof(float));
        }
        c->first = 0;
        for (int i = 0; i < n - c->overlap; i++)
            for (int ch = 0; ch < channels; ch++) mixed[i * channels + ch] = out[ch][i];
        if (audio) audio(user, mixed, (uint32_t)(n - c->overlap));
        align32(&b);
    }
    return 0;
}

/* ---- container ---- */
static uint32_t rd32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
bink_file *bink_open(const uint8_t *data, size_t size, bink_info *info) {
    if (size < 48 || memcmp(data, "BIK", 3) || data[3] < 'f' || data[3] > 'i') return NULL;
    const uint32_t frames = rd32(data + 8), w = rd32(data + 20), h = rd32(data + 24);
    const uint32_t flags = rd32(data + 36), tracks = rd32(data + 40);
    if (!frames || frames > 1000000 || !w || !h || w > 4096 || h > 4096 || (flags & 0x00100000) || tracks > 256
            || !rd32(data + 28) || !rd32(data + 32) || size < 44 + 12ull * tracks + 4ull * frames) return NULL;
    bink_file *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    c->data = data; c->size = size; c->version = data[3]; c->tracks = tracks;
    c->index_at = 44 + 12 * tracks;
    c->info = (bink_info){w, h, frames, rd32(data + 28), rd32(data + 32), 0, 0};
    if (tracks) {
        const uint8_t *t = data + 44 + 4 * tracks;
        const uint32_t rate = t[0] | t[1] << 8, kind = t[2] | t[3] << 8;
        if ((kind & 0x1000) && rate >= 8000) {
            c->info.audio_rate = rate; c->info.audio_channels = kind & 0x2000 ? 2 : 1;
            init_audio(c);
        }
    }
    init_codes();
    const size_t luma_w = (w + 15) & ~15u, luma_h = (h + 15) & ~15u, blocks = ((w + 7) >> 3) * (size_t)((h + 7) >> 3);
    int ok = 1;
    for (int p = 0; p < 3; p++) {
        c->stride[p] = (int)(p ? (w + 15) >> 4 : (w + 7) >> 3) * 8;
        for (int f = 0; f < 2; f++) {
            c->planes[f][p] = malloc(luma_w * luma_h);
            if (c->planes[f][p]) memset(c->planes[f][p], p ? 128 : 16, luma_w * luma_h); else ok = 0;
        }
    }
    c->bundle_memory = calloc(blocks + 1, 64 * SOURCES);
    if (!c->bundle_memory || !ok) { bink_close(c); return NULL; }
    for (int i = 0; i < SOURCES; i++) {
        c->bundles[i].data = c->bundle_memory + (size_t)i * blocks * 64;
        c->bundles[i].end = c->bundles[i].data + blocks * 64;
    }
    if (info) *info = c->info;
    return c;
}
void bink_close(bink_file *c) {
    if (!c) return;
    for (int f = 0; f < 2; f++) for (int p = 0; p < 3; p++) free(c->planes[f][p]);
    free(c->bundle_memory);
    free(c);
}
int bink_frame(bink_file *c, uint32_t index, bink_audio_fn audio, void *user) {
    if (index >= c->info.frames) return -1;
    const uint8_t *entry = c->data + c->index_at + 4 * (size_t)index;
    size_t at = rd32(entry) & ~1u, end = index + 1 < c->info.frames ? rd32(entry + 4) & ~1u : (size_t)rd32(c->data + 4) + 8;
    if (end > c->size) end = c->size;
    if (at >= end) return -1;
    int result = 0;
    for (uint32_t t = 0; t < c->tracks; t++) {
        if (end - at < 4) return -1;
        const size_t n = rd32(c->data + at);
        at += 4;
        if (n > end - at) return -1;
        if (!t && c->info.audio_rate && n >= 4 && decode_audio(c, c->data + at, n, audio, user)) result = -1;
        at += n;
    }
    return decode_video(c, c->data + at, end - at) ? -1 : result;
}
const uint8_t *bink_plane(const bink_file *c, int plane, int *stride) {
    *stride = c->stride[plane];
    return c->planes[c->cur][plane];
}
static inline uint8_t clip(int v) { return (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v); }
void bink_rgba(const bink_file *c, uint8_t *dest, uint32_t pitch, uint32_t rows) {
    /* BT.601, 16..235 */
    const uint32_t h = c->info.height < rows ? c->info.height : rows, w = c->info.width < pitch / 4 ? c->info.width : pitch / 4;
    for (uint32_t y = 0; y < h; y++, dest += pitch) {
        const uint8_t *l = c->planes[c->cur][0] + (size_t)y * (size_t)c->stride[0];
        const uint8_t *u = c->planes[c->cur][1] + (size_t)(y >> 1) * (size_t)c->stride[1];
        const uint8_t *v = c->planes[c->cur][2] + (size_t)(y >> 1) * (size_t)c->stride[2];
        for (uint32_t x = 0; x < w; x++) {
            const int k = 298 * (l[x] - 16) + 128, cb = u[x >> 1] - 128, cr = v[x >> 1] - 128;
            dest[4 * x] = clip((k + 409 * cr) >> 8);
            dest[4 * x + 1] = clip((k - 100 * cb - 208 * cr) >> 8);
            dest[4 * x + 2] = clip((k + 516 * cb) >> 8);
            dest[4 * x + 3] = 255;
        }
    }
}
