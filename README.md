# CallofRecomp

[![Support on Ko-fi / Apoyar en Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20the%20project%20%2F%20Apoyar-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/yosoydreamy)

[![Latest Release](https://img.shields.io/github/v/release/Dr3amyBerry/callofrecomp?label=Release&color=6D28D9)](https://github.com/Dr3amyBerry/callofrecomp/releases/latest)
[![Total Downloads](https://img.shields.io/github/downloads/Dr3amyBerry/callofrecomp/total?label=Downloads&color=2EA043)](https://github.com/Dr3amyBerry/callofrecomp/releases)
[![Platform](https://img.shields.io/badge/Android-8.0%2B%20ARM64-3DDC84?logo=android&logoColor=white)](#requirements--performance)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

> **Support / Apoyar:** CallofRecomp is free and open source. If you want to support development time and testing on modest phones, you can make a voluntary donation on **[Ko-fi](https://ko-fi.com/yosoydreamy)** *(voluntary donations only — no private builds or copyrighted game files are included or unlocked)*.

**Language / Idioma:** [English](#english) · [Español](#español)

---

## English

**Classic *Call of Duty* (PC 1.5) running natively on Android via static binary recompilation.**

CallofRecomp is an independent, open-source project focused on bringing the single-player campaign of classic *Call of Duty* (PC 1.5) to Android. It uses the original menus and assets from your own PC installation, adding [RetroTouch](https://github.com/Andiweli/RetroTouch) on-screen controls, true widescreen rendering, and a 60 FPS cap on phones (the experimental WSA x86_64 APK uses a 120 FPS cap with separately measured optimizations).

> [!IMPORTANT]
> You must supply your own compatible PC copy of the game. **This repository, the web packager, and all release APKs do not include copyrighted game files.**

**Quick links:**
[**Support on Ko-fi**](https://ko-fi.com/yosoydreamy)
· [**Download APK (latest)**](https://github.com/Dr3amyBerry/callofrecomp/releases/latest)
· [**Web Packager**](https://dr3amyberry.github.io/callofrecomp/)
· [**Project Status**](docs/PROJECT_STATUS.md)
· [**60 FPS Roadmap**](docs/ROADMAP.md)
· [**Optimization Ledger**](docs/OPTIMIZATION_LEDGER.md)
· [**Docs Index**](docs/INDEX.md)
· [**Report Issues**](https://github.com/Dr3amyBerry/callofrecomp/issues)

### Project Progress

**Overall: `████████░░` 76%**

> **Reference device:** TECNO CK6n (Helio G85, Mali-G52) · **Performance goal:** sustained **60 FPS** (≤ 16.7 ms CPU/frame) on modest phones without lowering visual quality.

| Milestone / Area | Progress | Current Status |
| --- | :---: | --- |
| **Static recompilation pipeline** | `██████████` 100% | ✅ All 4 PC 1.5 modules (`CoDSP`, `gamex86`, `cgamex86`, `uix86`) translated & running natively |
| **Menus, loading & saves** | `█████████░` 90% | ✅ Original menus, map loading, manual save/load & thumbnails verified on real hardware |
| **60 FPS on modest phones** | `████████░░` 85% | 🔄 **v0.2.8:** heavy training and Stalingrad at **60 FPS** (`14.2` and `15.7 ms/frame`) on Helio G85; the heaviest fights (Red Square) still run at **45–54 FPS** |
| **Controls & launcher UX** | `████████░░` 80% | ✅ RetroTouch layout editor, EN/ES launcher, web packager · ✅ v0.2.7: FPS counter, app icon, log export & gamepad support (remapping, menu navigation) · ✅ v0.2.8: new touch layout, unstretched menus & HUD, loading screen with real progress |
| **Full campaign verification** | `████░░░░░░` 40% | 🔄 Pre-release build — full end-to-end campaign playthroughs still being tested |

<details>
<summary><strong>Measured FPS progression on TECNO CK6n (Helio G85)</strong></summary>

| Build | Heavy Training Scene | Stalingrad Scene | Notes |
| --- | :---: | :---: | --- |
| **v0.2.4** (baseline) | `11.5 FPS` (85 ms) | — | Initial Android public release (~22 FPS in light training) |
| **v0.2.5** | `40.3–44.6 FPS` | `17.7–24.8 FPS` | Virtual x87 stack + value cache + entry pruning |
| **v0.2.6** | `51.0 FPS` (`18.0 ms`) | `35.9 FPS` (`27.1 ms`) | `double` x87 slots + 37 function-level hot CoDSP functions |
| **v0.2.7** | `51 FPS` (`17.1 ms`) | `40.1 FPS` (`24.2 ms`) | Nearly all of CoDSP translated function by function |
| **v0.2.8** | **`60.0 FPS`** (`14.2 ms`) | **`60.0 FPS`** (`15.7 ms`) | All modules function by function, direct calls, native hot loops, exact frame pacing |
| **v0.3.0** (current) | **`60 FPS`** | **`60 FPS`** (`14.6 ms`) | *United Offensive*, OpenGL on its own thread, shaders prepared on the loading screen |
| **Target** | **`60 FPS`** (`≤ 16.7 ms`) | **`60 FPS`** (`≤ 16.7 ms`) | Next: hold it in the heaviest fights too |

</details>

### *United Offensive* and What's Next

1. ***Call of Duty: United Offensive*** (single-player). **Playable since v0.3.0** (PC version 1.51), in the same app. All 13 missions open and chain to the credits; on the Helio G85 they start at 51–60 FPS. A full playthrough is still pending.
2. **Multithreading**: first step on by default since v0.3.0 (OpenGL on its own thread). Next: hold 60 FPS in the heaviest fights.

Meanwhile, *Call of Duty 1.5* keeps getting fixes and campaign testing. No dates are promised. Other classic *Call of Duty* titles may follow later.

### Getting Started on Android

1. Download `callofrecomp-arm64.apk` from the [latest release](https://github.com/Dr3amyBerry/callofrecomp/releases/latest) and install it on your phone.
2. On your PC, open the [web packager](https://dr3amyberry.github.io/callofrecomp/).
3. Select your **Call of Duty 1.5** installation folder and generate the `.codpack` file.
4. Copy the `.codpack` file to your phone, open CallofRecomp, and tap **Import .codpack package**.
5. Wait for the import to finish and tap **Play**. Start with the training mission.

The web packager processes everything **locally in your browser** — nothing is uploaded to any server. For large installations, use Chrome or Edge on PC so the package is streamed directly to disk in chunks (other browsers have a 512 MiB download limit). Do not close the tab while the package is being built.

You can also copy the PC installation directly to your phone and use **Choose game folder**. The folder must have this structure:

```text
Call of Duty/
├── CoDSP.exe
├── gamex86.dll
├── cgamex86.dll
├── uix86.dll
└── main/
    └── *.pk3
```

Include all `.pk3` files from your installation (language packs and patches included). All four binaries must match the supported 1.5 revision; both the web packager and Android verify their SHA-256 checksums. For *United Offensive* 1.51, also include `CoDUOSP.exe`, `uo_gamex86.dll`, `uo_cgamex86.dll`, `uo_uix86.dll` and the `uo/` folder. Other revisions, modified executables, and *Call of Duty 2* are not supported.

#### Compatible Edition & Checksums

This build targets the 1.5 binaries from *Call of Duty Deluxe Edition* in Spanish (`version.inf`: `ExtVersion 1.5`, `IntVersion 5.3`, `QA 3602`), the installation used for static recompilation. Only these exact byte-for-byte binaries are accepted; a 1.5 installation whose files differ (another language, 1.0 patched to 1.5, etc.) is rejected. It has not yet been verified whether Deluxe Editions in other languages share the same executables.

| File | SHA-256 |
| --- | --- |
| `CoDSP.exe` | `c755c7da411c87039ade462a2299402c3c4ca5c4fc4f1ae5cea6e25b05c69f47` |
| `gamex86.dll` | `27930aa3f663d0af39a90e6956c980be1e599e0f0c98191a9fb7eaba61481577` |
| `cgamex86.dll` | `6e51c61f3780654cbaecdef149810ccf3ab665aaeafa5ae75a13f714abc0f29b` |
| `uix86.dll` | `dd0738043c287a923357afe53bf2084fda8dd121ece20fcd57828bf5d8c68a4e` |

On Windows, you can verify a file hash in PowerShell with `Get-FileHash CoDSP.exe`.

### Requirements & Performance

| Requirement | Details |
| --- | --- |
| Android | 8.0 or newer (API 26+) |
| CPU | 64-bit ARM64 (separate x86_64 APK for WSA) |
| Graphics | OpenGL ES 2.0 or newer |
| RAM | Exact minimum TBD; 4 GB as a provisional baseline |
| Storage | Space for the APK, `.codpack`, and extracted assets (re-importing temporarily keeps the previous files) |
| FPS | 60 FPS cap; sustained performance depends on the device |

The launcher lets you choose between **Light** (up to 960×540), **Balanced** (up to 1280×720), and **High** (native resolution). Aspect ratio is preserved with a widescreen camera rather than stretching a 4:3 image, and menus, text, and the HUD keep their original proportions (stretched full-screen menus are an option in the launcher settings). Preset changes apply on game launch. On modest phones, start with **Light**.

While a mission loads, a progress bar shows the real percentage along with the mission's place and date. Touch controls are on by default when no gamepad is connected; tap the ⚙ in the top-right corner to edit their layout, show the FPS counter, or set up a gamepad. You can also hide them to interact directly with menus. Save games and settings are stored separately from imported assets. Once import succeeds, you can delete the `.codpack` file to free up space.

### What Works & What Needs Testing

- Verified on real phones: original menus, map loading, manual saves and autosaves, continuing after dying, level changes, touch controls, and gamepads.
- 60 FPS on our reference phone at the start of most missions we measured; the heaviest fights still drop to around 45–54 FPS.
- Smooth movement and aiming confirmed on PC after input fixes.
- Original menu confirmed on WSA with the native x86_64 build.
- Automated checks cover the engine, asset import, controls, and graphics presets.
- Full training and campaign progression, long play sessions across all missions, and performance across different ARM64 SoCs still require playtesting.

This is a **test build**: 60 FPS on every device and a fully verified campaign are not guaranteed yet. When reporting a bug, include your device model, Android version, graphics preset, map name, and the text from **View log**.

### Files & Privacy

The repository, web packager, and release APKs contain no original PC executables, DLLs, PK3s, or game assets — each user supplies their own copy. Any private pre-imported APK built for local testing stays local and is never distributed in releases.

The `.codpack` container enforces CRC32 verification, size limits, and allowed filenames. Android extracts into a temporary directory and validates the installation before activating it; an invalid package leaves your previous installation and save files intact. See the [package format specification](docs/guides/PACKAGE_FORMAT.md).

### Development

The project combines PE and resource analysis, p-code-to-C translation, a compatibility layer for binary calls, and native hosts for PC and Android. The original *Call of Duty* source code is not used or available.

Original binaries and generated recompilation C sources are local inputs/outputs ignored by Git. Cloning the repository lets you run the synthetic test suite, but **is not sufficient on its own to build the playable engine**. See the [analysis and recompilation guide](docs/guides/ANALYSIS_TOOLS.md) for the required tools and private artifacts.

Host tests:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

Web packager test (Node.js 20+):

```sh
node tests/test_game_package.mjs
```

Android build (once private generated sources are present):

```sh
python tools/recomp/build_android.py --sdk /path/to/Android/Sdk --ndk /path/to/ndk --java /path/to/jdk --abi arm64-v8a
```

The builder pins SDL2, gl4es, and RetroTouch, and checks APK signing and native library alignment. The signing keystore lives **outside the repository** (`../callofrecomp-backup-key/callofrecomp-debug.keystore`, or `CALLOFRECOMP_KEYSTORE` / `--keystore`); the builder stops if it is missing and never regenerates it automatically. Starting with v0.2.5, APKs use a new signing key because the v0.2.0–v0.2.4 key was lost, so v0.2.5+ cannot upgrade an existing 0.2.4 installation in place (later versions upgrade cleanly over v0.2.5 and newer). The web packager lives in `web/dist/`, has no runtime dependencies or backend, and can be served locally with `python -m http.server 8080 --directory web/dist`.

Private folders (`.local/`) and what can be regenerated are documented in [AGENTS.md](AGENTS.md).

### License

CallofRecomp's own code (analysis and recompilation tools, runtime, Android app, web packager, tests, and documentation) is released under the [GNU General Public License v3.0](LICENSE) (GPL-3.0-or-later) since version 0.2.8. If you distribute modified versions, you must release their source code under the same license. Releases up to 0.2.7 were published under the MIT License and remain available under it.

The license **does not cover** *Call of Duty*, its executables, DLLs, PK3s, or assets, nor code generated from them (for example, `recomp_out/`). All of those belong to their respective owners. This project is not affiliated with or endorsed by Activision. Third-party code retains its own licenses: SDL2 (zlib), gl4es (MIT), RetroTouch (MIT), minimp3 ([`tools/recomp/third_party/minimp3`](tools/recomp/third_party/minimp3/LICENSE)), and the Bink video decoder for *United Offensive*, reduced from FFmpeg ([LGPL-2.1-or-later](tools/recomp/third_party/bink/COPYING.LGPLv2.1)). Dependency licenses are bundled inside the APK (`assets/licenses/`).

---

## Español

[![Apoyar en Ko-fi](https://img.shields.io/badge/Ko--fi-Apoyar%20el%20proyecto-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/yosoydreamy)

> **Apoyar el proyecto:** CallofRecomp es independiente, gratuito y de código abierto. Si quieres apoyar el tiempo de desarrollo y las pruebas en teléfonos modestos, puedes hacer una donación voluntaria en **[Ko-fi](https://ko-fi.com/yosoydreamy)** *(las donaciones son opcionales y no desbloquean builds privadas ni incluyen archivos del juego)*.

***Call of Duty* clásico de PC (versión 1.5) corriendo de forma nativa en Android mediante recompilación estática.**

Proyecto independiente y de código abierto centrado en llevar la campaña de un jugador del *Call of Duty* clásico (PC 1.5) a Android. Usa los menús y recursos de tu propia instalación de PC, con controles táctiles [RetroTouch](https://github.com/Andiweli/RetroTouch), pantalla panorámica real y un límite de 60 FPS en teléfonos (la APK experimental para WSA usa límite 120 y optimizaciones medidas por separado).

> [!IMPORTANT]
> Es necesario aportar tu propia copia compatible del juego de PC. **El repositorio, el empaquetador web y las APK de los releases no incluyen archivos comerciales con derechos de autor.**

**Enlaces rápidos:**
[**Apoyar en Ko-fi**](https://ko-fi.com/yosoydreamy)
· [**Descargar APK (última)**](https://github.com/Dr3amyBerry/callofrecomp/releases/latest)
· [**Empaquetador web**](https://dr3amyberry.github.io/callofrecomp/)
· [**Estado actual**](docs/PROJECT_STATUS.md)
· [**Hacia 60 FPS**](docs/ROADMAP.md)
· [**Registro de mejoras**](docs/OPTIMIZATION_LEDGER.md)
· [**Índice documental**](docs/INDEX.md)
· [**Reportar errores**](https://github.com/Dr3amyBerry/callofrecomp/issues)

### Progreso del proyecto

**General: `████████░░` 76 %**

> **Teléfono de referencia:** TECNO CK6n (Helio G85, Mali-G52) · **Meta de rendimiento:** **60 FPS** sostenidos (≤ 16,7 ms de CPU por frame) en teléfonos modestos sin bajar calidad visual.

| Hito / Área | Progreso | Estado actual |
| --- | :---: | --- |
| **Pipeline de recompilación estática** | `██████████` 100% | ✅ Los 4 módulos de PC 1.5 (`CoDSP`, `gamex86`, `cgamex86`, `uix86`) traducidos y corriendo de forma nativa |
| **Menús, carga y guardados** | `█████████░` 90% | ✅ Menús originales, carga de mapas, guardado manual y miniaturas verificados en teléfono real |
| **60 FPS en teléfonos modestos** | `████████░░` 85% | 🔄 **v0.2.8:** entrenamiento pesado y Stalingrado a **60 FPS** (`14,2` y `15,7 ms/frame`) en Helio G85; los combates más cargados (Plaza Roja) siguen entre **45 y 54 FPS** |
| **Controles y UX del lanzador** | `████████░░` 80% | ✅ Editor táctil RetroTouch, lanzador ES/EN, empaquetador web · ✅ v0.2.7: contador de FPS, icono propio, exportar logs y soporte de mando (reasignación, navegación de menús) · ✅ v0.2.8: nueva distribución táctil, menús e indicadores sin estirar, pantalla de carga con avance real |
| **Verificación completa de campaña** | `████░░░░░░` 40% | 🔄 Versión de prueba — faltan pruebas completas de principio a fin de la campaña |

<details>
<summary><strong>Evolución medida de FPS en TECNO CK6n (Helio G85)</strong></summary>

| Versión | Entrenamiento pesado | Stalingrado | Notas |
| --- | :---: | :---: | --- |
| **v0.2.4** (base) | `11,5 FPS` (85 ms) | — | Primer release público estable (~22 FPS en entrenamiento ligero) |
| **v0.2.5** | `40,3–44,6 FPS` | `17,7–24,8 FPS` | Pila x87 virtual + caché de valores + poda de entradas |
| **v0.2.6** | `51,0 FPS` (`18,0 ms`) | `35,9 FPS` (`27,1 ms`) | Slots x87 en `double` + 37 funciones calientes de CoDSP a nivel de función |
| **v0.2.7** | `51 FPS` (`17,1 ms`) | `40,1 FPS` (`24,2 ms`) | Casi todo CoDSP traducido función por función |
| **v0.2.8** | **`60,0 FPS`** (`14,2 ms`) | **`60,0 FPS`** (`15,7 ms`) | Todos los módulos función por función, llamadas directas, bucles calientes nativos y ritmo de fotogramas exacto |
| **v0.3.0** (actual) | **`60 FPS`** | **`60 FPS`** (`14,6 ms`) | *United Offensive*, OpenGL en su propio hilo, shaders preparados en la pantalla de carga |
| **Meta** | **`60 FPS`** (`≤ 16,7 ms`) | **`60 FPS`** (`≤ 16,7 ms`) | Siguiente: mantenerlos también en los combates más cargados |

</details>

### *United Offensive* y lo siguiente

1. ***Call of Duty: United Offensive*** (un jugador). **Se puede jugar desde la v0.3.0** (versión 1.51 de PC), en la misma app. Las 13 misiones se abren y se encadenan hasta los créditos; en el Helio G85 empiezan entre 51 y 60 FPS. Falta jugar la campaña entera.
2. **Multihilo**: primer paso activado desde la v0.3.0 (OpenGL en su propio hilo). Siguiente: mantener los 60 FPS en los combates más cargados.

Mientras tanto, *Call of Duty 1.5* sigue recibiendo correcciones y pruebas de campaña. No se prometen fechas. Más adelante podrían venir otros *Call of Duty* clásicos.

### Empezar en Android

1. Descarga `callofrecomp-arm64.apk` del [último release](https://github.com/Dr3amyBerry/callofrecomp/releases/latest) e instálalo en tu teléfono.
2. En tu PC, abre el [empaquetador web](https://dr3amyberry.github.io/callofrecomp/).
3. Selecciona la carpeta de tu instalación **Call of Duty 1.5** y crea el archivo `.codpack`.
4. Copia ese archivo al teléfono, abre CallofRecomp y pulsa **Importar paquete .codpack**.
5. Espera a que termine la importación y pulsa **Jugar**. Empieza por el entrenamiento.

La web procesa los archivos **en tu navegador**: no sube nada a ningún servidor. Para instalaciones grandes, usa Chrome o Edge en PC; escriben el paquete por bloques directamente en el disco (otros navegadores tienen un límite de descarga de 512 MiB). No cierres la pestaña mientras se prepara el archivo.

También puedes copiar la instalación al teléfono y usar **Elegir carpeta del juego**. La carpeta seleccionada debe tener esta estructura:

```text
Call of Duty/
├── CoDSP.exe
├── gamex86.dll
├── cgamex86.dll
├── uix86.dll
└── main/
    └── *.pk3
```

Importa todos los `.pk3` de tu instalación, incluidos los de idioma y parches. Los cuatro binarios deben coincidir con la revisión 1.5 compatible; el empaquetador y Android comprueban sus SHA-256. Para *United Offensive* 1.51, incluye también `CoDUOSP.exe`, `uo_gamex86.dll`, `uo_cgamex86.dll`, `uo_uix86.dll` y la carpeta `uo/`. Otras revisiones, los ejecutables modificados y *Call of Duty 2* no son compatibles.

#### Edición compatible y sumas SHA-256

Esta build usa los binarios 1.5 de *Call of Duty Deluxe Edition* en español (`version.inf`: `ExtVersion 1.5`, `IntVersion 5.3`, `QA 3602`), la instalación empleada para la recompilación estática. Solo se aceptan estos binarios exactos byte a byte; cualquier otra 1.5 cuyos archivos difieran (otro idioma, 1.0 parcheada a 1.5, etc.) se rechaza. Aún no se ha comprobado si las Deluxe Edition en otros idiomas comparten el mismo ejecutable.

| Archivo | SHA-256 |
| --- | --- |
| `CoDSP.exe` | `c755c7da411c87039ade462a2299402c3c4ca5c4fc4f1ae5cea6e25b05c69f47` |
| `gamex86.dll` | `27930aa3f663d0af39a90e6956c980be1e599e0f0c98191a9fb7eaba61481577` |
| `cgamex86.dll` | `6e51c61f3780654cbaecdef149810ccf3ab665aaeafa5ae75a13f714abc0f29b` |
| `uix86.dll` | `dd0738043c287a923357afe53bf2084fda8dd121ece20fcd57828bf5d8c68a4e` |

En Windows puedes comprobarlo en PowerShell con `Get-FileHash CoDSP.exe`.

### Requisitos y rendimiento

| Requisito | Estado |
| --- | --- |
| Android | 8.0 o posterior (API 26+) |
| Procesador | ARM64 de 64 bits (APK x86_64 separado para WSA) |
| Gráficos | OpenGL ES 2.0 o posterior |
| RAM | Mínimo real pendiente de medir; 4 GB como punto de partida provisional |
| Almacenamiento | Espacio para el APK, el `.codpack` y los archivos extraídos (una reinstalación conserva temporalmente los anteriores) |
| FPS | Tope de 60; el rendimiento sostenido depende del dispositivo |

El lanzador permite elegir **Ligero** (hasta 960×540), **Equilibrado** (hasta 1280×720) y **Alta** (resolución nativa). Se respeta la proporción de la pantalla con cámara panorámica, sin estirar una imagen 4:3, y los menús, textos e indicadores mantienen su forma original (los menús estirados a pantalla completa son una opción de los ajustes del lanzador). El cambio de perfil se aplica al iniciar el juego. En teléfonos modestos, comienza en **Ligero**.

Al cargar una misión, una barra muestra el porcentaje real junto con el lugar y la fecha. Los controles táctiles aparecen activados si no hay un mando conectado; toca la ⚙ de la esquina superior derecha para editar su distribución, mostrar el contador de FPS o configurar un mando. También puedes ocultarlos para interactuar con el menú. Las partidas y la configuración se guardan por separado de los recursos importados. Después de una importación correcta puedes borrar el `.codpack` para recuperar espacio.

### Qué funciona y qué falta comprobar

- Comprobado en teléfonos reales: menús originales, carga de mapas, guardado manual y automático, continuar después de morir, cambios de nivel, controles táctiles y mandos.
- 60 FPS en nuestro teléfono de referencia al principio de casi todas las misiones medidas; los combates más cargados todavía bajan a unos 45–54 FPS.
- En PC, movimiento y apuntado fluido confirmados tras las correcciones.
- En WSA con la build nativa x86_64, menú original confirmado.
- Hay comprobaciones automáticas del motor, importación, controles y perfiles gráficos.
- La progresión completa del entrenamiento y de la campaña, sesiones largas por todas las misiones y el rendimiento en distintos SoC ARM64 todavía necesitan pruebas de juego.

Esta es una **versión de prueba**: todavía no se prometen 60 FPS en todos los teléfonos ni una campaña completamente verificada. Para informar de un problema, indica el modelo, versión de Android, perfil gráfico, mapa y adjunta el texto de **Ver registro**.

### Archivos y privacidad

El repositorio, la web y los APK de los releases no contienen los ejecutables de PC, DLL, PK3 ni recursos originales del juego: cada usuario aporta su instalación. El APK con recursos preimportados preparado para uso privado permanece local y no forma parte de los releases.

El contenedor `.codpack` aplica comprobación CRC32, límites de tamaño y nombres permitidos. Android extrae en una carpeta temporal y valida la instalación antes de activarla; un paquete inválido conserva la instalación anterior y las partidas. Consulta la [especificación del formato](docs/guides/PACKAGE_FORMAT.md).

### Desarrollo

El proyecto combina análisis de PE y recursos, traducción de p-code a C, una capa de compatibilidad para las llamadas del binario y hosts nativos para PC y Android. No se dispone del código fuente original de *Call of Duty*.

Los binarios originales y las fuentes generadas de la recompilación son entradas/salidas locales ignoradas por Git. Clonar el repositorio permite ejecutar las pruebas sintéticas, pero **no basta por sí solo para construir el motor jugable**. La guía de [análisis y recompilación](docs/guides/ANALYSIS_TOOLS.md) explica las herramientas y los artefactos privados necesarios.

Pruebas del host:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

Prueba del empaquetador web (Node.js 20+):

```sh
node tests/test_game_package.mjs
```

Construcción Android (con las fuentes privadas ya generadas):

```sh
python tools/recomp/build_android.py --sdk /ruta/Android/Sdk --ndk /ruta/ndk --java /ruta/jdk --abi arm64-v8a
```

El builder fija las dependencias SDL2, gl4es y RetroTouch, y comprueba la firma y la alineación de las librerías nativas. La clave de firma vive **fuera del repositorio** (`../callofrecomp-backup-key/callofrecomp-debug.keystore`, o `CALLOFRECOMP_KEYSTORE` / `--keystore`); el builder se detiene si falta y nunca la regenera solo. Desde la v0.2.5 las APK usan una clave nueva porque la clave de la v0.2.0–v0.2.4 se perdió, así que una APK nueva no puede actualizar una instalación 0.2.4 (las posteriores actualizan sin problemas sobre la v0.2.5 o más nuevas). La web está en `web/dist/`, no necesita dependencias ni backend y puede servirse localmente con `python -m http.server 8080 --directory web/dist`.

Las carpetas privadas (`.local/`) y qué se puede regenerar están descritas en [AGENTS.md](AGENTS.md).

### Licencia

El código propio de CallofRecomp (herramientas de análisis y recompilación, runtime, app Android, empaquetador web, pruebas y documentación) se publica bajo la [Licencia Pública General de GNU v3.0](LICENSE) (GPL-3.0 o posterior) desde la versión 0.2.8. Si distribuyes versiones modificadas, debes publicar su código fuente bajo la misma licencia. Las versiones hasta la 0.2.7 se publicaron bajo licencia MIT y siguen disponibles con ella.

La licencia **no cubre** *Call of Duty*, sus ejecutables, DLL, PK3 ni recursos, ni el código generado a partir de ellos (por ejemplo, `recomp_out/`). Todo ello pertenece a sus respectivos titulares. Este proyecto no está afiliado a Activision ni cuenta con su respaldo. El código de terceros conserva su propia licencia: SDL2 (zlib), gl4es (MIT), RetroTouch (MIT), minimp3 ([`tools/recomp/third_party/minimp3`](tools/recomp/third_party/minimp3/LICENSE)) y el decodificador de vídeo Bink para *United Offensive*, reducido a partir de FFmpeg ([LGPL-2.1 o posterior](tools/recomp/third_party/bink/COPYING.LGPLv2.1)). Las licencias de las dependencias se incluyen en el APK (`assets/licenses/`).
