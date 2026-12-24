"""Exhaustive check of CoDSP's zlib (with its HLE units) on every .pk3 entry.

hle_zlib_e2e.py samples 64 KiB .. 4 MiB entries of two .pk3s. This runs the
same production build of CoDSP's inflate + crc32 over every deflated entry
of every .pk3 of the install (any size the test harness's guest buffers
hold: 8 MiB compressed, 23 MiB plain), in batches, and compares each one
byte for byte with Python's zlib and the CRC of the zip directory.

    python tools/recomp/hle_zlib_all.py [--no-hle]
"""
from __future__ import annotations

import argparse
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hle_zlib_e2e as e2e  # noqa: E402

MAX_RAW, MAX_PLAIN = 0x7fff00, 0x1700000
BATCH_BYTES = 400 << 20


def all_entries(game: Path):
    """Yields (name, raw deflate, plain, crc) for every deflated entry; counts the rest."""
    skipped = {'stored': 0, 'too_big': 0}
    for pak in sorted(game.glob('*/*.pk3')):
        z = zipfile.ZipFile(pak)
        with open(pak, 'rb') as f:
            for i in z.infolist():
                if i.is_dir():
                    continue
                if i.compress_type != zipfile.ZIP_DEFLATED:
                    skipped['stored'] += 1
                    continue
                if i.compress_size > MAX_RAW or i.file_size > MAX_PLAIN:
                    skipped['too_big'] += 1
                    continue
                f.seek(i.header_offset)
                h = f.read(30)
                nlen, xlen = struct.unpack_from('<HH', h, 26)
                f.seek(i.header_offset + 30 + nlen + xlen)
                raw = f.read(i.compress_size)
                plain = zlib.decompress(raw, -15)
                assert zlib.crc32(plain) == i.CRC, (pak, i.filename)
                yield f'{pak.parent.name}/{pak.name}:{i.filename}', raw, plain, i.CRC
    all_entries.skipped = skipped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--no-hle', action='store_true')
    ap.add_argument('--cc', default=e2e.shutil.which('clang') or 'cc')
    ap.add_argument('--opt', default='-O2')
    a = ap.parse_args()
    text, fns, hle_fns = e2e.build_c(not a.no_hle)
    print(f'HLE: {" ".join(f"{t:x}" for t in hle_fns) or "none (--no-hle)"}', flush=True)
    total = bad = batches = 0
    total_bytes = 0
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / 'e2e.c').write_text(text)
        (d / 'img.bin').write_bytes(e2e.image(e2e.GAME / 'CoDSP.exe'))
        cmd = [a.cc, a.opt, '-ffp-contract=off', '-DCODRECOMP_X87_DOUBLE_SLOTS', '-I' + str(e2e.ROOT / 'tools/recomp'),
               str(d / 'e2e.c'), '-lm', '-o', str(d / 'e2e.exe')]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode:
            print(p.stderr[-4000:])
            return 2

        def run(batch):
            nonlocal bad, batches
            job = bytearray(struct.pack('<I', len(batch)))
            for _, raw, plain, crc in batch:
                job += struct.pack('<III', len(raw), len(plain), crc) + raw + plain
            (d / 'job.bin').write_bytes(bytes(job))
            q = subprocess.run([str(d / 'e2e.exe'), str(d / 'img.bin'), str(d / 'job.bin'), '1'],
                               capture_output=True, text=True, timeout=3600)
            line = q.stdout.strip().splitlines()[-1] if q.stdout.strip() else ''
            got = int(line.split('bad=')[1].split()[0]) if 'bad=' in line else -1
            batches += 1
            if got != 0 or q.returncode:
                bad += max(got, 1)
                print(f'BATCH {batches} FAILED rc={q.returncode}: {line} {q.stderr.strip()[:500]}', flush=True)
                print('  first entries:', ', '.join(n for n, *_ in batch[:5]), flush=True)
            else:
                print(f'batch {batches}: {len(batch)} entries OK ({line.split(" inflate")[0]})', flush=True)

        batch, size = [], 0
        for ent in all_entries(e2e.GAME):
            batch.append(ent)
            size += len(ent[1]) + len(ent[2])
            total += 1
            total_bytes += len(ent[2])
            if size >= BATCH_BYTES:
                run(batch)
                batch, size = [], 0
        if batch:
            run(batch)
    print(f'TOTAL entries={total} plain_bytes={total_bytes} bad={bad} batches={batches} '
          f'skipped={getattr(all_entries, "skipped", {})}')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
