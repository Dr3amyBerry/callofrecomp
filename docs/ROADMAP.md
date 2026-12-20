# Hacia 60 FPS: dónde investigar

Actualizado: 2026-12-20. Sustituye a todas las colas anteriores (siguen en el historial de git).

**Meta:** ≤ 16,7 ms de CPU por frame en el TECNO CK6n (Helio G85, Mali-G52) sin bajar calidad.
**Punto de partida:** APK 0.2.4 ≈ 22 FPS, ≈ 44 ms de CPU por frame. Hace falta un **2,6×** en el hilo del juego.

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

**0. Regenerar `recomp_out/`. Es la precondición.**
Se borró el 2026-12-19. Hay que unificar el proceso en un solo script (Ghidra `ExportPcode.java` → `pcode2c.py` para los cuatro módulos). Para validar, el C de CoDSP regenerado debe coincidir con los SHA-256 de la build base del 2026-10-24. La APK resultante, firmada con la clave nueva, se instala limpia en el TECNO.

**1. Poda de entradas.**
El `switch` solo debe llevar entradas reales:
- inicio de cada función (Ghidra y `analysis/recomp_verified_*_entries.json`);
- dirección de retorno tras cada `CALL`;
- destinos que llegan desde otro chunk;
- tablas de saltos.

Un PC desconocido va a la traducción actual completa, que se conserva como carril lento. No es un error. La semántica por instrucción no cambia, así que los oráculos Unicorn actuales siguen sirviendo tal cual. Esto desbloquea todo lo demás.

**2. Registros, flags y pila x87 en variables locales** dentro de cada región entre entradas, con volcado a `guest_regs` en las salidas (CALL, RET, salto indirecto, helpers que leen el estado). Con el paso 1 hecho, clang elimina solo los flags muertos y las cargas repetidas. La pila x87 virtual y la vcache (opt-in) encajan aquí.

**3. Llamadas directas.**
`CALL` a una función conocida se convierte en llamada C. `RET` hace `return` si la dirección coincide con la esperada; si no, pasa al dispatcher. Esto quita el ~5 % de `guest_run` y permite inlining.

**4. Solo después: HLE de funciones concretas** (teselado RB, XAnim) si siguen arriba en el perfil. El **renderer GLES3 nativo queda aparcado**: GPU + driver + gl4es suman ≈ 6 % del hilo. Se reevalúa cuando la CPU baje de ~20 ms/frame y haya tiempo GPU medido.

## 4. Cómo medir cada paso

- **Offline primero.** Instrucciones AArch64 por instrucción x86 en los chunks 186/187 y 151/152, y tamaño de `.text`. Equivalencia con los oráculos diferenciales (Unicorn) de las funciones afectadas.
- **TECNO.** A/B/A/B con `tools/recomp/diagnostics/android_abab.py`: misma escena (partida de entrenamiento fijada), espera de asentamiento y SHA de partidas. Nunca se declaran FPS sin captura física comparable.
- **Ojo con el «estado lento»:** tras cargar, durante un tiempo variable, la escena va a ≈ 17 FPS / 56 ms. Es carga del juego, no del traductor. El runner espera a que pase.

## 5. Qué queda fuera

- Los microajustes opt-in existentes se congelan. Muchos son parches de texto fijados al hash del C antiguo y se podarán del builder tras regenerar ([registro](OPTIMIZATION_LEDGER.md)).
- WSA x86_64 es secundario.
- `--hot-x87-transform` y CFG14 siguen bloqueados por corrección.
