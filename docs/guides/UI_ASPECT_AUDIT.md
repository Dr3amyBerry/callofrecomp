# Auditoría de la corrección 2D 4:3 (next6, 2026-12-23)

Teléfono TECNO CK6n (2400x1080), build `next6` (corrección activa) frente a la
misma build con `files/profile/ui_aspect` = `0` (estirada, equivale a la 0.2.7
sin el pk3 de la brújula). Capturas en
`.local/profiles/runs/tecno/2026-12-23/ui-audit/` (`new_*` = corregida,
`off_*` = estirada, `high_*`/`light_*` = otras calidades; `small/` = reducidas).

## Lo que funciona

- HUD inferior: brújula redonda y pegada a la izquierda, postura, barra de
  vida con su «+» pegadas a la derecha (`new_hud.png` / `off_hud.png`).
- Texto de objetivos (Tab) pegado a la izquierda, casillas alineadas con su
  texto (`new_objectives.png`).
- Fundido a negro de inicio de nivel cubre toda la pantalla; título de nivel,
  «Partida guardada», punto de mira y «Haz clic para iniciar» centrados.
- Ventanas de menú (Opciones, Cargar partida, diálogos Sí/No, Gráficos) dentro
  del área 4:3. Los toques dan en lo dibujado (Opciones, Volver, Cargar
  partida, filas, Cargar, Sí, Gráficos, Continuar): el mapeo inverso funciona.
- Light (960x432), Balanced (1280x576) y High (2400x1080) dan la misma
  disposición (escala 0,6).

## Problemas

| # | Captura | Qué falla | Causa probable | Arreglo propuesto |
|---|---|---|---|---|
| 1 | `new_pf_hud.png`, `high_hud.png` (vs `off_pf_hud.png`) | Munición «15 \| 285» y nombre del arma quedan ~470 px a la izquierda de su marco y del icono del cargador (que sí van a la derecha). | `ui_aspect_text_zone` compara la X del texto con `a->width` en píxeles, pero 0x4cdcc0 recibe X en unidades virtuales 640. «15» está en x=573/640 (89 %) y se clasifica como centro (573 < 853). La posición observada (1763 px) coincide con el mapeo centrado (1770). El test `tests/ui_aspect_smoke.c` usa píxeles (2000) y no lo detecta. | Pasar X a píxeles antes de elegir zona: `x * a->width / 640` (o umbrales 640·2/3 y 640·0,05). Corregir el test con valores virtuales. |
| 2 | `new_mainmenu.png`, `new_pf_pause.png`, `new_opciones.png` (vs `off_mainmenu.png`) | Las opciones del menú principal/pausa empiezan a la izquierda de la barra vertical del fondo y la cruzan; el logo queda fuera del área 4:3. | El fondo del menú (logo y barra incluidos en la imagen) ocupa todo el ancho y se exime; los textos se comprimen hacia el centro. | En menús (`hud == 0`) dibujar también el fondo de ancho completo dentro del 4:3 y rellenar los lados (negro, o una copia estirada y oscurecida debajo). Así fondo y opciones vuelven a coincidir. |
| 3 | `new_pf_weapsel` (`small/slots_cmp.png`), `high_weapsel.png` | La barra de selección de arma se parte: los números 1–4 van centrados y los iconos se van al tercio derecho; los iconos quedan lejos de su número y rozan el engranaje Android. | Zona por elemento según su centro (regla de tercios): la barra va del centro al borde derecho. El número 1 es texto (centro por el fallo 1) y el icono 1 cae en el tercio derecho. | Anclar al borde solo la franja inferior (centro Y > ~80 % de la altura: brújula, postura, vida, munición) y centrar todo lo demás. Con el fallo 1 arreglado, elegir la zona del texto por su extremo derecho o por la franja. |
| 4 | `new_loadscreen.png`, `new_pf_load.png` | La imagen de carga (diario) sigue estirada (letra ancha) mientras «Haz clic para iniciar la misión» se dibuja estrecho. | La imagen de carga es de ancho completo y se exime. | Durante la carga, poner la imagen en 4:3 con bandas, igual que en el fallo 2. |
| 5 | — | Los scripts de medición tocan coordenadas fijas: `android_mapbench.py`/`android_abab.py` usan Continuar en (1690,420) y Sí en (1040,536). Con corrección, «Continuar partida» ocupa x≈1346–1690 y Sí empieza en x≈1035: los dos toques caen justo en el borde. | Diálogo comprimido. | Tocar Sí en (1100,534) y Continuar en (1450,420), o pasar a coordenadas virtuales. |

No se pudieron comprobar la mira telescópica ni los prismáticos: `give` está
bloqueado («No se permiten los trucos») incluso con `+set sv_cheats 1 +devmap`,
y `+binoculars` no existe como comando. Pathfinder no tiene subtítulos de
diálogo al empezar; los textos centrales que aparecieron están bien.

## Mirilla (2026-12-26)

En 20:9 la mirilla salía más estrecha que alta. Dos causas, las dos de nuestra
corrección:

1. El cgame calcula el hueco horizontal con el campo de visión de la pantalla
   ancha, y luego se comprimía otra vez al 4:3. `codsp_ui_aspect_crosshair` le da
   el campo de visión del área 4:3. La escena ya está dibujada en ese momento.
2. El tamaño y el desplazamiento de cada barra van en píxeles puros y también se
   comprimían. `codsp_ui_aspect_crosshair_bar` lo compensa.

En 4:3 no cambia nada. Hueco entre barras opuestas en el TECNO (2400x1080):

| Escena | Vertical | Horizontal antes | Horizontal ahora |
|---|---|---|---|
| United Offensive, `foy` | 41 px | 26 px | 43 px |
| Call of Duty, `dawnville` | 35 px (33 antes) | 22 px | 36 px |

## Estado del teléfono al terminar

`next6` instalada (SHA de la APK igual al del archivo), calidad Balanced,
`config.cfg` restaurado desde la copia, sin `bench_args`, `ui_aspect` ni
`bench.cfg`. Las partidas tienen el mismo SHA-256 antes y después. Se borró
`autosave/pathfinder.svg`, creado por el `devmap` de esta auditoría.
