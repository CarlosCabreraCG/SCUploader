# Supuestos sobre la API de SensorCloud

Los tests automáticos no hablan con SensorCloud: usan `FakeClient` y `FakeConn`
(`tests/fakes.py`). Un fake **no es la API**: solo repite lo que *creemos* que la
API hace. Si un supuesto es falso, los tests siguen en verde y producción falla.
Esta lista dice qué asumimos, dónde se nota si es falso y cómo comprobarlo
**sin escribir datos** (solo lectura).

| ID | Supuesto (lo que el fake hace) | Si fuera falso… | Cómo comprobarlo |
|---|---|---|---|
| A-1 | `startTime` y `endTime` son **inclusivos**: pedir `[t, t]` devuelve el punto en `t`. | `--fromlastpoint` pierde o repite el punto de la frontera; el test de idempotencia (T-PIP-13) pasaría por una razón equivocada. | M-5: descargar `[t, t]` de un timestamp conocido de un canal destino. |
| A-2 | La descarga viene **ordenada** por timestamp y sin duplicados. | `split_into_intervals` y las ventanas darían intervalos erróneos. | Descargar 1 h de un canal y comprobar orden/duplicados. |
| A-3 | `latest` devuelve el punto de **mayor timestamp**; canal vacío → 200 sin cuerpo o 404. | `--fromlastpoint` arrancaría en un punto equivocado. | `get_latest_data_point` en un canal con datos y en uno vacío; comparar con la descarga. |
| A-4 | Token inválido/caducado → **401/403**, o un 4xx/5xx con "token" en el cuerpo. (`client._is_auth_error`) | Si el servidor usa otro código o texto, la re-autenticación (B-29) no se dispara. | Hacer una petición de **lectura** con `auth_token=invalido` y registrar status + cuerpo. El aviso de `_request` ya imprime esos datos cuando ocurra en Modal: revisar el log. |
| A-5 | Subir un timestamp que **ya existe** lo sobrescribe (no lo duplica). | Si duplica, reenviar datos (reintentos, B-09) ensuciaría el histórico. | M-6, solo en un dispositivo/canal de prueba, nunca en producción. |
| A-6 | La subida es atómica: un 401 significa que **no se guardó nada**. | Un reintento tras un fallo parcial duplicaría puntos (ver A-5). | Mismo ensayo que A-5. |
| A-7 | El servidor acepta un POST de decenas de miles de puntos. | B-20: subidas grandes fallarían. | Consultar la documentación; subir lotes crecientes en el canal de prueba. |
| A-8 | El valor se almacena como `float32`. | Pérdida de precisión (B-20). | Subir `12452.0176` y leerlo en el canal de prueba. |
| A-9 | Un mismo token sirve para varias peticiones y `authenticate` puede repetirse cuando se quiera. | La re-autenticación (B-29) podría invalidar otros tokens activos del mismo dispositivo (p. ej. dos hilos en `schedule`). | Observar en Modal; el scheduler comparte un único cliente por perfil. |

## Qué hacer con esto

1. **A-1, A-2, A-3 y A-4** son de solo lectura: se pueden comprobar ya. Conviene un script
   `tools/probe_api.py` de solo lectura (autentica, descarga, consulta `latest`, prueba un token
   inválido). No está escrito: se necesita tu OK para ejecutarlo con tus credenciales.
2. **A-5, A-6, A-7 y A-8** escriben datos: solo con un dispositivo/canal de pruebas.
3. Cuando se compruebe un supuesto, anotar aquí la fecha y el resultado, y ajustar el fake
   (`tests/fakes.py`) para que se parezca a la API real.
4. Antes de cambiar B-09 (`--fromlastpoint`), A-1, A-3 y A-5 deben estar comprobados.
