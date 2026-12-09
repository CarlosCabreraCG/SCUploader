# Golden files

Archivos de caracterización de `tests/test_golden.py`: congelan lo que el
pipeline produce **hoy** para cada `config/*.json` con series sintéticas.

- `<config>__S1|S2|S3.json`: resumen por canal (n, sha1, primero/último, mín/máx) de lo
  subido al destino completo y al simple, y las violaciones de alerta.
- `config_hashes.json`: sha256 del JSON canónico de cada `config/*.json`
  (T-JSON-01). Insensible a espacios.

## Reglas

1. **No edites estos archivos a mano.**
2. Un golden solo se regenera en el mismo commit que corrige un bug, y el
   mensaje del commit explica qué cambió:
   ```
   python -m pytest tests/test_golden.py --update-golden
   git diff tests/golden        # revisar: solo deben cambiar los canales que explica el bug
   ```
3. Los hashes de config solo se regeneran si **el dueño** cambió un JSON a propósito:
   ```
   python tests/tools/update_config_hashes.py
   ```
4. Cualquier otra diferencia es una regresión.

## Qué congelan hoy (incluidos los defectos conocidos)

- **B-03** (corregido en Fase 2): los datos sintéticos no superan ningún límite, así que S3 no tiene violaciones; B-03 se cubre en `test_alerts.py`/`test_pipeline.py`.
- **B-27** (`motrices`): el canal `57617F_ch2` no aparece en el destino.
- **B-28** (`torques2`): solo sube `57622T_ch1`; faltan `57619T`, `57621T` y `57620T`.

Cuando se corrija el código (o el dueño corrija los JSON), estos golden cambiarán y es lo esperado.
