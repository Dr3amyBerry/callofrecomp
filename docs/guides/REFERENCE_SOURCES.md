# Public reference sources and verification policy

Public source/reconstruction projects are allowed to accelerate analysis, but they are **references, not authority for the supplied single-player 1.5 binaries**.

## Sources currently useful

### OpenCoD1

Repository:
`https://github.com/opencod1/opencod1`

OpenCoD1 is a public reverse-engineering/reconstruction effort focused largely on Call of Duty 1.x multiplayer. It contains recovered engine/module interfaces, subsystem reconstructions, function-address notes, and CoD-specific ABI information. At the time of this review the repository metadata exposes no declared license and no root `LICENSE`, `LICENSE.md`, or `COPYING` file was found, so this project must **not copy or vendor OpenCoD1 source code**. It is used only as a research/indexing reference whose claims are independently checked against the supplied binaries.

High-value reference areas:

- `src/game_mp/g_public.h`
- `src/cgame_mp/cg_public.h`
- `src/ui_mp/ui_public.h`
- `src/game_mp/g_syscalls_mp.c`
- `src/client_mp/cl_cgame_mp.c`
- `src/server_mp/sv_game_mp.c`
- `src/universal/cvar.c`
- `src/universal/com_memory.c`
- renderer and qcommon reconstruction files

This is especially useful because several CoD-specific interfaces differ materially from stock Quake III / RTCW.

### id Software Return to Castle Wolfenstein SP source

Repository:
`https://github.com/id-Software/RTCW-SP`

RTCW SP is useful as an id Tech 3-family structural ancestor for VM boundaries, UI/game/cgame organization, renderer concepts, filesystem design, command/cvar systems, and platform abstraction.

It is **not** assumed to have identical Call of Duty command numbers, structures, or behavior.

## Verification rule

A public-reference symbol may enter our symbol ledger as **matched** only when the supplied CoD 1.5 SP binary provides independent supporting evidence, for example:

- identical command number plus compatible argument shape;
- distinctive string references;
- matching constants;
- matching control flow;
- matching engine call sites;
- matching data offsets/layout;
- behavior of the engine-side dispatcher;
- behavior of the DLL wrapper/dispatch target.

If only the external reference suggests a name, it remains **inferred** or is left unnamed.

## Why this rule is necessary

The supplied SP binary has already demonstrated real ABI differences:

- SP UI command ordering is not a verbatim RTCW UI table.
- SP UI ordering also differs from the reconstructed CoD multiplayer UI table.
- The SP game syscall dispatcher contains additional slots before the common cvar/hunk sequence.
- The SP game, cgame and UI vmMain ranges differ from the multiplayer reconstruction.

Therefore the executable/module pair being ported remains the source of truth.

## Practical workflow

```text
supplied SP binary
       │
       ├── recover numeric ABI / addresses / behavior
       │
public references
       │
       └── propose likely semantic correspondence
                    │
                    ↓
          independent comparison
                    │
            ┌───────┴────────┐
            │                │
          matched         inferred
            │                │
       symbol ledger     keep researching
```

This policy is intended to gain the speed advantage of existing public research without contaminating the project with false assumptions.

## Pinned reference checkouts

Kept locally under `.local/references/` only when small and in use; anything
else can be re-cloned at the exact revision below (`git clone URL && git checkout REV`).
All are research references only: never copy their code into this MIT project.

| Name | URL | Revision | Local | Use |
| --- | --- | --- | --- | --- |
| ioq3 | https://github.com/ioquake/ioq3.git | `87a99d18206e878a20289f05ac3c16005dcae5c3` | kept | Q3 BSP, collision traces, visibility: identify hot engine functions |
| iocod | https://github.com/KILLTUBE/iocod.git | `f8da04bd8ac5efd2b8aa4c21cf7d94d4e16a15f8` | kept | CoD1 compatibility reference |
| opencod1 | https://github.com/opencod1/opencod1.git | `718e994af62ca2cbc79d911bab73c445637b94e7` | kept | CoD1 reference |
| qemu (TCG) | https://github.com/qemu/qemu.git | `8ee6c77176cfee03be0ec7665b6652b2f31f1531` | kept | x86 translation techniques (flags, block linking) |
| Quake3e | https://github.com/ec-/Quake3e.git | `fe07ae0eb34aad954715c74ec0cd76baa48a0419` | removed | Q3 renderer reference |
| openmohaa | https://github.com/openmoh/openmohaa.git | `a2f340195975f4f042e28a60b62561dd9a0b2700` | removed | id Tech 3 derivative reference |
| gl4es | https://github.com/ptitSeb/gl4es.git | `ec16bedd8819c475326f4f1a3063772c6d986e06` | build dependency | Same pin as `build_android.py` |
