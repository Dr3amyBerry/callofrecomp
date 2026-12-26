// binkw32.dll for United Offensive: the engine loads a whole .bik into guest
// memory and asks for one RGBA picture at a time (0x407810); the decoder is
// third_party/bink. The sound goes to the mixer's movie channel (audio.h).
#ifdef CODRECOMP_GAME_UO
#include "audio.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../third_party/bink/bink_decode.c"

#define K(name) static uint32_t k_##name(uint32_t esp)
#define A(i) ARG(esp, i)

// The fields of BINK the engine reads: Width, Height, Frames, FrameNum (from 1).
enum { BINK_FRAMES = 8, BINK_FRAME_NUM = 12, BINK_SIZE = 0x40 };
static struct { uint32_t guest; bink_file *file; bink_info info; } movies[4];
static int find(uint32_t guest) {
    for (int i = 0; i < 4; i++) if (guest && movies[i].guest == guest) return i;
    return -1;
}
static uint32_t field(uint32_t guest, uint32_t at) { return mem32(guest + at); }
static void set_field(uint32_t guest, uint32_t at, uint32_t v) { memcpy(G(guest + at), &v, 4); }
static void sound(void *user, const float *samples, uint32_t frames) {
    audio_movie_push(user, samples, frames);
}

K(BinkOpen) {
    // Always BINKFROMMEMORY; the header holds the file size less 8
    const uint8_t *data = G(A(0));
    int i = 0;
    while (i < 4 && movies[i].guest) i++;
    if (i == 4 || !A(0)) return 0;
    const uint32_t size = mem32(A(0) + 4) + 8;
    if (size < 48 || size > (128u << 20)) return 0;
    movies[i].file = bink_open(data, size, &movies[i].info);
    if (!movies[i].file) { printf("bink: unsupported video, skipped\n"); return 0; }
    const bink_info *v = &movies[i].info;
    const uint32_t guest = guest_heap_alloc(BINK_SIZE);
    if (!guest) { bink_close(movies[i].file); return 0; }
    memset(G(guest), 0, BINK_SIZE);
    set_field(guest, 0, v->width); set_field(guest, 4, v->height);
    set_field(guest, BINK_FRAMES, v->frames); set_field(guest, BINK_FRAME_NUM, 1);
    movies[i].guest = guest;
    if (v->audio_rate) audio_movie_open(&movies[i], v->audio_rate, v->audio_channels);
    printf("bink: %ux%u, %u frames, %.2f fps, sound %u Hz\n", v->width, v->height, v->frames,
        (double)v->fps_num / v->fps_den, v->audio_rate);
    return guest;
}
K(BinkClose) {
    const int i = find(A(0));
    if (i < 0) return 0;
    audio_movie_close(&movies[i]);
    bink_close(movies[i].file);
    guest_heap_free(movies[i].guest);
    memset(&movies[i], 0, sizeof movies[i]);
    return 0;
}
K(BinkDoFrame) {
    const int i = find(A(0));
    if (i < 0) return 0;
    uint32_t n = field(A(0), BINK_FRAME_NUM);
    bink_frame(movies[i].file, n - 1, sound, &movies[i]);
    // The engine asks for one picture per tick of its clock at most. Below the
    // video's rate the sound would run ahead, so catch up with it, never past
    // the frame before the last one (where the engine closes the video).
    const double fps = (double)movies[i].info.fps_num / movies[i].info.fps_den;
    const double heard = audio_movie_seconds(&movies[i]);
    for (int k = 0; k < 6 && n + 1 < movies[i].info.frames && heard > n / fps + 0.1; k++)
        bink_frame(movies[i].file, n++, sound, &movies[i]);
    set_field(A(0), BINK_FRAME_NUM, n);
    return 0;
}
K(BinkNextFrame) {
    if (find(A(0)) < 0) return 0;
    const uint32_t n = field(A(0), BINK_FRAME_NUM);
    set_field(A(0), BINK_FRAME_NUM, n < field(A(0), BINK_FRAMES) ? n + 1 : 1);
    return 0;
}
// (bink, dest, pitch, height, x, y, flags): the engine always asks for RGBA at 0,0
K(BinkCopyToBuffer) {
    const int i = find(A(0));
    if (i >= 0 && A(1)) bink_rgba(movies[i].file, G(A(1)), A(2), A(3));
    return 0;
}
// The engine passes its "silent" flag here inverted; the videos keep their sound.
K(BinkSetSoundOnOff) { (void)esp; return 1; }
K(BinkSetSoundSystem) { (void)esp; return 1; }
K(BinkOpenMiles) { (void)esp; return 0; }

const thunk_def bink_thunks[] = {
    {"binkw32.dll", "_BinkOpen@8", k_BinkOpen, 8},
    {"binkw32.dll", "_BinkClose@4", k_BinkClose, 4},
    {"binkw32.dll", "_BinkCopyToBuffer@28", k_BinkCopyToBuffer, 28},
    {"binkw32.dll", "_BinkDoFrame@4", k_BinkDoFrame, 4},
    {"binkw32.dll", "_BinkNextFrame@4", k_BinkNextFrame, 4},
    {"binkw32.dll", "_BinkOpenMiles@4", k_BinkOpenMiles, 4},
    {"binkw32.dll", "_BinkSetSoundOnOff@8", k_BinkSetSoundOnOff, 8},
    {"binkw32.dll", "_BinkSetSoundSystem@8", k_BinkSetSoundSystem, 8},
    {0, 0, 0, 0}};
#endif
