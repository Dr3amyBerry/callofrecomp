# Multihilo: hilo de OpenGL (`LIBGL_CR_THREAD`)

Estado (2026-12-26): **encendido por defecto en Android desde la 0.3.0; gana en el TECNO en las cinco misiones medidas** (tabla en «Medidas en el TECNO»); falta sesión larga, tacto y pantalla apagada. Sirve a los dos juegos (CoD 1.5 y United Offensive 1.51) sin direcciones propias de ninguno.

El hilo del juego graba sus llamadas a OpenGL y copia los datos que usan. Otro hilo, dueño del contexto, las ejecuta en el mismo orden. **Ningún código del juego corre en paralelo**, así que no hay registros, pila ni memoria del juego compartidos entre dos hilos en marcha.

## Encenderlo

| Dónde | Cómo |
| --- | --- |
| Teléfono | encendido por defecto desde la 0.3.0; se apaga con la línea `LIBGL_CR_THREAD=0` en `profile/gl_env`, o `android_mapbench.py APK@LIBGL_CR_THREAD=1` |
| PC | variable de entorno `LIBGL_CR_THREAD=1` |

| Valor | Efecto |
| --- | --- |
| sin definir o `0` | apagado: las mismas llamadas directas de siempre |
| `1` | hilo de OpenGL |
| `2` | diagnóstico: graba, pero ejecuta en el hilo del juego (aísla fallos de grabación de fallos de concurrencia) |
| `3` | diagnóstico, muy lento: como `1` y compara la copia de la caché de modelos estáticos en cada dibujo que la usa; imprime `static cache copy checked=N bad=N`; hace lo mismo con la geometría del mapa (`map geometry copy checked=N bad=N`) |

El registro dice `gl thread: on` al arrancar. Con `profile/frame_stats` sale además una línea `gl thread: cpu= wait= calls/f= draws/f= waits/f= copied_KB/f= queue_KB=`.

## Qué se midió antes de elegir

Reparto del hilo del juego en los perfiles del TECNO ya guardados:

| Candidato | Plaza Roja, combate | UO Noville | Stalingrado | Decisión |
| --- | ---: | ---: | ---: | --- |
| **Hilo de OpenGL**: driver Mali, gl4es, sus copias y el swap | ≈ 25 % | ≈ 29 % | ≈ 24 % | **hecho** |
| Back end completo, como el SMP de Quake III: lo anterior y el teselado | ≈ 43 % | ≈ 45 % | ≈ 50 % | no hecho; ver abajo |
| Animación y esqueletos | ≲ 8 % | ≲ 8 % | ≲ 8 % | descartado: poco techo y exige estado del juego por hilo |
| Mezcla de audio | ≈ 0 % | ≈ 0 % | ≈ 0 % | descartado: ya corre en su propio hilo |

Son **techos**: lo que se quitaría si grabar fuera gratis. Grabar cuesta copiar de 0,3 a 4,4 MB y de 850 a 5.100 llamadas por frame, según la escena.

### Por qué no el back end completo

- Ninguno de los dos EXE trae el SMP de Quake III: no hay `r_smp`, ni `r_showSmp`, ni creación de hilos, y solo se usa un búfer de datos de frame. Conservan la lista de comandos (CoD 1: `0x4d4150` la entrega y `0x4cea70` la ejecuta; UO: `0x4d9c80`), pero no la separación entre hilos.
- Habría que ejecutar código traducido en dos hilos a la vez: registros, x87, pila y despachador por hilo, más duplicar los globales que comparten front end y back end. Un global olvidado sería una carrera silenciosa.
- Solo merece la pena si el hilo de OpenGL se queda corto en el teléfono.

## Diseño

Código: `tools/recomp/runtime/gl_mt.c`, con ganchos pequeños en `guest.c`, `window.c` y `smc_vbo.c`.

Cada thunk `t_glXxx(esp)` lee sus argumentos de la memoria del juego. Grabar una llamada es copiar ese marco de pila a una zona que el juego no usa (`0x72000000`, anillo de 16 MB); ejecutarla es llamar al mismo thunk con la dirección de la copia.

| Tipo de llamada | Qué se hace |
| --- | --- |
| Solo valores (`glBindTexture`, `glFinish`…) | se copian los argumentos |
| Puntero a unos bytes (`glLoadMatrixf`, `glTexEnvfv`…) | se copian también esos bytes |
| `gl*Pointer`, unidad de cliente | el hilo del juego recuerda el estado; se envía con el dibujo |
| `glDraw*` | se copian índices y vértices (el rango declarado más el usado) |
| `glLockArraysEXT` y `glUnlockArraysEXT` | se omiten: solo son una pista de rendimiento |
| **Todo lo demás** (consultas, subida de texturas, lectura de píxeles) | el juego **espera** a que el otro hilo la haga |

Una función que no esté en la tabla espera: es siempre correcto, solo más lento.

**Puntos de sincronía**

- Presentar un frame: puede quedar como mucho uno en cola. La entrada puede verse hasta un frame más tarde.
- Caché de modelos estáticos: los dibujos leen una copia privada que se actualiza en el orden de la cola. El espejo VBO de gl4es sigue esa copia.
- Geometría del mapa: se escribe al cargar y no cambia hasta el mapa siguiente. Cada bloque de 4 KiB se copia la primera vez que un dibujo lo usa a una ventana fija tras el espejo (96 MB reservados, memoria solo para lo usado); los dibujos siguientes solo apuntan ahí. `codsp_smc_init`, que el juego llama al empezar a cargar un mapa, vacía la cola y olvida los bloques. `LIBGL_CR_MAP=0` en `gl_env` vuelve a copiar en cada dibujo. En `ponyri-1` lo copiado baja de 3,1–3,4 MB a 0,9 MB por fotograma.
- Segundo plano en Android: SDL guarda y restaura el contexto en el hilo del juego. Al salir, el contexto vuelve a ese hilo; en el primer frame tras regresar, pasa otra vez al hilo de OpenGL.
- Si el segundo hilo no puede tomar el contexto, el juego sigue en un solo hilo.

## Medidas en el TECNO

2026-12-26, A/B/A/B con el mismo APK (solo cambia `gl_env`), modo dios, cámara girando, 30 s por pasada. Dos pasadas de cada estado.

| Misión | FPS, apagado | FPS, encendido | p10, apagado | p10, encendido | CPU del hilo del juego | CPU del hilo GL |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| UO `kharkov1` | 47,0 / 47,5 | 56,5 / 56,4 | 38,9 / 42,9 | 46,6 / 49,5 | 20,0 → 16,8 ms | 6,5 ms |
| UO `sicily1` | 46,9 / 45,9 | 51,7 / 51,5 | 32,5 / 30,5 | 32,5 / 35,9 | 19,9 → 17,5 ms | 12,6 ms |
| UO `noville` | 54,2 / 54,3 | 58,2 / 58,6 | 43,8 / 44,6 | 55,6 / 55,6 | 17,1 → 15,1 ms | 8,2 ms |
| CoD 1 Stalingrado | 60,0 / 59,8 | 60,0 / 60,0 | 59,4 / 59,0 | 59,3 / 59,8 | 15,8 → 14,7 ms | 7,9 ms |
| CoD 1 Plaza Roja (inicio) | 60,0 / 59,8 | 60,0 / 60,0 | 57,1 / 57,1 | 57,9 / 58,0 | 14,9 → 13,7 ms | 7,3 ms |

El juego espera al hilo de OpenGL menos de 0,7 ms por frame: el límite sigue en el hilo del juego.

Salir con el botón de inicio y volver funciona en partida y durante la carga: el registro da «context back on the game thread» y luego «on again».

## Medidas en PC

Ryzen 5 5600GT, frames 700–1300 de partidas deterministas. **No son FPS de teléfono.** `Juego` y `GL` son CPU por frame de cada hilo.

Con gl4es, la capa del APK, sobre ANGLE/Direct3D 11. Rangos de tres pasadas alternas (dos en la Plaza Roja):

| Escena | Frame, apagado | Frame, encendido | Cambio | Juego, apagado → encendido | GL |
| --- | ---: | ---: | ---: | ---: | ---: |
| CoD 1 Stalingrado | 4,52–4,59 ms | 3,97–3,99 ms | ≈ −13 % | 4,3 → 3,8 ms | 1,3–1,5 ms |
| CoD 1 Plaza Roja (inicio) | 2,53–2,54 ms | 2,34–2,38 ms | ≈ −7 % | 2,5 → 1,7 ms | 0,9–1,0 ms |
| UO Noville | 12,3–12,8 ms | 9,7–10,0 ms | ≈ −21 % | 11 → 8,9 ms | 3,1–3,5 ms |
| UO Kursk | 7,7–7,8 ms | 6,3 ms | ≈ −18 % | 7,0 → 6,2 ms | 1,3–1,5 ms |

Con el driver de OpenGL de AMD, sin gl4es, **no hay ganancia**: Stalingrado 3,83–3,92 → 3,89–3,97 ms y Noville 9,39–9,41 → 9,53–9,57 ms. Ese driver cuesta casi lo mismo que grabar. La ganancia depende de lo caros que sean gl4es y el driver, y en el TECNO suman ≈ 25–29 % del hilo del juego.

Con partidas en marcha no quedan esperas por llamadas; las hay al cargar (texturas y `glGetError`) y al guardar (lectura de píxeles).

## Verificación

Todo en PC, comparando huellas de imagen y de audio cada 50 frames, apagado frente a encendido.

| Prueba | Resultado |
| --- | --- |
| 8 misiones de CoD 1 y 13 de UO, driver AMD, 1.500 frames | 21 de 21 idénticas |
| Las mismas, otra semilla, con pausas al azar en los dos hilos, 900 frames | 21 de 21 idénticas |
| Las mismas, tercera semilla, gl4es sobre ANGLE, 900 frames | 21 de 21 idénticas |
| Apagado frente al motor anterior a este cambio | 21 de 21 idénticas |
| `vid_restart`, `snd_restart` y `map_restart` con el mundo dibujado, dos misiones por juego | idénticas |
| UO: intro con vídeos y cadena de 5 misiones hasta los créditos; menús de los dos juegos | idénticas |
| Segundo plano y vuelta (eventos simulados), salida normal y `quit` | idénticas; salida limpia |
| Copia de la caché estática (valor `3`, y `LIBGL_CR_CACHE=2`) | 0 fallos en más de 45.000 comprobaciones |
| Una partida por juego en tiempo real | sin errores |

`tests/test_gl_mt.py` ejecuta programas al azar sobre un OpenGL de mentira que lee todos los datos, con cambios de hilo y pausas, y recorre todos los entrelazados del protocolo de dormir y despertar. Encontró dos fallos de concurrencia que las partidas no habían mostrado, ya corregidos:

- el hilo de OpenGL podía despertar al juego antes de tiempo;
- al volver de segundo plano podía repetir llamadas ya ejecutadas.

**Sin verificar**

- Nada se ha probado en Android: ni el driver Mali, ni EGL, ni el segundo plano real.
- ThreadSanitizer: no existe para esta toolchain de Windows. En Linux basta `GL_MT_CFLAGS=-fsanitize=thread` con ese test.
- Los vídeos ROQ de CoD 1: en el arnés de PC no llegan a dibujarse, tampoco con el hilo apagado.

## Límites

- No es compatible con `--native-gl`: esa ruta lee los arrays del juego por su cuenta. En esas builds queda apagado.
- `--gl-profile` y `--gl-time-profile` miden dentro de los thunks, así que con el hilo encendido miden el hilo de OpenGL.
- La CPU **total** no baja: se reparte. En un teléfono con dos núcleos grandes, el calor y el consumo pueden comerse parte de la ganancia en sesiones largas.
- Si la GPU es el límite, el hilo del juego acabará esperando en el swap y no habrá ganancia.

## Qué falta probar en el TECNO

Hace falta una APK compilada con este código. La misma APK sirve para A y B: solo cambia `profile/gl_env`.

1. **Arranque.** Con `LIBGL_CR_THREAD=1`, el registro debe decir `gl thread: on`. Si dice `off, no context there`, el driver no deja mover el contexto.
2. **A/B/A/B**, apagado frente a encendido: Plaza Roja en combate (`redsquare-1`), Stalingrado con giro y UO Noville. Apuntar FPS, p10, CPU del hilo del juego y la línea `gl thread:`.
   - `wait` alto con `cpu` bajo: el límite es la GPU o el swap.
   - `cpu` del hilo de OpenGL por encima de 16,7 ms: el límite se ha mudado a ese hilo.
3. **Imagen.** Misma escena con y sin hilo: menús, brújula, humo, vídeos y bandas laterales.
4. **Segundo plano.** Botón de inicio y volver, apagar y encender la pantalla, y recibir una llamada; varias veces, también durante una carga y un vídeo.
5. **Sesión larga.** De 20 a 30 minutos por juego, mirando temperatura y FPS al final.
6. **Tacto.** Girar la cámara y comprobar si se nota el posible frame extra de retraso.
7. **Una pasada con el valor `3`** en una misión por juego: `bad` debe ser 0.

Se activó por defecto en la 0.3.0 por decisión del usuario; sigue sin probarse apagar y encender la pantalla.
