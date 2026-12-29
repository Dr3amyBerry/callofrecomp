# Reglas de trabajo (vigentes desde 2026-12-20)

## Objetivo

**Call of Duty 1.5 recompilado y jugable a 60 FPS en teléfonos modestos.**

- Referencia física: TECNO CK6n (MT6768 / Helio G85, ARM64, Mali-G52).
- Punto de partida: APK 0.2.4 ≈ 22 FPS, ≈ 44 ms de CPU por frame.
- Meta: ≤ 16,7 ms de CPU por frame sin bajar calidad.
- WSA x86_64 es secundario.

El perfil dice que el juego está limitado por CPU: el 86 % del hilo del juego es código x86 traducido. El orden de trabajo está en [docs/ROADMAP.md](docs/ROADMAP.md):

1. regenerar `recomp_out/`;
2. podar los puntos de entrada del `switch`;
3. registros, flags y x87 en variables locales;
4. llamadas directas;
5. HLE solo después.

Los microajustes no marcan la agenda.

## Correctitud: equivalencia observable

- La referencia es el **comportamiento observable del juego x86**: lógica, física, IA, guardados, audio e imagen. No se exige que el x87 interno sea bit a bit idéntico.
- Toda transformación debe pasar:
  - los oráculos diferenciales (Unicorn) de las funciones afectadas;
  - los tests;
  - una comprobación en el juego, misma escena y con imagen equivalente.
- Bloquean, no son «mejora pequeña»: corrupción de partidas, crash, divergencia visible de lógica o física, regresión visual.
- `--hot-x87-transform` y CFG14 siguen bloqueados por corrección.

## Forma de trabajar

- **Todo en `main`**, sin subramas ni worktrees. Cada bloque terminado y verificado lleva commit y push.
- Si trabajan varios agentes:
  - cada uno toca archivos distintos;
  - cada uno hace staging solo de lo suyo;
  - nunca `git add -A`, `reset --hard` ni `clean`.
- **Solo lo último.** No se guardan versiones antiguas «para comparar»:
  - git conserva el historial del código y la documentación;
  - en `.local/` se borra lo que una versión nueva sustituye;
  - el registro de optimizaciones lleva una fila por flag con su estado actual.
- **Un solo dueño del teléfono.** Solo un agente usa ADB a la vez.
- **Medición física:**
  - criba con `android_abab.py prepare --quick`: una pareja A/B, unos 6–7 min. Basta para cambios que prometan más de ~5 %;
  - A/B/A/B completo (~35 min) solo antes de activar algo por defecto o para efectos pequeños;
  - escenas fijadas con `--scene-profile`: ligera `.local/fixtures/tecno-training/`, pesada `.local/fixtures/tecno-heavy/` y muy pesada `.local/fixtures/tecno-stalingrad/` (objetivo actual: 60 FPS ahí); misma calidad;
  - el teléfono no se toca durante la medición; el PC sigue trabajando en paralelo;
  - comprobar el SHA de las partidas antes y después;
  - nunca desinstalar ni borrar datos del teléfono sin permiso.
- **Comunicación:** hallazgo, evidencia y siguiente acción. Nunca declarar FPS sin captura física comparable.

## Firma de las APK

- La clave vive **fuera del repo**: `../callofrecomp-backup-key/callofrecomp-debug.keystore`, o `CALLOFRECOMP_KEYSTORE`.
- El builder nunca la regenera: crear una nueva exige `--new-keystore`.
- La clave de la v0.2.0–v0.2.4 se perdió el 2026-12-19, así que la 0.2.5 no actualiza a la 0.2.4.

## Versiones publicadas

- Las notas de **cada** release llevan el enlace de apoyo: [Ko-fi](https://ko-fi.com/yosoydreamy) (donación voluntaria; no desbloquea nada).
- La app tiene un botón «Cómprame un café en Ko-fi» en el lanzador; no quitarlo.
- Al abrirse avisa una vez de que es gratis y solo está en GitHub, y siempre que la firma no sea la nuestra (`Authenticity.java`). Si algún día cambia la clave, hay que actualizar ahí la huella.

## Archivos privados (`.local/`, ignorado por git)

| Carpeta | Contenido | ¿Se puede regenerar? |
| --- | --- | --- |
| `private/` | Juego original, proyecto Ghidra, decompilación | **No** |
| `fixtures/` | Partida, config y captura de la escena de medición del TECNO | **No** |
| `dependencies/`, `references/` | SDL, gl4es, RetroTouch, repos de referencia | Sí |
| `builds/` | Builds intermedias | Sí |
| `archivo/` | Scripts y notas de los agentes ya cerrados (`agentes-*.tar.xz` con su lista `.json`) y `simbolos/`: `libmain.so` con símbolos de cada versión publicada | **No** |
| `profiles/runs/<objetivo>/<fecha>/<estudio>/` | Una sesión por experimento: `python tools/local_workspace.py new-run ...`. Al cerrar el bloque se deja solo lo último que sirva. | — |

Nunca subir a git binarios comerciales, C generado, partidas ni APK.

## Lectura mínima al empezar

`AGENTS.md` → [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) → [docs/ROADMAP.md](docs/ROADMAP.md) → [docs/OPTIMIZATION_LEDGER.md](docs/OPTIMIZATION_LEDGER.md).
