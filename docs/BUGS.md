# Catálogo de bugs y riesgos — DiesaCloudUploader

Revisión estática del código + comprobaciones **offline** (sin tocar SensorCloud
ni Brevo) realizada el 2026-12-09 sobre el commit `3062667`.

- Ningún archivo `config/*.json` fue modificado.
- "Confirmado" = reproducido con un script local sin red.
- "Por análisis" = deducido de leer el código; se confirma con el test indicado.

Severidad:

| Nivel | Significado |
|---|---|
| **CRÍTICO** | Rompe producción (GitHub Actions / Modal), expone secretos o anula una función principal (alertas). |
| **ALTO** | Comando roto, datos incorrectos subidos o fallos que pasan desapercibidos. |
| **MEDIO** | Casos borde reales, robustez, comportamiento sorprendente. |
| **BAJO** | Cosmético, latente o de mantenimiento. |

Cada entrada tiene: ubicación, evidencia, impacto, corrección propuesta y el
test que lo cubre (ver `docs/TEST_PLAN.md`).

---

## Resumen

| ID | Sev. | Título | Estado |
|---|---|---|---|
| SEC-01 | CRÍTICO | API keys reales versionadas en git (`.env.ca`, `.env.co`, `.env.mo`, `.env.p3`, `.env.p4`) | Confirmado |
| SEC-02 | CRÍTICO | `modal_app.py` sube todo el directorio (incluye `.env*`, `.git`, `.venv`) a la imagen | ✅ **Corregido (Fase 2)** |
| B-01 | CRÍTICO | `requirements.txt` no incluye `requests` → `main.py` no arranca en una instalación limpia | ✅ **Corregido (Fase 2)** |
| B-02 | CRÍTICO | `transfer` exige el destino simple por defecto; `.env.p1`/`.env.p2` (workflows) no lo tienen | ✅ **Corregido (Fase 2)** |
| B-03 | CRÍTICO | Las alertas de pico-pico de canales composite casi nunca se disparan | ✅ **Corregido (Fase 2)** |
| B-04 | ALTO | `show-config` falla: `SensorsConfig` no tiene `sensors_names` | ✅ **Corregido (Fase 3)** |
| B-05 | ALTO | `delete-points` llama a `delete_data_points`, que no existe | ✅ **Resuelto (Fase 3): subcomando retirado** |
| B-06 | ALTO | `--no-upload` sigue subiendo al dispositivo simple | ✅ **Corregido (Fase 2)** |
| B-07 | ALTO | Errores de subida/descarga no cambian el código de salida (CI en verde con fallos) | ✅ **Corregido (Fase 3)** |
| B-08 | ALTO | Sin timeouts HTTP ni cierre de conexiones; sin reintentos | ✅ **Corregido (Fase 3)** |
| B-09 | ALTO | `--fromlastpoint` corta intervalos en curso → resumen, demeaning, métricas de proceso y alertas calculados sobre intervalos parciales | Por análisis |
| B-10 | MEDIO | `--fromlastpoint` usa el mínimo global de todos los canales (canal muerto = descargas enormes) | Por análisis |
| B-11 | MEDIO | `minutes_back = 0` en varios JSON → con canal vacío la ventana es de 0 min para siempre | Por análisis |
| B-12 | MEDIO | Media móvil + `--fromlastpoint` pierde puntos en el borde entre ejecuciones | Por análisis |
| B-13 | MEDIO | `process_equations` con un token repetido → `SyntaxError` que aborta todo el `transfer` | **Confirmado** |
| B-14 | MEDIO | Métricas `START`/`END` devuelven timestamps (ns), no valores | Requiere decisión |
| B-15 | MEDIO | `schedule`: sin re-autenticación, sin destino simple, escribe en `data/` sin pedirlo | Por análisis |
| B-16 | MEDIO | Con varios `--env-file`, solo se usan el destino y las credenciales Brevo del primero | Por análisis |
| B-17 | MEDIO | `.env.p4` apunta a `config/sensors_config_4.json`, que no existe | Confirmado |
| B-18 | MEDIO | `sensors_config_cola.json` usa `sensors_names` (clave antigua) → canal sin alertas | Confirmado |
| B-19 | MEDIO | `download_data_xdr` ignora cualquier error de parseo (datos truncados en silencio) | Por análisis |
| B-20 | MEDIO | Toda la serie se sube en un solo POST; valores en `float32` | Por análisis |
| B-21 | BAJO | `send_email` reintenta sin espera y también ante errores 4xx | Por análisis |
| B-22 | BAJO | `_fmt_num` falla con `NaN`/`inf` → excepción después de haber subido | Por análisis |
| B-23 | BAJO | Validación de ecuaciones: rechaza notación científica en process y no compila las composite al cargar | Por análisis |
| B-24 | BAJO | `load_credentials` usa `os.environ` en silencio si el `.env` no existe | Por análisis |
| B-25 | BAJO | Emojis/símbolos en `print` pueden fallar en consolas Windows cp1252 | Observado |
| B-26 | BAJO | Versiones de Python distintas: Actions 3.11, Modal 3.14, local 3.14 | Por análisis |
| B-29 | ALTO | Subida (o cualquier petición) con token inválido/caducado: se perdía el ciclo; ahora se re-autentica y se repite 1 vez | ✅ **Corregido (Fase 2)** |
| B-27 | ALTO | `sensors_config_motrices.json`: `composite_equations["p14_2"] = "p12"` → `NameError`; el canal `57617F_ch2` nunca sube datos | **Confirmado** (error en el JSON) |
| B-28 | ALTO | `sensors_config_torques2.json`: las ecuaciones de `p4t1`, `p6t1` y `p6t2` son copia de `p4t2*2.20867` → solo sube `57622T_ch1` | **Confirmado** (error en el JSON) |
| DOC-01 | BAJO | README desactualizado (`gui`, `delete-points`, comportamiento del destino simple) | Confirmado |

---

## Detalle

### SEC-01 — API keys reales versionadas en git — CRÍTICO

- **Dónde:** `git ls-files '.env*'` devuelve `.env.ca`, `.env.co`, `.env.mo`,
  `.env.p3`, `.env.p4` (además de `.env.example`).
- **Evidencia:** contienen `API_KEY_SOURCE`/`API_KEY_DEST`/`API_KEY_DEST_SIMPLE`
  reales. `.gitignore` tiene `.env*`, pero se añadieron antes (o con `-f`), así
  que git los sigue versionando.
- **Impacto:** cualquiera con acceso al repositorio (y a su historial) puede
  leer y **borrar** datos de los dispositivos SensorCloud.
- **Corrección (decisión del dueño, no automática):**
  1. Rotar las API keys afectadas en SensorCloud (destino completo, destino
     simple y fuentes de esos `.env`).
  2. `git rm --cached .env.ca .env.co .env.mo .env.p3 .env.p4` (mantiene
     los archivos en disco).
  3. Si el remoto es o fue público, limpiar el historial (`git filter-repo`) y
     forzar el push; avisar a los colaboradores.
  4. Mantener `!.env.example` como excepción explícita en `.gitignore`.
- **Test:** `T-SEC-01` (CI falla si hay un `.env*` versionado distinto de `.env.example`).

### SEC-02 — Modal empaqueta secretos y basura — CRÍTICO

- **Dónde:** `modal_app.py:15` — `.add_local_dir(".", remote_path="/root/app")`
  **sin** `ignore`, seguido de un segundo `add_local_dir` (`:16`) con `ignore`.
- **Impacto:** el primero copia `.venv`, `.git` y **todos** los `.env*` a la
  imagen; el segundo no deshace lo del primero. Imagen pesada y con secretos.
- **Corrección:** eliminar la línea 15; en el `ignore` añadir `.env*`
  (el `.env.chinalco` ya se añade aparte con `add_local_file`). Mejor aún: usar
  `modal.Secret` en lugar de copiar el archivo.
- **Test:** `T-SEC-02` (revisión manual + `modal shell` → listar `/root/app`).

### B-01 — Falta `requests` en `requirements.txt` — CRÍTICO

- **Dónde:** `requirements.txt` solo tiene `python-dotenv` y `xdrlib3`.
  `main.py:8` importa `sensorcloud.alerts`, que hace `import requests`
  (`alerts.py:9`).
- **Impacto:** en GitHub Actions (`pip install -r requirements.txt` sobre un
  runner limpio) **cualquier** comando falla con `ModuleNotFoundError: requests`,
  aunque no se use `--send-email`. En local funciona porque el `.venv` ya lo tiene.
- **Extra:** en Windows sin `tzdata`, `ZoneInfo("America/Lima")` (`alerts.py:13`)
  falla al importar. El `.venv` actual tiene `tzdata`, un entorno nuevo puede no tenerlo.
- **Corrección:** añadir `requests>=2.31` y `tzdata; sys_platform == "win32"`.
  Opcional: importar `requests` dentro de `send_email`.
- **Test:** `T-ENV-01` (crear un venv limpio, instalar requirements e importar `main`).

### B-02 — El destino simple es obligatorio por defecto — CRÍTICO

- **Dónde:** `main.py:98` `upload_to_simple = not args.dont_upload_simple` y
  `main.py:117-122` aborta si faltan `DEST_DEVICE_SIMPLE`/`API_KEY_DEST_SIMPLE`.
- **Evidencia:** `.env.p1`, `.env.p2`, `.env.p3` y `.env.p4` no definen destino
  simple. Los workflows ejecutan `--env-file .env.p1 transfer --fromlastpoint`
  y `--env-file .env.p2 ...` sin `--dont-upload-simple`.
- **Impacto:** si los secretos `ENV_P1`/`ENV_P2` de GitHub coinciden con los
  archivos locales, **el workflow diario sale con error sin transferir nada**.
  El README dice "comportamiento por defecto *cuando el .env define* DEST_DEVICE_SIMPLE",
  lo que contradice al código.
- **Corrección:** `upload_to_simple = (simple configurado) and not args.dont_upload_simple`;
  mantener el error solo cuando se pide `--only-simple` sin credenciales.
- **Test:** `T-CLI-03`, `T-CLI-04`.

### B-03 — Las alertas de pico-pico composite no se disparan — CRÍTICO (confirmado)

- **Dónde:** `pipeline.py:270-271` evalúa alertas sobre `summary_data`;
  `alerts.py:190-199` vuelve a partir esa serie en intervalos usando
  `ma_max_gap_ns` (1 min por defecto).
- **Causa:** `summary_data` solo tiene 4 puntos por intervalo (primero, máx,
  mín, último). Entre ellos suele haber **más** de 1 min, así que
  `collect_violations` los trata como intervalos distintos de 1 punto cada uno:
  pico-pico = 0.
- **Reproducción:** intervalo continuo de 30 min a 1 Hz con máx = 60 y
  mín = −40 (pp = 100), límite 50 → `collect_violations` devuelve `[]`.
  Debería devolver 1 violación con pp = 100.
- **Impacto:** el job de Modal (`--send-email`) **nunca** avisa de los
  intervalos largos. Solo saltaría la alerta si el intervalo entero dura menos de ~1 min.
- **Corrección propuesta:** calcular las violaciones a partir de los intervalos
  de la serie completa (`split_into_intervals(upload_data, gap)`) y no
  re-segmentar el resumen. Alternativa: hacer que `summarize_intervals`
  devuelva también los límites de cada intervalo y reutilizarlos.
- **Test:** `T-ALR-01` … `T-ALR-04`.

### B-04 — `show-config` falla — ALTO (confirmado)

- **Dónde:** `main.py:260` usa `config.sensors_names`, atributo que no existe
  en `SensorsConfig` (`config.py`).
- **Impacto:** `AttributeError` al imprimir el primer perfil.
- **Corrección:** mostrar `config.sensors_table` (o quitar la línea).
- **Test:** `T-CLI-07`.

### B-05 — `delete-points` falla — ALTO (confirmado)

- **Dónde:** `main.py:231` llama a `client.delete_data_points(...)`;
  `SensorCloudClient` no define ese método.
- **Impacto:** el comando siempre falla (después de autenticarse).
- **Corrección:** implementar el método (verificar el endpoint de borrado en la
  documentación de la API de SensorCloud) **o** quitar el subcomando. Al ser
  destructivo, implementarlo con confirmación (`--yes`) y un modo `--dry-run`.
- **Test:** `T-CLI-08`, `T-CLI-09`.

### B-06 — `--no-upload` no es un modo en seco — ALTO

- **Dónde:** `main.py:97-98`: `--no-upload` solo apaga `upload_to_dest`;
  `upload_to_simple` sigue en `True`.
- **Impacto:** `transfer --no-upload --export-csv` (el ejemplo del README para
  "probar sin subir") **sí sube** al dispositivo simple, o falla si no está
  configurado. Es peligroso al hacer pruebas.
- **Corrección:** `--no-upload` debe apagar ambas subidas (y la autenticación
  de los destinos, salvo que haga falta `--fromlastpoint`).
- **Test:** `T-CLI-02`.
- **Hasta corregirlo:** para pruebas reales usar siempre
  `--no-upload --dont-upload-simple`.

### B-07 — Los fallos no se reflejan en el código de salida — ALTO

- **Dónde:** `pipeline.py:286-290` y `:341-344` ignoran el `bool` que
  devuelve `upload_data`; `download_data_xdr` devuelve `[]` ante un error HTTP
  (`client.py`, ~l. 221); `pipeline.py:222-225` omite canales sin datos;
  `main.py:154` imprime "Proceso completado exitosamente" siempre.
- **Impacto:** GitHub Actions y Modal quedan en verde aunque no se haya subido
  nada. Si falla la subida al simple y la del completo no, con `--fromlastpoint`
  el hueco del simple **ya no se rellena** (el umbral se toma del completo).
- **Corrección:** que el pipeline devuelva un resultado (subidos/fallidos por
  canal y dispositivo); `main` termina con `exit 1` (o un código distinto) si
  hubo fallos, e imprime un resumen final.
- **Test:** `T-PIP-10`, `T-CLI-10`.

### B-08 — HTTP sin timeouts ni reintentos — ALTO

- **Dónde:** `client.py:45-46` crea `HTTPSConnection(server)` sin `timeout`; las
  conexiones no se cierran nunca; no hay reintentos ante 5xx o errores de red.
- **Impacto:** un servidor que no responde deja colgado el job (hasta 6 h en
  Actions; corte a los 300 s en Modal, sin trazas útiles). Un error transitorio
  pierde la ejecución.
- **Corrección:** `HTTPSConnection(host, timeout=60)`, `conn.close()` en un
  `finally` y reintentos con backoff (2–3) para errores de red y 5xx; **no**
  reintentar POST de subida sin pensar en duplicados (ver B-20).
- **Test:** `T-CLI-11` (fake que lanza `socket.timeout`), `T-CLT-06`.

### B-09 — `--fromlastpoint` corta intervalos en curso — ALTO

- **Dónde:** `pipeline.py:141-142`: la ventana empieza **exactamente** en el
  último timestamp subido.
- **Causa:** si un intervalo continuo quedó a medias en la ejecución anterior,
  la nueva ejecución solo ve la segunda mitad. Consecuencias:
  - `summarize_intervals`: un primer/máx/mín/último "falso" para la mitad.
  - `apply_interval_demeaning`: el centro `(máx+mín)/2` se calcula sobre la
    mitad, así que el nivel del mismo intervalo salta entre ejecuciones.
  - `process_equations`: genera un punto nuevo con `tStart` = inicio de la
    ventana y métricas (PP, PROM…) de medio intervalo. El filtro `ts > threshold`
    no lo elimina.
  - Alertas: pp de intervalos parciales (falsos negativos).
- **Corrección propuesta:** descargar con margen hacia atrás (p. ej. desde
  `last_ts − lookback`, con `lookback` ≥ duración máxima esperada de un
  intervalo), reconstruir los intervalos completos y luego filtrar
  `ts > threshold`. En process, descartar el intervalo que contiene la frontera
  si su `tStart` ya fue subido. **Decisión de diseño pendiente** (ver PLAN.md).
- **Test:** `T-PIP-05` … `T-PIP-07`.

### B-10 — Mínimo global en `--fromlastpoint` — MEDIO

- **Dónde:** `pipeline.py:141-142` `start = min(known_starts)`.
- **Impacto:** un canal destino que dejó de recibir datos hace semanas fuerza a
  descargar semanas de **todos** los canales en cada ejecución (lento, timeout
  de Modal de 300 s, POST enormes). Los canales sin datos previos no usan
  `minutes_back`: heredan ese mínimo.
- **Corrección:** limitar la ventana a un máximo configurable
  (`max_catchup_minutes`) y/o descargar por canal fuente según los canales
  destino que alimenta.
- **Test:** `T-PIP-08`.

### B-11 — `minutes_back = 0` en varios JSON — MEDIO

- **Dónde:** `sensors_config_cola.json`, `sensors_config_motrices.json`,
  `sensors_config_torques.json`, `sensors_config_torques2.json`
  (`options.minutes_back = 0`).
- **Impacto:** sin `--fromlastpoint`, la ventana es de 0 minutos (no transfiere
  nada). Con `--fromlastpoint`, un canal destino **vacío** nunca recibe datos
  si ningún canal tiene datos previos. Para arrancar un canal nuevo hay que
  pasar `--minutes-back N` a mano.
- **Acción:** **no se tocan los JSON.** Confirmar con el dueño si es
  intencional; documentar el procedimiento de arranque o avisar en tiempo de
  ejecución cuando la ventana resulte vacía.
- **Test:** `T-PIP-09`.

### B-12 — Media móvil + `--fromlastpoint` pierde puntos — MEDIO

- **Dónde:** `transforms.py` `apply_centered_moving_average` descarta `half`
  puntos al inicio y al final de cada intervalo.
- **Impacto:** al final de la ejecución N se descartan los últimos `half`
  puntos; en la N+1 la ventana empieza en el último subido y se descartan otra
  vez los primeros `half`. Quedan `half−1` puntos que no se suben nunca. Solo
  afecta a `sensors_config.json` (`moving_average: true`).
- **Corrección:** la misma que en B-09 (margen hacia atrás).
- **Test:** `T-PIP-07`.

### B-13 — Tokens repetidos en `process_equations` — MEDIO (confirmado)

- **Dónde:** `transforms.py:239` `lambda {','.join(tokens)}` con `tokens` sin
  deduplicar.
- **Reproducción:** `"a_PP+a_PP"` da
  `SyntaxError: duplicate argument 'a_PP'`. Ocurre fuera del `try`, así que
  aborta el `transfer` completo (también los canales composite pendientes de subir).
- **Estado actual:** las ecuaciones de los JSON actuales no repiten tokens
  (latente), pero cualquier edición futura lo provocaría.
- **Corrección:** `tokens = list(dict.fromkeys(tokens))` y compilar la
  ecuación al cargar la configuración (fallo temprano).
- **Test:** `T-TRF-12`, `T-CFG-08`.

### B-14 — `START`/`END` son timestamps — MEDIO (requiere decisión)

- **Dónde:** `transforms.py:180-181` `"start": iv[0][0]`, `"end": iv[-1][0]`.
- **Duda:** el docstring dice "(ns)", pero en una ecuación como
  `p6_END - p6_START` el usuario probablemente espera **valores**
  (`iv[0][1]`, `iv[-1][1]`). Hoy restar dos timestamps en ns da duraciones
  enormes que se suben como `float32`.
- **Acción:** confirmar la semántica deseada antes de tocarlo. Revisar si algún
  JSON usa `_START`/`_END`.
- **Test:** `T-TRF-10`.

### B-15 — `schedule` incompleto — MEDIO

- **Dónde:** `scheduler.py:30` llama al pipeline sin `dest_client_simple`, sin
  `upload_to_simple` y sin `save_to_store=False`. El pipeline usa
  `save_to_store=True` por defecto (`pipeline.py:102`), mientras que `transfer`
  usa `False`.
- **Impacto:** el modo `schedule` no sube al simple, no alerta, escribe en
  `data/` sin pedirlo y nunca re-autentica (si el token caduca, todas las
  peticiones fallan y, por B-07, en silencio).
- **Corrección:** unificar las opciones con `transfer` (un objeto de opciones
  común); re-autenticar ante 401 en el cliente.
- **Test:** `T-SCH-01`, `T-CLT-07`.

### B-16 — Varios `--env-file`: solo cuenta el primero — MEDIO

- **Dónde:** `main.py:108` `dest_creds = profiles[0][0]`.
- **Impacto:** si `.env.p1` y `.env.p2` tienen destinos o credenciales Brevo
  distintas, las del segundo se ignoran sin avisar.
- **Corrección:** agrupar perfiles por destino o abortar con un mensaje claro si
  los destinos difieren.
- **Test:** `T-CLI-06`.

### B-17 — `.env.p4` apunta a un JSON inexistente — MEDIO (confirmado)

- `CONFIG_FILE=config/sensors_config_4.json` → `FileNotFoundError`.
- **Acción:** corregir el `.env` (no el JSON) o borrar el perfil. Decide el dueño.
- **Test:** `T-CFG-10` (cada `.env.*` local apunta a JSON existentes; test
  marcado `local`, no corre en CI).

### B-18 — `sensors_config_cola.json` usa `sensors_names` — MEDIO (confirmado)

- El JSON define `limit_values` y una clave antigua `sensors_names`, pero no
  `sensors_table`. `collect_violations` imprime "sin entrada válida en
  sensors_table" y **omite** el canal de las alertas.
- **Acción:** no tocar el JSON sin autorización. Opciones: (a) el dueño migra el
  JSON a `sensors_table`; (b) el código acepta `sensors_names` como alias
  (solo si tiene el mismo formato).
- **Test:** `T-CFG-09`.

### B-19 — Parseo XDR silencioso — MEDIO

- **Dónde:** `client.py:216` `except Exception: pass` en el bucle de
  `download_data_xdr`.
- **Impacto:** una respuesta truncada (o en otro formato) da datos parciales sin
  aviso. No se distingue "fin normal" de "error".
- **Corrección:** iterar mientras `unpacker.get_position() < len(buffer)`,
  capturar solo `EOFError`/`xdrlib.Error` y avisar si sobran bytes.
- **Test:** `T-CLT-02`, `T-CLT-03`.

### B-20 — Subida en un solo POST y `float32` — MEDIO

- **Dónde:** `client.py` `upload_data` empaqueta todos los puntos en un único
  cuerpo; `pack_float` (`:178`) es de 32 bits.
- **Impacto:** con ventanas de 4320 min (`sensors_config.json`) el cuerpo puede
  superar el límite del servidor. `float32` tiene ~7 cifras significativas:
  un valor como `12452.0176` se guarda como `12452.018` (se pierde la 4.ª decimal).
- **Corrección:** subir en lotes (p. ej. 50 000 puntos) y comprobar el límite
  documentado de SensorCloud. La precisión depende del formato de la API (si
  solo acepta `float`, documentarlo).
- **Test:** `T-CLT-04`, `T-CLT-05`.

### B-21 — Reintentos de email — BAJO

- `alerts.py:118`: 5 intentos seguidos, sin espera, también ante 400/401
  (inútil). Añadir backoff y reintentar solo ante 429/5xx o errores de red.
- **Test:** `T-ALR-07`.

### B-22 — `_fmt_num` con `NaN`/`inf` — BAJO

- `alerts.py:34`: `int(nan)` lanza `ValueError`; `int(inf)` lanza
  `OverflowError`. Ocurre al generar el email, **después** de subir → el
  `transfer` termina con error y el email no sale.
- Además, `evaluate_composite_series` puede producir `nan`/`inf`, que se suben
  tal cual. Filtrar o avisar.
- **Test:** `T-ALR-06`, `T-TRF-07`.

### B-23 — Validación de ecuaciones — BAJO

- `config.py` `_extract_vars_from_formula` rechaza `1e-3` (toma `e` como token).
- Las `composite_equations` no se compilan al cargar; un error de sintaxis o
  una variable mal escrita se detecta durante la ejecución e imprime una línea
  **por cada timestamp** (millones de líneas).
- **Corrección:** compilar todas las ecuaciones en `load_sensors_config`;
  permitir literales numéricos con exponente.
- **Test:** `T-CFG-05` … `T-CFG-07`.

### B-24 — `.env` inexistente — BAJO

- `config.py:84`: si el archivo no existe, `dotenv_values` devuelve `{}` y se
  usan las variables del entorno sin avisar. Un error tipográfico en
  `--env-file` puede usar credenciales de otro sitio.
- **Corrección:** si se pasó `--env-file` explícito y no existe, abortar.
- **Test:** `T-CFG-02`.

### B-25 — Consola Windows — BAJO

- Los `print` con `✓ ✗ ⚠ 📁 ✉` pueden lanzar `UnicodeEncodeError` en consolas
  cp1252 (Programador de tareas, redirecciones). En las pruebas se vio
  `✗` escapado.
- **Corrección:** `sys.stdout.reconfigure(errors="replace")` en `main()` o
  ejecutar con `PYTHONUTF8=1`.

### B-26 — Matriz de versiones de Python — BAJO

- Actions usa 3.11, Modal y el `.venv` local usan 3.14. `xdrlib3` y `zoneinfo`
  deben probarse en ambas versiones. CI con matriz `[3.11, 3.14]`.

### Fase 3 — qué se hizo (B-04, B-05, B-07, B-08)

- **B-04:** `show-config` imprime `sensors_table` en lugar del atributo inexistente.
- **B-05:** se **retiró** el subcomando `delete-points` (D-5: no se usaba y el endpoint de borrado no estaba verificado; era destructivo). Para restaurarlo habría que implementar el método con `--yes`/`--dry-run` y probarlo en un canal de prueba.
- **B-07:** `SensorCloudClient.errors` registra subidas rechazadas, descargas con error (≠404) y consultas de último punto fallidas. `transfer` imprime un resumen "CON ERRORES" y termina con código 1 (después de enviar el email de alertas, si lo hay). Un error de red se propaga como `SensorCloudError` y también da código 1.
- **B-08:** `HTTPSConnection` con timeout de 120 s, la conexión se cierra siempre, y los errores de red se reintentan 2 veces con espera 1 s/2 s **solo en GET**. Un POST (subida) no se reenvía a ciegas tras un error de red porque podría haberse guardado (ver `docs/API_ASSUMPTIONS.md` A-5/A-6). El mensaje de error nunca incluye la URL (lleva token/API key).

### B-29 — Token inválido durante la subida (visto en Modal) — ALTO, corregido

- **Síntoma reportado:** en Modal se autentica, descarga bien y la subida responde algo como
  "invalid token"; la ejecución se pierde (y con B-07 puede terminar "en verde").
- **Causa probable:** el token del destino se obtiene al inicio y caduca/se invalida antes de
  subir (descarga larga, reintentos, token de vida corta). No conocemos el código HTTP exacto.
- **Corrección (`client.py`):** todas las peticiones pasan por `SensorCloudClient._request`.
  Si la respuesta es 401/403 —o cualquier error 4xx/5xx cuyo cuerpo mencione *token*,
  *expired* o *unauthor*, excepto 404— se re-autentica y se repite la petición **una sola vez**
  con el token nuevo (la subida reenvía exactamente el mismo cuerpo). Si la re-autenticación
  falla se propaga el error; si el reintento también falla, se devuelve el fallo (sin bucles).
  El aviso imprime el código y los primeros 120 caracteres de la respuesta (nunca el token ni
  la API key), para averiguar qué responde realmente el servidor.
- **Por qué es seguro reintentar una subida:** el primer intento fue rechazado por autenticación,
  no se almacenó nada. Aun así, ver `docs/API_ASSUMPTIONS.md` (A-5) para el caso de duplicados.
- **Tests:** `T-CLT-07`, `07b`…`07h` (incluye el pipeline completo con la subida rechazada).
- **Pendiente (B-08/B-07):** timeouts y código de salida ≠ 0 si, tras el reintento, la subida falla.

### B-27 — `sensors_config_motrices.json`: ecuación con variable inexistente — ALTO (confirmado, defecto del JSON)

- **Dónde:** `composite_equations["p14_2"]` vale `"p12"`. El grupo `p14_2` solo
  declara la variable `p14_2`; `p12` no existe en ningún canal.
- **Efecto:** `compile_composite_equation` crea `lambda p14_2: p12`; cada punto
  lanza `NameError`, que `evaluate_composite_series` captura e imprime **una línea
  por timestamp** (miles de líneas de log) y devuelve `[]`. El nodo
  `57617F_ch2` no sube nada, sin error visible en el código de salida (ver B-07).
- **Causa probable:** typo; debería ser `"p14_2"` (o la fórmula que corresponda).
- **Acción:** **no se modifica el JSON desde este flujo.** El dueño decide.
  Mientras tanto el test `T-JSON-04[sensors_config_motrices.json]` está como
  `xfail(strict)`; al corregirlo pasará a XPASS y la suite avisará.
- **Mitigación en código (B-23):** compilar y validar todas las ecuaciones al
  cargar la configuración (fallar rápido con un mensaje claro) y no imprimir un
  error por timestamp.
- **Test:** `T-JSON-04`.

### B-28 — `sensors_config_torques2.json`: ecuaciones copiadas — ALTO (confirmado, defecto del JSON)

- **Dónde:** `composite_equations`: `p4t2`, `p4t1`, `p6t1`, `p6t2` valen todas
  `"p4t2*2.20867"`. Los grupos `p4t1`, `p6t1` y `p6t2` no declaran la variable `p4t2`.
- **Efecto:** `NameError` en cada punto de esos tres grupos; solo `57622T_ch1`
  (grupo `p4t2`) sube datos. Los demás nodos (`57619T`, `57621T`, `57620T`) quedan sin datos.
- **Acción:** igual que B-27: lo decide el dueño (probablemente cada grupo
  debería usar su propia variable: `p4t1*…`, `p6t1*…`, `p6t2*…`, con su factor).
- **Test:** `T-JSON-04`; golden `sensors_config_torques2__S*.json` lo documenta.

### DOC-01 — README

- Menciona el comando `gui` (no existe) y `delete-points` (roto); describe el
  destino simple como opcional (no lo es, B-02); no documenta
  `process_equations`, `limit_values`, `sensors_table`, `--send-email` ni
  `--fromlastpoint` con `minutes_back = 0`.

---

## Observaciones que NO son bugs (para no "arreglarlas" por error)

- `parse_channel_path` usa el **último** `_` como separador: es intencional
  (sensores con `_` en el nombre).
- `apply_interval_demeaning` resta el punto medio `(máx+mín)/2`, no la media
  aritmética. El nombre confunde, pero parece intencional (centrar pico-pico).
- `_collect_process_violations` usa `|valor|` como pico-pico: es una decisión
  documentada en el docstring.
- `eval` de ecuaciones con `__builtins__` vacío: aceptable porque los JSON son
  de confianza (los escribe el equipo). No usar con JSON de terceros.
- Cambio pendiente en `config/sensors_config_motrices.json` (`git status`): solo
  espacios en blanco (`"57612F_ch1":  "p2"` → `"57612F_ch1": "p2"`). Sin efecto
  funcional; el dueño decide si hace commit.
