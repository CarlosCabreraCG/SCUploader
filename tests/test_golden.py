"""Tests de caracterización (golden) sobre TODOS los config/*.json reales.

Congelan lo que el código produce HOY con series sintéticas. Una corrección de
bug solo puede cambiar los golden que ese bug explica. Para regenerar (solo en
el commit que corrige un bug, explicándolo en el mensaje):

    python -m pytest tests/test_golden.py --update-golden

Escenarios (ventana fija minutes_back=60, reloj congelado):
  S1: solo destino completo
  S2: completo + simple
  S3: completo + simple + check_limits (violaciones)

Por tamaño se guarda un resumen por canal (n, sha1 de los puntos, extremos),
no los miles de puntos.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import pytest

from fakes import S, T0, FakeClient, synthetic_channel
from sensorcloud.client import parse_channel_path
from sensorcloud.config import load_sensors_config
from sensorcloud.pipeline import transfer_complex_data_between_devices

pytestmark = pytest.mark.golden

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = sorted((ROOT / "config").glob("*.json"))
GOLDEN_DIR = ROOT / "tests" / "golden"

SCENARIOS = {
    "S1": dict(upload_to_dest=True, upload_to_simple=False, check_limits=False),
    "S2": dict(upload_to_dest=True, upload_to_simple=True, check_limits=False),
    "S3": dict(upload_to_dest=True, upload_to_simple=True, check_limits=True),
}


def _fmt(v: float) -> str:
    return "nan" if math.isnan(v) else f"{v:.6f}"


def _digest(points) -> dict:
    rel = [(int(t - T0) // S, v) for t, v in points]
    text = ";".join(f"{t}:{_fmt(v)}" for t, v in rel)
    finite = [v for _, v in rel if math.isfinite(v)]
    return {
        "n": len(rel),
        "sha1": hashlib.sha1(text.encode()).hexdigest(),
        "first": [rel[0][0], _fmt(rel[0][1])] if rel else None,
        "last": [rel[-1][0], _fmt(rel[-1][1])] if rel else None,
        "min": _fmt(min(finite)) if finite else None,
        "max": _fmt(max(finite)) if finite else None,
    }


def _run(path: Path, scenario: str, clock) -> dict:
    clock(T0)
    cfg = load_sensors_config(str(path))
    source = {}
    for i, ch in enumerate(sorted(cfg.sensors_channel)):
        source[parse_channel_path(ch)] = synthetic_channel(T0, phase=i * 0.7)
    src, dest, simple = FakeClient("SRC", source=source), FakeClient("D"), FakeClient("S")
    opts = SCENARIOS[scenario]
    violations = transfer_complex_data_between_devices(
        src, dest, cfg,
        minutes_back=60, minutes_back_end=0, save_to_store=False,
        dest_client_simple=simple if opts["upload_to_simple"] else None,
        **opts,
    )
    return {
        "dest": {f"{s}_{c}": _digest(p) for (s, c), p in sorted(dest.uploaded.items())},
        "simple": {f"{s}_{c}": _digest(p) for (s, c), p in sorted(simple.uploaded.items())},
        "violations": sorted(
            [v.sensor_key, round(v.peak_to_peak, 6), int(v.t_start_ns - T0) // S] for v in violations
        ),
    }


@pytest.mark.parametrize("scenario", list(SCENARIOS))
@pytest.mark.parametrize("path", CONFIGS, ids=[p.stem for p in CONFIGS])
def test_golden(path, scenario, frozen_now, update_golden, capsys):
    actual = _run(path, scenario, frozen_now)
    capsys.readouterr()  # descarta el ruido de los print del pipeline
    golden = GOLDEN_DIR / f"{path.stem}__{scenario}.json"
    text = json.dumps(actual, indent=1, sort_keys=True) + "\n"

    if update_golden:
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        golden.write_text(text, encoding="utf-8")
        return

    assert golden.exists(), f"falta {golden.name}: genera con --update-golden (ver docstring)"
    expected = json.loads(golden.read_text(encoding="utf-8"))
    assert json.loads(text) == expected, (
        f"{golden.name}: la salida cambió. Si es por un bug corregido, regenera con --update-golden "
        "y explícalo en el commit; si no, es una regresión."
    )
