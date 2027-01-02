# Hacia 60 FPS: dónde investigar

Actualizado: 2026-12-20. Sustituye a todas las colas anteriores (siguen en el historial de git).

**Meta:** ≤ 16,7 ms de CPU por frame en el TECNO CK6n (Helio G85, Mali-G52) sin bajar calidad.
**Punto de partida:** APK 0.2.4 ≈ 22 FPS, ≈ 44 ms de CPU por frame. Hace falta un **2,6×** en el hilo del juego.

## Prioridad máxima: mejorar el traductor (decidido el 2027-01-02)

Va **antes** que cualquier trabajo propio de CoD 1, CoD 2 o Battlefield: lo que se gane aquí lo ganan todos. Sin empezar.

| Frente | Qué cuesta hoy | Por dónde empezar |
| --- | --- | --- |
| Memoria simulada | Cada lectura y escritura suma la base `MEM` y el compilador no sabe qué accesos no se pisan | Mirar el ARM64 generado de las funciones más caras; distinguir la pila del resto de la memoria; no repetir lecturas |
| Registros compartidos | Entre funciones, los registros x86 se guardan y se recuperan de `R` | Pasar en registros ARM solo los que cada función usa de verdad (`unit_summary` ya los calcula) |
| Coma flotante antigua | El orden y el redondeo del x87 impiden atajos | Solo donde la equivalencia esté demostrada; nunca `-ffast-math` global |
| Instrucciones vectoriales | NEON casi no se usa | Reconocer patrones repetidos: matrices por vector, productos escalares, copias de vértices |

- **Primer paso:** medir cuánto pesa cada frente en las mismas funciones de CoD 1, CoD 2 y Battlefield, y empezar por el mayor. No hay cifras todavía.
- **Coste:** cambiar la traducción obliga a repetir el barrido de verificación de cada juego (horas de PC). Probar primero con pocas funciones y barrer una sola vez al final.
- **Funciones a mano:** las generales (copias, matemáticas, cadenas) deben quedar donde las reutilicen todos los juegos; las propias de un juego, aparte.

## 1. Qué dice el perfil

Perfil físico del TECNO del 2026-10-24: simpleperf `task-clock:u`, 30 s, 10.582 muestras, APK 0.2.4.

**El juego está limitado por CPU, no por GPU.** El hilo del juego (`SDLThread`) gasta ≈ 44 ms de CPU en un frame de ≈ 45 ms.

| Dónde se va el tiempo del hilo del juego | % |
| --- | ---: |
| `libmain.so`: código x86 traducido y runtime | **85,8** |
| Driver Mali (`libGLES_mali.so`) | 3,6 |
| libc (casi todo `memmove`) | 2,8 |
| gl4es (`libGL.so`) | 1,5 |

Reparto aproximado dentro de `libmain.so`. Las funciones se identificaron por las cadenas de sus llamadores en el export de Ghidra:

| Subsistema del motor | Funciones x86 | Chunks | % aprox. |
| --- | --- | --- | ---: |
| Renderer: teselado del backend (`RB_StageIteratorGenericARB`) y superficies de entidades (`R_AddEntitySurfaces`) | 0x504F20, 0x506980 | 186, 187 | 18 |
| XModel/XAnim (modelos y huesos) | 0x4753B0–0x47BD40 | 83–88 | 12 |
| Geometría y efectos (`CFxScheduler`) | 0x419580–0x41CD60 | 18–22 | 11 |
| Visibilidad/culling | 0x4D6BC0–0x4D94C0 | 151, 152 | 9 |
| Dispatcher (`guest_run`) | runtime | — | 5 |

No hay una sola función que arreglar: el coste está repartido por todo el motor. Lo que lo encarece es **cómo** se traduce el código, no qué código es.

## 2. La causa: la forma del C generado

Lo confirma el C generado de CoDSP (por ejemplo, el chunk 186) junto con `tools/recomp/pcode2c.py`:

1. **Cada instrucción x86 es un punto de entrada.** El `switch (PC)` de `dyn:` tiene un `case` por instrucción (`pcode2c.py`, emisión de `dyn:`). Como cualquier etiqueta puede ser destino, clang no puede mantener los registros x86 en registros ARM entre instrucciones.
2. **El estado vive en memoria.** Cada instrucción lee y escribe `guest_regs+offset` y temporales `T[]` en memoria, con máscaras `u128`.
3. **Los flags se calculan siempre.** La paridad se hace con `popc` y casi nunca se lee.
4. **No existen llamadas reales.** `CALL` es `PC=destino; return;` y `RET` es `goto dyn`. Todo pasa por el dispatcher y no hay inlining posible.

Los microajustes medidos hasta ahora atacaban síntomas de esta forma: FLD32, shifts, signo, caché de dispatch, O2 parcial. Ninguno pasó del ruido.

## 3. Orden de trabajo

**0. Regenerar `recomp_out/`. Hecho el 2026-12-20.**
Un solo comando: `python tools/recomp/regenerate.py --game-dir <juego> --ghidra <Ghidra>`. Exporta desde el proyecto Ghidra analizado, en solo lectura, y traduce los cuatro módulos.

Verificado de dos formas:
- El C de CoDSP es idéntico byte a byte al de la build base del 2026-10-24, salvo finales de línea y tres parches que, sin sus flags, compilan como el original.
- gamex86, cgamex86 y uix86 exportan exactamente el mismo conjunto de instrucciones.

Una importación limpia pierde 5 instrucciones verificadas en 0x4DC150, así que hay que usar el proyecto guardado.

**1. Poda de entradas.**
El `switch` solo debe llevar entradas reales:
- inicio de cada función (Ghidra y `analysis/recomp_verified_*_entries.json`);
- dirección de retorno tras cada `CALL`;
- destinos que llegan desde otro chunk;
- tablas de saltos.

Un PC desconocido va a la traducción actual completa, que se conserva como carril lento. No es un error. La semántica por instrucción no cambia, así que los oráculos Unicorn actuales siguen sirviendo tal cual. Esto desbloquea todo lo demás.

*Prototipo (2026-12-20): `pcode2c --fast-entry-chunks LISTA|all`, OFF por defecto.*
- Funcionamiento: cada chunk elegido recibe una segunda traducción, con el mismo texto C y un `switch` solo con entradas reales; su `default:` llama al chunk completo.
- Equivalencia: el diferencial compilado (8 programas aleatorios × `-O0`/`-O2` × 1500 entradas) es idéntico.
- Chunk 186 en ARM64 `-O1`: conserva 69 entradas de 1.500 instrucciones; lecturas de memoria **−53 %**, escrituras **−40 %**, instrucciones −11,7 %.
- Falta: A/B/A/B en el TECNO con los chunks calientes.

**2. Registros, flags y pila x87 en variables locales** dentro de cada región entre entradas, con volcado a `guest_regs` en las salidas (CALL, RET, salto indirecto, helpers que leen el estado). Con el paso 1 hecho, clang elimina solo los flags muertos y las cargas repetidas. La pila x87 virtual y la vcache (opt-in) encajan aquí.

**3. Llamadas directas.**
`CALL` a una función conocida se convierte en llamada C. `RET` hace `return` si la dirección coincide con la esperada; si no, pasa al dispatcher. Esto quita el ~5 % de `guest_run` y permite inlining.

**4. Solo después: HLE de funciones concretas** (teselado RB, XAnim) si siguen arriba en el perfil.

**Renderer nativo OpenGL ES 3 (probado y aparcado el 2026-12-24).** Ruta híbrida con gl4es (`--native-gl` + `profile/native_gl`, OFF por defecto): cubre el 99 % de los draws con 0 píxeles distintos en el PC, pero en el TECNO solo empata con gl4es (−0,8 % CPU, dentro del ruido), porque el driver Mali cobra ~14 µs por cada `glDraw*` aunque los vértices vayan en VBO. Lo siguiente que podría ganar en la parte gráfica es **reducir el número de draws** (batching de etapas compatibles), no otra capa de traducción. Contexto original: La CPU bajó a ~17,5 ms/frame y la parte gráfica ya pesa ~20 % del hilo en combate: driver Mali 6,9 %, gl4es 5,3 %, `memmove` 6,3 % y unos 150 dibujados por frame a ~29 µs cada uno, porque el juego manda los vértices desde la memoria del cliente en cada dibujado. Se estiman 2–3 ms recuperables. **Regla fija: gl4es se queda siempre como respaldo.**
- Si el teléfono no tiene OpenGL ES 3, o le falta algo que el camino nativo necesita, el juego usa gl4es como hoy.
- Si el camino nativo falla en ejecución (shader, error de GL, estado no soportado), vuelve a gl4es sin cerrarse ni estropear la imagen.
- Ningún teléfono que funcione hoy puede perder compatibilidad, ni siquiera cuando el camino nativo pase a ser el predeterminado.

## 4. Cómo medir cada paso

- **Offline primero.** Instrucciones AArch64 por instrucción x86 en los chunks 186/187 y 151/152, y tamaño de `.text`. Equivalencia con los oráculos diferenciales (Unicorn) de las funciones afectadas.
- **TECNO.** A/B/A/B con `tools/recomp/diagnostics/android_abab.py`: misma escena (partida de entrenamiento fijada), espera de asentamiento y SHA de partidas. Nunca se declaran FPS sin captura física comparable.
- **Ojo con el «estado lento»:** tras cargar, durante un tiempo variable, la escena va a ≈ 17 FPS / 56 ms. Es carga del juego, no del traductor. El runner espera a que pase.

## 5. Después de los 60 FPS: expansión y luego multihilo (decidido el 2026-12-25)

Orden fijado: **60 FPS en el TECNO → release 0.2.8 → United Offensive (la expansión) → multihilo.** UO usa el mismo motor: el recompilador, el runtime, la app y los controles sirven tal cual; hay que rehacer lo atado a direcciones de CoDSP (HLE, hooks, chunks calientes). El multihilo va después para hacerlo una vez y que sirva a los dos juegos.

**Multihilo**, cuando toque: CoD 1 hace casi todo en un solo hilo y el combate pesado (25–35 ms/frame en el TECNO) no llegará a 60 FPS solo con optimizaciones en serie.
- Primero, estudiar qué partes se pueden separar sin cambiar el comportamiento observable. Candidatas: el backend del renderer (enviar los dibujados desde otro hilo, como el SMP de Quake III), el teselado/animación de modelos y el audio.
- Regla: equivalencia observable, igual que el resto del proyecto; activable y con respaldo al modo de un hilo.

## 6. Mejoras de prioridad baja

- ~~Precompilar los shaders de gl4es en cada teléfono.~~ **Hecho** (0.3.0, ampliado en la 0.3.1): 534 efectos preparados entre el menú y la primera carga, repartidos en cinco procesos. Quedan como tirones el arranque de la misión y el autoguardado (43–60 ms).
- **Editor de los controles táctiles** ([#15](https://github.com/Dr3amyBerry/callofrecomp/issues/15)), para la próxima versión de CoD 1 / UO: cambiar el ancho y el alto de la zona de mirar por separado (tras agrandarla a toda la pantalla ya no recupera su forma) y restablecer un solo control sin perder el resto. Copiar la disposición de un juego al otro ya está hecho.
- **Otros juegos de la saga:** lista por año, con cuáles encajan y en qué orden, en [FUTURE_GAMES.md](FUTURE_GAMES.md). Sin fechas ni compromiso.

## 7. Qué queda fuera

- Los microajustes opt-in existentes se congelan. Los parches de texto fijados al hash del p-code antiguo (signo, FLD32, shift izquierdo, outline x87, f2d-p4) se eliminaron el 2026-12-20 ([registro](OPTIMIZATION_LEDGER.md)).
- WSA x86_64 es secundario.
- `--hot-x87-transform` y CFG14 siguen bloqueados por corrección.
