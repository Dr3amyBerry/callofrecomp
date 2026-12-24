# Ruta de dibujo GLES3 nativa (opt-in)

Actualizado: 2026-12-24. Estado: **prototipo, OFF por defecto.** Primera medida en el TECNO (v1, sin iluminación): neutra (17,23 → 17,46 ms, dentro del ruido), imagen correcta, 22 % de draws en nativo; el 76 % se rechazaba por iluminación. La v2 cubre iluminación y quads: pendiente de medir.

## Regla de compatibilidad (obligatoria, también si algún día pasa a ser el defecto)

**gl4es es siempre el respaldo.** Un dispositivo que hoy funciona no puede perder compatibilidad por esta ruta:

1. Al arrancar, antes de cambiar nada, se comprueba: contexto OpenGL ES 3.x (`GL_VERSION`), todas las funciones GLES3 necesarias, el puente de gl4es presente y de la versión correcta, búfer de streaming creado sin error y un programa de prueba que compila y enlaza. Si algo falla, la ruta queda apagada y el juego corre **exactamente** como hoy: los punteros de gl4es no se tocan.
2. En marcha: si un estado no está cubierto, si un shader no compila/enlaza o si el búfer se llena, **ese draw** lo dibuja gl4es. Si aparece un error GL tras un draw nativo (se comprueba en los 64 primeros y siempre en modo `verify`), o falla `glMapBufferRange`, **toda la ruta** se apaga y todo vuelve a gl4es sin reiniciar.
3. Una línea en el log dice qué ruta está activa y por qué: `codrecomp: native_gl: path=gl4es (not requested)` / `path=gl4es (context is not OpenGL ES 3 …)` / `path=native GLES3 for supported draws, GL4ES for the rest (OpenGL ES 3.2 …, upload=persistent, ring=16 MB, position cache)` / `OFF at runtime (…)`.
4. El contexto se sigue pidiendo igual que hoy (ES 2.0 desde SDL); la ruta solo se activa si el driver devuelve un contexto 3.x (Mali y ANGLE lo hacen). Con la ruta apagada no cambia ni un byte de lo que recibe gl4es.

## Qué usa el juego de verdad (inventario)

Inventario estático del código x86 de CoDSP (decompilación de Ghidra; la tabla `qgl*` se reconstruyó desde el código máquina de `QGL_Init`: `push "glXxx"` → `call GetProcAddress` → `mov [dllX],eax; mov [qglX],eax`). Script en `.local/builds/agent-gl/` (no versionado, depende de datos privados).

- 118 entradas GL con algún sitio de llamada; 31 son de extensiones ATI/NV/ARB-program/VBO/fence que el puente no anuncia (`gl_guest_string` solo expone multitexture, compiled_vertex_array, env_add/combine/dot3, s3tc y cube_map), así que nunca se ejecutan.
- **Dibujo:** `glDrawElements(GL_TRIANGLES, n, GL_UNSIGNED_SHORT, tess.indexes)` desde el iterador de etapas (0x4f60e0 `RB_StageIteratorGeneric`, 0x4f32c0 `R_DrawElements`) y variantes; `glDrawArrays` en 9 funciones (2D, decals, debug); `glBegin/glEnd` solo en depuración y en el panel lateral 2D del runtime.
- **Arrays:** solo arrays de cliente: posición `float` 3/4 (stride 0 o 16), color `ubyte4`, texcoords `float2` por unidad (stride 0 o 0x18/0x20), normales solo con iluminación. `glLockArraysEXT(0, numVertexes)` alrededor de todas las etapas: las posiciones no cambian dentro del lock, colores y texcoords sí (gl4es asume lo mismo: `NB_LOCKVA`).
- **Estado (GL_State 0x4cb710):** blend src ∈ {ZERO, ONE, DST_COLOR, 1-DST_COLOR, SRC_ALPHA, 1-SRC_ALPHA, DST_ALPHA, 1-DST_ALPHA, SRC_ALPHA_SATURATE}, dst ∈ {ZERO, ONE, SRC_COLOR, 1-SRC_COLOR, SRC_ALPHA, 1-SRC_ALPHA, DST_ALPHA, 1-DST_ALPHA}; alpha test GT 0 / LT 0.5 / GE 0.5; depth LEQUAL/EQUAL/ALWAYS + máscara; polygon offset; cull; modo línea (debug).
- **TexEnv (0x4cb640, 0x4f3410):** MODULATE, REPLACE, ADD, DECAL y **COMBINE** con fuentes/operandos/escala leídos del shader del juego; 2 unidades.
- **Niebla (0x4c8830):** fixed-function `GL_FOG` (LINEAR/EXP/EXP2 según el mapa), color negro en pasadas aditivas, `glHint(GL_FOG_HINT)`.
- **Iluminación fixed-function (0x4cc300/0x4cc440):** luces del mapa + ambiente con `GL_LIGHTING` en modelos cuando el cvar/config lo permite; material fijo (sin `glColorMaterial`).
- **Matrices:** `glLoadMatrixf` (proyección y modelview), identidad, `glOrtho` 2D, `glTranslated` en una textura; matriz de textura posible.

Las proporciones por frame (cuántos draws van por cada combinación) no se pueden contar sin capturar en el teléfono; la propia ruta lo cuenta (ver «Estadísticas»).

## Decisión: nivel de los thunks GL, híbrido con gl4es

| Opción | A favor | En contra |
| --- | --- | --- |
| **Thunks GL, reemplazo total de gl4es** | Elimina todo gl4es | Hay que reimplementar texturas (DXT→RGBA, formatos), iluminación, inmediato, listas, lectura de píxeles…; un fallo rompe dispositivos que hoy van. Incompatible con «gl4es siempre de respaldo». |
| Backend (iterador de etapas RB) | Llamadas más gruesas | El coste GL no está en los thunks (≈ 50 instrucciones por llamada, ≈ 0,05 ms/frame); habría que reimplementar `ComputeColors/TexCoords` fuera del x86 o enlazar con estructuras internas: más riesgo de divergencia sin ganar nada en el driver. |
| **Thunks GL, híbrido (elegida)** | gl4es sigue recibiendo todas las llamadas y es dueño del estado, texturas y matrices; solo los draws cubiertos se dibujan en nativo. Incremental: cada draw no cubierto o cualquier error vuelve a gl4es. Equivalencia por construcción del estado (es el de gl4es). | No quita el coste de las ~1.300 llamadas de estado en gl4es (≈ 0,7 ms con el temporizador inflado); eso es la fase 2. |

Números que justifican atacar el draw: perfil `gl_time` del TECNO (Stalingrado, combate): ~150 draws/frame ≈ 4,4 ms (≈ 29 µs/draw), estado ≈ 0,7 ms, punteros ≈ 0,65 ms, LockArrays ≈ 0,23 ms. simpleperf limpio: driver Mali 6,9 %, gl4es 5,3 %, `memmove` 6,3 %, ioctl 1,3 % del hilo. El draw de gl4es hace `realize_glenv` (selección de programa FPE, subida de uniforms, ~8 punteros de atributo de cliente) y el driver copia los arrays de cliente en cada draw.

## Cómo funciona

```
thunk guest (gl_thunks.c) ──► p_glDrawElements = ngl_glDrawElements ──► ¿cubierto? ─sí─► GLES3 nativo
        │                                                                 └─no─► sync ► gl4es
        └─ resto de llamadas: NGL_SYNC() si hace falta ► gl4es (sin cambios)
```

- **Puente con gl4es** (`tools/recomp/patches/gl4es-native-bridge.patch`, solo con `--native-gl`; sin él se revierte y `libGL.so` queda idéntica): añade `gl4es_cr_native_prepare()` al final de `texture_params.c`. Devuelve el estado que gl4es usaría para ese draw: su `fpe_ReleventState` canónico (unidades 0-1), valores de uniforms tal como gl4es los sube (`floor(ref·255)`, niebla, colores de texenv, color actual), punteros a sus matrices MVP/MV/textura, los arrays de cliente y el lock; además hace el mismo `realize_textures(1)` que un draw de gl4es (bindings y parámetros de sampler). No dibuja ni cambia programa/atributos. Rechaza con motivo: lista en compilación, GL_SELECT, programa del juego, modo línea/punto, FBO, VBO del juego, unidad ≥ 2, cube/3D/rect/NPOT ajustado, o lo que gl4es emularía por renderlist.
- **Clave y shaders** (`runtime/native_gl_shader.c`, C puro): la clave contiene solo lo que cambia el GLSL. El GLSL copia el que gl4es genera (`fpe_shader.c` + `shaderconv.c` de la revisión fijada): `#version 100`, `mediump` por defecto, `highp` en posición/texcoords/niebla, `texture2DProj`, test alfa `floor(a*255.)`, niebla por píxel con `abs(eye.z)`. Cubre MODULATE/REPLACE/ADD/DECAL/COMBINE/COMBINE4 con cualquier formato, test alfa, niebla LINEAR/EXP/EXP2, matriz de textura, color por vértice o constante e **iluminación fixed-function** (v2: luces direccionales y posicionales con atenuación, focos, observador local, especular con o sin brillo, `GL_NORMALIZE`; productos material×luz, color de escena y matriz normal tomados de gl4es; se reproduce incluso la caché de `spotCosCutoff` por programa de gl4es). Primitivas: triángulos, strips, fans y, convertidos como gl4es, `GL_QUADS` (cada quad → (0,1,2)(0,2,3)), `GL_QUAD_STRIP` y `GL_POLYGON`. Deja a gl4es: iluminación a dos caras, `glColorMaterial`, especular separado, color secundario, planos de recorte, puntos, texgen, `GL_BLEND` de texenv (gl4es duplica su última línea; se mantiene allí), niebla por coordenada, normales sin array, texturas no 2D (`tex_target`) o con ajuste NPOT (`tex_adjust`), unidad ≥ 2 (`tex_unit`).
- **Streaming** (`runtime/native_gl_ring.h`, C puro): un búfer de 16 MB compartido para vértices e índices, con fences por frame; nunca se escribe sobre bytes de un frame cuyo fence no ha señalado; si el frame actual llenara el anillo, ese draw va a gl4es. Subida `persistent` (EXT_buffer_storage, mapeado persistente y coherente: una sola copia), si no `map` (`glMapBufferRange` sin sincronizar) o `subdata`. Las posiciones del lock se suben una vez por lock y se reutilizan en las demás etapas; colores, texcoords e índices (rebasados a 0) se suben en cada draw.
- **Convivencia de bindings:** la ruta usa su propio VAO (atributos e índices de gl4es en el VAO 0 quedan intactos), su programa y `GL_ARRAY_BUFFER`. Antes de que gl4es reciba cualquier llamada que pueda tocarlos, `native_gl_sync()` restaura VAO 0, el `GL_ARRAY_BUFFER` y el programa que gl4es cree activos. Lo hace `NGL_SYNC()` en cada thunk generado (excepto los wrappers de dibujo/lock y 63 llamadas de estado puras que gl4es procesa sin tocar programa/VAO/búfer) y `native_gl_frame()` antes del swap y del relleno de bandas 2D, que llama a gl4es directamente.
- Con la ruta compilada pero sin activar, los wrappers no se instalan. Con el build normal (`--native-gl` ausente), `gl_thunks.c` y `window.c` compilan a objetos **idénticos byte a byte** a los de antes (comprobado con el NDK aarch64 `-O2`).

## Verificación hecha (offline)

| Prueba | Resultado |
| --- | --- |
| Espejo de texto frente al generador de gl4es (`tests/native_gl_mirror_check.c`): 6.000 estados aleatorios (texenv/formatos/combine/escalas/matriz/alfa/niebla/iluminación con 0–8 luces, direccionales/posicionales, focos, observador local, brillo, normalize), se compila el `fpe_shader.c` real de gl4es en el PC y se comparan los `main()` normalizados | 5.897 estados comparados, **0 diferencias** (103 fuera del subconjunto, rechazados con motivo) |
| Píxeles en el PC con ANGLE (ES 3.0 sobre D3D11) y gl4es compilado para Windows con el puente (`tests/native_gl_angle_check.c`): misma secuencia de llamadas tipo iterador de etapas (lock + 3 pasadas con depth EQUAL, lightmap DST_COLOR, multitextura aditiva, alfa GE 0.5 + niebla lineal, EXP2 + ADD luminancia + polygon offset, DECAL con textura ALPHA, COMBINE ×2, matriz de textura, GL_QUADS / `glBegin` / iluminación que van a gl4es intercalados, 2D ortho con fan), cada caso en su baldosa de 64×64 | v2 (con dos casos de iluminación tipo CoD: ambiente de modelo, material ambient+diffuse/especular/emisión, luz direccional; luz posicional con atenuación + foco de 40° + observador local + brillo 12; `GL_QUADS` y `GL_POLYGON` 2D): **0 píxeles distintos de 65.536**, 15 de 16 draws en nativo (solo `glBegin` va a gl4es); también 0 con `verify` |
| Anillo con GPU simulada (latencias 0–4 frames, bloqueante o no, 20.000 pasos) | 0 solapes con frames en vuelo |
| Mapeo estado→shader (`native_gl_shader_smoke.c`) | todos los motivos de rechazo, uniforms necesarios, detalles de precisión/fórmulas |
| Parche del puente | aplica al `texture_params.c` fijado (LF y CRLF), solo añade líneas, ida y vuelta exacta, struct idéntico al de `native_gl_bridge.h` |
| NDK 30 aarch64 `-O2`: `native_gl.c`, `native_gl_shader.c`, `gl_thunks.c`, `window.c` (con y sin `CODRECOMP_NATIVE_GL`) y `texture_params.c` parcheado | compila sin errores; exporta `gl4es_cr_native_prepare` |

Tests: `python -m pytest tests/test_native_gl.py` (la prueba ANGLE solo con `NATIVE_GL_ANGLE_DIR` y `NATIVE_GL_GL4ES_LIB`).

Diferencias visibles que no se pueden descartar offline: ninguna conocida. ANGLE no es Mali: la precisión `mediump` real (fp16) y el orden de operaciones del compilador de shaders de Mali solo se ven en el teléfono. Como el GLSL es el mismo que el de gl4es (mismas expresiones y calificadores), lo esperable es imagen igual; la pasada con depth EQUAL depende de que `gl_Position` salga igual con el mismo MVP (se usa la matriz de gl4es tal cual) y la misma expresión.

## Medidas offline (CPU)

ANGLE en el PC, con las llamadas pesadas del driver (draws y subidas) anuladas para medir solo las capas («driver nulo»), escena de 13 draws (malla de 625 vértices, 22 KB por draw):

| | µs por escena |
| --- | ---: |
| gl4es | 13–20 |
| ruta nativa (subdata) | 36–58 |

Desglose por draw nativo en el PC: `prepare` 0,39 µs, clave 0,05, **copia de vértices 2,6** (22 KB), bind/uniforms/atributos 0,49, draw (anulado) 0,19. v2: reutiliza el último programa si la clave se repite, no vuelve a llamar a `glVertexAttribPointer` si el puntero no cambió (las posiciones cacheadas se repiten entre etapas), copias con stride de tamaño fijo (4/8/12/16 bytes) que el compilador convierte en cargas/almacenamientos; desglose v2 (escena con iluminación): prepare 0,41, clave 0,07, copia 1,6, bind 0,49 µs por draw.

**Lectura honesta:** la capa nativa no es más barata que la de gl4es si no se cuenta el driver; lo que hace es **pasar la copia de los arrays de cliente del driver a nosotros** (una sola vez para las posiciones de cada lock) y darle al driver draws con VBO+VAO y pocos cambios de programa/uniform. El ahorro esperado está en el driver Mali (6,9 % + `memmove` 6,3 % + ioctl) y en `realize_glenv` de gl4es, y **solo se puede medir en el teléfono**. Con `subdata` habría doble copia en Mali; el modo `persistent` (por defecto si hay `GL_EXT_buffer_storage`) evita la segunda. En ANGLE `map` es patológico (copia de 16 MB por mapeo: 26 ms/escena); en Mali hay que comprobarlo.

## Lo que falta

1. **Medir la v2 en el TECNO** (criba rápida) con las estadísticas de cobertura y, en una pasada aparte, `timing` para ver el coste por draw de cada ruta.
2. Caché de binarios de programa (`glProgramBinary`) para evitar compilar a mitad de partida (gl4es tiene su PSA).
3. Fase 2: estado sombreado en los thunks para no pasar las llamadas de estado por gl4es cuando el draw siguiente va a ser nativo (requiere replicar el seguimiento de texturas/matrices o leerlo bajo demanda del puente).
4. `GL_QUADS`/`GL_POLYGON` de `glDrawArrays` (decals) convirtiéndolos a triángulos como gl4es.
5. Probar el modo `map` y el tamaño del anillo en Mali; partida larga (guardar/cargar, mapas con niebla EXP, modelos iluminados) antes de pensar en activarlo por defecto.

## Compilar, activar y medir (sesión principal, teléfono)

1. APK B: `python tools/recomp/build_android.py --native-gl` (resto de opciones igual que la A). Aplica el parche del puente en `build-android-deps/gl4es`; cualquier build posterior **sin** `--native-gl` lo revierte solo.
2. Activar en el teléfono (sin activar, la APK B se comporta como la A):
   `adb shell run-as org.callofrecomp sh -c 'echo 1 > files/profile/native_gl'`
   (o `CODRECOMP_NATIVE_GL=1` en el entorno). Opciones en el mismo archivo, separadas por espacios: `verify` (errores GL en cada draw y control de la caché de posiciones), `map` o `subdata` (forzar modo de subida), `nocache`, `nostats`. Desactivar: borrar el archivo o escribir `0`.
3. Comprobar en logcat la línea `native_gl: path=…` al crear el contexto y, cada 5 s, `native_gl: stats: native=… gl4es=… programs=… pos_hits=… ring_waits=… ring_fails=… fallback: <motivo>=<n>…`. Con la palabra `timing` en `profile/native_gl` sale además `native_gl: timing: native X us/draw, gl4es Y us/draw`: tiempo de CPU del hilo dentro de cada draw por cada ruta (el de gl4es incluye el intento nativo fallido). Sirve para comparar el coste por draw en el propio teléfono; la medida añade una llamada al reloj por draw, no usarla en la criba de FPS.
4. Criba: `android_abab.py prepare --quick` con A = build normal y B = `--native-gl` con `profile/native_gl` presente (o la misma APK B con y sin el archivo, para aislar el efecto del parche), escena `--scene-profile .local/fixtures/tecno-stalingrad/` o `tecno-heavy`, misma calidad; capturas de las dos fases y SHA de las partidas antes/después.
5. Si la imagen difiere: repetir con `verify` y mirar `verify_mismatch` y los errores; si la ruta se apaga sola, la línea `OFF at runtime (…)` dice por qué.

## v2 en el TECNO y variantes para la siguiente criba (v3)

TECNO, Stalingrado con giro, A/B/A/B (A/C build normal, B/D `--native-gl` + `profile/native_gl=1`): 17,58 / 18,51 / 17,53 / 18,40 ms. Cobertura 38.541 draws nativos frente a 254 en gl4es cada 5 s (solo `tex_target`), `verify_mismatch=0`. **La ruta nativa es ≈ 5 % más lenta (+0,9 ms/frame)**; `timing` daba ≈ 36 µs por draw nativo, casi todo dentro del driver Mali (el código propio son ≈ 2,6 µs en el PC).

Con la misma APK `--native-gl` se prueban variantes cambiando solo `files/profile/native_gl` (palabras separadas por espacios):

| Contenido de `profile/native_gl` | Qué cambia |
| --- | --- |
| `1 timing` | v2 tal cual + desglose por draw (prepare, programa, copia, uniforms, atributos, draw), llamadas GLES por draw, syncs, fence y esperas por frame |
| `1 range timing` | `glDrawRangeElements(0, n-1)`: el driver no tiene que recorrer los índices en la memoria del anillo |
| `1 ibodata timing` | índices en un element buffer aparte, reespecificado con `glBufferData` en cada draw (copia de CPU que el driver gestiona) |
| `1 ibodata range timing` | las dos anteriores |
| `1 flush range timing` | anillo persistente no coherente (escritura en memoria cacheada) + `glFlushMappedBufferRange` por draw |
| `1 map range timing` | `glMapBufferRange` sin sincronizar por draw |
| `1 subdata range timing` | `glBufferSubData` por draw |
| `1 nouniformcache timing` | sube todos los uniforms en cada draw (para medir cuánto ahorra la caché) |

Sin `timing` para medir FPS. La eliminación de uniforms redundantes ya está activa por defecto (caché por programa); el VAO y el `GL_ARRAY_BUFFER` solo se vuelven a enlazar tras un `native_gl_sync` (la línea `timing calls/draw` da `bind_vao`/`bind_buffer` por draw y `syncs` por frame para comprobarlo). UBO no implementado: obliga a pasar los shaders a GLSL 3.00 (deja de ser el texto de gl4es) y solo compensa si `uniform` por draw sale alto en el desglose.

## v3 en el TECNO y cambios de la v4

Desglose v3 (µs por draw nativo, con la sobrecarga de `timing`): v2 46,1 (draw 21,2, copia 9,0, uniforms 5,0, prepare 4,2, programa 2,0, atributos 1,8); `range` 37,1 (draw 12,6). `ibodata` y `map` peores, `subdata` inutilizable en Mali (2,9 ms/draw), `flush` ≈ `range`. Llamadas por draw con `range`: 17,5 uniforms, 3 punteros, 1,8 `glUseProgram`, 1,7 VAO + 1,7 búfer; 131 syncs por frame.

v4 (`ac05989`), por defecto en la ruta nativa:
- `glDrawRangeElements` siempre (`norange` lo quita).
- `glLockArraysEXT`/`glUnlockArraysEXT` ya no devuelven los bindings a gl4es (su lock solo toca sus campos de vao): eran los ~131 syncs/frame y los rebinds de VAO/búfer/programa que venían después (`locksync` lo restaura; también si `LIBGL_USEVBO` > 1).
- Uniforms de luces/material/productos empaquetados en un único `uniform highp vec4 _ngl_L[1+6·luces]`: mismos valores, misma precisión y mismas expresiones que el GLSL de gl4es (solo cambian los nombres de los miembros); una llamada `glUniform4fv` en vez de ~17 (`nopack` vuelve a los structs de gl4es). UBO descartado: exigiría GLSL 3.00 y no ahorra más que el array.
- La caché de posiciones guarda el rango de índices del primer draw del lock en vez de copiar el lock entero (la mayoría de locks tienen un solo draw). Colores y texcoords no se pueden cachear por lock: CoD los recalcula en el mismo array para cada etapa.

Palabras para la criba: `1` (v4), `1 timing` (desglose), `1 nopack`, `1 norange`, `1 locksync`.
