// Every sound of the .pk3 files read both ways of runtime/audio.c: whole on the
// calling thread and by the stream thread. Same rate, length, first and last
// samples. Argument: a list with one
// "method crc32 packed size data-offset pk3" line per sound (decimal).
#define SDL_MAIN_HANDLED
#include "../runtime/audio.c"
static pack_entry wanted;
static float a[2 * 4096], b[2 * 4096];
int main(int argc, char **argv) {
    FILE *list = fopen(argv[1], "r");
    int total = 0, direct = 0, bad = 0, refused = 0;
    unsigned long long data;
    while (fscanf(list, "%u %u %u %u %llu %1099[^\n]", &wanted.method, &wanted.crc, &wanted.packed, &wanted.size, &data, wanted.path) == 6) {
        wanted.data = data; total++;
        unsigned char *bytes = malloc(wanted.size);
        if (!bytes || !stream_read(&wanted, bytes, wanted.size, NULL)) { printf("read %s %llu\n", wanted.path, data); bad++; free(bytes); continue; }
        sample *old = &samples[0], *new = &samples[1];
        *old = (sample){.allocated = 1, .volume = 1, .pan = .5f, .loops = 1}; *new = *old;
        const int decoded = decode_stream(old, &bytes, wanted.size);
        if (!stream_begin(new, &wanted)) { direct++; if (!decoded) refused++; clear_pcm(old); free(bytes); continue; }
        const uint64_t length = new->load_frames, was = old->stream ? old->stream->samples / old->stream->info.channels : old->frames;
        const uint32_t rate = new->source_rate;
        new->load->owner = new; atomic_fetch_add(&stream_loads, 1);
        SDL_DetachThread(SDL_CreateThread(stream_thread, "t", new->load)); stream_loads_finish();
        int same = decoded && !new->load && length == was && rate == old->source_rate && new->rate == old->rate;
        for (int part = 0; part < 2 && same; part++) {
            for (int i = 0; i < 2; i++) {
                sample *s = &samples[i];
                const uint64_t at = part ? (was > 3000 ? was - 3000 : 0) : 0;
                if (s->stream) stream_seek(s, at); else s->cursor = (double)at;
                s->playing = 4; samples[1 - i].playing = 8;
                audio_mix(i ? b : a, 4096, 44100);
            }
            same = !memcmp(a, b, sizeof a);
        }
        if (!same) { bad++; printf("differs: %s %llu length %llu/%llu\n", wanted.path, data, (unsigned long long)was, (unsigned long long)length); }
        clear_pcm(old); clear_pcm(new); free(bytes);
    }
    printf("%d sounds, %d by the original way (%d not playable either way), %d wrong\n", total, direct, refused, bad);
    return bad != 0;
}
