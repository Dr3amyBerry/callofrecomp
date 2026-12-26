/* Bink 1 decoder for a whole .bik file in memory. LGPL-2.1-or-later, see bink_decode.c. */
#ifndef BINK_DECODE_H
#define BINK_DECODE_H
#include <stddef.h>
#include <stdint.h>

typedef struct bink_file bink_file;
typedef struct {
    uint32_t width, height, frames;
    uint32_t fps_num, fps_den;
    uint32_t audio_rate, audio_channels;   /* 0: no audio */
} bink_info;
/* Receives interleaved float samples; `frames` counts one sample per channel. */
typedef void (*bink_audio_fn)(void *user, const float *samples, uint32_t frames);

/* The data must outlive the handle. NULL: not a file this decoder can play. */
bink_file *bink_open(const uint8_t *data, size_t size, bink_info *info);
void bink_close(bink_file *b);
/* Decodes frame `index` (0-based); frames depend on the previous one, so they go
 * in order. The audio stored with the frame goes to `audio` when it is not NULL.
 * 0 on success; on damaged data the picture keeps what was decoded. */
int bink_frame(bink_file *b, uint32_t index, bink_audio_fn audio, void *user);
/* The last picture. */
const uint8_t *bink_plane(const bink_file *b, int plane, int *stride);
void bink_rgba(const bink_file *b, uint8_t *dest, uint32_t pitch, uint32_t rows);
#endif
