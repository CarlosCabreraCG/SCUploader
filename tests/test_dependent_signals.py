"""dependent_signals: completar intervalos vacíos de una señal con su hermana de otra fuente."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import main

from fakes import S, T0, FakeClient, continuous, simple_config, with_gaps, write_config
from sensorcloud.config import load_sensors_config
from sensorcloud.pipeline import transfer_complex_data_between_devices
from sensorcloud.transforms import fill_missing_intervals

GAP = 60 * S
N = 100  # 3.125 s a 32 Hz
DT = 1 / 32


def burst(t0, fn=lambda i: float(i)):
    return continuous(t0, N, DT, fn)


def _cfg(tmp_path, name, **kw):
    return load_sensors_config(str(write_config(tmp_path, simple_config(**kw), name=name)))


def provider_cfg(tmp_path):
    """Fuente 'motrices': canal 2_ch1 -> p13 (divisor 5)."""
    return _cfg(tmp_path, "mot.json",
                sensors_channel={"2_ch1": {"var": "p13", "slope": 1.0, "offset": 0.0, "divisor": 5}},
                composite_equations={"p13": "p13"},
                output_nodes={"P13_ch1": "p13"})


def cola_cfg(tmp_path):
    """Fuente 'cola': canal 3_ch1 -> p1."""
    return _cfg(tmp_path, "cola.json",
                sensors_channel={"3_ch1": {"var": "p1", "slope": 1.0, "offset": 0.0, "divisor": 1}},
                composite_equations={"p1": "p1"},
                output_nodes={"P1_ch1": "p1"})


def consumer_cfg(tmp_path, eq="p13*0.52+22.655"):
    """Fuente 'cabeza': canal 1_ch1 -> p8. Declara cómo completar su propia p8."""
    return _cfg(tmp_path, "cab.json",
                sensors_channel={"1_ch1": {"var": "p8", "slope": 1.0, "offset": 0.0, "divisor": 5}},
                composite_equations={"p8": "p8"},
                output_nodes={"P8_ch1": "p8"},
                dependent_signals={"p8": eq})


def run(cfg, source, dest, shared):
    return transfer_complex_data_between_devices(
        source, dest, cfg, minutes_back=120, save_to_store=False, shared_signals=shared)


def joint(*runs):
    """Simula main.py: planifica con todas las configs y ejecuta en el orden resultante."""
    profiles = [(SimpleNamespace(config_file=f"c{i}"), cfg) for i, (cfg, _) in enumerate(runs)]
    shared, ordered = main._plan_dependent_signals(profiles)
    src_by_cfg = {id(cfg): src for cfg, src in runs}
    dest = FakeClient("DEST")
    for _, cfg in ordered:
        run(cfg, src_by_cfg[id(cfg)], dest, shared)
    return dest


A, B, C = T0 - 3600 * S, T0 - 1800 * S, T0 - 60 * S
P8_RAW = with_gaps(burst(A, lambda i: 1.0), burst(C, lambda i: 3.0))  # falta B


def test_fill_unit_solo_intervalos_vacios():
    target = burst(A)[:10]  # intervalo A parcial: se respeta
    sibling = with_gaps(burst(A, lambda i: 99.0), burst(B, lambda i: 7.0))
    out, n = fill_missing_intervals(target, sibling, GAP)
    assert n == 1
    assert out == sorted(target + burst(B, lambda i: 7.0))


def test_fill_unit_sin_hermana_no_cambia():
    target = burst(A)
    assert fill_missing_intervals(target, [], GAP) == (target, 0)


def _check_p8(up, expected_b):
    got_b = [p for p in up if B <= p[0] < B + 10 * S]
    assert [t for t, _ in got_b] == [t for t, _ in expected_b]
    assert [v for _, v in got_b] == pytest.approx([v for _, v in expected_b])
    assert [p for p in up if p[0] < B] == [(t, v / 5) for t, v in burst(A, lambda i: 1.0)]
    assert [p for p in up if p[0] >= C] == [(t, v / 5) for t, v in burst(C, lambda i: 3.0)]


def test_descarga_conjunta_completa_p8(tmp_path, frozen_now):
    frozen_now(T0)
    p13_raw = with_gaps(burst(A, lambda i: 10.0 + i), burst(B, lambda i: 20.0 + i), burst(C, lambda i: 30.0 + i))
    # cabeza primero en el .env: el plan la mueve al final
    dest = joint((consumer_cfg(tmp_path), FakeClient("CAB", source={("1", "ch1"): P8_RAW})),
                 (provider_cfg(tmp_path), FakeClient("MOT", source={("2", "ch1"): p13_raw})))
    _check_p8(dest.uploaded[("P8", "ch1")],
              [(t, (v / 5) * 0.52 + 22.655) for t, v in burst(B, lambda i: 20.0 + i)])


def test_descarga_conjunta_var_de_tercera_fuente_con_random(tmp_path, frozen_now):
    """Caso chinalco: la ecuación vive en cabeza, usa p1 (cola) y completa p8."""
    frozen_now(T0)
    p1_raw = with_gaps(burst(A), burst(B, lambda i: 100.0 + i), burst(C))
    dest = joint((cola_cfg(tmp_path), FakeClient("COLA", source={("3", "ch1"): p1_raw})),
                 (consumer_cfg(tmp_path, "p1*0.50+78+random.uniform(0, 1)"),
                  FakeClient("CAB", source={("1", "ch1"): P8_RAW})),
                 (provider_cfg(tmp_path),
                  FakeClient("MOT", source={("2", "ch1"): burst(A)})))
    up = dest.uploaded[("P8", "ch1")]
    got_b = [p for p in up if B <= p[0] < B + 10 * S]
    base = [(100.0 + i) * 0.5 + 78 for i in range(N)]
    noise = [v - b for (_, v), b in zip(got_b, base)]
    assert len(got_b) == N
    assert all(0 <= x <= 1 for x in noise)
    assert len(set(noise)) > 1  # un random distinto por punto
    assert len(up) == 3 * N


def test_sin_shared_no_completa(tmp_path, frozen_now):
    frozen_now(T0)
    dest = FakeClient("DEST")
    run(consumer_cfg(tmp_path), FakeClient("CAB", source={("1", "ch1"): burst(A)}), dest, None)
    assert len(dest.uploaded[("P8", "ch1")]) == N


def test_sin_la_fuente_objetivo_no_hay_plan(tmp_path, capsys):
    profiles = [(SimpleNamespace(config_file="c0"), cola_cfg(tmp_path)),
                (SimpleNamespace(config_file="c1"), consumer_cfg(tmp_path, "p99*2"))]
    shared, _ = main._plan_dependent_signals(profiles)
    assert shared is None
    assert "se ignora" in capsys.readouterr().out


def test_p8_sin_ningun_dato_se_completa_entero(tmp_path, frozen_now):
    frozen_now(T0)
    dest = joint((provider_cfg(tmp_path), FakeClient("MOT", source={("2", "ch1"): burst(A)})),
                 (consumer_cfg(tmp_path), FakeClient("CAB", source={})))
    assert len(dest.uploaded[("P8", "ch1")]) == N


@pytest.mark.parametrize("eq", ["p13*2+rand(-1, 1)", "random.uniform(0, 1)*p13", "p1 + p13"])
def test_validacion_ok(tmp_path, eq):
    consumer_cfg(tmp_path, eq)


@pytest.mark.parametrize("deps, msg", [
    ({"p99": "p13*2"}, "no está en sensors_channel"),
    ({"p8": "p8*2"}, "propia variable"),
    ({"p8": "3+rand(0,1)"}, "ninguna variable"),
    ({"p8": "p13*("}, "inválida"),
    ({"p8": "p13+random.gauss(0,1)"}, "no se puede evaluar"),
    ({"p8": "p13+open(1)"}, "no se puede evaluar"),
])
def test_validacion_error(tmp_path, deps, msg):
    with pytest.raises(ValueError, match=msg):
        _cfg(tmp_path, "bad.json",
             sensors_channel={"1_ch1": {"var": "p8", "slope": 1.0, "offset": 0.0, "divisor": 5}},
             composite_equations={"p8": "p8"}, output_nodes={"P8_ch1": "p8"},
             dependent_signals=deps)
