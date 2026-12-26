# Documentación

Empieza por aquí, en este orden:

1. [AGENTS.md](../AGENTS.md): reglas de trabajo.
2. [PROJECT_STATUS.md](PROJECT_STATUS.md): qué funciona y qué bloquea.
3. [ROADMAP.md](ROADMAP.md): dónde investigar para llegar a 60 FPS.
4. [OPTIMIZATION_LEDGER.md](OPTIMIZATION_LEDGER.md): estado de cada flag.

## Guías técnicas

| Guía | Tema |
| --- | --- |
| [ANALYSIS_TOOLS](guides/ANALYSIS_TOOLS.md) | Análisis PE, Ghidra, `pcode2c.py`, regeneración de `recomp_out/` |
| [ANDROID_BUILD](guides/ANDROID_BUILD.md) | Compilar la APK |
| [PACKAGE_FORMAT](guides/PACKAGE_FORMAT.md) | Formato `.codpack` |
| [RECOMP_MEMORY](guides/RECOMP_MEMORY.md), [RECOMP_CLOCKS](guides/RECOMP_CLOCKS.md) | Memoria y relojes del runtime |
| [AUDIO_BRIDGE](guides/AUDIO_BRIDGE.md), [LEGACY_FS_BRIDGE](guides/LEGACY_FS_BRIDGE.md), [FRAME_PACING](guides/FRAME_PACING.md) | Puentes del runtime |
| [SYMBOL_LEDGER](guides/SYMBOL_LEDGER.md), [REFERENCE_SOURCES](guides/REFERENCE_SOURCES.md) | Símbolos identificados y fuentes de referencia |
| [MULTITHREADING](guides/MULTITHREADING.md) | Hilo de OpenGL, opt-in: diseño, medidas y qué probar en el teléfono |
| [MANUAL_PLAYTEST](guides/MANUAL_PLAYTEST.md) | Comprobación manual en el juego |

`analysis/` guarda los hechos verificados del binario original: VM, syscalls, sistema de archivos y localización.

El historial (informes fechados, bitácora, notas de versiones anteriores) está en git, no en el árbol de trabajo.
