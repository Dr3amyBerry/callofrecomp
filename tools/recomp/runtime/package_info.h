#pragma once
/* Which project signed the APK this library was loaded from (APK Signature
 * Scheme v2/v3, https://source.android.com/docs/security/features/apksigning).
 * Read from the file itself. Anything unexpected is "unknown", never "other". */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { PACKAGE_UNKNOWN, PACKAGE_OURS, PACKAGE_OTHER };

static uint32_t package_ror(uint32_t v, int n) { return v >> n | v << (32 - n); }
static void package_sha256(const uint8_t *data, size_t size, uint8_t out[32]) {
    static const uint32_t k[64] = {
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    };
    uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                     0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    const uint64_t bits = (uint64_t)size * 8;
    const size_t blocks = (size + 9 + 63) / 64;
    for (size_t b = 0; b < blocks; b++) {
        uint8_t chunk[64] = {0};
        const size_t at = b * 64;
        if (at < size) memcpy(chunk, data + at, size - at < 64 ? size - at : 64);
        if (size >= at && size - at < 64) chunk[size - at] = 0x80;
        if (b == blocks - 1) for (int i = 0; i < 8; i++) chunk[63 - i] = (uint8_t)(bits >> 8 * i);
        uint32_t w[64], v[8];
        for (int i = 0; i < 16; i++)
            w[i] = (uint32_t)chunk[4 * i] << 24 | (uint32_t)chunk[4 * i + 1] << 16 | (uint32_t)chunk[4 * i + 2] << 8 | chunk[4 * i + 3];
        for (int i = 16; i < 64; i++)
            w[i] = w[i - 16] + (package_ror(w[i - 15], 7) ^ package_ror(w[i - 15], 18) ^ w[i - 15] >> 3)
                 + w[i - 7] + (package_ror(w[i - 2], 17) ^ package_ror(w[i - 2], 19) ^ w[i - 2] >> 10);
        memcpy(v, h, sizeof v);
        for (int i = 0; i < 64; i++) {
            const uint32_t t1 = v[7] + (package_ror(v[4], 6) ^ package_ror(v[4], 11) ^ package_ror(v[4], 25))
                + ((v[4] & v[5]) ^ (~v[4] & v[6])) + k[i] + w[i];
            const uint32_t t2 = (package_ror(v[0], 2) ^ package_ror(v[0], 13) ^ package_ror(v[0], 22))
                + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
            memmove(v + 1, v, 7 * sizeof v[0]);
            v[4] += t1;
            v[0] = t1 + t2;
        }
        for (int i = 0; i < 8; i++) h[i] += v[i];
    }
    for (int i = 0; i < 32; i++) out[i] = (uint8_t)(h[i / 4] >> (24 - 8 * (i % 4)));
}

/* Same value as Authenticity.CERTIFICATE, each byte xor (0xA7 + 31 * index). */
static const uint8_t package_expected[32] = {
    0x66, 0xcf, 0x93, 0xb7, 0x3d, 0x60, 0x12, 0xae,
    0xa2, 0x9e, 0x07, 0xdc, 0x39, 0x2c, 0x01, 0xed,
    0xc6, 0xe3, 0xe0, 0xb5, 0x09, 0xdd, 0x7f, 0x50,
    0xcb, 0x76, 0xd3, 0xc7, 0xc3, 0xee, 0xa0, 0xdb
};

typedef struct { const uint8_t *at; size_t size; } package_span;
static uint64_t package_le(const uint8_t *p, int bytes) {
    uint64_t v = 0;
    for (int i = bytes; i-- > 0;) v = v << 8 | p[i];
    return v;
}
/* Takes one uint32 length-prefixed item off the front of `from`. */
static int package_take(package_span *from, package_span *item) {
    if (from->size < 4) return 0;
    const uint64_t n = package_le(from->at, 4);
    if (n > from->size - 4) return 0;
    item->at = from->at + 4;
    item->size = (size_t)n;
    from->at += 4 + (size_t)n;
    from->size -= 4 + (size_t)n;
    return 1;
}
/* Every signer in one v2/v3 block must carry the expected certificate. */
static int package_signers(package_span block) {
    package_span signers, signer, data, digests, certificates, certificate;
    if (!package_take(&block, &signers) || !signers.size) return PACKAGE_UNKNOWN;
    int result = PACKAGE_OURS;
    while (signers.size) {
        if (!package_take(&signers, &signer) || !package_take(&signer, &data) || !package_take(&data, &digests)
                || !package_take(&data, &certificates) || !package_take(&certificates, &certificate) || !certificate.size)
            return PACKAGE_UNKNOWN;
        uint8_t digest[32], different = 0;
        package_sha256(certificate.at, certificate.size, digest);
        for (int i = 0; i < 32; i++) different |= digest[i] ^ package_expected[i] ^ (uint8_t)(0xA7 + 31 * i);
        if (different) result = PACKAGE_OTHER;
    }
    return result;
}
static int package_pairs(const uint8_t *at, size_t size) {
    int found = PACKAGE_UNKNOWN;
    while (size >= 12) {
        const uint64_t n = package_le(at, 8);
        if (n < 4 || n > size - 8) return PACKAGE_UNKNOWN;
        const uint32_t id = (uint32_t)package_le(at + 8, 4);
        if (id == 0x7109871au || id == 0xf05368c0u || id == 0x1b93ad61u) {  /* v2, v3, v3.1 */
            const int signers = package_signers((package_span){at + 12, (size_t)n - 4});
            if (signers == PACKAGE_UNKNOWN) return PACKAGE_UNKNOWN;
            if (found != PACKAGE_OTHER) found = signers;
        }
        at += 8 + (size_t)n;
        size -= 8 + (size_t)n;
    }
    return found;
}
static int package_check(const char *path) {
    enum { TAIL = 22 + 65535, LARGEST = 8 << 20 };
    int result = PACKAGE_UNKNOWN;
    uint8_t *tail = NULL, *block = NULL, footer[24];
    FILE *f = fopen(path, "rb");
    if (!f) return result;
    if (fseek(f, 0, SEEK_END)) goto done;
    const long size = ftell(f);
    if (size < 22) goto done;
    const long tail_size = size < TAIL ? size : TAIL;
    tail = malloc((size_t)tail_size);
    if (!tail || fseek(f, size - tail_size, SEEK_SET) || fread(tail, 1, (size_t)tail_size, f) != (size_t)tail_size) goto done;
    long end = tail_size - 22;  /* end of central directory record */
    while (end >= 0 && !(package_le(tail + end, 4) == 0x06054b50u && (long)package_le(tail + end + 20, 2) == tail_size - 22 - end)) end--;
    if (end < 0) goto done;
    const uint64_t directory = package_le(tail + end + 16, 4);
    if (directory < 32 || directory > (uint64_t)(size - tail_size + end)) goto done;
    /* The block sits right before the central directory: size, pairs, size, magic. */
    if (fseek(f, (long)directory - 24, SEEK_SET) || fread(footer, 1, 24, f) != 24 || memcmp(footer + 8, "APK Sig Block 42", 16)) goto done;
    const uint64_t n = package_le(footer, 8);
    if (n < 24 || n > LARGEST || n + 8 > directory) goto done;
    block = malloc((size_t)n);
    if (!block || fseek(f, (long)(directory - n), SEEK_SET) || fread(block, 1, (size_t)n, f) != n) goto done;
    result = package_pairs(block, (size_t)n - 24);
done:
    free(block);
    free(tail);
    fclose(f);
    return result;
}
/* APK that holds a loaded library: ".../base.apk!/lib/abi/x.so", or ".../lib/abi/x.so" next to it. */
static int package_path(const char *library, char *out, size_t size) {
    const char *inside = strstr(library, "!/"), *stop = inside;
    if (!stop) {
        stop = library + strlen(library);
        for (int up = 0; up < 3; up++) {
            while (stop > library && stop[-1] != '/') stop--;
            if (stop == library) return 0;
            stop--;
        }
    }
    const int n = snprintf(out, size, "%.*s%s", (int)(stop - library), library, inside ? "" : "/base.apk");
    return n > 0 && (size_t)n < size;
}
