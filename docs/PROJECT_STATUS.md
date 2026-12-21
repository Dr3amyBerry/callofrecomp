# Estado del proyecto

Actualizado: 2026-12-20.

## Objetivo vigente

**Call of Duty 1.5 jugable a 60 FPS en teléfonos modestos.** El teléfono de referencia es el TECNO CK6n (Helio G85, Mali-G52). La APK 0.2.4 da ≈ 22 FPS con ≈ 44 ms de CPU por frame. Dónde investigar y en qué orden: [ROADMAP](ROADMAP.md).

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
| Tests | 409 Python (11 omitidos), tests JVM de Android y CTest. |

## Bloqueos actuales

1. **`recomp_out/` está vacío.** El C generado y los `.pcode` se borraron el 2026-12-19. Solo se pueden empaquetar APK con código nativo ya compilado (`--package-only`).
2. **Clave de firma nueva.** La clave de la v0.2.0–v0.2.4 se perdió. La nueva está fuera del repo, en `../callofrecomp-backup-key/` (ver README). La 0.2.5 no podrá instalarse encima de la 0.2.4: hay que avisarlo en las notas de la versión.
3. **Regenerar `recomp_out/`** sigue siendo necesario para cualquier cambio de código nativo (todo el [ROADMAP](ROADMAP.md)).

## Pendiente para la 0.2.5

- APK candidata ARM64 lista sin regenerar: `--package-only` con el `libmain` de la build base del 2026-10-24 (flags por defecto de `main`, idéntico byte a byte), el Java actual y la clave nueva (SHA-256 `9632b4a5…`). Instalada y probada en el TECNO.
- La APK x86_64 se puede hacer igual, con las librerías de la 0.2.4 WSA.
- Escribir las notas de la versión, incluido el cambio de firma.
- Responder los issues: #1, #2, #4 y #5 quedan resueltos o documentados. Siguen abiertos #3 (mando) y #6 (United Offensive, no planeado).
