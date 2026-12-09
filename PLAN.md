# PLAN — Estabilización de DiesaCloudUploader

> Estado: **Fase 1 (red de seguridad) hecha; el código de producción sigue sin tocar.** 154 tests en verde + 32 `xfail` (un bug cada uno).
> Fecha: 2026-12-09 · Commit base: `3062667` (`main`)
>
> Documentos relacionados:
> - [`docs/BUGS.md`](docs/BUGS.md): catálogo de bugs con evidencia, impacto y corrección propuesta.
> - [`docs/TEST_PLAN.md`](docs/TEST_PLAN.md): estrategia y lista de tests (IDs `T-…`).

---

## 1. Qué hace el sistema (resumen)

```
.env (credenciales, CONFIG_FILE)        config/*.json (canales, ecuaciones, límites)
            │                                         │
            ▼                                         ▼
main.py ──► SensorCloudClient (fuente) ──► download_data_xdr  (PASO 1)
                    │
                    ▼
            transforms: calibración lineal (PASO 2)
                    │
                    ├─► composite_equations ─► [media móvil] ─► [demeaning] ─► filtro fromlastpoint
                    │        ├─► destino COMPLETO  (serie entera)
                    │        └─► destino SIMPLE    (primero/máx/mín/último por intervalo) ─► alertas pico-pico
                    │
                    └─► process_equations ─► 1 punto por intervalo ─► completo + simple ─► alertas |valor|
                                                                     │
                                                    alerts.send_email (Brevo) si --send-email
```

Ejecución en producción:

| Dónde | Comando | Estado |
|---|---|---|
| GitHub Actions `routine_daily_9am.yml` | `--env-file .env.p1 transfer --fromlastpoint` | **Probablemente roto** (B-01, B-02) |
| GitHub Actions `routine_30m.yml` | `--env-file .env.p2 transfer --fromlastpoint` (solo manual) | **Probablemente roto** (B-01, B-02) |
| Modal `modal_app.py` (cada 30 min) | `--env-file .env.chinalco transfer --fromlastpoint --send-email` | Funciona, pero **las alertas no saltan** (B-03) y la imagen lleva secretos (SEC-02) |

---

## 2. Reglas del trabajo (no negociables)

1. **No modificar `config/*.json`.** Ningún commit de este plan toca esa
   carpeta. Lo garantizan el test `T-JSON-01` (hashes) y
   `git diff --exit-code -- config/` en CI. Si un bug requiere cambiar un JSON
   (B-11, B-18), se **documenta** y decide el dueño.
2. **No escribir en SensorCloud durante las pruebas.** Tests automáticos 100 %
   offline (la red queda bloqueada en `conftest.py`). Las pruebas manuales usan
   `--no-upload --dont-upload-simple` hasta que B-06 esté corregido.
3. **Test primero.** Cada bug: test rojo (o `xfail strict`) → corrección →
   verde. Un commit por bug, con el ID en el mensaje (`fix(B-03): …`).
4. **Caracterización antes de refactorizar.** Las salidas actuales se
   congelan en golden files; solo cambian en el commit que corrige el bug que
   explica la diferencia.
5. **Cambios mínimos.** Nada de refactors "de paso". Mantener la interfaz de la
   CLI y de `transfer_complex_data_between_devices` (se pueden **añadir**
   parámetros con valor por defecto, no quitarlos).
6. **Rama y PR.** Trabajar en `fix/estabilizacion`; `main` solo recibe PRs con
   la CI en verde. Los workflows de producción no se tocan hasta la fase 4.
7. **Secretos:** nunca imprimir API keys; nunca añadir `.env*` (salvo
   `.env.example`) al repositorio.

---

## 3. Fases

### Fase 0 — Preparación (sin cambios funcionales)

| # | Tarea | Hecho cuando |
|---|---|---|
| 0.1 | Decidir qué hacer con el cambio pendiente (solo espacios) en `config/sensors_config_motrices.json`: commit o `git checkout`. **Lo decide el dueño.** | `git status` limpio en `config/` |
| 0.2 | Crear la rama `fix/estabilizacion` y el tag `baseline-pre-fixes`. | — |
| 0.3 | Añadir `requirements-dev.txt` (pytest, pytest-cov) y `pytest.ini` con los marcadores `local`, `golden`, `live`. | `pytest` arranca |
| 0.4 | Responder las **decisiones pendientes** (§5). | Respuestas anotadas en este archivo |

### Fase 1 — Red de seguridad ✅ HECHA (solo tests, cero cambios en `sensorcloud/` ni en `main.py`)

| # | Tarea | Tests |
|---|---|---|
| 1.1 | `tests/conftest.py`: bloqueo de red, reloj congelado, `tmp_path` para `data/` y CSV | — |
| 1.2 | `tests/fakes.py`: `FakeSensorCloudClient`, conexión HTTP falsa, generadores de series | — |
| 1.3 | Guardianes: hashes de JSON, todos los JSON cargan y compilan | T-JSON-01…05 |
| 1.4 | Tests unitarios de comportamiento **correcto actual** (transforms, config, client XDR) | T-TRF-*, T-CFG-01…06/11, T-CLT-01/02/04/08/09 |
| 1.5 | Golden de caracterización para cada JSON × escenarios S1–S3 | §6 de TEST_PLAN |
| 1.6 | Tests que reproducen cada bug como `xfail(strict=True)` | uno por bug |
| 1.7 | Workflow `tests.yml` (matriz 3.11 / 3.14), sin secretos | CI en verde |

**Salida de la fase 1:** suite en verde sobre el código sin tocar, con todos los
bugs visibles como `xfail`. Detalle en `docs/TEST_PLAN.md` §0. Cómo correrla: `python -m pytest -q`.

### Fase 2 — Críticos
Orden pensado para desbloquear producción primero:

| # | Bug | Cambio (resumen) | Riesgo de regresión | Tests que deben pasar |
|---|---|---|---|---|
| 2.1 | **SEC-01** | *(acción del dueño)* rotar las keys; `git rm --cached` de los `.env` versionados; excepción `!.env.example` | Ninguno en el código | T-SEC-01 |
| 2.2 | **B-01** | `requests` y `tzdata` (Windows) en `requirements.txt` | Nulo | T-ENV-01 |
| 2.3 | **B-02** | el simple se usa solo si está configurado; error solo con `--only-simple` | Bajo: cambia el comportamiento con `.env` sin simple (hoy fallan) | T-CLI-01, 03, 04, 05, 15 |
| 2.4 | **B-06** | `--no-upload` apaga ambas subidas | Bajo | T-CLI-02 |
| 2.5 | **B-03** | violaciones a partir de los intervalos de la serie completa, no del resumen | Medio: aparecerán emails que antes no salían (es lo esperado). Avisar a los destinatarios. | T-ALR-01…04, golden S3 actualizado |
| 2.6 | **SEC-02** | quitar el `add_local_dir` sin `ignore` e ignorar `.env*` en Modal | Bajo: verificar con `modal run` antes de `deploy` | T-SEC-02 (manual) |

### Fase 3 — Altos

| # | Bug | Cambio (resumen) | Tests |
|---|---|---|---|
| 3.1 | B-04 | `show-config` muestra `sensors_table` | T-CLI-07 |
| 3.2 | B-05 | implementar `delete_data_points` con `--yes` / `--dry-run`, **o** retirar el subcomando (decisión §5) | T-CLI-08, 09 |
| 3.3 | B-07 | el pipeline devuelve un resumen por canal/dispositivo; `main` sale con código ≠ 0 si hubo fallos | T-PIP-10, 11, T-CLI-10 |
| 3.4 | B-08 | `timeout` en `HTTPSConnection`, `close()` en `finally`, reintentos con backoff en GET/auth | T-CLT-06, T-CLI-11 |
| 3.5 | B-09 + B-12 | `--fromlastpoint` con margen hacia atrás (`lookback`) y filtro `ts > threshold` después de calcular | T-PIP-05, 06, 07, 13 |

B-09 es el cambio más delicado: altera qué se descarga. Hacerlo **en un PR
aparte**, con golden y comparación manual M-4 (TEST_PLAN §7).

### Fase 4 — Medios y bajos

B-10, B-11 (solo aviso en tiempo de ejecución), B-13, B-14 (según la
decisión), B-15, B-16, B-17 (corregir `.env.p4`), B-18 (según la decisión),
B-19, B-20, B-21, B-22, B-23, B-24, B-25, B-26. Cada uno con su test de `docs/TEST_PLAN.md`.

Después: añadir `needs`/protección para que los workflows de producción solo
corran desde `main` con la CI en verde.

### Fase 5 — Documentación

- Actualizar el README (DOC-01): quitar `gui`; documentar `process_equations`,
  `limit_values`, `sensors_table`, `--send-email`, `--fromlastpoint` y el
  arranque de canales nuevos con `minutes_back = 0`; sección "Cómo correr los tests".
- `CHANGELOG.md` con los bugs corregidos (IDs).

---

## 4. Procedimiento por cada corrección

```
1. git switch fix/estabilizacion && git pull
2. Quitar el xfail del test del bug (o escribirlo) → pytest → ROJO
3. Corregir con el cambio mínimo
4. pytest -m "not local and not live" → VERDE (toda la suite)
5. Si cambia un golden: revisar el diff; regenerar SOLO los afectados;
   explicar en el commit
6. git diff --exit-code -- config/   → sin cambios
7. Commit: "fix(B-xx): <resumen>"  (un bug por commit)
8. Si toca la red o el pipeline: prueba manual M-3/M-4 en modo seguro
```

Para cada PR se revisa: los tests nuevos, que no haya diffs en `config/`, que
los golden solo cambien por el motivo indicado, y que se haya hecho la prueba
manual si aplica.

---

## 5. Decisiones pendientes (las toma el dueño del proyecto)

| # | Pregunta | Afecta | Recomendación |
|---|---|---|---|
| D-1 | ¿Commit o revertir el cambio de espacios en `sensors_config_motrices.json`? | Fase 0 | Commit aparte, antes de generar los hashes |
| D-2 | ¿El repositorio remoto es o fue público? ¿Se rotan las API keys de SEC-01? | SEC-01 | Rotar siempre; limpiar el historial si fue público |
| D-3 | Las alertas composite: ¿pico-pico del **intervalo completo** de la serie (tras media móvil y demeaning)? | B-03 | Sí, el mismo pp que se ve en el dashboard simple |
| D-4 | Sin destino simple en el `.env`: ¿subir solo al completo en silencio o con un aviso? | B-02 | Con un aviso de una línea |
| D-5 | `delete-points`: ¿implementarlo o retirarlo? | B-05 | Retirarlo salvo que se use; si se implementa, con `--yes` |
| D-6 | `START`/`END` en `process_equations`: ¿valores o timestamps? | B-14 | Valores (primer y último valor del intervalo) |
| D-7 | `lookback` para `--fromlastpoint`: ¿cuál es la duración máxima de un intervalo continuo (un ciclo de operación)? | B-09 | Configurable; por defecto 2× la duración típica |
| D-8 | ¿`minutes_back = 0` es intencional en cola, motrices, torques y torques2? | B-11 | Mantenerlo y documentar el arranque con `--minutes-back` |
| D-9 | `sensors_config_cola.json` tiene `sensors_names` y no `sensors_table`: ¿migrar el JSON (lo hace el dueño) o aceptar el alias en el código? | B-18 | Migrar el JSON (lo hace el dueño) |
| D-10 | `.env.p4` → `sensors_config_4.json` no existe: ¿qué JSON usa? | B-17 | Corregir el `.env` |
| D-11 | Varios `--env-file` con destinos distintos: ¿error o agrupar por destino? | B-16 | Error explícito (más simple y seguro) |
| D-12 | Límite de puntos por POST de SensorCloud | B-20 | Consultar la documentación de la API; lotes de 50 000 mientras tanto |
| D-13 | `sensors_config_motrices.json` (`p14_2` → `p12`) y `sensors_config_torques2.json` (3 ecuaciones copiadas de `p4t2`) tienen ecuaciones que no funcionan: ¿las corrige el dueño? | B-27, B-28 | Corregirlas a mano (esos canales hoy no suben datos) y regenerar hashes y golden |

---

## 6. Riesgos del propio plan

| Riesgo | Mitigación |
|---|---|
| Corregir B-03 genera muchos emails de golpe | Primera ejecución con `--send-email` en local (Brevo simulado) para contar violaciones; avisar a los destinatarios |
| B-09 cambia los datos subidos a dispositivos con histórico | PR aparte, comparación M-4 con la línea base, despliegue en Modal en una hora tranquila y revisión del dashboard tras 2 ciclos |
| Fakes que no se parecen a la API real | Prueba manual M-5 (extremos inclusivos) y M-2 (formato XDR real) antes de la fase 3 |
| Diferencias entre Python 3.11 y 3.14 | Matriz de CI |
| Despliegue en Modal con código a medias | `modal deploy` solo desde `main` etiquetado; `modal app stop sensorcloud-sync` como rollback inmediato (ver README) |

---

## 7. Checklist de cierre

- [ ] Fase 1: suite en verde + todos los bugs visibles como `xfail`
- [ ] Fase 2: críticos corregidos; workflow diario en verde con `workflow_dispatch`
- [ ] Fase 3: altos corregidos; `--fromlastpoint` validado con M-4
- [ ] Fase 4: medios y bajos corregidos o descartados con justificación en `docs/BUGS.md`
- [ ] Fase 5: README y CHANGELOG actualizados
- [ ] `git log -- config/` sin commits de este trabajo (salvo D-1, si el dueño lo aprueba)
