/* Damages a real .bik and decodes it: build with -fsanitize=address,undefined.
 * usage: bink_decode_fuzz file.bik rounds frames */
#include "../tools/recomp/third_party/bink/bink_decode.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static uint64_t seed = 88172645463325252ull;
static uint32_t rnd(uint32_t n) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (uint32_t)(seed >> 20) % n; }
static float sum;
static void audio(void *user, const float *s, uint32_t n) { (void)user; sum += s[n - 1]; }
int main(int argc, char **argv) {
    if (argc < 4) return 2;
    FILE *f = fopen(argv[1], "rb");
    if (!f) return 2;
    fseek(f, 0, SEEK_END); const long n = ftell(f); rewind(f);
    uint8_t *good = malloc((size_t)n);
    if (!good || fread(good, 1, (size_t)n, f) != (size_t)n) return 2;
    fclose(f);
    const uint32_t frames = (uint32_t)atoi(argv[3]);
    int opened = 0, damaged = 0;
    for (int r = 0; r < atoi(argv[2]); r++) {
        /* exact-size copy, so reading past the end is caught */
        const size_t size = r % 5 == 4 ? 1 + rnd((uint32_t)n) : (size_t)n;
        uint8_t *bad = malloc(size); memcpy(bad, good, size);
        uint32_t first = 0; memcpy(&first, good + 56, 4); first &= ~1u;
        const uint32_t zone = r % 3 == 0 ? 2000 : first + 40000 * frames < size ? first + 20000 * frames : (uint32_t)size;
        for (uint32_t k = 1 + rnd(40); k; k--) bad[rnd(zone < size ? zone : (uint32_t)size)] = (uint8_t)rnd(256);
        if (r % 2 && size > 48) memcpy(bad, good, size < 60 ? size : 60);
        bink_info i; bink_file *b = bink_open(bad, size, &i);
        if (b) {
            opened++;
            uint8_t *rgba = malloc(512 * 512 * 4);
            for (uint32_t k = 0; k < frames && k < i.frames; k++) damaged += bink_frame(b, k, audio, NULL) != 0;
            bink_rgba(b, rgba, 512 * 4, 512); free(rgba); bink_close(b);
        }
        free(bad);
    }
    printf("opened %d, damaged frames %d\n", opened, damaged); free(good);
    return 0;
}
