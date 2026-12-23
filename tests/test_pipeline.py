"""pipeline.py con clientes falsos (T-PIP-*, T-ALR-04)."""
from __future__ import annotations

import csv
import math

import pytest

from fakes import S, T0, FakeClient, continuous, simple_config, with_gaps, write_config
from sensorcloud import datastore
from sensorcloud.config import load_sensors_config
from sensorcloud.pipeline import transfer_complex_data_between_devices
from sensorcloud.transforms import apply_centered_moving_average, summarize_intervals

GAP = 60 * S
OUT = ("OUT", "ch1")


def make_cfg(tmp_path, **kw):
    return load_sensors_config(str(write_config(tmp_path, simple_config(**kw))))


def run(cfg, source, dest, simple=None, **kw):
    kw.setdefault("minutes_back", 60)
    kw.setdefault("save_to_store", False)
    kw.setdefault("upload_to_simple", simple is not None)
    return transfer_complex_data_between_devices(source, dest, cfg, dest_client_simple=simple, **kw)


def src_with(points, key=("1", "ch1")):
    return FakeClient("SRC", source={key: points})


def vals(points):
    return [round(v, 6) for _, v in points]


# ---- T-PIP-01 / 02 ----------------------------------------------------------

def test_pip_01_composite_basico_con_calibracion(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path, sensors_channel={"1_ch1": {"var": "a", "slope": 2.0, "offset": 1.0, "divisor": 4}})
    raw = continuous(T0 - 600 * S, 10, 1.0, lambda i: 10.0 + i)
    dest = FakeClient("DEST")
    run(cfg, src_with(raw), dest)
    expected = [(t, ((2 * v + 1) / 4) * 2) for t, v in raw]
    assert dest.uploaded[OUT] == expected
    assert list(dest.uploaded) == [OUT]


def test_pip_02_solo_simple_recibe_el_resumen(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    raw = with_gaps(continuous(T0 - 1800 * S, 100, 1.0, lambda i: i % 13),
                    continuous(T0 - 900 * S, 100, 1.0, lambda i: -(i % 7)))
    simple = FakeClient("SIMPLE")
    run(cfg, src_with(raw), None, simple, upload_to_dest=False)
    full = [(t, v * 2) for t, v in raw]
    assert simple.uploaded[OUT] == summarize_intervals(full, GAP)


def test_pip_02b_completo_y_simple_a_la_vez(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    raw = continuous(T0 - 600 * S, 50, 1.0, lambda i: (i * 7) % 11)
    dest, simple = FakeClient("D"), FakeClient("S")
    run(cfg, src_with(raw), dest, simple)
    assert len(dest.uploaded[OUT]) == 50
    assert 1 <= len(simple.uploaded[OUT]) <= 4


# ---- T-PIP-03 / 04 ----------------------------------------------------------

def test_pip_03_export_csv(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    raw = continuous(T0 - 600 * S, 30, 1.0, lambda i: i)
    run(cfg, src_with(raw), FakeClient("D"), FakeClient("S"), export_csv=True,
        csv_output_dir=str(tmp_path / "csv"))
    runs = list((tmp_path / "csv").glob("ejecucion_*"))
    assert len(runs) == 1
    assert (runs[0] / "OUT_ch1.csv").exists() and (runs[0] / "OUT_ch1__simple.csv").exists()
    rows = [r for r in csv.reader((runs[0] / "OUT_ch1.csv").open()) if r and not r[0].startswith("#")]
    assert rows[0] == ["timestamp_ns", "timestamp_iso", "valor"] and len(rows) == 31


def test_pip_04_datastore_sin_duplicados(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    raw = continuous(T0 - 600 * S, 30, 1.0, lambda i: i)
    data_dir = str(tmp_path / "data")
    for _ in range(2):
        run(cfg, src_with(raw), FakeClient("D"), save_to_store=True, data_dir=data_dir)
    assert len(datastore.load_points("OUT_ch1", data_dir=data_dir)) == 30
    assert datastore.list_channels(data_dir) == ["OUT_ch1"]


# ---- T-PIP-05/06/07: dos ejecuciones --fromlastpoint sobre un intervalo que cruza la frontera ----

def _fn(i):
    return math.sin(2 * math.pi * i / 700.0) * (1 + i / 10_000.0)


def _two_runs(cfg, clock, dest, simple=None):
    """Datos continuos 0..1000 s desde B. Ejecución 1 en B+500 s; ejecución 2 en B+1000 s."""
    B = T0
    src = src_with(continuous(B, 1001, 1.0, _fn))
    for now in (B + 500 * S, B + 1000 * S):
        clock(now)
        run(cfg, src, dest, simple, from_last_point=True, minutes_back=60)
    return B


@pytest.mark.xfail(reason="B-09: --fromlastpoint corta el intervalo -> el resumen incluye extremos falsos en la frontera")
def test_pip_05_simple_no_inventa_extremos_en_la_frontera(tmp_path, frozen_now):
    cfg = make_cfg(tmp_path)
    dest, simple = FakeClient("D"), FakeClient("S")
    B = _two_runs(cfg, frozen_now, dest, simple)
    full = [(B + int(i * S), _fn(i) * 2) for i in range(1001)]
    allowed = {t for t, _ in summarize_intervals(full, GAP)}
    got = {t for t, _ in simple.uploaded.get(OUT, [])}
    assert got <= allowed, f"puntos del resumen que no son extremos del intervalo real: {sorted((got - allowed))}"


@pytest.mark.xfail(reason="B-09: process_equations emite métricas de un intervalo parcial (y uno nuevo por ventana)")
def test_pip_06_process_un_punto_por_intervalo_real(tmp_path, frozen_now):
    cfg = make_cfg(tmp_path, composite_equations={}, process_equations={"a_PP": "a_PP"},
                   output_nodes={"OUT_ch1": "a_PP"})
    dest = FakeClient("D")
    B = _two_runs(cfg, frozen_now, dest)
    series = [_fn(i) for i in range(1001)]
    true_pp = max(series) - min(series)
    got = dest.uploaded.get(OUT, [])
    assert {t for t, _ in got} <= {B}, "solo puede haber un punto: el tStart real del intervalo"
    assert all(v == pytest.approx(true_pp, rel=1e-5) for _, v in got), "pp debe ser el del intervalo completo"


@pytest.mark.xfail(reason="B-12: media móvil + --fromlastpoint pierde puntos en el borde entre ejecuciones")
def test_pip_07_media_movil_sin_huecos(tmp_path, frozen_now):
    cfg = make_cfg(tmp_path, options={"moving_average": True, "ma_window": 5})
    dest = FakeClient("D")
    B = _two_runs(cfg, frozen_now, dest)
    full = [(B + int(i * S), _fn(i) * 2) for i in range(1001)]
    expected = apply_centered_moving_average(full, 5, GAP)
    got = sorted(dest.uploaded[OUT])
    assert [t for t, _ in got] == [t for t, _ in expected]
    assert vals(got) == vals(expected)


# ---- T-PIP-09 / 11 / 12 / 13 / 14 -------------------------------------------

def test_pip_09_minutes_back_cero_con_destino_vacio_no_sube_nada(tmp_path, frozen_now):
    """Caracteriza B-11: con minutes_back=0 y un canal vacío, --fromlastpoint nunca arranca."""
    frozen_now(T0)
    cfg = make_cfg(tmp_path, options={"minutes_back": 0})
    dest = FakeClient("D")
    run(cfg, src_with(continuous(T0 - 600 * S, 100)), dest, from_last_point=True, minutes_back=None)
    assert dest.upload_calls == []


def test_pip_11_variable_sin_datos_no_sube_ni_falla(tmp_path, frozen_now, capsys):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    dest = FakeClient("D")
    run(cfg, FakeClient("SRC"), dest)
    assert dest.upload_calls == []
    assert "Faltan datos" in capsys.readouterr().out


def test_pip_12_grupo_inexistente_se_avisa_y_el_resto_sigue(tmp_path, frozen_now, capsys):
    frozen_now(T0)
    cfg = make_cfg(tmp_path, output_nodes={"OUT_ch1": "a", "BAD_ch1": "zz"})
    dest = FakeClient("D")
    run(cfg, src_with(continuous(T0 - 600 * S, 10)), dest)
    assert list(dest.uploaded) == [OUT]
    assert "BAD_ch1" in capsys.readouterr().out


def test_pip_13_idempotencia_fromlastpoint(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    src = src_with(continuous(T0 - 600 * S, 601, 1.0, lambda i: i % 9))
    dest = FakeClient("D")
    run(cfg, src, dest, from_last_point=True)
    n_calls = len(dest.upload_calls)
    assert n_calls == 1
    run(cfg, src, dest, from_last_point=True)
    assert len(dest.upload_calls) == n_calls, "sin datos nuevos no debe subirse nada"


def test_pip_13b_fromlastpoint_sube_solo_lo_nuevo(tmp_path, frozen_now):
    cfg = make_cfg(tmp_path)
    src = src_with(continuous(T0 - 600 * S, 601, 1.0, lambda i: i))
    dest = FakeClient("D")
    frozen_now(T0 - 300 * S)
    run(cfg, src, dest, from_last_point=True)
    frozen_now(T0)
    run(cfg, src, dest, from_last_point=True)
    ts = [t for t, _ in dest.uploaded[OUT]]
    assert ts == sorted(set(ts)), "sin duplicados ni desorden entre ejecuciones"
    assert len(ts) == 601


def test_pip_14_varias_fuentes_mismo_destino(tmp_path, frozen_now):
    frozen_now(T0)
    cfg1 = make_cfg(tmp_path, output_nodes={"AAA_ch1": "a"})
    cfg2 = make_cfg(tmp_path, output_nodes={"BBB_ch1": "a"})
    dest = FakeClient("D")
    # 2 puntos por fuente: un intervalo de un solo punto es una medición pendiente y se descarta
    run(cfg1, src_with([(T0 - 11 * S, 1.0), (T0 - 10 * S, 1.0)]), dest)
    run(cfg2, src_with([(T0 - 11 * S, 5.0), (T0 - 10 * S, 5.0)]), dest)
    assert dest.uploaded[("AAA", "ch1")] == [(T0 - 11 * S, 2.0), (T0 - 10 * S, 2.0)]
    assert dest.uploaded[("BBB", "ch1")] == [(T0 - 11 * S, 10.0), (T0 - 10 * S, 10.0)]


# ---- T-ALR-04: alertas de punta a punta ------------------------------------

def _alert_cfg(tmp_path):
    return make_cfg(
        tmp_path,
        composite_equations={"a": "a"},
        limit_values={"OUT_ch1": "50"},
        sensors_table={"OUT_ch1": {"nombre": "Polea 04", "lado": "derecha", "tipo": "flexión"}},
    )


def test_alr_04_intervalo_corto_sobre_el_limite_llega_a_la_lista(tmp_path, frozen_now):
    frozen_now(T0)
    raw = continuous(T0 - 300 * S, 40, 1.0, lambda i: 100.0 if i == 10 else 0.0)  # <1 min
    v = run(_alert_cfg(tmp_path), src_with(raw), FakeClient("D"), FakeClient("S"), check_limits=True)
    assert len(v) == 1 and v[0].sensor_name == "Polea 04" and v[0].peak_to_peak == 100.0


def test_alr_04_intervalo_largo_sobre_el_limite_llega_a_la_lista(tmp_path, frozen_now):
    frozen_now(T0)
    raw = continuous(T0 - 3600 * S, 1800, 1.0, lambda i: 60.0 if i == 300 else (-40.0 if i == 1200 else 0.0))
    v = run(_alert_cfg(tmp_path), src_with(raw), FakeClient("D"), FakeClient("S"), check_limits=True)
    assert len(v) == 1 and v[0].peak_to_peak == pytest.approx(100.0)


def test_alr_04_check_limits_falso_no_evalua(tmp_path, frozen_now):
    frozen_now(T0)
    raw = continuous(T0 - 300 * S, 40, 1.0, lambda i: 100.0 if i == 10 else 0.0)
    assert run(_alert_cfg(tmp_path), src_with(raw), FakeClient("D"), FakeClient("S"), check_limits=False) == []


# ---- seno_process -----------------------------------------------------------

def test_pip_20_seno_process_atenua_conservando_la_media(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path, composite_equations={"a": "(a + 60) * 2.208"}, seno_process={"a": 0.5})
    # a oscila entre -70 y -50 (centro -60) -> tras la ecuación: -22.08..22.08 -> centro 0
    raw = continuous(T0 - 600 * S, 40, 1.0, lambda i: -60 + (10 if i % 4 == 1 else -10 if i % 4 == 3 else 0))
    dest = FakeClient("D")
    run(cfg, src_with(raw), dest)
    vals = [v for _, v in dest.uploaded[OUT]]
    assert abs(max(vals) - 11.04) < 1e-9 and abs(min(vals) + 11.04) < 1e-9


def test_pip_21_sin_seno_process_no_cambia_nada(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    raw = continuous(T0 - 600 * S, 10, 1.0, lambda i: i)
    dest = FakeClient("D")
    run(cfg, src_with(raw), dest)
    assert dest.uploaded[OUT] == [(t, v * 2) for t, v in raw]


# ---- ventana minutes_back / minutes_back_end (ambos medidos desde ahora) -----

MIN = 60 * S


def test_pip_30_ventana_es_desde_ahora_menos_mb_hasta_ahora_menos_mbe(tmp_path, frozen_now):
    """minutes_back=1000, minutes_back_end=960 -> [ahora-1000min, ahora-960min] = 40 minutos."""
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    src = src_with(continuous(T0 - 1100 * MIN, 10, 1.0))
    run(cfg, src, FakeClient("D"), minutes_back=1000, minutes_back_end=960)
    _, _, start, end = src.download_calls[0]
    assert (start, end) == (T0 - 1000 * MIN, T0 - 960 * MIN)


def test_pip_31_ventana_desde_options_del_json(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path, options={"minutes_back": 1000, "minutes_back_end": 960})
    src = src_with(continuous(T0 - 1100 * MIN, 10, 1.0))
    run(cfg, src, FakeClient("D"), minutes_back=None)
    _, _, start, end = src.download_calls[0]
    assert end - start == 40 * MIN and end == T0 - 960 * MIN


def test_pip_32_minutes_back_end_cero_llega_hasta_ahora(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    src = src_with(continuous(T0 - 100 * MIN, 10, 1.0))
    run(cfg, src, FakeClient("D"), minutes_back=60, minutes_back_end=0)
    _, _, start, end = src.download_calls[0]
    assert (start, end) == (T0 - 60 * MIN, T0)


def test_pip_33_minutes_back_menor_que_end_es_error(tmp_path, frozen_now):
    frozen_now(T0)
    cfg = make_cfg(tmp_path)
    with pytest.raises(ValueError, match="minutes_back"):
        run(cfg, src_with([]), FakeClient("D"), minutes_back=900, minutes_back_end=960)


def test_pip_orden_calibracion_composite_seno(tmp_path, frozen_now):
    """Orden fijo: sensors_channel (slope/offset/divisor) -> composite_equations -> seno_process.

    Con una ecuación NO lineal (a*a) cada orden distinto da un resultado distinto, así que el
    test falla si alguna etapa se aplica en otro orden.
    """
    frozen_now(T0)
    cfg = make_cfg(
        tmp_path,
        sensors_channel={"1_ch1": {"var": "a", "slope": 2.0, "offset": 1.0, "divisor": 4}},
        composite_equations={"a": "a * a + 3"},
        seno_process={"a": 0.5},
    )
    raw = continuous(T0 - 600 * S, 20, 1.0, lambda i: float(i) - 7.0)
    dest = FakeClient("DEST")
    run(cfg, src_with(raw), dest)

    cal = [(2.0 * v + 1.0) / 4 for _, v in raw]          # 1) sensors_channel
    comp = [c * c + 3 for c in cal]                      # 2) composite_equations
    centro = (max(comp) + min(comp)) / 2
    esperado = [centro + 0.5 * (c - centro) for c in comp]  # 3) seno_process
    got = [v for _, v in dest.uploaded[("OUT", "ch1")]]
    assert got == pytest.approx(esperado, abs=1e-5)

    # control: seno antes que composite daría otra cosa (el test distingue los órdenes)
    c_cal = (max(cal) + min(cal)) / 2
    alterno = [(c_cal + 0.5 * (c - c_cal)) ** 2 + 3 for c in cal]
    assert got != pytest.approx(alterno, abs=1e-3)
