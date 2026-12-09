# Plan de pruebas — DiesaCloudUploader

Objetivo: poder corregir los bugs de `docs/BUGS.md` **sin romper** lo que hoy
funciona, **sin tocar `config/*.json`** y **sin escribir nunca** en los
dispositivos SensorCloud reales durante las pruebas automáticas.

---

## 0. Estado de implementación (Fase 1 hecha el 2026-12-09)

Comando: `python -m pytest -q` → **188 pasan, 19 `xfail` (uno por bug abierto)**, 0 fallos, ~1 s, sin red.
(Fase 2: B-01, B-02, B-03, B-06 y B-29; Fase 3: B-04, B-05, B-07 y B-08 corregidos; sus `xfail` se quitaron. Sin tests de email por decisión del dueño: se asume que Brevo funciona.)

| Archivo | Tests cubiertos |
|---|---|
| `tests/conftest.py`, `fakes.py` | red bloqueada, reloj congelado, cliente/HTTP falsos, XDR |
| `test_configs_real.py` | T-JSON-01…05 (los 9 JSON reales, solo lectura) |
| `test_config.py` | T-CFG-01…08, 11 (+ extras) |
| `test_transforms.py` | T-TRF-01…09, 11…13 |
| `test_alerts.py` | T-ALR-01…03, 05…08 |
| `test_client.py` | T-CLT-01…09 |
| `test_pipeline.py` | T-PIP-01…07, 09, 11…14 y T-ALR-04 |
| `test_cli.py` | T-CLI-01…08, 10…16 |
| `test_scheduler.py` | T-SCH-01 |
| `test_golden.py` | 9 configs × S1/S2/S3 = 27 golden |
| `test_repo_hygiene.py` | T-SEC-01, T-ENV-01, T-CFG-10 (local) |

**Tests `xfail(strict)` = los bugs abiertos.** Al corregir uno, su test pasa a
XPASS y la suite falla hasta que se quite el marcador (`@pytest.mark.xfail`): es lo esperado.

**No implementados todavía (dependen de decisiones del dueño, ver PLAN.md §5):**
T-TRF-10 (`START`/`END`, D-6), T-CFG-09 (`sensors_names`, D-9), T-PIP-08 (tope de
descarga, B-10), T-PIP-10 (forma del resultado del pipeline, B-07; cubierto a
nivel CLI por T-CLI-10), T-CLI-09 (`delete-points --yes`, D-5), T-SEC-02 (manual).

**Tests con diseño provisional** (se ajustan cuando se decida el diseño):
- T-PIP-05/06/07 codifican invariantes que cualquier corrección sana de B-09/B-12
  debe cumplir (sin extremos falsos en la frontera, un punto de proceso por
  intervalo real con su pp completo, media móvil sin huecos). No fijan *cómo* (D-7).
- T-ALR-01 llama a `collect_violations(summary)`; si D-3 cambia esa firma, se
  adapta el test conservando el escenario.
- T-CLI-06 asume la recomendación de D-11 (error ante destinos distintos).

**Defectos nuevos hallados al escribir los tests:** B-27 y B-28 (ecuaciones
rotas en `sensors_config_motrices.json` y `sensors_config_torques2.json`).

---

## 1. Principios

1. **Offline por defecto.** Ningún test automático abre una conexión de red.
   Un fixture `autouse` bloquea `http.client.HTTPSConnection.connect` y
   `requests.post` y hace fallar el test si alguien intenta salir a la red.
2. **Los JSON son de solo lectura.** Los tests los leen, nunca los escriben. Un
   test guardián comprueba sus hashes (ver §5.1).
3. **Primero caracterizar, después corregir.** Antes de cambiar código se
   congelan las salidas actuales (*golden files*). Cada corrección solo puede
   cambiar las salidas que su bug explica; el resto debe seguir idéntico.
4. **Un bug = un test rojo primero.** Se escribe el test que reproduce el bug
   (falla), se corrige y el test pasa. El test queda como regresión.
5. **Datos sintéticos y deterministas.** Nada de `time.time_ns()` libre en los
   tests: se congela el reloj (`monkeypatch` de `time.time_ns`).
6. **Pruebas reales solo manuales, en modo seguro** (§7), y solo después de
   corregir B-06.

---

## 2. Herramientas

`requirements-dev.txt` (nuevo; no se instala en producción):

```
-r requirements.txt
pytest>=8
pytest-cov>=5
```

Opcional: `freezegun` (también se puede hacer con `monkeypatch`).

Comandos:

```bash
python -m pytest -q                       # suite rápida offline
python -m pytest -q -m "not local"        # lo que corre en CI
python -m pytest --cov=sensorcloud --cov-report=term-missing
```

Marcadores (`pytest.ini` / `pyproject.toml`):

- `local`: necesita archivos `.env.*` locales (no corre en CI).
- `golden`: tests de caracterización.
- `live`: contra SensorCloud real. **Excluido siempre** salvo
  `-m live` explícito **y** la variable `SC_LIVE_OK=1`.

---

## 3. Estructura propuesta

```
tests/
├── conftest.py              # bloqueo de red, reloj congelado, rutas
├── fakes.py                 # FakeSensorCloudClient, FakeHTTPResponse, generadores de series
├── xdr_helpers.py           # empaquetar respuestas XDR como las del servidor
├── test_config.py           # load_credentials / load_sensors_config / validación
├── test_configs_real.py     # todos los config/*.json: cargan, compilan, hash intacto
├── test_transforms.py       # funciones puras de transforms.py
├── test_alerts.py           # collect_violations, render_email_html, send_email (mock)
├── test_client.py           # SensorCloudClient con HTTPSConnection simulada
├── test_pipeline.py         # transfer_complex_data_between_devices con fakes
├── test_cli.py              # main.build_parser + cmd_* con clientes falsos
├── test_scheduler.py
├── test_repo_hygiene.py     # .env versionados, requirements
└── golden/
    ├── README.md            # cómo regenerarlos y cuándo está permitido
    └── <config>__<escenario>.json
```

### 3.1 `FakeSensorCloudClient`

Misma interfaz pública que `SensorCloudClient`:

| Método | Comportamiento falso |
|---|---|
| `authenticate()` | marca `is_authenticated=True`; puede configurarse para lanzar `SensorCloudError`. |
| `download_data_xdr(s, c, t0, t1)` | devuelve los puntos de `self.source[(s,c)]` con `t0 <= ts <= t1` (incluir ambos extremos, como hace hoy el servidor; **comprobar** este supuesto en §7). |
| `upload_data(s, c, pts, ...)` | añade a `self.uploaded[(s,c)]`, registra la llamada; puede configurarse para devolver `False`. |
| `get_latest_data_point(s, c)` | máximo de `self.uploaded[(s,c)]` o `None`. |
| `add_sensor/add_channel/delete_channel` | registran la llamada. |

Esto permite simular **varias ejecuciones seguidas** (`--fromlastpoint`)
reutilizando el mismo fake destino.

### 3.2 Generadores de series

- `continuous(t0, n, dt_s, fn)` → intervalo continuo.
- `with_gaps([...])` → concatena intervalos separados por gaps > `ma_max_gap`.
- Casos especiales: serie vacía, 1 punto, timestamps duplicados, desordenados,
  valores `nan`/`inf`, intervalo exactamente en el límite del gap (`== max_gap_ns`).

---

## 4. Fase 0 — Línea base (antes de tocar código)

| Paso | Acción | Criterio |
|---|---|---|
| 0.1 | Rama `fix/plan-pruebas` desde `main`. Tag `baseline-pre-fixes`. | — |
| 0.2 | Instalar `requirements-dev.txt` en el `.venv`. | `pytest --version` OK |
| 0.3 | Guardar `sha256` de `config/*.json` en `tests/golden/config_hashes.json`. | Generado una sola vez, a mano, revisado |
| 0.4 | Tests de caracterización (§6) con el código **actual** → se generan los golden. | Suite en verde sobre el código sin cambios |
| 0.5 | Tests que reproducen cada bug, marcados `xfail(strict=True, reason="B-xx")`. | Todos aparecen como `xfail` |

`strict=True` hace que, al corregir un bug, el test pase a `XPASS` y la suite
falle: así no se olvida quitar el `xfail`.

---

## 5. Tests por módulo

Formato: **ID — qué se prueba — resultado esperado**. (B-xx) = cubre ese bug.

### 5.1 Guardianes del repositorio (`test_repo_hygiene.py`, `test_configs_real.py`)

- **T-JSON-01** — hash de cada `config/*.json` igual al de `config_hashes.json`.
  Si alguien cambia un JSON, el test falla con el mensaje
  "Los JSON de config no se modifican desde este flujo".
  *(Nota: el cambio de espacios pendiente en `sensors_config_motrices.json`
  debe confirmarse o revertirse **antes** de generar los hashes.)*
- **T-JSON-02** — cada `config/*.json` carga con `load_sensors_config` sin excepción.
- **T-JSON-03** — por cada JSON: cada `output_nodes[x]` existe en
  `composite_equations` o en `process_equations`; cada variable de cada grupo
  existe en `sensors_channel`; no hay variables duplicadas en `sensors_channel`.
- **T-JSON-04** — cada ecuación composite y process **compila** (con tokens
  deduplicados) y se evalúa con valores 1.0 sin excepción. (B-13, B-23)
- **T-JSON-05** — informe (no fallo): JSON con `minutes_back == 0`, JSON con
  `limit_values` sin `sensors_table`. Se imprime como *warning*. (B-11, B-18)
- **T-SEC-01** — `git ls-files ".env*"` solo devuelve `.env.example`. (SEC-01)
- **T-ENV-01** — `requirements.txt` contiene `requests` (y `tzdata` para
  Windows); en CI: venv limpio + `pip install -r requirements.txt` +
  `python -c "import main"`. (B-01)

### 5.2 `config.py` (`test_config.py`)

Todos con `.env` temporales en `tmp_path`, nunca los reales.

- **T-CFG-01** — `.env` mínimo (1 fuente) → 1 `Credentials`, `config_file` por defecto.
- **T-CFG-02** — `--env-file` inexistente → error claro, no fallback a
  `os.environ`. (B-24)
- **T-CFG-03** — listas paralelas: 3 fuentes y 3 `CONFIG_FILE`; 3 fuentes y 1
  `CONFIG_FILE` (se replica); 3 y 2 → `EnvironmentError`.
- **T-CFG-04** — `API_KEY_SOURCE` y `SOURCE_DEVICE` de distinta longitud → error.
- **T-CFG-05** — `process_equations` con nombre de grupo inválido, métrica no
  permitida o variable inexistente → `ValueError` con mensaje útil.
- **T-CFG-06** — grupo presente en composite **y** process → `ValueError`.
- **T-CFG-07** — ecuación con literal `1e-3` → aceptada (hoy falla). (B-23)
- **T-CFG-08** — ecuación process con token repetido → se acepta y evalúa. (B-13)
- **T-CFG-09** — JSON con `sensors_names` y sin `sensors_table` → comportamiento
  decidido (alias o aviso explícito al cargar). (B-18)
- **T-CFG-10** *(local)* — cada `.env.*` del disco apunta a JSON existentes. (B-17)
- **T-CFG-11** — `PipelineOptions.ma_max_gap_ns` = minutos × 60 × 1e9.

### 5.3 `transforms.py` (`test_transforms.py`) — funciones puras

- **T-TRF-01** `split_into_intervals`: vacío → `[]`; 1 punto → 1 intervalo;
  gap exactamente igual a `max_gap_ns` → **mismo** intervalo; gap + 1 ns →
  intervalo nuevo.
- **T-TRF-02** `apply_centered_moving_average`: ventana par → se ajusta a impar;
  ventana < 3 → 3; intervalo más corto que la ventana → descartado; valores
  conocidos (p. ej. rampa 1..10 con ventana 3 → 2..9); timestamps conservados.
- **T-TRF-03** `apply_interval_demeaning`: cada intervalo queda con
  `máx + mín == 0` (centrado en el punto medio).
- **T-TRF-04** `apply_linear_calibration`: `(slope*v+offset)/divisor`;
  `divisor` ausente o 0 → 1; canal sin calibración → sin cambios.
- **T-TRF-05** `evaluate_composite_series`: solo timestamps comunes; resultado
  ordenado; división por cero en un punto → se omite ese punto y el resto sigue.
- **T-TRF-06** `compile_composite_equation`: `__import__`/`open` no disponibles
  (builtins vacíos).
- **T-TRF-07** composite que produce `nan`/`inf` → comportamiento decidido
  (filtrar + aviso). (B-22)
- **T-TRF-08** `compute_interval_metrics_by_var`: pp, prom, max, min correctos
  por intervalo.
- **T-TRF-09** `_find_interval_by_tstart`: coincidencia exacta; el más cercano
  dentro de la tolerancia; fuera de la tolerancia → `None`; lista vacía → `None`;
  comparar con búsqueda lineal en 1 000 casos aleatorios (semilla fija).
- **T-TRF-10** métricas `START`/`END` → según la decisión de B-14 (valor o ns).
- **T-TRF-11** `evaluate_process_series`: la variable secundaria no casa
  (fuera de ±5 s) → se descarta ese intervalo; el timestamp del resultado es
  el `tStart` del principal.
- **T-TRF-12** token repetido (`a_PP+a_PP`) → no lanza `SyntaxError`. (B-13)
- **T-TRF-13** `summarize_intervals`: devuelve ≤ 4 puntos por intervalo,
  ordenados, sin timestamps duplicados (máx = primero, etc.); conserva los
  timestamps originales.

### 5.4 `alerts.py` (`test_alerts.py`)

- **T-ALR-01** — intervalo de 30 min a 1 Hz con pp = 100 y límite 50 →
  **1** violación con `peak_to_peak == 100` y `t_start_ns` = inicio del
  intervalo. *(Hoy devuelve 0: **B-03**.)*
- **T-ALR-02** — dos intervalos separados por un gap, uno sobre el límite y
  otro por debajo → 1 violación.
- **T-ALR-03** — pp exactamente igual al límite → violación (`>=`).
- **T-ALR-04** — prueba de punta a punta en el pipeline: fake con un intervalo
  largo que supera el límite + `check_limits=True` → la violación llega a la
  lista que devuelve el pipeline. (B-03)
- **T-ALR-05** — `limit_values` ausente, `"-"`, `"abc"`; `sensors_table`
  ausente o incompleta → sin violaciones y **un solo** aviso por canal.
- **T-ALR-06** — `render_email_html` con `nan`/`inf`/enteros/decimales no lanza
  excepción. Fechas en hora de Perú (caso fijo: `0 ns` →
  `1969-12-31 19:00:00`). (B-22)
- **T-ALR-07** — `send_email` con `requests.post` simulado: 201 → `True`
  (1 llamada); 400 → no reintenta (tras corregir B-21); 500×5 → `False`
  (5 llamadas, con espera simulada); faltan API key, remitente o destinatarios
  → `False` sin llamar a la red.
- **T-ALR-08** — `_collect_process_violations` usa `|valor|` (caracteriza el
  comportamiento actual).

### 5.5 `client.py` (`test_client.py`)

Se parchea `SensorCloudClient._get_connection` para devolver una conexión
falsa que graba `request(method, url, body, headers)` y devuelve una
`FakeHTTPResponse(status, body)`.

- **T-CLT-01** — `authenticate`: 200 con XDR(token, server) → `server` y
  `auth_token` guardados; 401 → `SensorCloudError`; la API key aparece en la URL
  pero **no** en ningún `print` (capturar stdout).
- **T-CLT-02** — `download_data_xdr`: N pares `(uhyper, float)` → N puntos
  exactos; respuesta vacía → `[]`; 404/500 → `[]` + mensaje.
- **T-CLT-03** — respuesta truncada (par incompleto al final) → hoy se ignora en
  silencio; tras corregir B-19: aviso o excepción. (B-19)
- **T-CLT-04** — `upload_data`: el cuerpo XDR se decodifica de vuelta (versión
  1, tipo HERTZ, rate 10, N, pares) y coincide con la entrada (tolerancia
  `float32`); lista vacía → `False` sin petición.
- **T-CLT-05** — subida en lotes (tras B-20): 120 000 puntos → k peticiones,
  ninguna mayor que el lote, y concatenadas = entrada.
- **T-CLT-06** — timeouts (tras B-08): `HTTPSConnection` recibe `timeout`; la
  conexión se cierra también si hay excepción.
- **T-CLT-07** — 401 durante una petición → re-autentica una vez y reintenta
  (tras B-15).
- **T-CLT-08** — `get_latest_data_point`: 200 con un punto, 200 vacío, 404 → `None`.
- **T-CLT-09** — `parse_channel_path`: `"57612F_ch1"`, `"sigma_x_ch1"`
  (último `_`), sin `_` → `ValueError`.

### 5.6 Pipeline (`test_pipeline.py`) — el núcleo

Fakes para fuente, destino y destino simple; reloj congelado en `T0`.

- **T-PIP-01** — composite básico: 2 canales fuente con calibración conocida →
  valores subidos = fórmula aplicada a mano; sensor/canal destino correctos.
- **T-PIP-02** — `upload_to_dest=False, upload_to_simple=True` → solo el
  simple recibe datos; el simple recibe exactamente `summarize_intervals(...)`.
- **T-PIP-03** — `export_csv=True` en `tmp_path` → existen `<canal>.csv` y
  `<canal>__simple.csv` con el contenido esperado.
- **T-PIP-04** — `save_to_store` → `data/<canal>.csv` en `tmp_path`; dos
  ejecuciones con solapamiento → sin duplicados (upsert por timestamp).
- **T-PIP-05** — **dos ejecuciones `--fromlastpoint` seguidas** sobre un
  intervalo que cruza la frontera: la unión de lo subido al **simple** es igual
  a `summarize_intervals` de la serie completa (hoy no: B-09).
- **T-PIP-06** — igual que el anterior con `process_equations`: no aparece un
  punto extra con `tStart` = inicio de la ventana 2. (B-09)
- **T-PIP-07** — igual con `moving_average=True`: la unión de lo subido al
  completo es igual a la media móvil de la serie completa (sin huecos). (B-12)
- **T-PIP-08** — `--fromlastpoint` con un canal destino "muerto" (último
  punto hace 30 días) → la ventana descargada respeta el tope configurado. (B-10)
- **T-PIP-09** — `minutes_back=0`, destino vacío, `--fromlastpoint` → aviso
  explícito "ventana vacía". (B-11)
- **T-PIP-10** — el fake destino devuelve `False` en `upload_data` → el
  resultado del pipeline indica el fallo (y luego `main` sale con código ≠ 0). (B-07)
- **T-PIP-11** — variable sin datos en la fuente → canal omitido y reportado
  en el resumen como "sin datos" (no como éxito).
- **T-PIP-12** — `output_nodes` apunta a un grupo inexistente → aviso; el
  resto de canales se procesa.
- **T-PIP-13** — idempotencia: ejecutar dos veces `--fromlastpoint` sin datos
  nuevos en la fuente → la segunda no sube nada.
- **T-PIP-14** — varias fuentes (2 perfiles) hacia el mismo destino → no se
  pisan los canales ni las violaciones.

### 5.7 CLI (`test_cli.py`)

Se parchean `_build_source_client`, `_build_dest_clients` y
`_build_dest_simple_client` para devolver fakes; `.env` en `tmp_path`.

Matriz de flags de `transfer` (destino simple **configurado** / **no configurado**):

| ID | Flags | Esperado |
|---|---|---|
| T-CLI-01 | *(ninguno)*, simple configurado | sube al completo y al simple |
| T-CLI-02 | `--no-upload` | **no** sube a nada (B-06) |
| T-CLI-03 | *(ninguno)*, simple **no** configurado | sube solo al completo, sin error (B-02) |
| T-CLI-04 | `--only-simple`, simple no configurado | error claro, código ≠ 0 |
| T-CLI-05 | `--only-simple --dont-upload-simple` | error de exclusión mutua |
| T-CLI-06 | dos `--env-file` con destinos distintos | error o agrupación según la decisión (B-16) |
| T-CLI-07 | `show-config` | no lanza excepción; lista `sensors_table` (B-04) |
| T-CLI-08 | `delete-points` | según la decisión: funciona contra el fake o el subcomando no existe (B-05) |
| T-CLI-09 | `delete-points` sin `--yes` | no borra nada |
| T-CLI-10 | subida que falla | código de salida ≠ 0 y resumen con el canal fallido (B-07) |
| T-CLI-11 | fuente lanza `socket.timeout` | código ≠ 0, mensaje claro, sin colgarse (B-08) |
| T-CLI-12 | `--send-email` sin violaciones | no llama a Brevo |
| T-CLI-13 | `--send-email --dont-upload-simple` | aviso y no evalúa límites |
| T-CLI-14 | `download` | CSV con los puntos del fake |
| T-CLI-15 | workflow simulado: `--env-file <copia sintética de .env.p1> transfer --fromlastpoint` | termina con código 0 (B-01 + B-02) |

### 5.8 Scheduler (`test_scheduler.py`)

- **T-SCH-01** — `run_scheduler` con intervalo pequeño y `time.sleep`
  parcheado: llama al pipeline con las mismas opciones que `transfer`
  (simple, `save_to_store=False`); una excepción en un ciclo no mata el hilo. (B-15)

---

## 6. Tests de caracterización (golden)

Sirven para demostrar que una corrección **no cambia** lo que no debe cambiar.

1. Para **cada** `config/*.json` (leído, no modificado) se generan series
   sintéticas para todos sus canales fuente: dos intervalos de 10 min a 1 Hz
   separados por un gap de 5 min, con forma senoidal más rampa (semilla fija).
2. Se ejecuta `transfer_complex_data_between_devices` con fakes en 3 escenarios:
   - `S1`: ventana fija (`minutes_back` forzado a 60);
   - `S2`: `upload_to_simple=True`;
   - `S3`: `check_limits=True`.
3. Se guarda en `tests/golden/<config>__<S>.json`: puntos subidos por
   dispositivo/canal (valores redondeados a 6 decimales) y violaciones.
4. El test compara la salida actual con el golden.

Regla: un golden **solo** se regenera (`pytest --update-golden`) en el mismo
commit que corrige un bug, y el mensaje del commit explica qué cambió
(p. ej. "B-03: ahora aparecen violaciones en motrices/S3").
Cualquier otra diferencia es una regresión.

---

## 7. Pruebas manuales contra SensorCloud (solo lectura)

Solo cuando la suite offline esté en verde y **B-06 esté corregido**.
Antes de eso, añadir **siempre** `--dont-upload-simple` además de `--no-upload`.

| Paso | Comando | Verificar |
|---|---|---|
| M-1 | `python main.py --env-file .env.co show-config` | sin excepción |
| M-2 | `python main.py --env-file .env.co download --device source --sensor <s> --channel ch1 --minutes-back 30 --output tmp/m2.csv` | CSV con datos y timestamps crecientes |
| M-3 | `python main.py --env-file .env.co transfer --minutes-back 60 --no-upload --dont-upload-simple --export-csv --output-dir tmp/m3` | CSV por canal; comparar con una ejecución del commit `baseline-pre-fixes` (mismo `--minutes-back-end` fijo para que la ventana sea igual) |
| M-4 | Igual que M-3 en la rama nueva y en la línea base, con ventana fija (`--minutes-back 120 --minutes-back-end 60`) | `diff` de los CSV: solo difieren los canales que explica un bug corregido |
| M-5 | Comprobar el supuesto de §3.1: ¿`startTime`/`endTime` son inclusivos? Descargar `[t, t]` de un timestamp conocido | documentar el resultado |
| M-6 | *(opcional, con un dispositivo de pruebas, nunca producción)* subida real de un canal de prueba y lectura con `get_latest_data_point` | timestamps y valores (tolerancia `float32`) |

Los `tmp/` no se versionan.

---

## 8. Integración continua

Nuevo workflow `.github/workflows/tests.yml`:

- Se ejecuta en `push` y `pull_request`.
- Matriz Python `["3.11", "3.14"]` (Actions usa 3.11 y Modal 3.14). (B-26)
- Pasos: checkout → `pip install -r requirements-dev.txt` →
  `pytest -m "not local and not live" --cov=sensorcloud`.
- Paso extra: `git diff --exit-code -- config/` (ningún paso del CI modifica los JSON).
- No usa ningún secreto.

Los workflows de producción (`routine_*.yml`) **no** se tocan hasta que este
esté en verde. Después se les puede añadir `needs: tests`, o ejecutarlos solo
desde `main` protegido.

---

## 9. Criterios de aceptación globales

- [ ] `pytest -m "not local and not live"` en verde en 3.11 y 3.14.
- [ ] Ningún `xfail` pendiente para bugs CRÍTICOS y ALTOS.
- [ ] Cobertura ≥ 85 % en `transforms.py`, `alerts.py` y `pipeline.py`;
      ≥ 70 % global.
- [ ] `T-JSON-01` en verde: hashes de `config/*.json` intactos.
- [ ] Golden: solo cambios justificados en los commits de corrección.
- [ ] M-3/M-4 sin diferencias inesperadas frente a la línea base.
- [ ] Una ejecución manual de cada workflow (`workflow_dispatch`) termina en
      verde y un fallo provocado (API key incorrecta en una copia del secreto)
      termina en **rojo**.
