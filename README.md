# CallofRecomp

[![Support on Ko-fi / Apoyar en Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20the%20project%20%2F%20Apoyar-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/yosoydreamy)

[![Latest Release](https://img.shields.io/github/v/release/Dr3amyBerry/callofrecomp?label=Release&color=6D28D9)](https://github.com/Dr3amyBerry/callofrecomp/releases/latest)
[![Total Downloads](https://img.shields.io/github/downloads/Dr3amyBerry/callofrecomp/total?label=Downloads&color=2EA043)](https://github.com/Dr3amyBerry/callofrecomp/releases)
[![Platform](https://img.shields.io/badge/Android-8.0%2B%20ARM64-3DDC84?logo=android&logoColor=white)](#requirements)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

**Language / Idioma:** [English](#english) · [Español](#español)

---

## English

**Play the classic *Call of Duty* and its expansion *United Offensive* on your Android phone.**

CallofRecomp runs the single-player campaigns of the PC versions natively on Android. There is no emulator: the original program was translated ahead of time (static recompilation). It adds touch controls, gamepad support, and real widescreen.

> [!IMPORTANT]
> You need your own PC copy of the game. **Nothing here includes game files**: not the repository, the web packager, or the APK.

[**Download the APK**](https://github.com/Dr3amyBerry/callofrecomp/releases/latest) · [**Web packager**](https://dr3amyberry.github.io/callofrecomp/) · [**Report a problem**](https://github.com/Dr3amyBerry/callofrecomp/issues) · [**Support on Ko-fi**](https://ko-fi.com/yosoydreamy)

### How to install

1. Install `callofrecomp-arm64.apk` from the [latest release](https://github.com/Dr3amyBerry/callofrecomp/releases/latest) on your phone.
2. On your PC, open the [web packager](https://dr3amyberry.github.io/callofrecomp/) in Chrome or Edge.
3. Select your game folder and create the `.codpack` file. Everything happens in your browser; nothing is uploaded.
4. Copy that file to your phone, open CallofRecomp, and tap **Import .codpack**.
5. When it finishes, tap **Play**. You can then delete the `.codpack` file.

Already have *Call of Duty* installed and want to add *United Offensive*? Create a new package from a folder with both games and import it with **Change game files**.

### Requirements

- Android 8.0 or newer with a 64-bit ARM processor (ARM64).
- OpenGL ES 2.0. We suggest at least 4 GB of RAM; the real minimum has not been measured.
- *Call of Duty* **1.5** for PC and, optionally, *United Offensive* **1.51**.

**Only specific game files work.** They come from the Spanish *Call of Duty Deluxe Edition*, and other editions or languages may be rejected.

<details>
<summary><strong>Folder contents and checksums</strong></summary>

```text
Call of Duty/
├── CoDSP.exe
├── gamex86.dll
├── cgamex86.dll
├── uix86.dll
├── main/
│   └── *.pk3
│
│   (optional: United Offensive)
├── CoDUOSP.exe
├── uo_gamex86.dll
├── uo_cgamex86.dll
├── uo_uix86.dll
└── uo/
    └── *.pk3
```

Include every `.pk3`, language packs and patches too. To check a file on Windows, run `Get-FileHash CoDSP.exe` in PowerShell.

| File | SHA-256 |
| --- | --- |
| `CoDSP.exe` | `c755c7da411c87039ade462a2299402c3c4ca5c4fc4f1ae5cea6e25b05c69f47` |
| `gamex86.dll` | `27930aa3f663d0af39a90e6956c980be1e599e0f0c98191a9fb7eaba61481577` |
| `cgamex86.dll` | `6e51c61f3780654cbaecdef149810ccf3ab665aaeafa5ae75a13f714abc0f29b` |
| `uix86.dll` | `dd0738043c287a923357afe53bf2084fda8dd121ece20fcd57828bf5d8c68a4e` |
| `CoDUOSP.exe` | `c17e57c060f08ef65d7cddea738cced61ab7ccb6d98df95fe185b1ab8aa7e325` |
| `uo_gamex86.dll` | `9fd3665ba2b67426bfd76df673d7e6575e237224bd5e86c4b979a4287bbeb32e` |
| `uo_cgamex86.dll` | `38f65a0dfb63b69b2029524c8a7445256bf6281bd338213c4cedff17b30e4e9b` |
| `uo_uix86.dll` | `dd1c36329c30a89baea4c119a8f19f0d58d52fdc81bc45df2b429d5530959513` |

</details>

### Current state (0.3.0)

| | *Call of Duty* 1.5 | *United Offensive* 1.51 |
| --- | --- | --- |
| Missions | All open | All 13 open and chain to the credits |
| Speed on a Helio G85 | 60 FPS in the 8 missions measured | 60 FPS in 8 of 13; the rest, 51–59 |
| Saving, touch controls | ✅ | ✅ |
| Whole campaign played through | Not yet | Not yet |

Speed was measured on a TECNO CK6n at the start of each mission. Busy fights can still drop: *Sicily 1*, the heaviest mission, falls below 40 FPS at times.

This is a **test version**, so expect some bugs. When you report one, please include your phone model, Android version, graphics quality, mission, and the text from **View** under *Log and settings*.

### Tips

- **Slow phone?** Choose **Light** quality in the launcher. **Balanced** and **High** look sharper.
- **Settings:** tap the ⚙ in the top-right corner while playing to move the touch buttons, make them transparent or invisible, set up a gamepad, or show FPS.
- **Updating:** install the new APK over the old one; saves and settings are kept. Version 0.2.4 and earlier cannot be updated this way because the signing key changed.
- **Windows Subsystem for Android:** the last x86_64 build is [0.2.4](https://github.com/Dr3amyBerry/callofrecomp/releases/tag/v0.2.4).

### What's next

1. Hold 60 FPS in the heaviest fights.
2. Play both campaigns from start to finish and fix what comes up.

Other classic *Call of Duty* games may follow. No dates are promised.

### For developers

The project translates the original x86 program to C and adds a compatibility layer for Android and PC. The game's binaries and the generated C code are not in the repository, so a clone can run the tests but **cannot build the playable game on its own**.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
node tests/test_game_package.mjs
```

More: [analysis and recompilation](docs/guides/ANALYSIS_TOOLS.md) · [Android build](docs/guides/ANDROID_BUILD.md) · [package format](docs/guides/PACKAGE_FORMAT.md) · [project status](docs/PROJECT_STATUS.md) · [roadmap](docs/ROADMAP.md) · [measured optimizations](docs/OPTIMIZATION_LEDGER.md) · [all docs](docs/INDEX.md). Most of these documents are in Spanish.

### License

CallofRecomp's own code is [GPL-3.0-or-later](LICENSE) since 0.2.8; versions up to 0.2.7 remain under MIT. The license **does not cover** *Call of Duty*, its files, or code generated from them, which belong to their owners. This project is not affiliated with or endorsed by Activision.

Third-party code: [RetroTouch](https://github.com/Andiweli/RetroTouch) (MIT), SDL2 (zlib), gl4es (MIT), [minimp3](tools/recomp/third_party/minimp3/LICENSE), and a Bink video decoder reduced from FFmpeg ([LGPL-2.1-or-later](tools/recomp/third_party/bink/COPYING.LGPLv2.1)). Their licenses are included in the APK.

The project is free. [Ko-fi](https://ko-fi.com/yosoydreamy) donations are voluntary and unlock nothing.

---

## Español

**Juega al *Call of Duty* clásico y a su expansión *United Offensive* en tu teléfono Android.**

CallofRecomp ejecuta las campañas de un jugador de las versiones de PC de forma nativa en Android. No es un emulador: el programa original se tradujo de antemano (recompilación estática). Añade controles táctiles, soporte de mando y pantalla panorámica real.

> [!IMPORTANT]
> Necesitas tu propia copia del juego de PC. **Aquí no se incluye ningún archivo del juego**: ni en el repositorio, ni en el empaquetador web, ni en la APK.

[**Descargar la APK**](https://github.com/Dr3amyBerry/callofrecomp/releases/latest) · [**Empaquetador web**](https://dr3amyberry.github.io/callofrecomp/) · [**Informar de un problema**](https://github.com/Dr3amyBerry/callofrecomp/issues) · [**Apoyar en Ko-fi**](https://ko-fi.com/yosoydreamy)

### Cómo instalarlo

1. Instala en el teléfono `callofrecomp-arm64.apk`, del [último release](https://github.com/Dr3amyBerry/callofrecomp/releases/latest).
2. En tu PC, abre el [empaquetador web](https://dr3amyberry.github.io/callofrecomp/) con Chrome o Edge.
3. Elige la carpeta del juego y crea el archivo `.codpack`. Todo ocurre en tu navegador; no se sube nada.
4. Copia ese archivo al teléfono, abre CallofRecomp y pulsa **Importar .codpack**.
5. Cuando termine, pulsa **Jugar**. Después puedes borrar el `.codpack`.

¿Ya tienes *Call of Duty* instalado y quieres añadir *United Offensive*? Crea un paquete nuevo desde una carpeta con los dos juegos e impórtalo con **Cambiar archivos del juego**.

### Requisitos

- Android 8.0 o posterior con procesador ARM de 64 bits (ARM64).
- OpenGL ES 2.0. Recomendamos al menos 4 GB de RAM; el mínimo real no está medido.
- *Call of Duty* **1.5** para PC y, si quieres, *United Offensive* **1.51**.

**Solo funcionan unos archivos concretos del juego.** Son los de *Call of Duty Deluxe Edition* en español; otras ediciones o idiomas pueden ser rechazados.

<details>
<summary><strong>Contenido de la carpeta y sumas SHA-256</strong></summary>

```text
Call of Duty/
├── CoDSP.exe
├── gamex86.dll
├── cgamex86.dll
├── uix86.dll
├── main/
│   └── *.pk3
│
│   (opcional: United Offensive)
├── CoDUOSP.exe
├── uo_gamex86.dll
├── uo_cgamex86.dll
├── uo_uix86.dll
└── uo/
    └── *.pk3
```

Incluye todos los `.pk3`, también los de idioma y parches. Para comprobar un archivo en Windows, usa `Get-FileHash CoDSP.exe` en PowerShell.

| Archivo | SHA-256 |
| --- | --- |
| `CoDSP.exe` | `c755c7da411c87039ade462a2299402c3c4ca5c4fc4f1ae5cea6e25b05c69f47` |
| `gamex86.dll` | `27930aa3f663d0af39a90e6956c980be1e599e0f0c98191a9fb7eaba61481577` |
| `cgamex86.dll` | `6e51c61f3780654cbaecdef149810ccf3ab665aaeafa5ae75a13f714abc0f29b` |
| `uix86.dll` | `dd0738043c287a923357afe53bf2084fda8dd121ece20fcd57828bf5d8c68a4e` |
| `CoDUOSP.exe` | `c17e57c060f08ef65d7cddea738cced61ab7ccb6d98df95fe185b1ab8aa7e325` |
| `uo_gamex86.dll` | `9fd3665ba2b67426bfd76df673d7e6575e237224bd5e86c4b979a4287bbeb32e` |
| `uo_cgamex86.dll` | `38f65a0dfb63b69b2029524c8a7445256bf6281bd338213c4cedff17b30e4e9b` |
| `uo_uix86.dll` | `dd1c36329c30a89baea4c119a8f19f0d58d52fdc81bc45df2b429d5530959513` |

</details>

### Estado actual (0.3.0)

| | *Call of Duty* 1.5 | *United Offensive* 1.51 |
| --- | --- | --- |
| Misiones | Todas se abren | Las 13 se abren y se encadenan hasta los créditos |
| Velocidad en un Helio G85 | 60 FPS en las 8 misiones medidas | 60 FPS en 8 de 13; el resto, 51–59 |
| Guardado y controles táctiles | ✅ | ✅ |
| Campaña entera jugada | Todavía no | Todavía no |

La velocidad se midió en un TECNO CK6n al principio de cada misión. Los combates cargados todavía pueden bajar: *Sicily 1*, la misión más pesada, cae a ratos por debajo de 40 FPS.

Es una **versión de prueba**, así que puede haber fallos. Si informas de uno, indica el modelo de teléfono, la versión de Android, la calidad gráfica, la misión y el texto de **Ver**, en *Registro y ajustes*.

### Consejos

- **¿El teléfono va justo?** Elige la calidad **Ligero** en el lanzador. **Equilibrado** y **Alta** se ven más nítidos.
- **Ajustes:** toca la ⚙ de la esquina superior derecha mientras juegas para mover los botones táctiles, hacerlos transparentes o invisibles, configurar un mando o mostrar los FPS.
- **Actualizar:** instala la APK nueva encima de la anterior; se conservan partidas y ajustes. La 0.2.4 y anteriores no se pueden actualizar así, porque cambió la clave de firma.
- **Windows Subsystem for Android:** la última versión x86_64 es la [0.2.4](https://github.com/Dr3amyBerry/callofrecomp/releases/tag/v0.2.4).

### Lo siguiente

1. Mantener los 60 FPS en los combates más pesados.
2. Jugar las dos campañas de principio a fin y corregir lo que aparezca.

Más adelante podrían venir otros *Call of Duty* clásicos. No se prometen fechas.

### Para desarrolladores

El proyecto traduce a C el programa x86 original y añade una capa de compatibilidad para Android y PC. Los binarios del juego y el C generado no están en el repositorio: al clonarlo puedes ejecutar las pruebas, pero **no basta para construir el juego**.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
node tests/test_game_package.mjs
```

Más información: [análisis y recompilación](docs/guides/ANALYSIS_TOOLS.md) · [compilar para Android](docs/guides/ANDROID_BUILD.md) · [formato del paquete](docs/guides/PACKAGE_FORMAT.md) · [estado del proyecto](docs/PROJECT_STATUS.md) · [plan de trabajo](docs/ROADMAP.md) · [mejoras medidas](docs/OPTIMIZATION_LEDGER.md) · [toda la documentación](docs/INDEX.md).

### Licencia

El código propio de CallofRecomp es [GPL-3.0 o posterior](LICENSE) desde la 0.2.8; las versiones hasta la 0.2.7 siguen bajo MIT. La licencia **no cubre** *Call of Duty*, sus archivos ni el código generado a partir de ellos, que pertenecen a sus titulares. Este proyecto no está afiliado a Activision ni cuenta con su respaldo.

Código de terceros: [RetroTouch](https://github.com/Andiweli/RetroTouch) (MIT), SDL2 (zlib), gl4es (MIT), [minimp3](tools/recomp/third_party/minimp3/LICENSE) y un decodificador de vídeo Bink reducido a partir de FFmpeg ([LGPL-2.1 o posterior](tools/recomp/third_party/bink/COPYING.LGPLv2.1)). Sus licencias van incluidas en la APK.

El proyecto es gratuito. Las donaciones en [Ko-fi](https://ko-fi.com/yosoydreamy) son voluntarias y no desbloquean nada.
