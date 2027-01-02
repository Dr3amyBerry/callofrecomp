# Estado del proyecto

Actualizado: 2026-12-25.

## Objetivo vigente

**Call of Duty 1.5 jugable a 60 FPS en teléfonos modestos.** El teléfono de referencia es el TECNO CK6n (Helio G85, Mali-G52). La APK 0.2.4 da ≈ 22 FPS con ≈ 44 ms de CPU por frame. Dónde investigar y en qué orden: [ROADMAP](ROADMAP.md).

**2026-12-25, TECNO, cámara girando (`android_mapbench.py --spin`, 25–30 s al principio de cada misión):** Stalingrado 59,9 FPS / 15,7 ms, entrenamiento 60,0 / 13,3, Brecourt 60,0 / 13,4, Hurtgen 60,0 / 13,2, Pegasus de día 60,0 / 14,0, Plaza Roja 60,0 (p10 56,6) / 14,8, Burnville 59,6 / 14,7. **Falta:** el combate cargado de la Plaza Roja (autoguardado `redsquare-1`) da **52,9 FPS** medianos (p10 48,3) y 18,1 ms en 45 s (`.local/fixtures/tecno-redsquare/run.py`). Perfil plano: renderer del juego 20 %, esqueletos 13 %, driver Mali 8,8 %, colisiones 7,6 %, libc 6,8 % (casi todo `memmove`), gl4es 6,2 %; ninguna función pasa del 5,2 %, así que ya no queda un punto caliente que dé los 2–3 ms que faltan. Lo único de ese tamaño es sacar los dibujados (gl4es + driver, unos 15–20 %) a otro hilo. Ese combate no es determinista: en 8 pasadas de 60 s la mediana fue de 44,7 a 53,7 FPS. `--crt-rounding` (arreglo de `floor`/`ceil`/`modf`) comprobado en el teléfono y activado por defecto.

**2026-12-20:** la pila x87 virtual con vcache (`pcode2c --x87-virtual-stack --x87-value-cache`) **dobla los FPS**: 21,4 → 42,2 FPS y 45,1 → 22,9 ms de CPU por frame, en un A/B/A/B válido con imagen idéntica. Falta probar el juego más allá de la escena fija antes de activarla por defecto. Sumándole la poda de entradas (`--fast-entry-chunks`, 31 chunks) llega a **47,0 FPS y 20,4 ms**: +11 % en otro A/B/A/B válido. Para 60 FPS quedan ≈ 3,7 ms por frame en la escena ligera. Escena pesada (`.local/fixtures/tecno-heavy/`: cuerpo a tierra bajo el alambre con fuego de ametralladora): **base 11,5 FPS / 85 ms → mejor actual 37,4 FPS / 26 ms (×3,2)**. El runner restaura el perfil de escena (config + partida) antes de cada fase (`--scene-profile`).

## Qué funciona

| Área | Estado |
| --- | --- |
| Android ARM64 | Arranque, menús originales, entrenamiento y gameplay en teléfono real. La campaña completa no está verificada. |
| WSA x86_64 | APK separada con `--wsa-release`. Secundario. |
| Controles | RetroTouch con editor de disposición. APUNTAR usa `toggle cl_run` (`756cc8c`). Verificado en el TECNO el 2026-12-20: el menú original muestra «Activar apuntar con la vista: Ratón derecho», que es el botón que envía AIM. Sin soporte de mando. |
| Idioma de la app | Español en dispositivos `es-*`, inglés en el resto (`756cc8c`). Launcher y controles verificados en inglés en el TECNO. Los textos del juego vienen de los PK3 del usuario. |
| Instalación | Solo los binarios 1.5 exactos (Deluxe Edition en español); SHA-256 en el README. |
| Guardar partida | El guardado manual abortaba justo después de `G_SaveGame` (`FATAL pc=00514450`), un callback `ret` sin traducir. Arreglado en `eff1776` y verificado en el TECNO: guarda la partida y la miniatura, y el juego sigue. Al guardar con un nombre, el juego **borra el autoguardado del mismo nombre**; es comportamiento original (`G_SaveGame` llama a la syscall 39, que borra solo dentro de `save/`). |
| Tests | 498 Python pasan (30 omitidos), tests JVM de Android y CTest. |

## Sin publicar (para la próxima versión)

- **Un error en un guion de misión ya no cierra el juego** (`guest_cxx_throw` en `guest.c`), los dos juegos. El motor lanza una excepción de C++, su intérprete de guiones la captura y sigue; nuestra versión no sabía hacerlo y terminaba en `FATAL RaiseException(e06d7363)`. Afecta sobre todo a los mods; no se sabe si la campaña original llega a provocarlo.
  - **Comprobado en PC:** prueba nueva `recomp_cxx_throw_smoke`; cinco misiones normales (1.000 fotogramas, los dos juegos) con imagen y audio idénticos. En United Offensive la captura tiene la misma forma, pero no se ha provocado ningún error de guion.
- **Mod Sandstorm para CoD 1** ([#21](https://github.com/Dr3amyBerry/callofrecomp/issues/21), versión SandStormFinal; 18 `.pk3` y archivos sueltos, sin `.dll`). En PC, con su carpeta en el perfil y `+set fs_game SandStorm +spmap sand1` (`sand2`, `sand3`), las tres misiones entran y aguantan 6.000 fotogramas sin cierres; `sand2` se cerraba al empezar por lo anterior. Nadie las ha jugado enteras. `sandstorm13.pk3` viene dañado de origen y el juego lo ignora.
  - Un mod con `.dll` propio no puede funcionar.
- **Mods en el lanzador** (`Mods.java`), los dos juegos: botón «Mods» bajo Jugar para importar una carpeta, elegir uno o borrarlo. Al jugar con un mod que trae misiones se abre la lista, con las que arrancan sus accesos directos de PC primero; la entrada «Menú del juego» sirve para cargar partidas.
  - Cada mod vive en `mods/<juego>/<nombre>/`, fuera de la instalación, que no se toca. El motor lo lee como tercera carpeta (`files_mods_dir`, variable `CODRECOMP_MODS`) y guarda sus partidas y ajustes aparte, en `<perfil>/<nombre>/`.
  - Cambiar de mod o elegir misión con el juego abierto reinicia el proceso, como al cambiar de juego.
- **Registro que explica los fallos** (el del #20 no decía nada):
  - `play_log.h`: cuándo aparece y se quita la pantalla de carga, FPS y fotograma más lento cada 30 s, y avisos si el juego deja de dibujar 10 s o la carga pasa de 60 s.
  - El informe añade memoria, espacio libre, mod y `.pk3` extra, cómo terminaron las tres últimas ejecuciones (Android 11+) y el final de la sesión anterior (`codrecomp.prev.log`).
- Las rutas con `..` se resuelven por nombre, como en Windows (`files.c`); en Android fallaban si la carpeta intermedia no existía.
- **Comprobado en el TECNO (2027-01-02):** importar Sandstorm con el selector de Android (256 archivos, 16 s, eligiendo la carpeta de encima), lista de misiones, `sand1` (unos 3 minutos, 49–60 FPS) y `sand2` (alrededor de un minuto de combate, 40 FPS) sin cierres; partidas del mod aparte y las normales sin cambios; el informe del registro y volver al juego sin mod. En PC, `pathfinder` y `foy` (1.000 fotogramas) con imagen y audio idénticos.
  - Sin probar: `sand3` en el TECNO, borrar un mod, un mod de United Offensive y cargar desde el menú una partida del mod.

## Versión 0.3.2 (2027-01-02)

- **Comprobado en el TECNO antes de publicar:** los dos juegos entran en partida (`sicily1` 56,3 FPS de media y `stalingrad` 59,8, una pasada corta de cada), partidas y ajustes iguales después. Misma firma que la 0.3.1. Falta una sesión larga.

- **Menos trabajo por fotograma en combates al aire libre.** Medido en la partida del usuario (United Offensive, `ponyri-1`), con el bot en la misma ruta y en modo dios, 48 s por pasada, antes/después/después/antes: ciclos del hilo del juego por fotograma 24,6 y 26,7 M → 22,4 y 23,5 M (≈ −11 %); CPU 15,6 y 16,8 → 13,9 y 14,3 ms; FPS medios 56,6 y 54,5 → 57,6 y 59,4. Son dos pasadas de cada y la IA no repite el combate igual; el peor segundo sigue en 44–55 FPS. Cambios:
  - la geometría del mapa se copia una vez para el hilo de OpenGL, no en cada dibujo ([MULTITHREADING.md](guides/MULTITHREADING.md));
  - los sonidos enteros se reproducen desde la memoria del juego, sin copiarlos en cada disparo ([AUDIO_BRIDGE.md](guides/AUDIO_BRIDGE.md));
  - el recorrido de índices de cada dibujo usa NEON.
  - **Comprobado en el TECNO** (2027-01-01): 80.000 dibujos comparados byte a byte en United Offensive y 20.000 en CoD 1 (Stalingrado y, sin cerrar, Brecourt), sin diferencias; imagen correcta en los dos. **Falta** el sonido de oído y una sesión larga.
- **Choques y líneas de visión** (`trace_cache.c`, `hle/trace.py`), en los dos juegos: eran el 17 % del hilo en `ponyri-1`. El juego preguntaba por todos los objetos sólidos de la escena, cerca o lejos (97 % lejos), y repetía preguntas idénticas al mapa (47 %). Ahora descarta los lejanos con una caja y reutiliza la respuesta.
  - **TECNO 2027-01-01**, misma APK, apagado/encendido/encendido/apagado, 48 s: 22,0 y 23,1 → 19,4 y 20,0 M ciclos por fotograma (≈ −13 %); CPU 14,4 y 14,5 → 13,0 y 13,0 ms; FPS medios 59,0 y 59,4 → 59,6 y 59,8; peor segundo 47,6 y 53,4 → 54,7 y 56,7.
  - **Comprobado:** PC, 21 misiones de los dos juegos, 18.750 fotogramas cada una (≈ 5 min a 60 FPS, jugados por un bot al azar que reinicia la misión si fracasa): imagen y audio idénticos con los atajos apagados y encendidos, sin cierres. Partida en marcha el 83–97 % del tiempo; `bomber` 69 % y `foy` 60 %, porque el bot fracasa a menudo. Comparando cada atajo con el original: ≈ 711 M en el PC y 5 M en el TECNO (United Offensive y CoD 1), 0 diferencias. Falta la campaña completa jugada por una persona.
- **Objetos fijos sin copias enormes en el driver** (`cr_cache_compact`, parche `static-cache-vbo` de GL4ES), los dos juegos. Al girar, casi la mitad de esos dibujos no podía usar la memoria gráfica y el driver copiaba hasta 30.000 vértices por dibujo para usar unos 2.000. Ahora recibe solo los que usa.
  - **TECNO 2027-01-02**, United Offensive `sicily1`, girando y disparando, antes/después/después/antes, 27 s: **FPS medios 45,8 y 47,3 → 55,8 y 56,2**; p10 31,8 y 36,8 → 47,2 y 43,7; peor segundo 29,8 y 31,5 → 36,9 y 42,2; hilo de OpenGL 14,5 y 14,3 → 9,8 y 9,6 ms; hilo del juego 18,2 y 17,3 → 15,5 y 15,0 ms.
  - `bastogne2`, una pasada de cada: 59,1 → 59,5 FPS, hilo de OpenGL 10,5 → 7,8 ms. Otras once misiones, medidas antes del cambio, ya iban a 59,5–60 al empezar.
  - **Comprobado:** PC, GL4ES sobre ANGLE, 22 misiones (700 a 1.600 fotogramas), imagen y audio idénticos a no usar la caché; un índice mal de cada 3.000, puesto a propósito, se detecta.
  - El mismo paquete incluye lo del giroscopio, que no se midió por separado.
- **Giroscopio:** la app preguntaba la orientación de la pantalla en cada lectura (unas 250 por segundo) y el hilo de la interfaz era el 10 % de la CPU del proceso; ahora, 4 veces por segundo.
- **Queja leída en APKVision** (versión sin confirmar; su ficha dice 0.3.0): «tartamudeo extremo» en Dulag (`powcamp`). **No se reproduce en el TECNO** con esta versión: 127 s, dentro del campo y con enemigos, 60,0 FPS de media, peor segundo 58,9, sin tirones. Solo se probó la primera zona.
- **Dos copias menos al dibujar**: los índices de los modelos fijos (`hle/smodel.py`, los dos juegos) y las coordenadas de textura en United Offensive (`hle/coduosp_tc.py`; CoD 1 ya lo tenía).
  - **TECNO 2027-01-01**, `ponyri-1` con el bot, antes/después/después/antes, 48 s: 19,8 y 19,8 → 19,7 y 18,5 M ciclos por fotograma (≈ −3,5 % de media, pero una pasada apenas baja: cerca del ruido); CPU 13,3 y 13,4 → 13,1 y 12,9 ms; **FPS medios sin cambio** (59,7).
  - **Comprobado:** oráculos sin diferencias y, en el PC, 21 misiones de 700 fotogramas con imagen y audio idénticos.
- **Barra de carga real en las 13 misiones de United Offensive** (`LoadProfiles.java`, curvas medidas en el TECNO con `load_profiles.py --game uo`); con las de CoD 1 son 46 mapas. Comprobada a la vista en `kharkov2` y, en CoD 1, `brecourt`.
- **En qué se va el hilo del juego** en `ponyri-1` (TECNO, 40 s, antes de las dos copias): dibujar 23 %, decidir qué se ve 18 %, IA y lógica 16 %, jugador, efectos y HUD 15 %, choques y visión 10 %, esqueletos 5 %, guiones 4 %, esperas 3 %, resto 6 %.
- **Bot de medición** (`play_bot.h`): camina, mira y dispara siguiendo un archivo de órdenes; no existe en el juego normal ([ANALYSIS_TOOLS.md](guides/ANALYSIS_TOOLS.md)).
- **#20, United Offensive en inglés se quedaba en «Cargando la misión…»** en la misión del bombardero y en la siguiente, con el juego funcionando debajo (0.2.8 a 0.3.1). Es la única misión que cambia `g_speed`, y en inglés y alemán el juego lo anuncia con «Server: g_speed changed to…», que la app tomaba por el inicio de la carga de un mapa. En español dice «Servidor:», por eso no se vio antes. Arreglado en `loading_status.h`; reproducido en el PC y en el TECNO (2027-01-01) con los textos en inglés: sin el arreglo la pantalla no se va en más de un minuto; con él se juegan el bombardero y el puente.
- **#18, apuntar con el giroscopio del teléfono**, en los dos juegos y apagado por defecto: siempre o solo al apuntar con la mira, sensibilidad de 0,25x a 8x (2x por defecto; a 1x la vista gira los mismos grados que el teléfono), invertir horizontal y vertical, y botón «Calibrar». Se suma al táctil y al mando; no mueve nada en menús, cargas ni ajustes.
  - `GyroMotion.java` interpreta el sensor con tres ideas de [GamepadMotionHelpers](https://github.com/JibbSmart/GamepadMotionHelpers) (MIT): aprende el error del sensor cuando el teléfono está quieto, sigue la gravedad y con ella corrige que el teléfono esté algo torcido (subir salía en diagonal).
  - `gyro_look.h` y `turn_view` (`window.c`) suman el giro exacto a los ángulos de la cámara en cada fotograma, con las reglas de `CL_MouseMove` (zoom, arma fija, vista bloqueada), en vez de pasar por el ratón, que avanza en pasos de 0,11°.
  - Comprobado en el TECNO (2027-01-01) con giros simulados sobre el sensor real: 30°/s a 1,7x dan 51°/s con ±1 % entre fotogramas, en CoD 1 y United Offensive, y «Calibrar» con el teléfono en la mesa. El usuario lo probó con la mano en la primera versión: a veces subía en diagonal y le faltaba precisión; falta que pruebe esta, un mando a la vez y las armas fijas (con «solo al apuntar» no actúa en ellas).
  - **El TECNO no tiene giroscopio físico:** solo acelerómetro (`sc7a20e`) y brújula (`mmc5603`, 50 Hz como máximo). Su sensor `GYROSCOPE` (fabricante «MTK», sin versión «uncalibrated») se calcula por software: leído durante una partida, entrega 200 lecturas por segundo pero solo 50 valores distintos. Una brújula mal ajustada explicaría las diagonales que se quitaron moviendo el teléfono, y «Calibrar» en reposo no arregla eso. El teléfono se sostenía unos 10° torcido. Hay que probarlo también en un teléfono con giroscopio físico.
  - **Teléfonos sin giroscopio real** (`GyroInput.real`: Android no ofrece la versión «uncalibrated» del sensor o el nombre dice que es virtual): se dice en Ajustes, al activarlo y al empezar a jugar, con el consejo de mover el teléfono en 8; el botón «Calibrar» solo sale con giroscopio real. El aviso se repite si Android dice que la brújula está mal ajustada, como mucho cada dos minutos.
  - **Opcional, apagado: arriba y abajo solo con el acelerómetro** (`GyroMotion.tiltOnly`, filtro 1€). Probado en el PC con ruido simulado y en el TECNO quieto (la vista no se mueve); falta probarlo con la mano.
- **Cámara táctil:** sensibilidad de 0,25x a 4x e invertir cada eje. Medido en el TECNO: el mismo gesto gira 14,4° a 1x y 25,1° a 1,7x.
- **Ajustes por categorías** con el estilo del lanzador (`SettingsPanel.java`, `Look.java`): Táctil, Giroscopio, Mando, Pantalla y Otros, en el lanzador y en el juego.
- **Copiar los botones táctiles de un juego al otro** (#15, `TouchLayouts.java`), desde el lanzador o jugando: lugar, tamaño, transparencia y botones añadidos o quitados; «Correr» se queda en United Offensive. Comprobado en el TECNO de CoD 1 a United Offensive, dentro del juego. Los demás ajustes ya eran comunes a los dos.
- **Aviso al abrir por primera vez:** la app es gratis, solo se distribuye en GitHub y no respaldamos paquetes con archivos del juego. Sale una vez, también a quien actualice.
- **Aviso de copia alterada** (`Authenticity.java`): compara el SHA-256 del certificado de firma con el oficial; si no coincide, avisa en cada arranque, sin bloquear. El registro de errores añade la línea `Signature`. El builder avisa si se firma con otra clave. Límite: quien modifique la APK también puede quitar esta comprobación.
- **Aviso de versión nueva** (`Updates.java`): como mucho una vez al día, el lanzador mira a qué versión apunta `releases/latest` en GitHub y, si es más nueva, ofrece descargarla. No envía datos del jugador ni del teléfono ni descarga nada. Se apaga desde el propio aviso o en Ajustes. Es el único uso del permiso de internet, que la app pide desde ahora; hay que contarlo en las notas de la versión. Depende de que las etiquetas sigan siendo `vX.Y.Z`.
- **Aviso de archivos de APKVision:** al importar una carpeta o un paquete con «apkvision» en la ruta o el nombre, informa sin parar la importación. No se detecta por los archivos: son iguales a los de una copia legítima.
- **Comprobado en el TECNO** (2026-12-30) con una APK que decía ser la 0.3.0: el aviso sale en español e inglés, una vez al día, y apagado no consulta; el de APKVision sale con una carpeta de prueba. Con la 0.3.1 no sale nada, United Offensive llega al menú y las partidas no cambian.
- **Importar una carpeta sin archivos del juego** ya da error también con los juegos instalados; antes decía «Importación terminada». Lo instalado no se toca.
- **Botón de Ko-fi:** «Cómprame un café en Ko-fi».
- **Comprobado en el TECNO** (2026-12-30), en español e inglés: con la firma oficial, la bienvenida sale una sola vez, los dos juegos llegan al menú y una partida guardada de CoD 1 carga; con otra clave, el aviso sale en cada arranque y se puede jugar igual. Actualizar encima deja iguales las partidas y los ajustes.

## Versión 0.3.1 (2026-12-29)

- **#14:** restablecer los botones con los controles ocultos lanzaba una excepción de RetroTouch (sin disposición activa). Arreglado; comprobado en el TECNO desde el menú principal.
- **#7:** los números de las armas y la lista de objetivos usan la misma zona que sus iconos (`ui_aspect_text_zone` mira también la Y). Comprobado en el TECNO: números en CoD 1, objetivos en UO.
- **Controles:** segundo botón de disparo pequeño e independiente (`fire_small`, nunca mueve la cámara; comprobado en el TECNO), disparo fijo, inclinarse con un toque, agacharse y tumbarse en tres modos; área táctil redonda y 32 botones (`patch_retrotouch.py`); botones de modo de disparo, armas 1–3 y consola.
- **Consola** con teclado de Android (`nativeKeyboard`, SDL sin autocorrección) y **trucos** apagados por defecto (`guest_allow_cheats`).
- **Pantalla:** contador de FPS a la derecha y modo 4:3 con barras negras (`PerformanceSurface`).
- **Menos tirones.** TECNO, 20 s de partida en seis misiones (una pasada de cada): de 27 parones de más de 40 ms a 13. Ninguno viene ya de los efectos ni de la música; quedan el arranque de la misión (al pulsar fuego), el autoguardado (43–60 ms) y frames lentos sueltos de Sicilia 1.
  - La música y el ambiente se leen en su propio hilo ([AUDIO_BRIDGE.md](guides/AUDIO_BRIDGE.md)); antes, 60–140 ms por pista.
  - La lista de efectos pasa de 304 a 534 e incluye 224 genéricos que sirven para cualquier mezcla de luces: en calidad Alta (40 misiones en PC, 2.800 imágenes iguales) no se compila ninguno durante la partida.
  - **Primer arranque** (sin caché del juego ni del driver, entrando directo a entrenamiento): 531 efectos en **16,0 s**; con un solo proceso eran 38,5–44,3 s, y la 0.3.0 tardaba 17,8 s con 304. El driver Mali compila de uno en uno por proceso, así que lo reparten el juego y cuatro procesos auxiliares (`shader_prep.c`, `shader_jobs.c`, `ShaderHelper.java`). Empieza con el menú (25,6 s si se queda uno en él, sin espera después). Las siguientes veces, 1,1–1,3 s. Si Android mata los auxiliares, el juego lo compila todo él solo (42 s, comprobado).
- **Comprobado en el TECNO** (2026-12-29): botones de modo de disparo, armas 1 y 2, pistola y consola; agacharse y tumbarse con un toque y mientras se mantiene; la inclinación se cancela al saltar o al cambiar de lado; `god`, `give all` y `noclip`; pasar de la 0.3.0 a la 0.3.1 deja iguales las 45 partidas guardadas y los ajustes. Falta: `notarget` con enemigos delante, los mandos con las acciones nuevas y escuchar la música.

## Versión 0.3.0 (2026-12-26)

- **Cierre al reiniciar el sonido** (presente en la 0.2.8 y anteriores): `snd_restart`, que el menú de opciones de sonido lanza al aplicar, terminaba en `FATAL pc=0040ddd0: no recompiled code at this address`. Faltaban por exportar 6 funciones a las que solo se llega por puntero (3 en `CoDSP.exe`, 2 en `cgamex86`, 1 en `uix86`); las encontró `tools/recomp/code_gaps.py`. El p-code gana 14 instrucciones y ninguna de las anteriores cambia.
- Comprobado en PC: `+snd_restart` reinicia el sonido y el juego sigue; entrenamiento, zona pesada y Stalingrado dan imagen y audio idénticos a la 0.2.8 (2.500 frames deterministas por escena). En el teléfono todavía no se ha probado.
- **United Offensive** en la misma app, con selector de juego: vídeos, campaña encadenada en PC y FPS por misión en [united_offensive_findings.md](../analysis/united_offensive_findings.md). Vídeos y campaña encadenada comprobados también en el TECNO (falta escuchar el sonido de los vídeos).
- **Mirilla cuadrada** en pantallas anchas, en los dos juegos: detalle y medidas en [UI_ASPECT_AUDIT.md](guides/UI_ASPECT_AUDIT.md).
- **Shaders preparados al empezar la carga** (`runtime/shader_states.bin`: 304 efectos vistos en los teléfonos, tras recorrer las 13 misiones de United Offensive y 27 mapas de Call of Duty 1; 0,6–1,1 s en el TECNO **con la caché del driver ya hecha**; la primera vez tras instalar son 17,8 s; en 7 misiones repetidas con 297, los que faltaban bajan de 109 a 7, ya añadidos, claves del archivo de GL4ES; `gl4es_cr_warm_program`): ocupan el primer 30 % de la barra. TECNO, `pathfinder` sin caché: shaders nuevos en partida 16 → 1, tirones 8 → 3, p10 52,2 → 59,8 FPS (una pasada de cada). Para ampliar la lista, unir las claves de otros `.gl4es.psa`.
- **Visibilidad en los dos juegos** (`tools/recomp/hle/cull.py`): decide qué nodos, superficies y modelos se dibujan. Imagen idéntica; en el TECNO es casi neutro (≈ 1 % en `noville`).

## Versión 0.2.8 (2026-12-25)

- Actualización comprobada en el TECNO: 0.2.7 oficial → 0.2.8 encima, `files/profile/main` idéntico (SHA) tras instalar; misma clave.
- Una pasada por versión, cámara girando al principio de la misión: Stalingrado 40,1 → 60,0 FPS (24,2 → 15,7 ms de CPU), entrenamiento 51,6 → 60,0 (16,0 → 13,5 ms).
- El C generado es idéntico, archivo a archivo, al de la build probada en el juego.

## Versión 0.2.6 (2026-12-21)

- Solo ARM64; WSA sigue en la 0.2.4. Misma clave que la 0.2.5: actualiza encima.
- Traducción por defecto = I: `regenerate.py` sin argumentos (x87 en `double` en los 4 módulos, poda y llamadas directas, 37 funciones calientes de CoDSP con `fnlevel.py`, lista en `analysis/fnlevel_hot_codsp.txt`) y `build_android.py` sin argumentos.
- TECNO: entrenamiento pesado 51 FPS / 18,0 ms (A/B/A/B válido frente a E); Stalingrado 35,9 FPS / 27,1 ms (criba).

## Traducción por defecto (desde 2026-12-21)

`regenerate.py` aplica `DEFAULT_PCODE2C_ARGS` (vstack + vcache + poda de entradas en todo; llamadas directas en CoDSP y `gamex86`) y el builder compila el C generado con `-O2 -ffp-contract=off`. `--no-default-args` / `--recomp-opt 1` dan la traducción anterior. TECNO: entrenamiento pesado 40,3 → 44,6 FPS; Stalingrado 17,7 → 24,75 FPS.

## Pendiente

- **Objetivo de rendimiento: 60 FPS en Stalingrado.** La partida del 2026-12-21 (`.local/fixtures/tecno-stalingrad/`, SHA intacto) no carga ni desde «Continuar partida» (el motor lee basura como nombre de mapa); se abandona. Escena de medición: cruce del Volga con `android_mapbench.py --spin` (gira la cámara para que entren humo y explosiones). Pendiente: una partida nueva de la zona pesada cuando salga la próxima versión.
- **2D estirado:** CoD 1 dibuja menús, textos, imágenes e iconos sobre un lienzo virtual 640×480 (4:3) que hoy se estira al ancho de la pantalla (20:9 ≈ +67 % de ancho). Arreglo propuesto: comprimir la X de todo lo 2D hacia el centro en el punto donde el motor dibuja imágenes 2D (lienzo 4:3 centrado; el 3D sigue con FOV Hor+), y retirar el parche de brújula para no aplicarlo dos veces. Después, opcional: anclar HUD a los bordes reales.
- **Verificación visual de todas las pantallas «Haz clic para iniciar la misión»** (pedida el 2026-12-24). En algunos mapas el texto «Haz clic para iniciar la misión» tapa el texto de la imagen de carga (visto a ojo en el teléfono). Hay que capturar esa pantalla en los 33 mapas de un jugador (`load_profiles.py measure` ya los carga uno a uno sin pulsar «iniciar»: basta añadir una captura) y corregir la posición o el anclaje del texto donde se solape.
- **Controles táctiles:** si están activados y se entra al menú, al salir deben seguir activados (hoy el botón MENÚ los oculta y hay que reactivarlos con la tuerca).

- **Discrepancia conocida en 0x5070e0 a `-O2` estricto:** `FNLEVEL_REAL=1 pytest tests/test_fnlevel.py` da 23 de 25 en `RealFunctionTests`; fallan `test_hot_functions_conservative` y `_abi_flags` por 1 caso de 150 en el que cambia qué NaN se escribe. Es anterior al HLE de visibilidad (mismo fallo en `3029193`). Falta aclararla.
- Perfil nuevo de la 0.2.6 (Stalingrado y entrenamiento) para la siguiente lista de funciones calientes: resto de CoDSP, `gamex86`, `cgamex86`, `uix86`.

- **Bug sin reproducir: imagen en una esquina.** Captura de un usuario desconocido (Reddit, 2026-12-21), pantalla 2800×1260 (20:9), barra de estado visible: el juego ocupa solo ~46 % arriba a la izquierda y el resto queda gris. Hipótesis: ese teléfono ignora el tamaño fijo del buffer EGL que pide `GameActivity` (el motor dibuja con `r_customwidth/height` del buffer, pero la superficie real es la pantalla completa). Comprobar `SurfaceHolder.setFixedSize` y la escala del `SurfaceView` en dispositivos 20:9.
- **Soporte para mandos** (issue #3).

- A/B/A/B completo de la combinación de la 0.2.5 y partida larga (movimiento, combate, guardar/cargar).
- `gamex86`/`cgamex86` con vstack + vcache + poda: repetir la criba. La primera falló el control de escena porque se tocó el teléfono.
- Llamadas indirectas (CALLIND) por un helper del runtime.
- Responder los issues: #1, #2, #4 y #5 quedan resueltos o documentados. #3 (mando) cerrado; sigue abierto #6 (United Offensive, lo siguiente según el ROADMAP §5).
