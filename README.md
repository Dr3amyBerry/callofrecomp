# CallofRecomp

**ES:** Proyecto experimental para llevar *Call of Duty* clásico de PC (versión 1.5) a Android mediante recompilación estática. Es necesario aportar una copia compatible del juego; **el repositorio y las APK no incluyen sus archivos comerciales**.

**EN:** Experimental static recompilation project bringing classic *Call of Duty* PC 1.5 to Android. Requires your own compatible PC installation. **The repository and APKs do not include copyrighted game assets.**

**Estado / Status:** versión de prueba (pre-release). Menús y componentes están en pruebas; **todavía no se ha verificado que toda la campaña pueda completarse en dispositivos Android reales**.

**Objetivo:** **60 FPS en teléfonos modestos** (referencia TECNO CK6n, Helio G85). Hoy ≈ 22 FPS; el cuello de botella es la CPU ejecutando código x86 traducido ([hacia 60 FPS](docs/ROADMAP.md)).

**Estado del proyecto:** [Estado actual](docs/PROJECT_STATUS.md) · [Hacia 60 FPS](docs/ROADMAP.md) · [Índice documental](docs/INDEX.md).

**Enlaces / Links:** [Descargar APK / Download](https://github.com/Dr3amyBerry/callofrecomp/releases/tag/v0.2.5) · [Empaquetador web / Packager](https://dr3amyberry.github.io/callofrecomp/) · [Registro de mejoras / Optimization ledger](docs/OPTIMIZATION_LEDGER.md) · [Estado / Status](docs/PROJECT_STATUS.md) · [Reportar errores / Issues](https://github.com/Dr3amyBerry/callofrecomp/issues) · [Apoyar / Donate (Ko-fi)](https://ko-fi.com/yosoydreamy)

**Call of Duty clásico para Android, mediante recompilación estática de la versión PC 1.5.**

Proyecto independiente en desarrollo, centrado en la campaña de un jugador.
Usa los menús y recursos de tu instalación de PC, con controles táctiles
[RetroTouch](https://github.com/Andiweli/RetroTouch), pantalla panorámica y un
límite de 60 FPS en teléfonos. La APK experimental WSA usa límite 120 y las
optimizaciones medidas por separado. Necesitas tu propia copia del juego.

[**Descargar APK**](https://github.com/Dr3amyBerry/callofrecomp/releases/tag/v0.2.5)
· [**Preparar archivos del juego**](https://dr3amyberry.github.io/callofrecomp/)
· [**Desarrollo y evidencia técnica**](docs/INDEX.md)
· [**Apoyar en Ko-fi**](https://ko-fi.com/yosoydreamy)

## Empezar en Android

1. Descarga `callofrecomp-arm64.apk` del release e instálalo en tu teléfono.
2. En tu PC, abre el [empaquetador web](https://dr3amyberry.github.io/callofrecomp/).
3. Selecciona la carpeta de tu instalación **Call of Duty 1.5** y crea el archivo `.codpack`.
4. Copia ese archivo al teléfono. Abre CallofRecomp y pulsa **Importar paquete .codpack**.
5. Espera a que termine la importación y pulsa **Jugar**. Empieza por el entrenamiento.

La web procesa los archivos **en tu navegador**: no los sube a ningún servidor.
Para instalaciones grandes, usa Chrome o Edge en PC; escriben el paquete por
bloques directamente en el disco. Otros navegadores tienen un límite de descarga
de 512 MiB. No cierres la pestaña mientras se prepara el archivo.

También puedes copiar la instalación al teléfono y usar **Elegir carpeta del juego**.
La carpeta seleccionada debe tener esta estructura:

```text
Call of Duty/
├── CoDSP.exe
├── gamex86.dll
├── cgamex86.dll
├── uix86.dll
└── main/
    └── *.pk3
```

Importa todos los PK3 de tu instalación, incluidos los del idioma y los parches.
Los cuatro binarios deben coincidir con la revisión 1.5 compatible; el empaquetador
y Android comprueban sus SHA-256. Otras revisiones, ejecutables modificados,
United Offensive y Call of Duty 2 no son compatibles con esta build.

**Edición compatible / Compatible edition:** binarios 1.5 de *Call of Duty Deluxe
Edition* en español (`version.inf`: ExtVersion 1.5, IntVersion 5.3, QA 3602), la
instalación usada para la recompilación. La recompilación estática traduce ese
ejecutable concreto: otra 1.5 cuyos archivos no coincidan byte a byte (otro idioma,
1.0 parcheada a 1.5, etc.) se rechaza. Aún no se ha comprobado si las Deluxe
Edition en otros idiomas comparten el mismo ejecutable. *Only these exact 1.5
binaries are accepted; a 1.5 install whose files differ (other language, 1.0
patched to 1.5, etc.) is rejected.*

| Archivo / File | SHA-256 |
| --- | --- |
| `CoDSP.exe` | `c755c7da411c87039ade462a2299402c3c4ca5c4fc4f1ae5cea6e25b05c69f47` |
| `gamex86.dll` | `27930aa3f663d0af39a90e6956c980be1e599e0f0c98191a9fb7eaba61481577` |
| `cgamex86.dll` | `6e51c61f3780654cbaecdef149810ccf3ab665aaeafa5ae75a13f714abc0f29b` |
| `uix86.dll` | `dd0738043c287a923357afe53bf2084fda8dd121ece20fcd57828bf5d8c68a4e` |

En Windows puedes comprobarlo con `Get-FileHash CoDSP.exe` en PowerShell.

## Requisitos y rendimiento

| Requisito | Estado |
| --- | --- |
| Android | 8.0 o posterior, API 26+ |
| Procesador | ARM64 de 64 bits; APK x86_64 separado para WSA |
| Gráficos | OpenGL ES 2.0 o posterior |
| RAM | Mínimo real pendiente de medir; 4 GB como punto de partida provisional |
| Almacenamiento | Espacio para el APK, el paquete y los archivos extraídos; una reinstalación conserva temporalmente los anteriores |
| FPS | Tope de 60; el rendimiento sostenido depende del dispositivo |

El lanzador permite elegir **Ligero** (hasta 960×540), **Equilibrado** (hasta
1280×720) y **Alta** (resolución nativa). Se respeta la proporción de la pantalla;
el escenario usa una cámara panorámica sin estirar una imagen 4:3. El cambio de
perfil se aplica al iniciar el juego. Para teléfonos modestos, comienza en Ligero.

Durante el arranque y la carga de misiones aparece un indicador de actividad
que cambia con las fases del motor. No representa un porcentaje medido.

La opción de ocultar los controles permite interactuar con el menú. Las partidas
y la configuración se guardan por separado de los recursos importados. Después
de una importación correcta puedes borrar el `.codpack` para recuperar espacio.

## Qué funciona y qué falta comprobar

- Menús originales, carga de mapas y controles táctiles integrados.
- En PC, el usuario confirmó movimiento y apuntado fluido tras las correcciones.
- En WSA con la build nativa x86_64, el usuario confirmó el menú original.
- Hay comprobaciones automáticas del motor, importación, controles y perfiles gráficos.
- La progresión completa del entrenamiento y de la campaña, guardado/carga durante las misiones y el rendimiento en teléfonos ARM64 reales necesitan pruebas de juego.

Esta es una **versión de prueba**. No se promete 60 FPS en todos los teléfonos ni
una campaña completamente verificada. Para informar de un problema, indica el
modelo, versión de Android, perfil gráfico y mapa; adjunta el texto de **Ver registro**.

## Archivos y privacidad

El repositorio, la web y los APK del release no contienen los ejecutables de PC,
DLL, PK3 ni recursos originales del juego. Cada usuario aporta su instalación.
El APK con recursos preimportados preparado para uso privado permanece local y
no forma parte de los releases.

El contenedor `.codpack` tiene comprobación CRC32, límites de tamaño y nombres
permitidos. Android extrae a una carpeta temporal y valida la instalación antes
de activarla. Un paquete inválido conserva la instalación anterior y las partidas.
Consulta la [especificación del formato](docs/guides/PACKAGE_FORMAT.md).

## Desarrollo

El proyecto combina análisis de PE y recursos, traducción de p-code a C, una capa
de compatibilidad para las llamadas del binario y hosts nativos para PC/Android.
No se dispone del código fuente original de Call of Duty.

Los binarios y fuentes generadas de la recompilación son entradas/salidas locales
ignoradas por Git. Clonar el repositorio permite ejecutar las pruebas sintéticas;
**no basta por sí solo para construir el motor jugable**. La documentación de
[análisis y recompilación](docs/guides/ANALYSIS_TOOLS.md) explica las herramientas y los
artefactos privados necesarios.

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

Construcción Android, con las fuentes privadas ya generadas:

```sh
python tools/recomp/build_android.py --sdk /ruta/Android/Sdk --ndk /ruta/ndk --java /ruta/jdk --abi arm64-v8a
```

El builder fija las dependencias SDL2, gl4es y RetroTouch, comprueba la firma y la
alineación de las librerías nativas. La clave de firma vive **fuera del repositorio**
(`../callofrecomp-backup-key/callofrecomp-debug.keystore`, o `CALLOFRECOMP_KEYSTORE`
/ `--keystore`); el builder se detiene si falta y nunca la regenera solo. Desde la
v0.2.5 las APK usan una clave nueva: la clave de la v0.2.0–v0.2.4 se perdió, así
que una APK nueva no puede actualizar una instalación 0.2.4. La web está en `web/dist/`, no necesita dependencias ni backend y
puede servirse con `python -m http.server 8080 --directory web/dist`.

Las carpetas privadas (`.local/`) y qué se puede regenerar están descritas en
[AGENTS.md](AGENTS.md).

## Apoyar el proyecto / Support

**ES:** CallofRecomp es un proyecto independiente y gratuito de código abierto. Si quieres apoyar el tiempo de desarrollo y las pruebas hacia los 60 FPS en teléfonos modestos, puedes hacer una donación voluntaria en [Ko-fi](https://ko-fi.com/yosoydreamy). Las donaciones son opcionales y no desbloquean builds privadas ni incluyen archivos del juego.

**EN:** CallofRecomp is an independent, free, open-source project. If you want to support development time and testing toward 60 FPS on modest Android phones, you can make a voluntary donation on [Ko-fi](https://ko-fi.com/yosoydreamy). Donations are optional and do not unlock private builds or include any game files.

[![Apoyar en Ko-fi / Support on Ko-fi](https://img.shields.io/badge/Ko--fi-Apoyar%20%2F%20Donate-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/yosoydreamy)

## Licencia / License

**ES:** El código propio de CallofRecomp (herramientas de análisis y
recompilación, runtime, app Android, empaquetador web, pruebas y documentación)
se publica bajo la [licencia MIT](LICENSE). Si redistribuyes o modificas este
código, conserva el aviso de copyright y la licencia.

La licencia **no cubre** *Call of Duty*, sus ejecutables, DLL, PK3 ni recursos,
ni el código generado a partir de ellos (por ejemplo, `recomp_out/`). Todo ello
pertenece a sus respectivos titulares. Este proyecto no está afiliado a
Activision ni cuenta con su respaldo. El código de terceros conserva su propia
licencia: SDL2 (zlib), gl4es (MIT), RetroTouch (MIT) y minimp3
([`tools/recomp/third_party/minimp3`](tools/recomp/third_party/minimp3/LICENSE)).
Las licencias de las dependencias se incluyen en el APK (`assets/licenses/`).

**EN:** CallofRecomp's own code (analysis and recompilation tools, runtime,
Android app, web packager, tests and documentation) is released under the
[MIT License](LICENSE). If you redistribute or modify it, keep the copyright
notice and license.

The license **does not cover** *Call of Duty*, its executables, DLLs, PK3s or
assets, nor any code generated from them (for example, `recomp_out/`). These
belong to their respective owners. This project is not affiliated with or
endorsed by Activision. Third-party code keeps its own license: SDL2 (zlib),
gl4es (MIT), RetroTouch (MIT) and minimp3
([`tools/recomp/third_party/minimp3`](tools/recomp/third_party/minimp3/LICENSE)).
