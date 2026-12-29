#!/usr/bin/env python3
"""Rebuild runtime/shader_states.bin, the programs prepared on the loading screen.

  shader_list.py ARCHIVE...   add the states of `.gl4es.psa` archives or raw key files

Each entry is a GL4ES fpe_state_t (351 bytes, no game data). A lit state names
the kind of each light, so its combinations cannot be listed: only the exact
ones already in the list stay, and every lit material gets the generic state of
1..8 lights (patches/gl4es/warm-programs.patch, cr_generic_state). New unlit
states are added as they are."""
import struct
import sys
from pathlib import Path

LIST = Path(__file__).resolve().parent / 'runtime/shader_states.bin'
SIZE = 351
SIGN = b'GL4ES PrecompiledShaderArchive\0'
LIGHTS, SPOT, POSITIONAL = 336, 337, 338          # one bit per light
FLAGS, LIT, NORMALIZE, RESCALING = 340, 0x20, 0x40, 0x80
GENERIC, GENERIC_BIT = 316, 1                     # texenv[15].dummy


def raw_states(data):
    if len(data) % SIZE:
        raise ValueError('not a list of shader states')
    return [data[i:i + SIZE] for i in range(0, len(data), SIZE)]


def states(data):
    if not data.startswith(SIGN):
        return raw_states(data)
    count, at, found = struct.unpack_from('<i', data, 39)[0], 43, []
    for _ in range(count):
        found.append(data[at:at + SIZE])
        at += SIZE + 8 + struct.unpack_from('<i', data, at + SIZE + 4)[0]
    if at != len(data):
        raise ValueError('unexpected archive layout')
    return found


def is_generic(state):
    return bool(state[GENERIC] & GENERIC_BIT)


def is_lit(state):
    return bool(state[FLAGS] & LIT and state[LIGHTS])


def generic(state, lights):
    state = bytearray(state)
    state[LIGHTS] = state[SPOT] = state[POSITIONAL] = (1 << lights) - 1
    if state[FLAGS] & RESCALING:
        state[FLAGS] = state[FLAGS] & ~RESCALING | NORMALIZE
    state[GENERIC] |= GENERIC_BIT
    return bytes(state)


def build(current, seen):
    exact = [s for s in current if not is_generic(s)]
    seen = [s for s in seen if not is_generic(s)]
    exact += [s for s in seen if not is_lit(s)]
    mixes = [s for s in current if is_generic(s)]
    mixes += [generic(s, n) for s in exact + seen if is_lit(s) for n in range(1, 9)]
    return list(dict.fromkeys(exact)) + list(dict.fromkeys(mixes))


def main(paths):
    current = raw_states(LIST.read_bytes())
    new = build(current, [s for p in paths for s in states(Path(p).read_bytes())])
    LIST.write_bytes(b''.join(new))
    print(f'{len(current)} -> {len(new)} states, {sum(map(is_generic, new))} of them generic')


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
