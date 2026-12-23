"""transforms.py: funciones puras (T-TRF-*)."""
from __future__ import annotations

import math
import random

import pytest

from fakes import S, continuous
from sensorcloud.transforms import (
    _find_interval_by_tstart,
    apply_centered_moving_average,
    apply_interval_demeaning,
    apply_linear_calibration,
    compile_composite_equation,
    compute_interval_metrics_by_var,
    evaluate_composite_series,
    evaluate_process_series,
    split_into_intervals,
    summarize_intervals,
)

GAP = 60 * S


def _var(points):
    return {"timestamps": [t for t, _ in points], "values_dict": dict(points), "data_points": points}


# ---- T-TRF-01 ---------------------------------------------------------------

def test_trf_01_split_vacio_y_un_punto():
    assert split_into_intervals([], GAP) == []
    assert split_into_intervals([(0, 1.0)], GAP) == [[(0, 1.0)]]


def test_trf_01_gap_exacto_es_mismo_intervalo_y_gap_mas_uno_corta():
    assert len(split_into_intervals([(0, 1.0), (GAP, 2.0)], GAP)) == 1
    assert len(split_into_intervals([(0, 1.0), (GAP + 1, 2.0)], GAP)) == 2


# ---- T-TRF-02 ---------------------------------------------------------------

def test_trf_02_media_movil_rampa():
    pts = continuous(0, 10, 1.0, lambda i: i + 1)  # 1..10
    out = apply_centered_moving_average(pts, window=3, max_gap_ns=GAP)
    assert [v for _, v in out] == [2, 3, 4, 5, 6, 7, 8, 9]
    assert [t for t, _ in out] == [t for t, _ in pts[1:-1]]  # timestamps conservados


def test_trf_02_ventana_par_se_ajusta_y_menor_que_3_sube_a_3(capsys):
    pts = continuous(0, 10, 1.0, lambda i: i)
    assert len(apply_centered_moving_average(pts, window=4, max_gap_ns=GAP)) == 10 - 4  # -> 5
    assert len(apply_centered_moving_average(pts, window=1, max_gap_ns=GAP)) == 10 - 2  # -> 3


def test_trf_02_intervalo_corto_se_descarta_y_vacio():
    assert apply_centered_moving_average([], 5, GAP) == []
    pts = continuous(0, 4, 1.0)  # < ventana 5
    assert apply_centered_moving_average(pts, 5, GAP) == []


# ---- T-TRF-03 ---------------------------------------------------------------

def test_trf_03_demeaning_centra_cada_intervalo():
    iv1 = continuous(0, 5, 1.0, lambda i: 10 + i)              # 10..14 -> centro 12
    iv2 = continuous(1000 * S, 5, 1.0, lambda i: -3 + 2 * i)   # -3..5  -> centro 1
    out = apply_interval_demeaning(iv1 + iv2, GAP)
    assert len(out) == 10
    for chunk in (out[:5], out[5:]):
        vals = [v for _, v in chunk]
        assert max(vals) + min(vals) == pytest.approx(0)
    assert apply_interval_demeaning([], GAP) == []


# ---- T-TRF-04 ---------------------------------------------------------------

def test_trf_04_calibracion_lineal():
    data = {"c": [(1, 10.0), (2, 20.0)]}
    out = apply_linear_calibration(data, {"c": {"slope": 2.0, "offset": 1.0, "divisor": 4}})
    assert out["c"] == [(1, (2 * 10 + 1) / 4), (2, (2 * 20 + 1) / 4)]


def test_trf_04_divisor_cero_o_ausente_es_uno_y_canal_sin_calibracion():
    data = {"c": [(1, 10.0)], "d": [(1, 5.0)]}
    out = apply_linear_calibration(data, {"c": {"slope": 1.0, "offset": 0.0, "divisor": 0}})
    assert out["c"] == [(1, 10.0)]
    assert out["d"] == [(1, 5.0)]  # sin calibración -> sin cambios
    out = apply_linear_calibration({"c": [(1, 3.0)]}, {"c": {"slope": 1.0, "offset": 0.0}})
    assert out["c"] == [(1, 3.0)]


# ---- T-TRF-05 / 06 ----------------------------------------------------------

def test_trf_05_composite_solo_timestamps_comunes_ordenados():
    a = _var([(3, 1.0), (1, 2.0), (2, 3.0)])
    b = _var([(2, 10.0), (3, 20.0), (4, 30.0)])
    out = evaluate_composite_series({"a": a, "b": b}, ["a", "b"], "a + b")
    assert out == [(2, 13.0), (3, 21.0)]


def test_trf_05_division_por_cero_omite_solo_ese_punto(capsys):
    a = _var([(1, 1.0), (2, 1.0), (3, 1.0)])
    b = _var([(1, 1.0), (2, 0.0), (3, 2.0)])
    out = evaluate_composite_series({"a": a, "b": b}, ["a", "b"], "a / b")
    assert out == [(1, 1.0), (3, 0.5)]


def test_trf_05_sin_timestamps_comunes():
    a, b = _var([(1, 1.0)]), _var([(2, 1.0)])
    assert evaluate_composite_series({"a": a, "b": b}, ["a", "b"], "a+b") == []


def test_trf_06_eval_sin_builtins():
    f = compile_composite_equation("a + 1", ["a"])
    assert f(a=1) == 2
    bad = compile_composite_equation("__import__('os').getcwd()", ["a"])
    with pytest.raises(Exception):
        bad(a=1)
    with pytest.raises(Exception):
        compile_composite_equation("open('x')", ["a"])(a=1)


@pytest.mark.xfail(reason="B-22: composite que produce nan/inf se sube tal cual (decisión: filtrar + aviso)")
def test_trf_07_composite_no_devuelve_nan_ni_inf():
    a = _var([(1, 1.0), (2, 1.0)])
    out = evaluate_composite_series({"a": a}, ["a"], "a * 1e308 * 10")  # desborda a inf
    assert all(math.isfinite(v) for _, v in out)


# ---- T-TRF-08 ---------------------------------------------------------------

def test_trf_08_metricas_por_intervalo():
    iv1 = continuous(0, 5, 1.0, lambda i: [1, 5, 2, 9, 3][i])
    iv2 = continuous(1000 * S, 3, 1.0, lambda i: [-1, -4, 0][i])
    m = compute_interval_metrics_by_var({"a": _var(iv1 + iv2)}, GAP)["a"]
    assert len(m) == 2
    assert (m[0]["max"], m[0]["min"], m[0]["pp"], m[0]["prom"]) == (9, 1, 8, 5)
    assert (m[1]["max"], m[1]["min"], m[1]["pp"], m[1]["prom"]) == (0, -4, 4, -2)
    assert m[0]["tStart"] == 0 and m[0]["tEnd"] == 4 * S


# ---- T-TRF-09 ---------------------------------------------------------------

def test_trf_09_find_interval_casos_basicos():
    metrics = [{"tStart": t * S} for t in (0, 100, 200)]
    assert _find_interval_by_tstart(metrics, 100 * S, 5 * S) is metrics[1]
    assert _find_interval_by_tstart(metrics, 103 * S, 5 * S) is metrics[1]
    assert _find_interval_by_tstart(metrics, 150 * S, 5 * S) is None
    assert _find_interval_by_tstart([], 0, 5 * S) is None


def test_trf_09_find_interval_equivale_a_busqueda_lineal():
    rng = random.Random(1234)
    for _ in range(1000):
        starts = sorted(rng.sample(range(0, 10_000), rng.randint(1, 12)))
        metrics = [{"tStart": t * S} for t in starts]
        ts = rng.randint(-50, 10_050) * S
        tol = 5 * S
        got = _find_interval_by_tstart(metrics, ts, tol)
        best = min(metrics, key=lambda m: abs(m["tStart"] - ts))
        if abs(best["tStart"] - ts) > tol:
            assert got is None
        else:
            assert got is not None and abs(got["tStart"] - ts) == abs(best["tStart"] - ts)


# ---- T-TRF-11 / 12 ----------------------------------------------------------

def _metrics(tstart, pp, prom=0.0):
    return [{"tStart": tstart, "tEnd": tstart + 10, "max": prom + pp / 2, "min": prom - pp / 2,
             "pp": pp, "prom": prom, "start": tstart, "end": tstart + 10}]


def test_trf_11_process_une_variables_por_tstart_y_usa_el_del_principal():
    mbv = {"a": _metrics(100 * S, 4.0), "b": _metrics(102 * S, 10.0)}
    out = evaluate_process_series("a_PP", "a_PP + b_PP", "a", mbv)
    assert out == [(100 * S, 14.0)]


def test_trf_11_secundaria_fuera_de_tolerancia_descarta_el_intervalo():
    mbv = {"a": _metrics(100 * S, 4.0), "b": _metrics(120 * S, 10.0)}
    assert evaluate_process_series("a_PP", "a_PP + b_PP", "a", mbv) == []
    assert evaluate_process_series("a_PP", "a_PP", "z", mbv) == []  # principal sin datos


@pytest.mark.xfail(reason="B-13: tokens repetidos -> SyntaxError 'duplicate argument'")
def test_trf_12_tokens_repetidos():
    mbv = {"a": _metrics(0, 3.0)}
    assert evaluate_process_series("a_PP", "a_PP + a_PP", "a", mbv) == [(0, 6.0)]


# ---- T-TRF-13 ---------------------------------------------------------------

def test_trf_13_summarize_cuatro_puntos_por_intervalo_ordenados_sin_duplicados():
    iv1 = continuous(0, 100, 1.0, lambda i: math.sin(i / 7.0) + i * 0.001)
    iv2 = continuous(1000 * S, 50, 1.0, lambda i: -i * 0.5)
    summ = summarize_intervals(iv1 + iv2, GAP)
    ts = [t for t, _ in summ]
    assert ts == sorted(ts) and len(ts) == len(set(ts))
    s1 = [p for p in summ if p[0] < 1000 * S]
    s2 = [p for p in summ if p[0] >= 1000 * S]
    assert 1 <= len(s1) <= 4 and 1 <= len(s2) <= 4
    assert s1[0] == iv1[0] and s1[-1] == iv1[-1]
    assert max(v for _, v in s1) == max(v for _, v in iv1)
    assert min(v for _, v in s1) == min(v for _, v in iv1)
    # timestamps originales conservados
    assert set(summ) <= set(iv1 + iv2)


def test_trf_13_summarize_vacio_y_punto_unico():
    assert summarize_intervals([], GAP) == []
    assert summarize_intervals([(5, 1.0)], GAP) == [(5, 1.0)]


# ---- seno_process: escalado de amplitud conservando la media ----------------

def test_trf_20_amplitud_conserva_el_punto_medio_y_escala_extremos():
    from sensorcloud.transforms import apply_amplitude_scaling
    # (-60 + v) * 2.208 -> onda con max 30, min -10 => centro 10, semi-amplitud 20
    pts = [(i * S, v) for i, v in enumerate([10, 30, 10, -10, 10, 30, 10, -10])]
    out = apply_amplitude_scaling(pts, 0.5, GAP)
    vals = [v for _, v in out]
    assert max(vals) == 20 and min(vals) == 0 and (max(vals) + min(vals)) / 2 == 10
    assert [t for t, _ in out] == [t for t, _ in pts]
    amp = apply_amplitude_scaling(pts, 2, GAP)
    assert max(v for _, v in amp) == 50 and min(v for _, v in amp) == -30


def test_trf_21_factor_1_y_vacio_son_identidad():
    from sensorcloud.transforms import apply_amplitude_scaling
    pts = [(0, 1.0), (S, 5.0)]
    assert apply_amplitude_scaling(pts, 1, GAP) == pts
    assert apply_amplitude_scaling([], 0.5, GAP) == []


def test_trf_22_cada_intervalo_conserva_su_propia_media():
    from sensorcloud.transforms import apply_amplitude_scaling
    iv1 = [(i * S, v) for i, v in enumerate([-12, -8, -12, -8])]        # centro -10
    iv2 = [(1000 * S + i * S, v) for i, v in enumerate([48, 52, 48, 52])]  # centro 50
    out = apply_amplitude_scaling(iv1 + iv2, 0.5, GAP)
    assert [v for _, v in out[:4]] == [-11, -9, -11, -9]
    assert [v for _, v in out[4:]] == [49, 51, 49, 51]


def test_trf_23_intervalo_de_un_punto_no_cambia():
    from sensorcloud.transforms import apply_amplitude_scaling
    assert apply_amplitude_scaling([(0, 7.0)], 3, GAP) == [(0, 7.0)]


# ---------------------------------------------------------------------------
# drop_pending_points: mediciones pendientes del sensor real
# ---------------------------------------------------------------------------

def test_drop_pending_points_descarta_timestamp_repetido_y_punto_aislado():
    from sensorcloud.transforms import drop_pending_points

    S = 1_000_000_000
    good = [(i * S, float(i)) for i in range(10)]
    stacked = [(1_000 * S, 1.0), (1_000 * S, 2.0), (1_000 * S, 3.0)]  # varios puntos, 1 timestamp
    single = [(2_000 * S, 9.0)]                                       # un solo punto aislado
    clean, n_rep, n_single = drop_pending_points(good + stacked + single, 60 * S)
    assert clean == good
    assert (n_rep, n_single) == (1, 1)


def test_drop_pending_points_no_toca_datos_completos():
    from sensorcloud.transforms import drop_pending_points

    S = 1_000_000_000
    iv1 = [(i * S, 1.0) for i in range(5)]
    iv2 = [(1_000 * S + i * S, 2.0) for i in range(5)]
    clean, n_rep, n_single = drop_pending_points(iv2 + iv1, 60 * S)
    assert clean == iv1 + iv2 and (n_rep, n_single) == (0, 0)
    assert drop_pending_points([], 60 * S) == ([], 0, 0)
