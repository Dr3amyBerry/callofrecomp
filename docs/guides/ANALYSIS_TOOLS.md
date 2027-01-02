# callofrecomp

Clean-room static analysis and native recompilation research for the **PC release of Call of Duty 1.5** with an eventual **Android ARM64** target.

## Repository policy

The repository intentionally does **not** contain original Call of Duty executables, DLLs, PK3 archives, audio, textures, maps, videos, or other copyrighted game assets. Original files are treated as external inputs and are only used to produce reproducible metadata and compatibility findings.

Recommended local layout:

```text
originals/
├── CoDSP.exe
├── CoDMP.exe
├── gamex86.dll
├── cgamex86.dll
├── uix86.dll
└── main/
    └── *.pk3
```

`originals/` is ignored by Git.

## Current target

The first target is single-player Call of Duty 1.5. Multiplayer and United Offensive are deliberately out of scope until the base single-player path is understood and bootable.

Verified baseline from the supplied installation:

- `version.inf`: `ExtVersion=1.5`, `Platform=PC`, `Product=Call of Duty`.
- `CoDSP.exe`: PE32 / x86 executable.
- `gamex86.dll`, `cgamex86.dll`, `uix86.dll`: PE32 / x86 modules exporting `dllEntry` and `vmMain`.
- The engine contains OpenGL initialization/extension strings and loads several Windows-specific system/audio APIs.
- The native VM loader, VM call wrapper, and all three module-to-engine syscall dispatchers have now been located and mapped.

See [`PROJECT_STATUS.md`](../PROJECT_STATUS.md) for the current status and [`AGENTS.md`](../../AGENTS.md) for working rules.

Technical references: [`analysis/initial_findings.md`](../../analysis/initial_findings.md), [`analysis/vm_abi_findings.md`](../../analysis/vm_abi_findings.md), [`analysis/engine_vm_findings.md`](../../analysis/engine_vm_findings.md), [`analysis/game_syscall_findings.md`](../../analysis/game_syscall_findings.md), [`analysis/opengl_loader_findings.md`](../../analysis/opengl_loader_findings.md), and [`docs/ROADMAP.md`](../ROADMAP.md).

## Reproduce the verified baseline

For the exact supplied CoD 1.5 SP binaries, the preferred analysis entry point is now:

```bash
python tools/analyze_baseline.py --originals originals
```

The command first verifies all four SHA-256 fingerprints against `analysis/baselines/cod1_sp_pc_1_5.json`. It refuses to continue on a mismatched binary, then regenerates the PE, module-ABI, and engine-VM JSON reports under `analysis/local/`.

A small portable host scaffold is also available:

```bash
cmake -S . -B build
cmake --build build
ctest --test-dir build --output-on-failure
```

The current C layer contains only evidence-backed VM word/ABI definitions and the verified SP game syscall prefix; unverified syscall names are intentionally absent.

## Tools

### PE inspector

Dependency-free PE32 parser used to fingerprint the original binaries and recover sections, imports, exports, entry points and hashes.

```bash
python tools/pe_inspect.py \
  originals/CoDSP.exe \
  originals/gamex86.dll \
  originals/cgamex86.dll \
  originals/uix86.dll \
  --json analysis/local/pe_report.json
```

### Module ABI probe

Recovers the observed `dllEntry` callback slot, `vmMain` indexed dispatch table, and direct-immediate syscall IDs from the native single-player modules.

```bash
python tools/vm_abi_probe.py \
  originals/gamex86.dll \
  originals/cgamex86.dll \
  originals/uix86.dll \
  --json analysis/local/vm_abi.json
```

The syscall-ID pass is deliberately conservative: call sites that cannot be resolved with the supported patterns remain unresolved instead of being guessed.

### Engine VM probe

Maps both directions of the VM boundary inside `CoDSP.exe`: engine→module `VM_Call` command sites and module→engine syscall callback jump tables.

For the verified 1.5 baseline:

```bash
python tools/engine_vm_probe.py originals/CoDSP.exe \
  --vm-call-va 0x44f270 \
  --handle game=0x13f9db8 \
  --handle cgame=0x14bd620 \
  --handle ui=0x14bd648 \
  --callback game=0x44a2f0 \
  --callback cgame=0x401a50 \
  --callback ui=0x410b00 \
  --json analysis/local/engine_vm.json
```

### Engine syscall-handler edge inventory

Disassembles bounded jump-table handler cases using `objdump`, recording direct
`call` and `jmp` destinations as address evidence. This does **not** infer syscall names.

```bash
python tools/syscall_handler_edges.py originals/CoDSP.exe \
  --callback-va 0x0044A2F0 \
  --start-id 20 \
  --end-id 43 \
  --json analysis/local/game_syscall_edges_20_43.json
```

See [`analysis/game_syscall_edges_20_43.md`](../../analysis/game_syscall_edges_20_43.md).

### SP syscall ABI signature probe

For the verified 1.5 single-player baseline, this reads the numbered engine
dispatcher handlers and records **direct argument-slot references** and
**conservative EAX return shapes**, without guessing types or hidden arguments.

The probe script was removed on 2026-12-20 (it remains in git history); its
findings are kept below.

This phase documents seven independently matched syscall IDs while retaining
unknown identifiers for the others. See
[`analysis/sp_game_syscall_signatures_20_43.md`](../../analysis/sp_game_syscall_signatures_20_43.md).

### Recovered game module wrappers

For the exact supplied SP game DLL, this tool recovers the canonical wrapper
addresses and the **order of data words** passed from module registers/stack
through its engine syscall callback. It does *not* claim the higher-level C
calling convention is known.

```bash
python tools/module_wrapper_probe.py originals/gamex86.dll \
  --ids 21,22,23,36,37,40,41 \
  --require-sha256 27930aa3f663d0af39a90e6956c980be1e599e0f0c98191a9fb7eaba61481577 \
  --json analysis/local/game_wrapper_provenance.json
```

Alternatively, after verifying all four original binaries, generate that report
alongside the other baseline JSON files in one step:

```bash
python tools/analyze_baseline.py --originals originals --with-wrapper-provenance
```

The optional wrapper pass uses GNU `objdump`. Without the option,
`analyze_baseline.py` keeps its previous tool dependencies and output behavior.

For the seven analyzed syscalls, the callback receives 1–4 data words. ID 40
is especially important: its four origins are **caller stack word 0, EDX, ECX,
EAX**, not just the three registers. See
[`analysis/module_syscall_wrapper_provenance.md`](../../analysis/module_syscall_wrapper_provenance.md).

### Portable native host services

The new [`include/codrecomp/host_services.h`](../../include/codrecomp/host_services.h)
defines pointer-width-safe filesystem/console services for a future reconstructed
engine. It is a new host **contract, not yet a runtime implementation** or
a claim that native CoD 1.5 callers use the same C prototypes.

`tests/host_services_smoke.c` covers the interface and native pointer handling
through CTest on the existing CI workflow.

### Static-analysis regression tests

```bash
python -m unittest discover -s tests -p 'test_*.py' -v

# Optional: also validate the exact private PC 1.5 binaries locally
CODRECOMP_ORIGINALS=originals python -m unittest discover -s tests -p 'test_*.py' -v
```

The tests use synthetic PE fixtures in CI; proprietary game files are never
required or committed. The Python tests are also registered with CTest.

### Ghidra headless decompilation

Exports decompiled C, a function index and defined strings for each SP binary
into `decomp/<binary>/` (git-ignored: it is derived from proprietary code).
Requires Ghidra 11+ and a JDK 21.

```bash
GHIDRA_HOME=/path/to/ghidra tools/ghidra_decompile.sh originals decomp
```

Decompiler output is a navigation aid for evidence gathering, **not** source to
commit or ship; reconstructed code must still be written and validated cleanly.

### Static recompilation of modules (prototype)

The original `CoDSP.exe` engine is now also recompiled. On desktop the SDL2
boundary loads the original PK3s, finishes renderer initialization, opens SDL
audio and parses the original UI menus. PCM/WAV playback has deterministic tests;
MP3 streams now have bounded block decoding and filesystem callback support;
spatial effects and Android gameplay remain pending. The desktop campaign now
enters mission 1 (`pathfinder`), with controls confirmed by the user.

The PC training path now loads original map surfaces, visibility, models,
entities, lights and effects, finishes client initialization and visibly displays
the original briefing and enters its first-person scene. The campaign also starts
and saves; sustained campaign progression still needs validation.
For deeper indirect callback coverage, pass
`--discover-data-code-pointers` to `ExportPcode.java` for each module. Explicit
verified entries and export arguments are recorded in
[`analysis/recomp_verified_code_entries.json`](../../analysis/recomp_verified_code_entries.json)
and [`analysis/recomp_verified_game_entries.json`](../../analysis/recomp_verified_game_entries.json).

To (re)generate all of `recomp_out/` (p-code export plus translation of the
four modules) in one step:

```sh
python tools/recomp/regenerate.py --game-dir "<original CoD 1.5 install>" --ghidra <Ghidra install>
```

It verifies each binary's SHA-256 and exports p-code from the analyzed Ghidra
project (`ghidra_projects/codrecomp.gpr`, opened read-only), passing the
verified entry arguments from `analysis/recomp_verified_*_entries.json`. It then
runs `pcode2c.py` with the published part counts (12/8/4/1) and compares
instruction counts with the last build. `--skip-export` reuses existing `.pcode`;
`--pcode2c-arg=...` passes experiments (for example
`--pcode2c-arg=--fast-entry-chunks=186,187`). A fresh import (`--project none`)
loses five verified CoDSP instructions at 0x4DC150, so prefer the analyzed project.

With private `codsp/uix86/cgamex86/gamex86_recomp*.c` outputs generated by
`pcode2c.py` under ignored `recomp_out/`, build the desktop engine with:

```sh
python tools/recomp/build_engine.py --cc /path/to/clang --sdl2 /path/to/SDL2-prefix
./recomp_out/codrecomp_engine.exe "/path/to/original-install" recomp_out/home +set r_fullscreen 0
```

For profiles created with the older simulated clocks, add `+set cg_nopredict 0`
to restore smooth aiming. New x86 profiles calibrate CPU speed from real clocks
and select the original configuration normally. See
[engine clocks](RECOMP_CLOCKS.md) for the measured ADS regression and fix.

The default rebuilds generated code. `--reuse-objects` explicitly reuses local
objects when only runtime shims changed. Build failures stop the script before
execution. On Linux the executable has no `.exe` suffix.

Synthetic runtime tests are included in CTest on compilers with `__int128`.
For an explicit desktop input integration probe, add `--input-probe` to
`tools/recomp/build_engine.py`. It builds a separate `codrecomp_input_probe`
executable that queues a click after 45 seconds, W down/up at 60/63 seconds,
then fire, reload and aim events during seconds 65–70
through SDL, without changing the normal engine host. Capture its log and screen
to verify actual guest progress; elapsed time alone does not prove gameplay.
Allow loading to finish before the scheduled click on slower machines.
Set `CODRECOMP_FRAME_STATS=1` to log frame rate and average/minimum/maximum frame
duration once per second while diagnosing pacing.
The GL and audio regressions also build when CMake can find SDL2, for example with
`-DCMAKE_PREFIX_PATH=/path/to/SDL2-prefix`.

`tools/recomp/` turns an original module DLL into portable C via Ghidra p-code
and checks it against the real DLL by diffing engine-syscall traces:

```bash
GHIDRA_HOME=/path/to/ghidra tools/recomp/run_module.sh originals uix86
```

The recompiled `uix86.dll` reproduces the original's full UI initialisation
trace. Results and limits: [`analysis/static_recompilation_prototype.md`](../../analysis/static_recompilation_prototype.md).

### PK3 inventory

Reads PK3/ZIP metadata without extracting the archive:

```bash
python tools/pk3_inventory.py originals/main/pak0.pk3 --json analysis/local/pak0.json
```

## Read-only virtual filesystem and PK3 support

The C++17 library `codrecomp_vfs` mounts loose-file directories and ZIP32/PK3
archives **without extracting proprietary game assets to disk**. It supports
ZIP stored/DEFLATE members (zlib), CRC-32 and size verification, case-insensitive
PK3 keys, bounded read sizes and unsafe-path rejection.

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

The `codrecomp_vfs_smoke` test generates synthetic PK3 archives and needs no
original data. To additionally test with user-owned game archives:

```bash
./build/codrecomp_vfs_smoke /path/to/originals/main/pakb.pk3
./build/codrecomp_vfs_smoke /path/to/originals/main/localized_spanish_pak4.pk3
```

Both archives were mounted and their known sample members read successfully,
including CRC validation, using the original files supplied through Drive.

The C++ `ReadOnlyHostAdapter` exposes native host-width callbacks for
`fs_open`, `fs_read` and `fs_close`. The new
[`GuestMemory`](../../include/codrecomp/guest_memory.hpp) +
[`LegacyFsReadBridge`](../../include/codrecomp/legacy_fs_read_bridge.hpp) then
bridges **only three verified SP game syscall IDs** (21 open, 22 read,
37 close) using validated guest 32-bit addresses, permissions and handles.
It accepts original read mode **0**; write/append modes **1–3** are blocked.

The original `CoDSP.exe` has now been independently matched against
file-mode strings: `0=rb`, `1=wb`, `2=ab`, `3=ab` with an extra post-write
sync flag. Details: [FS mode and searchpath evidence](../../analysis/fs_modes_and_searchpath_evidence.md).

The bridge is exercised in the host-only `guest_vm_bridge_smoke` CTest.
All six current CTest targets passed in GitHub Actions. This is **not**
an x86 emulator or a playable Android port: reconstructed game-module
code is not yet connected, streaming/seek and writable saves are missing,
and the original engine's linked-list PK3 search ordering is only partly
understood. Our VFS's last-mounted-wins lookup is provisional.

See the [VM filesystem bridge contract](LEGACY_FS_BRIDGE.md) and
[technical VFS analysis](../../analysis/filesystem_vfs_phase.md) for evidence,
limits and next steps.

### Observed searchpath insertion order (partial)

The portable `codrecomp_searchpath_order` library independently models one
verified searchpath insertion function from the original executable. It is
covered by CTest.
This **does not yet define full PK3 loading precedence**, so it is not wired
into the VFS until all node constructors and classification rules are mapped.
See [searchpath insertion evidence](../../analysis/searchpath_insertion.md).

### Sequential PK3 streaming

`Vfs::open_stream` reads loose files and PK3 ZIP store/DEFLATE members
through bounded 32 KiB refills rather than buffering entire resources.
`ReadOnlyHostAdapter` now holds these stream cursors for native opaque
handles. ZIP CRC/declared sizes are verified when the cursor reaches EOF;
a corrupted stream becomes permanently failed. `ReadStream::seek` now
supports begin/current/end offsets with bounded rewind/replay; it preserves
ZIP CRC integrity, but compressed-file backward seeks are O(file offset).
`ReadOnlyHostAdapter` exposes an optional **host-only** `fs_seek` callback;
no unverified original game syscall ID has been assigned.

Synthetic CTest coverage includes large incompressible ZIP data, partial
reads, invalid CRC and EOF; the implementation was also locally validated
against user-owned original PK3 archives. The guest bridge still validates
32-bit guest memory and copies from a staging buffer, and game asset data
remains outside Git.

### Startup searchpath discovery (partial)

A removed probe (see git history) fingerprinted an original CoD 1.5 SP
function which first calls an engine helper with zero-valued selectors and
then scans indices **13 down to 0** with another selector. This does not
establish complete PK3 mount priority or locale overlay behavior.
See [the startup scan evidence](../../analysis/searchpath_startup_scan.md).

### Localized PK3 and language metadata (verified)

A removed probe (see git history) extracted the exact 14-entry
language table from the pinned PC 1.5 SP binary. It independently confirms
that searchpath node `+0x0C` marks localized content and `+0x10` holds
a language index (**Spanish = 4**). PK3/directory object pointers occupy
distinct node fields. See
[`analysis/localization_searchpath.md`](../../analysis/localization_searchpath.md).

This does **not** yet establish the *complete* PK3/loose-file precedence or
runtime selected-language filtering, so the VFS remains unchanged.

The model now includes a separate `SearchpathOrder::eligible(...)` method
for the **observed localized-source filtering** in two original FS lookup
branches: nonlocalized entries pass, while localized entries require a
matching active language and an inactive rejection gate. This still does
not establish complete mount priority or the setting lifecycle, and is
not yet attached to the VFS.

## Development rule

Analysis output must be reproducible. Do not rename guessed functions as facts: recovered names must record whether they are **observed**, **matched**, or **inferred**. This matters because the final native port will be built from reconstructed behavior rather than copied proprietary source.

## Ghidra original function-entry / chunk mapping (opt-in, 2026-10-14)

For original private `ExportPcode.java` outputs, `tools/recomp/function_map.py`
can read just `I` and `F` records to produce an ignored JSON entry-to-chunk
map; use `--parts` to match the generated files. The regular
`tools/recomp/pcode2c.py` accepts `--function-map-out` if an identical
diagnostic JSON is desired during a future recompilation. Without this
option, generated code is unchanged.

Existing `cpu sample: chunk` records from opt-in profiles can be correlated
with these maps by `tools/recomp/analyze_guest_hotspots.py`. This does
**not** recover function ownership or measure per-function CPU times.
Current hot-spot findings are summarized in [ROADMAP](../ROADMAP.md).

## Original Ghidra body ownership and ARM64 symbolization (opt-in, 2026-10-14)

For a saved analyzed original project, `ExportPcode.java` can emit
only `F/B` metadata via `--function-bodies-only`. Unlike inferring a
function end from its next entry, each `B` contains a real inclusive
Ghidra function body interval and preserves discontiguous code.
`tools/recomp/function_map.py --body-records <ignored-private-file>`
joins this metadata with an earlier raw `*.pcode` export to produce
schema-v2 private maps, without changing the generated C or gameplay.

`tools/recomp/resolve_guest_samples.py` accepts a normalized ARM64
ELF-PC TSV or a symbolized C source-line TSV. Its inline-aware
`llvm-addr2line -a -f -i` resolution maps native locations to generated
x86 labels, then to Ghidra B bodies where uniquely known. It reports
unresolved, ambiguous and unmapped buckets rather than assigning
fictional CPU cost. Do not publish raw
function ranges, proprietary P-code, native address traces or personal
original game resources.

## Informes de FPS de un teléfono Android real (2026-10-14)

La herramienta tools/recomp/analyze_frame_stats.py analiza dos registros privados opt-in de frame stats y compara medianas de ventanas de aproximadamente un segundo, sin confundirlas con percentiles de frames. El perfil físico vigente del TECNO y su lectura están en [ROADMAP](../ROADMAP.md).

## Bot para repetir una ruta (2027-01-01)

Para comparar dos APK en la misma zona sin tocar el teléfono. Si existe `files/profile/bot` (CoD 1) o `files/profile-uo/bot` (United Offensive), el personaje sigue sus órdenes, una por línea; si el archivo cambia con el juego abierto, empieza de nuevo. Órdenes en la cabecera de [play_bot.h](../../tools/recomp/runtime/play_bot.h); ruta de ejemplo para la partida `ponyri-1`: [bot_ponyri.txt](../../tools/recomp/diagnostics/bot_ponyri.txt).

- Modo dios: archivo `force_cheats` en la misma carpeta y la orden `tap 64` (F7).
- El registro dice cada segundo `bot: order=N at=x,y,z yaw=` y avisa con `bot: stuck` si no avanza.
- Guardar antes las partidas y la configuración: el juego autoguarda durante la ruta. Al terminar, restaurarlas y borrar `bot` y `force_cheats`.
- La IA no repite el combate igual: hacen falta varias pasadas alternas.
