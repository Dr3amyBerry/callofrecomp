# Registro de optimizaciones

Estado actual de cada flag (2026-12-20). Una fila por flag; nada de narrativa.

Los informes fechados se borraron el 2026-12-20 y siguen en git: `git log --diff-filter=D --name-only -- docs/performance`.

**Estados:** `integrado` · `opt-in` (OFF por defecto) · `inconcluso` · `sin ganancia` · `regresivo` · `bloqueado`.

**Referencia TECNO:** APK 0.2.4 ≈ 22 FPS, ≈ 44 ms CPU/frame. Mejor medido (2026-12-20): pila x87 virtual + vcache + poda de entradas ≈ 47 FPS, ≈ 20,4 ms.

**APK 0.2.5 (ARM64):** solo CoDSP con `--x87-virtual-stack --x87-value-cache --fast-direct-calls --fast-entry-chunks=186,152,187,88,19,151,18,83,29,20,86,84,154,87,142,141,122,150,178,143,28,153,22,173,174,140,89,37,92,184,55,66`. Escena pesada 40,65 FPS, 23,7 ms. Dirección actual: [ROADMAP](ROADMAP.md).

## En producción

| Flag | Estado | Medida |
| --- | --- | --- |
| `--wsa-release` (x86_64: `--wsa-cumulative` + `--local-guest-state` + región x87 nativa + tope 120 FPS) | integrado en la APK WSA 0.2.4 | WSA 65,75 → 68,15 FPS (+3,65 %) |

## ARM64 candidatos

| Flag | Estado | Medida / límite |
| --- | --- | --- |
| **`pcode2c --fast-entry-chunks` (31 chunks calientes) sobre vstack+vcache** (paso 1 del ROADMAP) | **opt-in, A/B/A/B válido; candidato a integrar** | **TECNO 2026-12-20 (builds con el arreglo de guardado):** A1/A2 vcache 42,2 / 42,5 FPS (22,8 / 22,7 ms) frente a B1/B2 vcache+poda 47,0 / 47,0 FPS (20,4 / 20,4 ms): **+11 % FPS, −10,5 % CPU/frame**. 4 fases estables, imagen idéntica (diferencia media 0,01/255), sin errores, partida intacta. Offline (chunk 186, ARM64 `-O1`): lecturas −53 %, escrituras −40 %. Diferencial compilado idéntico, también combinado con la pila virtual y la vcache. APK +2 MB |
| **`pcode2c --x87-virtual-stack --x87-value-cache`** | **opt-in, A/B/A/B válido; candidato a integrar** | **TECNO 2026-12-20, builds de hoy desde `main`:** A1/A2 21,45 / 21,40 FPS (45,1 ms) frente a B1/B2 42,65 / 41,75 FPS (22,7 / 23,1 ms): **+97 % FPS, −49 % CPU/frame**. Las 4 fases estables; imagen idéntica píxel a píxel (diferencia media 0,01/255); partida intacta; sin errores en el log. Equivalencia: diferencial compilado de `test_x87_virtual_stack`; vcache exacta por `f2d(d2f(x,10),10) == x87_q(x)` (28,2 M casos). Falta jugar más allá de la escena fija (movimiento, combate, guardar/cargar) antes de ponerlo por defecto. La APK «C» del 2026-10-24 (32,1 FPS) se compiló con una versión previa no publicada y no cuenta |
| `pcode2c --fast-entry-chunks=all` (221 chunks) frente a 31 calientes | sin ganancia | Escena pesada TECNO 2026-12-20: 37,15 frente a 37,35 FPS (25,9–26,2 ms), dentro del ruido; APK +7 MB. Quedarse con la lista caliente |
| `pcode2c --fast-entry-locals` (todos los registros guest en array local, paso 2) | **regresivo leve** | Offline (chunk 186): escrituras −70 %, lecturas −41 %. **TECNO, escena pesada, A/B/A/B válido: 37,05 → 36,1 FPS (−2,6 %)**. Hipótesis: cada entrada y salida del chunk (frecuentes, porque CALL/RET pasan por el dispatcher) copia ~200 bytes, incluidas las ranuras x87. Con `--fast-entry-locals-max 0x300` (solo GPR y flags), criba rápida en la escena pesada: 37,35 → 37,95 FPS (+1,6 %, ruido). No compensa mientras CALL/RET pasen por el dispatcher |
| **`pcode2c --fast-direct-calls`** (paso 3: CALL a otro chunk como llamada C directa + `goto` al retorno) | **opt-in, criba positiva** | Solo CoDSP y desde chunks rápidos (1.065 llamadas); profundidad máxima 200 (`recomp_depth`). La primera APK abortó al arrancar: el RET del callee deja `recomp_miss` puesto; corregido en `718442f` con un diferencial estructurado que falla con el código antiguo. **Criba rápida, escena pesada: 37,15 → 38,7 FPS (+4,2 %), 26,0 → 25,0 ms**, sin errores. Falta A/B/A/B |
| vstack + vcache + poda en `gamex86` (con llamadas directas) y `cgamex86` | inconcluso | Criba rápida en la escena pesada, 2026-12-21: A1 40,7 FPS; B1 falló el control de escena (13,5 % frente al 12 % permitido) porque se tocó el teléfono durante la fase. Repetir |
| **Escena Stalingrado** (`android_mapbench.py`: `devmap stalingrad`, 30 s del cruce en barca, unos 3 min por APK) | banco de criba | Base 0.2.5: 17,7 FPS, 54,6 ms (repetición 56,25 ms; ruido ~3 %) |
| **B:** `--fast-entry-chunks=all` + vstack/vcache en los 4 módulos + `--fast-direct-calls` en CoDSP y `gamex86` | **criba positiva** | Stalingrado: 54,6 → 42,5 / 43,8 ms (**−22 %**), 17,7 → 22,7 / 21,65 FPS; imagen y escena iguales, sin errores |
| **C:** B + `--recomp-opt 2` (código generado a `-O2 -ffp-contract=off`) | **criba positiva** | Stalingrado: 39,6 ms, 24,3 FPS (**−8 %** frente a B) |
| **E:** C + entradas de tablas de salto (`fff31bc`) | **integrado por defecto** (`regenerate.py` `DEFAULT_PCODE2C_ARGS`, builder `--recomp-opt 2`) | Stalingrado: 38,75 ms, 24,75 FPS (−2 % frente a C). **TECNO 2026-12-21, entrenamiento pesado, 0.2.5 frente a E:** A1/A2 40,4 / 40,2 FPS (24,0 ms) frente a B1/B2 44,1 / 45,1 FPS (21,8 / 21,3 ms): **+10,5 % FPS, −10 % CPU/frame**. Imagen equivalente en las 4 fases (0,5–0,9 %), partida intacta. B2 falló la puerta de estabilidad por `p10_gap` 12,9 %: se bajó el volumen del teléfono durante la fase (panel de Android); mediana más alta. Aceptado. WSA x86_64 no revalidado con estos defaults |
| `--function-units` (prototipo con `Lr` local) sobre E (= D) | opt-in, criba positiva | Stalingrado, misma sesión: E 38,75 ms → D 37,84 ms (−2,4 %); D repetido: 37,9 ms. Soldados correctos. Sin diferencial propio: no va por defecto. Lo sustituirá el backend tipado (`fnlevel.py`) |
| **`fnlevel.py patch`** (unidad de función tipada: GPR, flags, carriles SSE y temporales en locales `uint32_t`/`uint64_t`; flags muertos a nivel de función; `--abi-flags` opt-in: CF/PF/ZF/SF/OF muertos en CALL/RET) | **opt-in, verificado offline; falta criba en el TECNO** | ARM64 `-O2`, instrucciones frente a `--function-units` con registros en memoria `restrict` (5070e0: 10.169): 5070e0 **6.746 (×1,51)**, con `--abi-flags` **5.038 (×2,02)**; 4fcae0 3.147 → 1.908 / 1.854; 5065e0 556 → 538 / 489; 5061b0 190 → 169. El bucle SSE caliente de 5070e0 ya estaba vectorizado en el chunk rápido (29 instr./iteración en los tres): la ganancia está en llamadas, entradas, temporales y conversiones binary80. Diferencial compilado (`fnlevel_diff.py`, callees como stubs): 4 funciones × 400 ensayos, `-O0` y `-O2 -ffp-model=strict` bit a bit, 0 diferencias con y sin `--abi-flags` (5070e0: 2.684 comparaciones, 34/94 sitios de retorno). Lo que queda: permutaciones y conversiones de la pila x87 en los límites de tirada (modelo de 8 ranuras sin TOP) |
| **`pcode2c --x87-double-slots`** + `-DCODRECOMP_X87_DOUBLE_SLOTS` en todo el build (ST0..ST7 y temporales x87 de 10 bytes como binary64; binary80 solo en FLD/FSTP m80 y FSAVE/FRSTOR) | **opt-in, verificado offline; falta criba en el TECNO** | Todo o nada: los 4 módulos con el flag y el runtime con la define (si no, no enlaza o `module_load` aborta); incompatible con `--hot-x87-transform`, FCOM/NaN-bits y la región x87 nativa (`#error`) y con unidades `fnlevel` (siguen en binary80). ARM64 `-O2` estático, producción (E) frente a E + flag: partes CoDSP p9 484.529 → 337.271 instr. (−30 %), p10 655.805 → 352.815 (−46 %); chunk 187 (5070e0, bucle 507c80) rápido 13.237 → 8.279 (−37 %); chunk 180 (4fcae0) 10.764 → 7.404 (−31 %); chunk 186 (5061b0, 5065e0) rápido 6.031 → 6.002. Diferencial compilado (`tests/test_x87_double_slots.py`): 32 programas x87 sintéticos × 600 ensayos y 5 funciones reales de CoDSP (5070e0, 5061b0, 5065e0, 4fcae0, 507c80) a `-O0` y `-O2 -ffp-model=strict`, 0 diferencias. Diferencias documentadas: FLD m80 de más de 53 bits seguido de FSTP m80 sin aritmética, y sNaN de FLD m64 guardado en crudo. En CoD solo hay tbyte en la CRT (CoDSP: 5 cargas, 13 constantes, 3 almacenamientos, 1 FSAVE, 1 FRSTOR); hay constantes m80 de más de 53 bits (π, π·2⁶³, una de prueba de precisión); solo divergen si llegan sin aritmética a un FSTP m80/FSAVE, y los FSTP m80 de CoD son derrames de la CRT que se recargan con FLD m80 antes de operar |
| Barrera de memoria alrededor de las llamadas directas (`df219f6`) | **integrado** (corrección) | El callee toca R/MEM, no los punteros `restrict` del llamador: sin barrera era UB en C con `-O2`. `asm` vacío con clobber de memoria; coste 0–1 instrucciones |
| `fnlevel.py patch` sobre las 37 funciones calientes de CoDSP (Stalingrado, ~45 % de la CPU entre las 41 con ≥0,2 %) | **criba positiva** | `fnlevel_diff` 400 ensayos: 37/37 exactas a `-O2 -ffp-model=strict` (35 también a `-O0`; 44a050/401a50 desbordan la pila del arnés a `-O0`), también con `--x87-double-slots`. Excluidas 4: 429800 (op no soportada), 47bd40/47ac70 (miss en el arnés), 50a9b0 (diferencia a `-O2`). `fsin`/`fcos` aceptados como ops puras (`1d7ef4c`) |
| **H:** E + barrera + `--x87-double-slots` (4 módulos) | **criba positiva** | `libmain.so` 356 → 268 MB (−25 % de código). **Stalingrado 2026-12-21, misma sesión: E 25,6 FPS / 37,7 ms → G (fnlevel 37) 27,6 / 34,9 ms (−7,4 %) → H 32,4 / 29,85 ms (−20,9 %)** |
| **`regenerate.py --fnlevel-all`** (todas las funciones verificadas como unidades: CoDSP 3264/3290, gamex86 1419/1432, cgamex86 956/965, uix86 537/541; ≈99 % de las instrucciones; `fnlevel_sweep.py`) | opt-in, APK en compilación | Diferencial bit a bit de cada unidad (100 trials; 400 las calientes), conservador y con ABI flags: 0 diferencias. .text +0,35 MB, .rodata +2,9 MB, compilación −15–20 %. Falta medida física y partida |
| gl4es `LIBGL_BATCH=1` / `=4` (agrupar draws pequeños; desactivado por defecto en Android) | **regresivo** | Stalingrado: +16 % / +14 % CPU por frame. Probado con `profile/gl_env` (hook de experimento) y `android_mapbench.py APK@LIBGL_KEY=V` |
| gl4es `LIBGL_NOERROR=1` | sin ganancia | Stalingrado, alterno 4 pasadas: ≈ −1,5 % CPU, dentro del ruido (dos pasadas iguales difirieron 13 %; la primera tras instalar sale más lenta) |
| `fnlevel` envoltorio de chunk + unidades en `gamex86`/`cgamex86` (`6841d83`, por defecto desde ese commit) | criba neutra | Stalingrado, misma sesión: 0.2.6 27,45 ms → 26,82 ms (−2,3 %, dentro del ruido); p10 26,5 → 31,3 FPS |
| **`regenerate.py --fnlevel-abi-flags`** (flags CF/PF/ZF/SF/OF muertos en CALL/RET dentro de las unidades; excluidas las de la CRT `analysis/fnlevel_abi_exclude.txt`) | **aprobado para defecto** (partida jugada sin errores, 2026-12-21) | Prueba estática `abi_flags_check.py`: 1 excepción real en 38.927 retornos (CRT 0x52f8a5 devuelve en ZF), ninguna unidad la toca. Diferencial 37/37 exactas. **Stalingrado: 27,45 → 24,64 ms (−10,2 %), 35,5 → 39,45 FPS**, imagen correcta, sin errores. **A/B/A/B válido, entrenamiento pesado:** 0.2.6 50,85 / 50,8 FPS (18,19 / 18,08 ms) frente a A+B 51,5 / 51,05 FPS (17,50 / 17,58 ms): −3,3 % CPU, +1 % FPS (aquí el frame ya no lo limita solo la CPU). 4 fases estables, imagen equivalente, partida intacta. Partida jugada por el usuario sin errores visuales |
| **I:** H + `fnlevel` 37 funciones con `--x87-double-slots` | **criba positiva; candidata** | **Stalingrado: 35,9 FPS (p10 30,0), 27,06 ms (−28,3 % frente a E; 0.2.5 era 17,7 FPS / 54,6 ms)**. Imagen correcta, sin errores. **A/B/A/B válido, TECNO 2026-12-21, entrenamiento pesado, E frente a I:** A1/A2 45,55 / 44,8 FPS (21,06 / 21,30 ms) frente a B1/B2 50,9 / 51,1 FPS (18,04 / 17,94 ms): **+13 % FPS, −15 % CPU/frame**. 4 fases estables, imagen equivalente (0,5–0,95 %), partida intacta. Falta partida jugada (guardar/cargar, combate) |
| Chunks con op no soportada (CoDSP 29, `swi` nunca ejecutado) envueltos con `--fast-entry-chunks` (`4648290`) | criba positiva | Perfil nuevo del TECNO (escena pesada): `codsp_chunk_29` era el símbolo nº 1 (5,6 %) porque se quedaba sin separación de espacios, poda ni llamadas directas. **Criba rápida: 38,4 → 40,65 FPS (+5,9 %), 25,1 → 23,7 ms**, sin errores |
| `pcode2c --x87-virtual-stack` sola | opt-in | ≈ +5 % (2026-10-24, A/B incompleto) |
| `--arm64-local-guest-state` | opt-in, inconcluso | 19,57 → 22,12 FPS brutos, con A1 anómalo |
| `--x87-normal-f2d` (p1/p8) | opt-in | +3,31 % FPS histórico; sin fidelidad binary80 completa |
| `--arm64-x87-conv-fast`, `--arm64-bind-local`, `--arm64-code-layout` / `--arm64-symbol-order`, `--audio-mix-span` | opt-in, sin medir | Solo oráculos y pruebas de plumbing |
| `--gl-state-filter`, `pcode2c --module-flag-liveness` | en curso, sin verificar | Tests sintéticos |

## Cerrados: no reactivar sin una hipótesis nueva

**Eliminados del código el 2026-12-20**, porque eran parches de texto fijados al hash de un p-code antiguo y fallaban con el `recomp_out/` regenerado: `--arm64-x87-sign-bits` (−0,68 % FPS), `--x87-normal-f2d-p4` / `-selective` / `-profiled`, `--arm64-x87-fld32-normal`, `--arm64-x87-fld32-visibility`, `--arm64-narrow-left-shift` y `--x87-stack-shift-outline`. Todos sin ganancia demostrada.

| Flag | Estado |
| --- | --- |
| Superregiones, POPCOUNT especializado | sin ganancia |
| `--fast-copy32`, `--visibility-o2` | inconcluso / regresivo según variante (los usa `--wsa-cumulative`) |
| `--x87-nan-bits`, `--x87-fcom-fastpath` | inconcluso / regresivo (los usa `--wsa-cumulative`) |
| `--arm64-narrow-sar`, `--arm64-narrow-right-shift` | sin ganancia demostrada (ahorros de bytes, no de FPS) |
| `--arm64-dispatch-entry-cache`, `--dispatch-last-cache`, `--arm64-safe-icf`, `--core-hot-o2(-parts)`, `--render-o2` | sin ganancia demostrada |
| `--cfg14-geom-region`, `--hot-x87-transform` | **bloqueado** por corrección (fallos R/PC y errores binary80→double frente al x86 original) |
| ANGLE, Vulkan propio, gl4es VBO modos 2/3 | sin ganancia; código eliminado del repo |

## Diagnóstico (no optimizan)

`--cpu-profile`, `--gl-profile`, `--gl-time-profile`, `--gl-vk-state-capture`, `--wsa-uncap-bench`.

## Para añadir una fila

Flag, estado, medida A/B/A/B del TECNO (FPS y ms CPU, misma escena, SHA de partidas sin cambios) y límites. Sin captura física comparable no hay número de FPS.
