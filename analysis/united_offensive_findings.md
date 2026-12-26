# United Offensive 1.51 (un jugador): hechos del binario original

Archivos y huellas: [`baselines/uo_sp_pc_1_51.json`](baselines/uo_sp_pc_1_51.json). Vienen en la misma Deluxe Edition en español que usamos para CoD 1.5.

- **Mismas bases de imagen** que CoD 1.5 (0x400000, 0x20000000, 0x30000000, 0x40000000). `CoDUOSP.exe` ocupa más datos (termina en 0x492A000), sin chocar con la pila ni el heap del runtime.
- **Compilador más nuevo** (enlazador 7.10 frente a 7.0): el código comparte fuente, pero no bytes. Funciones con las mismas instrucciones, sin contar direcciones: 21 % de los bytes de código en `CoDUOSP.exe`, 9 % en `uo_gamex86`, 12 % en `uo_cgamex86`, 16 % en `uo_uix86`. Las direcciones de los HLE, ganchos y listas `fnlevel` de CoD 1 **no valen** aquí.
- **`stxt774`/`stxt371`** (desde 0x4922000): restos de la protección del disco. Ninguna instrucción, dato ni puntero del juego apunta ahí; se quitan del p-code (`code_end`).
- **Importaciones nuevas frente a CoD 1:** `binkw32.dll` (8 funciones, vídeos `.bik`), `InterlockedExchange` y `EnumThreadWindows`.
- **CRT 7.1:** `GetModuleHandleA("kernel32.dll")` tiene que devolver un módulo. Si devuelve 0, el arranque salta por punteros nulos (0x52BC4D). `FlsAlloc` y compañía pueden faltar: el CRT cae a `Tls*`.
- **Funciones que solo se alcanzan por puntero:** `code_entries` del baseline (Ghidra no las declara).
- **Cursor del menú:** 0x401E6D90/94, limitado a 640×480 por 0x4000CA60 (en CoD 1, 0x401C0470/74).
- **Vídeos:** `_BinkOpen@8(mem, 0x04080000)` se llama en 0x407DEA con el `.bik` entero ya en memoria. El motor lee de la estructura BINK `Width` (+0), `Height` (+4), `Frames` (+8) y `FrameNum` (+0xC, desde 1), y cierra cuando `FrameNum == Frames`. `_BinkCopyToBuffer@28(bink, 0x57e740, 0x800, 0x200, 0, 0, 6)` pide RGBA. Los 7 archivos son BIKi de 512×512, 29,97 fps, audio DCT estéreo.
- **Dibujo del vídeo (0x408120):** en pantallas más anchas que 4:3 el motor deja en cola un cuadro negro (0x41168C) que acabaría encima del vídeo. `codsp_ui_aspect_video` vacía antes la cola y centra el vídeo en 4:3. En el vídeo de fin de campaña el último lote es el botón «Ir al informe» y debe quedar encima.
- **Archivos sueltos:** no sustituyen a los de los `.pk3`; un `zz_*.pk3` en `uo/` del perfil, sí.
- **Cielo (0x4E6E20):** el `switch` de 0x4E6F33 (tabla 0x4E7354, 4 casos) no lo resuelve Ghidra; sus casos van en `code_entries`. Los vértices del cielo viven en un búfer (0x26B88C0: tipo en +4, puntero en +8).
- Todo lo que falta por exportar lo encuentra `tools/recomp/code_gaps.py` (casos de `switch` y funciones a las que solo se llega por puntero).

## Estado (2026-12-26)

- **Vídeos (PC):** `runtime/bink_movie.c` con el decodificador reducido de FFmpeg (`third_party/bink`). 11.396 fotogramas de los 7 vídeos idénticos a FFmpeg y audio con error ≤ 1,2e-6; 800 archivos dañados sin errores de memoria (`tests/bink_decode_fuzz.c`). Se ven el de arranque, los de `+cinematic` y los de fin de campaña, con su botón para saltar. **TECNO:** los mismos, en 4:3 con bandas negras (decisión del 2026-12-26) y sin cierres. Los controles táctiles se ocultan mientras `cls.state` (0x4842100) vale 3 y un toque salta el vídeo. Sonido sin escuchar en el teléfono.
- **Paso de una misión a la siguiente (PC y TECNO):** campaña encadenada entera, de `bastogne1` a los créditos, con las 13 misiones y los 3 mapas de vídeo, sin `FATAL`. Cada misión se dio por cumplida a los 12 s con un script de prueba, así que no comprueba los objetivos. En el TECNO llega al mapa de créditos; las presentaciones (`gmi_*`) esperan «Haz clic para iniciar la misión» y se saltan con FUEGO.
- **Visibilidad:** nodos, superficies y modelos estáticos (0x4E3670, 0x4E34D0, 0x4E4720) con HLE (`hle/cull.py`). 60 de 60 imágenes idénticas en cada una de las 13 misiones. Casi neutro en el TECNO: −0,18 ms por frame en `noville`, nada en `sicily1`.
- **Unidades:** barrido de todo `CoDUOSP.exe`: 3.534 de 3.563 funciones aceptadas, 0 discrepancias (`fnlevel_all_coduosp*.txt`).
- **TECNO, cámara girando y modo dios** (antes del HLE de visibilidad; una pasada por misión, mediana / p10 de FPS):

  | Misión | FPS | p10 | Misión | FPS | p10 |
  | --- | --- | --- | --- | --- | --- |
  | `sicily1` | 45,5 | 31,8 | `noville` | 53,7 | 44,5 |
  | `sicily2` | 60 | 58 | `trenches` | 59,3 | 54,5 |
  | `bomber` | 60 | 58,8 | `ponyri` | 57,3 | 50,9 |
  | `trainbridge` | 60 | 59,9 | `kursk` | 60 | 58,8 |
  | `bastogne1` | 59,9 | 58,8 | `kharkov1` | 48,6 | 39,5 |
  | `bastogne2` | 52,0 | 42,9 | `kharkov2` | 60 | 59,6 |
  | `foy` | 52,5 | 43,2 | | | |

## Primer estado (2026-12-25, sin optimizar)

- **PC:** menú principal, y las 13 misiones cargan y entran a jugar (unos 25 s cada una, `+devmap`, sin cierres), con la traducción general (`FAST`, sin unidades `fnlevel`, HLE ni ganchos 2D).
- **TECNO CK6n:** APK de prueba aparte (`org.callofrecomp.uo`, sin publicar), misma traducción que en PC. Las 13 misiones cargan y entran a jugar sin `FATAL`. Una pasada por misión, 30 s al empezar, calidad «Equilibrada», cámara quieta (mediana de FPS / ms de CPU):

  | Misión | FPS | CPU | Misión | FPS | CPU |
  | --- | --- | --- | --- | --- | --- |
  | `sicily1` | 25,9 | 37,2 | `noville` | 24,9 | 38,6 |
  | `sicily2` | 51,8 | 18,6 | `trenches` | 28,8 | 33,5 |
  | `bomber` | 38,0 | 25,6 | `ponyri` | 30,0 | 32,1 |
  | `trainbridge` | 57,8 | 16,6 | `kursk` | 58,8 | 16,0 |
  | `bastogne1` | 51,1 | 19,0 | `kharkov1` | 21,0 | 45,4 |
  | `bastogne2` | 41,6 | 23,1 | `kharkov2` | 58,5 | 16,4 |
  | `foy` | 32,8 | 29,3 | | | |

  En `kharkov1` el jugador quieto muere antes de acabar la medida, así que su cifra es orientativa.
- **Quién recibe las teclas** (`cls.keyCatchers`): 0x4842104 (CoD 1: 0x1439264).
- **Sin comprobar:** progresión real (cumplir los objetivos), guardar y cargar, y una posible mancha de hojas en `trainbridge`. `foy` avisa de «Cannot precache» en dos modelos.
- **Falta:** cumplir las misiones de verdad, sonido de los vídeos en el teléfono, y subir `sicily1`, `kharkov1`, `bastogne2`, `foy` y `noville` a 60 FPS.
