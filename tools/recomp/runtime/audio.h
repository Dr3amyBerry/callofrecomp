#pragma once
#include "recomp_rt.h"

extern const thunk_def audio_thunks[];
// Mix host-owned sample buffers into interleaved stereo float output.
void audio_mix(float *output, uint32_t frames, uint32_t output_rate);

// One video soundtrack at a time (runtime/bink_movie.c). `owner` identifies the
// video: calls from any other are ignored.
void audio_movie_open(const void *owner, uint32_t rate, uint32_t channels);
void audio_movie_push(const void *owner, const float *samples, uint32_t frames);
void audio_movie_close(const void *owner);
// Seconds of soundtrack already mixed; 0 without a sound device.
double audio_movie_seconds(const void *owner);
