"""Guardianes sobre los config/*.json REALES (solo lectura).

T-JSON-01..05. Estos tests nunca escriben en config/.
"""
from __future__ import annotations

import json
import re
import sys
import warnings
from pathlib import Path

import pytest

from sensorcloud.config import load_sensors_config
from sensorcloud.transforms import compile_composite_equation

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = sorted((ROOT / "config").glob("*.json"))
HASHES_FILE = ROOT / "tests" / "golden" / "config_hashes.json"

sys.path.insert(0, str(ROOT / "tests" / "tools"))
from update_config_hashes import canonical_hash  # noqa: E402


def _ids(paths):
    return [p.name for p in paths]


def test_json_01_hashes_intactos():
    """T-JSON-01: los JSON de config no se modifican desde este flujo."""
    expected = json.loads(HASHES_FILE.read_text(encoding="utf-8"))
    actual = {p.name: canonical_hash(p) for p in CONFIGS}
    changed = sorted(k for k in expected if k in actual and expected[k] != actual[k])
    missing = sorted(set(expected) - set(actual))
    new = sorted(set(actual) - set(expected))
    assert not changed and not missing and not new, (
        "Los JSON de config no se modifican desde este flujo. "
        f"Cambiados: {changed}; borrados: {missing}; nuevos: {new}. "
        "Si el dueño lo hizo a propósito: python tests/tools/update_config_hashes.py"
    )


@pytest.mark.parametrize("path", CONFIGS, ids=_ids(CONFIGS))
def test_json_02_carga(path):
    """T-JSON-02: cada config carga con load_sensors_config."""
    load_sensors_config(str(path))


@pytest.mark.parametrize("path", CONFIGS, ids=_ids(CONFIGS))
def test_json_03_coherencia(path):
    """T-JSON-03: nodos -> grupos existentes; variables de grupos existen; sin vars duplicadas."""
    cfg = load_sensors_config(str(path))
    known_vars = set(cfg.channel_to_var.values())
    assert len(known_vars) == len(cfg.sensors_channel), "hay variables duplicadas en sensors_channel"

    for node, group in cfg.output_nodes.items():
        assert group in cfg.composite_equations or group in cfg.process_equations, (
            f"{node} -> '{group}' no existe en composite_equations ni process_equations"
        )
        if group in cfg.composite_equations:
            for v in (x.strip() for x in group.split(",")):
                assert v in known_vars, f"variable '{v}' del grupo '{group}' no está en sensors_channel"


# JSON reales con un defecto conocido (el dueño decide si los corrige; este flujo NO los toca).
KNOWN_BAD_EQUATIONS = {
    "sensors_config_motrices.json":
        "B-27: composite_equations['p14_2'] = 'p12' usa una variable que no está en el grupo -> NameError en cada punto",
    "sensors_config_torques2.json":
        "B-28: composite_equations de p4t1, p6t1 y p6t2 son 'p4t2*2.20867' (copia) -> NameError; solo p4t2 sube datos",
}


def _eq_params():
    for p in CONFIGS:
        reason = KNOWN_BAD_EQUATIONS.get(p.name)
        marks = [pytest.mark.xfail(strict=True, reason=reason)] if reason else []
        yield pytest.param(p, id=p.name, marks=marks)


@pytest.mark.parametrize("path", list(_eq_params()))
def test_json_04_ecuaciones_compilan(path):
    """T-JSON-04: todas las ecuaciones compilan y se evalúan con 1.0 (tokens deduplicados)."""
    cfg = load_sensors_config(str(path))

    for group, eq in cfg.composite_equations.items():
        vars_ = [v.strip() for v in group.split(",")]
        func = compile_composite_equation(eq, vars_)
        func(**{v: 1.0 for v in vars_})

    for group, eq in cfg.process_equations.items():
        tokens = list(dict.fromkeys(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", eq)))
        func = eval(f"lambda {','.join(tokens)}: {eq}", {"__builtins__": {}})
        func(**{t: 1.0 for t in tokens})


@pytest.mark.parametrize("path", CONFIGS, ids=_ids(CONFIGS))
def test_json_05_avisos_informativos(path):
    """T-JSON-05: informe (no falla). B-11: minutes_back == 0. B-18: limit_values sin sensors_table."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    cfg = load_sensors_config(str(path))
    if cfg.options.minutes_back == 0:
        warnings.warn(f"{path.name}: minutes_back == 0 (B-11)")
    if raw.get("limit_values") and not raw.get("sensors_table"):
        warnings.warn(f"{path.name}: limit_values sin sensors_table; sus canales no alertan (B-18)")
    if "sensors_names" in raw:
        warnings.warn(f"{path.name}: usa la clave antigua 'sensors_names' (B-18)")
