# United Offensive 1.51 (un jugador): hechos del binario original

Archivos y huellas: [`baselines/uo_sp_pc_1_51.json`](baselines/uo_sp_pc_1_51.json). Vienen en la misma Deluxe Edition en español que usamos para CoD 1.5.

- **Mismas bases de imagen** que CoD 1.5 (0x400000, 0x20000000, 0x30000000, 0x40000000). `CoDUOSP.exe` ocupa más datos (termina en 0x492A000), sin chocar con la pila ni el heap del runtime.
- **Compilador más nuevo** (enlazador 7.10 frente a 7.0): el código comparte fuente, pero no bytes. Funciones con las mismas instrucciones, sin contar direcciones: 21 % de los bytes de código en `CoDUOSP.exe`, 9 % en `uo_gamex86`, 12 % en `uo_cgamex86`, 16 % en `uo_uix86`. Las direcciones de los HLE, ganchos y listas `fnlevel` de CoD 1 **no valen** aquí.
- **`stxt774`/`stxt371`** (desde 0x4922000): restos de la protección del disco. Ninguna instrucción, dato ni puntero del juego apunta ahí; se quitan del p-code (`code_end`).
- **Importaciones nuevas frente a CoD 1:** `binkw32.dll` (8 funciones, vídeos `.bik`), `InterlockedExchange` y `EnumThreadWindows`.
- **CRT 7.1:** `GetModuleHandleA("kernel32.dll")` tiene que devolver un módulo. Si devuelve 0, el arranque salta por punteros nulos (0x52BC4D). `FlsAlloc` y compañía pueden faltar: el CRT cae a `Tls*`.
- **Funciones que solo se alcanzan por puntero:** `code_entries` del baseline (Ghidra no las declara).
- **Cursor del menú:** 0x401E6D90/94, limitado a 640×480 por 0x4000CA60 (en CoD 1, 0x401C0470/74).
- **Vídeos:** `_BinkOpen@8` se llama en 0x407DEA. Con resultado 0, el motor escribe «ROQSize<=0» y sigue sin vídeo.
- **Cielo (0x4E6E20):** el `switch` de 0x4E6F33 (tabla 0x4E7354, 4 casos) no lo resuelve Ghidra; sus casos van en `code_entries`. Los vértices del cielo viven en un búfer (0x26B88C0: tipo en +4, puntero en +8).
- Todo lo que falta por exportar lo encuentra `tools/recomp/code_gaps.py` (casos de `switch` y funciones a las que solo se llega por puntero).

## Estado (2026-12-25)

- **PC:** menú principal, y las 13 misiones cargan y entran a jugar (unos 25 s cada una, `+devmap`, sin cierres), con la traducción general (`FAST`, sin unidades `fnlevel`, HLE ni ganchos 2D).
- **Sin comprobar:** progresión, guardar y cargar, cambios de nivel, y una posible mancha de hojas en `trainbridge`. `foy` avisa de «Cannot precache» en dos modelos.
- **Falta:** vídeos Bink, 2D sin estirar, redondeo de `floor`/`ceil`, unidades `fnlevel` y HLE, y el soporte en la app (importar `uo/` y elegir juego).
