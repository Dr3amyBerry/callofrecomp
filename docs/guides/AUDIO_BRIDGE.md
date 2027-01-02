# Portable Miles boundary

The engine remains the recompilation of the original `CoDSP.exe`; replace its
Miles imports with a portable SDL audio backend, retaining original sound assets.
Guest callbacks and guest pointers must never execute on the audio thread.

## Evidence from the pinned executable

- `0x00445C80`: startup, file callbacks and digital-driver initialization.
- `0x004416B0`: `open_digital_driver(rate, format, channels, flags)`; format
  1 means 8-bit and 2 means 16-bit. The engine requests 11/22/44 kHz.
- `0x004417F0`: provider enumeration outputs iterator, provider and guest name.
  Successful provider open returns zero. The positional provider exposes
  maximum sample count and reports unsupported EAX properties with `-1`.
- `0x00441B80`: allocate 32 digital and up to 32 positional sample handles.
- `0x00442500` family: sample status 2 is finished; playing uses another state.
- `0x00445A30`: `WAV_info` returns a nine-word structure: format, data address,
  data bytes, rate, bits, channels, sample frames, block size, initial address.
- `0x00442800` family: sample format flags 0/1 are 8/16-bit mono, 2/3 stereo,
  and 5/7 are IMA ADPCM mono/stereo.

## Implementation phases

1. SDL device startup, providers, owned PCM sample buffers, volume/pan/rate,
   loop and playback state, WAV metadata and deterministic mixer tests.
2. Decode compressed WAV/MP3 and implement streams through original filesystem
   callbacks; validate loading and playback of original sound assets.
3. Positional attenuation/panning and effects, shutdown/restart, decoder and
   resource limits. Exercise menu, campaign map and sustained gameplay.

The audio callback mixes host-owned PCM, and whole samples straight from the
guest heap: like Miles, `AIL_set_sample_address` and `AIL_set_sample_info` do not
copy, because the game keeps a sound in memory while it plays. Copying it at every
shot cost 4 % of the game thread in a fight. Double buffers and memory outside the
guest heap are still copied. Guest entry points execute on the
engine thread. SDL's device lock serializes changes with the callback. Unsupported
codecs fail explicitly; they must not silently report successful playback.

SDL's WAV reader and conversion APIs are documented at
https://wiki.libsdl.org/SDL2/SDL_LoadWAV_RW and
https://wiki.libsdl.org/SDL2/SDL_ConvertAudio.

## Streams on their own thread (2026-12-29)

The original opens a streamed sound (music, ambience) by reading the whole file
inside the frame, twice when it lives in a `.pk3`. With `CODRECOMP_ASYNC_STREAMS`
(Android build) the game still opens and closes the file, but the runtime finds
the zip entry (`pack_entry.h`), takes rate and length from the WAV header or
from `stream_lengths.bin` (all the MP3 of both games, made by
`tools/recomp/stream_lengths.py`), and a low-priority thread inflates and hands
it to the mixer. Anything unusual falls back to the original path with the same
handle. `CODRECOMP_SYNC_STREAMS=1` forces that path. `diagnostics/stream_exact.c`
compares both for every sound: 4,210 sounds, no differences.

## Verified desktop checkpoint (2026-10-12)

The real engine opens a 44,100 Hz stereo float SDL device, initializes its
32 positional channels and parses all UI menus through ui/pregame.menu.
This establishes resource loading and driver startup, not audible playback or
a visible working menu. CTest passes 11/11, including deterministic PCM mixing,
loop/pause/end states, 8-bit byte offsets, x87 float return ABI, WAV metadata,
resampling, output bounds and malformed metadata rejection.

The optimized run passes both recovered callbacks and reaches
`Common Initialization Complete`. With the double-buffer bridge, it remains
active for a 40-second observation; visible menu/video output is not yet verified.
Direct `+set com_introplayed 1 +spmap training` reaches another missing entry,
`0x0045AA90`, in an original initialization table. The rebuilt engine passes
it and stops at guest heap exhaustion; runtime memory allocation/release is
the next blocker. Gameplay is unverified.

The mixer retains positions but does not yet apply spatial attenuation. EAX,
reverb and preferences are unsupported; the corresponding setters currently
return without implementing effects. MP3 streams are implemented as described below.
Do not treat device startup as full Miles
compatibility.

Verified callback entries and their original assignment sites are recorded in
[the code-entry ledger](../../analysis/recomp_verified_code_entries.json). Pass its
export arguments to ExportPcode when recreating the private engine output.

## Double-buffer contract

The optional native x86 probe in `tools/recomp/hosts/miles_buffer_probe.c` loads
the user's original DLL and measures actual API state transitions. On the
supplied 2003 DLL: free slots are returned once by `sample_buffer_ready` (a
reservation); loading starts playback without `start_sample`; both occupied
slots return -1. `sample_position` is the current buffer's byte offset and
returns to zero at the next buffer. The original engine's `0x00443D10` submits
queued cinematic PCM this way. Later Miles versions changed automatic startup;
see the vendor's [development history](https://www.radgametools.com/msshist.htm).

The SDL bridge copies both buffers into host-owned stereo float memory. Consumed
slots become reusable; an underrun outputs silence and can accept more PCM.
A zero-length buffer marks EOF. Invalid submissions release their reservation,
and `end_sample` discards queued playback. Tests cover alternation, reservation,
guest-memory independence, position reset, refill, EOF and error recovery.

## MP3 streams and PC checkpoint

The stream bridge reads compressed bytes through the original engine's registered
open/seek/read/close callbacks, including short reads. It closes the file and frees
guest scratch allocations before returning. Each compressed file is limited to
64 MiB; decoded PCM uses a fixed 1,152-frame block, rather than retaining an entire
decoded track. SDL's callback decodes host-owned bytes and never enters guest code.
Opening scans an MP3 stream on the engine thread to establish duration and a seek
index. Start, pause/resume, looping, playback rate, volume/pan and millisecond
seeking are supported; stream reverb remains unsupported. WAV streams use SDL's
WAV decoder and conversion to host-owned stereo float PCM, capped at 64 MiB per
decoded stream, with the same playback controls. There is no global compressed-byte
budget yet. Unsupported formats fail explicitly.

The decoder is the CC0 minimp3 implementation, pinned with license, upstream commit
and hashes under `tools/recomp/third_party/minimp3`. Regression coverage uses
synthetic silent MPEG-1 Layer III frames and mocked original filesystem callbacks;
no original audio is included. Tests cover short reads, duration, pause/resume,
seek, EOF, looping, close, invalid/missing files and actual WAV stream mixing,
alongside the existing PCM/WAV tests. CTest: 12/12.

The real PC `training` run now finishes `CL_InitCGame` and visibly displays the
original Spanish briefing, including “Haz clic para iniciar la misión”. The
process remains active beyond a 45-second observation. A separate SDL input probe
now enters the rendered first-person training scene, with soldiers, terrain and
HUD visible. Its timed W events are queued successfully; movement and sustained
campaign gameplay still need verification. The original training voiceovers are
PCM WAV streams, which prompted the WAV stream extension. The current
user-requested milestone is first mission playable on PC before Android.
