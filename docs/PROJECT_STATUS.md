# Estado del proyecto

Actualizado: 2026-12-20.

## Objetivo vigente

**Call of Duty 1.5 jugable a 60 FPS en teléfonos modestos.** El teléfono de referencia es el TECNO CK6n (Helio G85, Mali-G52). La APK 0.2.4 da ≈ 22 FPS con ≈ 44 ms de CPU por frame. Dónde investigar y en qué orden: [ROADMAP](ROADMAP.md).

## Qué funciona

| Área | Estado |
| --- | --- |
| Android ARM64 | Arranque, menús originales, entrenamiento y gameplay en teléfono real. La campaña completa no está verificada. |
| WSA x86_64 | APK separada con `--wsa-release`. Secundario. |
| Controles | RetroTouch con editor de disposición. APUNTAR usa `toggle cl_run` (arreglado en `756cc8c`; falta probarlo en el juego). Sin soporte de mando. |
| Idioma de la app | Español en dispositivos `es-*`, inglés en el resto (`756cc8c`). Los textos del juego vienen de los PK3 del usuario. |
| Instalación | Solo los binarios 1.5 exactos (Deluxe Edition en español); SHA-256 en el README. |
| Tests | 415 Python (11 omitidos), tests JVM de Android y CTest. |

## Bloqueos actuales

1. **`recomp_out/` está vacío.** El C generado y los `.pcode` se borraron el 2026-12-19. No se puede compilar ninguna APK hasta regenerarlos (paso 0 del [ROADMAP](ROADMAP.md)).
2. **Clave de firma nueva.** La clave de la v0.2.0–v0.2.4 se perdió. La nueva está fuera del repo, en `../callofrecomp-backup-key/` (ver README). La 0.2.5 no podrá instalarse encima de la 0.2.4: hay que avisarlo en las notas de la versión.
3. **TECNO sin la app.** Para medir hay que reinstalar, copiar los archivos del juego (≈ 1,2 GB; el teléfono tiene ≈ 10 GB libres) y restaurar la partida fijada desde `.local/fixtures/`.

## Pendiente para la 0.2.5

- Regenerar `recomp_out/` y compilar con la clave nueva.
- Probar en el juego APUNTAR y el idioma de la interfaz.
- Escribir las notas de la versión, incluido el cambio de firma.
- Responder los issues: #1, #2, #4 y #5 quedan resueltos o documentados. Siguen abiertos #3 (mando) y #6 (United Offensive, no planeado).
