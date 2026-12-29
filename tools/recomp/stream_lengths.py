"""Table of the MP3 streams of both games for runtime/audio.c (stream_lengths.bin).

python stream_lengths.py GAME_DIR   (needs clang or gcc)

One 16-byte record per distinct .mp3 of the .pk3 files, sorted: crc32 and size
(as in the zip), frames, rate and channels, measured by the same minimp3 code
that plays them. Only these numbers go into the app, no game data.
"""
import shutil, struct, subprocess, sys, tempfile, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBE = r'''
#include <stdio.h>
#include <stdlib.h>
#define MINIMP3_IMPLEMENTATION
#define MINIMP3_FLOAT_OUTPUT
#define MINIMP3_NO_STDIO
#include "third_party/minimp3/minimp3_ex.h"
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
int main(void) {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
#endif
    unsigned size;
    while (fread(&size, 4, 1, stdin) == 1) {
        unsigned char *b = malloc(size);
        if (!b || fread(b, 1, size, stdin) != size) return 1;
        mp3dec_ex_t d = {0};
        if (mp3dec_ex_open_buf(&d, b, size, MP3D_SEEK_TO_SAMPLE) || !d.samples) puts("0 0 0");
        else printf("%llu %d %d\n", (unsigned long long)d.samples / d.info.channels, d.info.hz, d.info.channels);
        mp3dec_ex_close(&d); free(b);
    }
    return 0;
}
'''


def main(game: Path) -> None:
    files = {}
    for pack in sorted(game.glob('*/*.pk3')):
        with zipfile.ZipFile(pack) as z:
            for i in z.infolist():
                if i.filename.lower().endswith('.mp3') and (i.CRC, i.file_size) not in files:
                    files[i.CRC, i.file_size] = z.read(i)
    keys = sorted(files)
    with tempfile.TemporaryDirectory() as t:
        source, exe = Path(t, 'probe.c'), Path(t, 'probe.exe')
        source.write_text(PROBE)
        subprocess.run([shutil.which('clang') or 'gcc', '-O2', f'-I{HERE}', str(source), '-o', str(exe), '-lm'], check=True)
        lines = subprocess.run([str(exe)], input=b''.join(struct.pack('<I', len(files[k])) + files[k] for k in keys),
                               capture_output=True, check=True).stdout.split(b'\n')
    out = b''
    for (crc, size), line in zip(keys, lines, strict=False):
        frames, rate, channels = map(int, line.split())
        if frames and rate <= 65535 and channels in (1, 2):
            out += struct.pack('<IIIHH', crc, size, frames, rate, channels)
    (HERE / 'runtime/stream_lengths.bin').write_bytes(out)
    print(f'{len(keys)} mp3, {len(out) // 16} records')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
