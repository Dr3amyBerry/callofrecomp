/* Reader of the APK signing block: valid, foreign and damaged files.
 * With arguments: prints the result for each path (0 unknown, 1 ours, 2 other). */
#include "package_info.h"
#undef NDEBUG
#include <assert.h>

static const char *TMP = "package_info_smoke.tmp";
static size_t put(uint8_t *p, uint64_t v, int n) { for (int i = 0; i < n; i++) p[i] = (uint8_t)(v >> 8 * i); return (size_t)n; }
/* One signer with a 5-byte certificate, wrapped as a v3 block inside a minimal zip. */
static size_t build(uint8_t *f, uint32_t id) {
    uint8_t pair[64]; size_t n = 0;
    n += put(pair + n, 21, 4);                             /* signers */
    n += put(pair + n, 17, 4); n += put(pair + n, 13, 4);   /* signer, signed data */
    n += put(pair + n, 0, 4);                              /* digests */
    n += put(pair + n, 5, 4);                              /* certificates: length prefix + 1 byte */
    n += put(pair + n, 1, 4); pair[n++] = 'x';
    size_t at = 0;
    const uint64_t body = 8 + 4 + n, size = body + 24;
    at += put(f + at, size, 8); at += put(f + at, 4 + n, 8); at += put(f + at, id, 4);
    memcpy(f + at, pair, n); at += n;
    at += put(f + at, size, 8); memcpy(f + at, "APK Sig Block 42", 16); at += 16;
    const size_t directory = at;
    at += put(f + at, 0x06054b50u, 4); at += put(f + at, 0, 8); at += put(f + at, 0, 4);
    at += put(f + at, directory, 4); at += put(f + at, 0, 2);
    return at;
}
static int check(const uint8_t *data, size_t size) {
    FILE *f = fopen(TMP, "wb"); assert(f); assert(fwrite(data, 1, size, f) == size); fclose(f);
    return package_check(TMP);
}
int main(int argc, char **argv) {
    if (argc > 1) { for (int i = 1; i < argc; i++) printf("%d %s\n", package_check(argv[i]), argv[i]); return 0; }
    uint8_t d[32]; char path[64];
    package_sha256((const uint8_t *)"abc", 3, d); assert(d[0] == 0xba && d[1] == 0x78 && d[31] == 0xad);
    package_sha256((const uint8_t *)"", 0, d); assert(d[0] == 0xe3 && d[31] == 0x55);
    uint8_t zero[64] = {0};
    package_sha256(zero, 64, d); assert(d[0] == 0xf5 && d[1] == 0xa5 && d[31] == 0x4b);
    package_sha256(zero, 55, d); assert(d[0] == 0x02 && d[1] == 0x77);
    package_sha256(zero, 56, d); assert(d[0] == 0xd4 && d[1] == 0x81);

    uint8_t apk[256] = {0}; const size_t size = build(apk, 0xf05368c0u);
    assert(check(apk, size) == PACKAGE_OTHER);
    build(apk, 0x12345678u); assert(check(apk, size) == PACKAGE_UNKNOWN);  /* no known scheme */
    build(apk, 0x7109871au); assert(check(apk, size) == PACKAGE_OTHER);
    for (size_t cut = 0; cut < size; cut++) assert(check(apk, cut) == PACKAGE_UNKNOWN);
    for (size_t i = 0; i < size; i++) for (int v = 0; v < 256; v += 51) {  /* never crashes nor becomes ours */
        const uint8_t old = apk[i]; apk[i] = (uint8_t)v; assert(check(apk, size) != PACKAGE_OURS); apk[i] = old;
    }
    assert(package_check("does-not-exist.apk") == PACKAGE_UNKNOWN);
    remove(TMP);

    assert(package_path("/data/app/~~a==/org.x-b==/base.apk!/lib/arm64-v8a/libmain.so", path, sizeof path));
    assert(!strcmp(path, "/data/app/~~a==/org.x-b==/base.apk"));
    assert(package_path("/data/app/org.x-b==/lib/arm64/libmain.so", path, sizeof path) && !strcmp(path, "/data/app/org.x-b==/base.apk"));
    assert(!package_path("libmain.so", path, sizeof path) && !package_path("/data/app/org.x/lib/arm64/libmain.so", path, 8));
    puts("package_info_smoke OK");
    return 0;
}
