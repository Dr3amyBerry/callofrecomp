/* Prints one FNV-1a line per frame (planes) and writes the audio as float samples.
 * usage: bink_decode_check file.bik audio.f32 [planes.yuv] */
#include "../tools/recomp/third_party/bink/bink_decode.h"
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
static FILE *audio_out;
static void audio(void *user, const float *s, uint32_t n) { fwrite(s, 4 * *(uint32_t *)user, n, audio_out); }
int main(int argc, char **argv) {
    if (argc < 3) return 2;
    FILE *f = fopen(argv[1], "rb");
    if (!f) return 2;
    fseek(f, 0, SEEK_END); long n = ftell(f); rewind(f);
    uint8_t *data = malloc((size_t)n);
    if (!data || fread(data, 1, (size_t)n, f) != (size_t)n) return 2;
    fclose(f);
    bink_info i; bink_file *b = bink_open(data, (size_t)n, &i);
    if (!b) { puts("rejected"); return 1; }
    audio_out = fopen(argv[2], "wb");
    FILE *yuv = argc > 3 ? fopen(argv[3], "wb") : NULL;
    int bad = 0; clock_t start = clock();
    for (uint32_t k = 0; k < i.frames; k++) {
        if (bink_frame(b, k, audio, &i.audio_channels)) bad++;
        uint64_t h = 1469598103934665603ull;
        for (int p = 0; p < 3; p++) {
            int stride; const uint8_t *d = bink_plane(b, p, &stride);
            for (uint32_t y = 0; y < i.height >> !!p; y++) {
                if (yuv) fwrite(d + y * (uint32_t)stride, 1, i.width >> !!p, yuv);
                for (uint32_t x = 0; x < i.width >> !!p; x++) h = (h ^ d[y * (uint32_t)stride + x]) * 1099511628211ull;
            }
        }
        printf("%016llx\n", (unsigned long long)h);
    }
    fprintf(stderr, "%u frames, %d damaged, %.2f ms each with the hash\n", i.frames, bad,
        1000.0 * (double)(clock() - start) / CLOCKS_PER_SEC / i.frames);
    bink_close(b); fclose(audio_out); if (yuv) fclose(yuv); free(data);
    return bad != 0;
}
