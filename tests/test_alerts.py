"""alerts.py (T-ALR-*)."""
from __future__ import annotations

import pytest

from fakes import S, continuous
from sensorcloud import alerts
from sensorcloud.alerts import Violation, collect_violations, render_email_html, send_email, _fmt_peru
from sensorcloud.config import Credentials, SensorsConfig

CH = "x_ch1"


def _cfg(limit="50"):
    return SensorsConfig(
        limit_values={CH: limit},
        sensors_table={CH: {"nombre": "Polea 04", "lado": "derecha", "tipo": "flexión"}},
    )


def test_alr_01_intervalo_largo_sobre_el_limite_alerta():
    """Intervalo continuo de 30 min a 1 Hz, pp=100, límite 50 -> 1 violación con pp=100."""
    pts = continuous(0, 1800, 1.0, lambda i: 0.0)
    pts[300] = (300 * S, 60.0)
    pts[1200] = (1200 * S, -40.0)
    cfg = _cfg("50")
    v = collect_violations(cfg, CH, pts, set())  # se evalúa la serie COMPLETA, no el resumen
    assert len(v) == 1
    assert v[0].peak_to_peak == pytest.approx(100.0)
    assert v[0].t_start_ns == 0


def test_alr_02_dos_intervalos_cortos_solo_uno_sobre_el_limite():
    cfg = _cfg("50")
    iv1 = continuous(0, 40, 1.0, lambda i: 100.0 if i == 10 else 0.0)        # pp=100 (<1 min)
    iv2 = continuous(1000 * S, 40, 1.0, lambda i: 5.0 if i == 10 else 0.0)   # pp=5
    v = collect_violations(cfg, CH, iv1 + iv2, set())
    assert len(v) == 1 and v[0].t_start_ns == 0 and v[0].peak_to_peak == 100.0


def test_alr_03_pp_igual_al_limite_es_violacion():
    cfg = _cfg("10")
    pts = continuous(0, 40, 1.0, lambda i: 10.0 if i == 5 else 0.0)
    assert len(collect_violations(cfg, CH, pts, set())) == 1


def test_alr_03b_pp_menor_que_limite_no_alerta():
    cfg = _cfg("10.5")
    pts = continuous(0, 40, 1.0, lambda i: 10.0 if i == 5 else 0.0)
    assert collect_violations(cfg, CH, pts, set()) == []


@pytest.mark.parametrize("limit", [None, "-", "abc"])
def test_alr_05_limite_ausente_guion_o_invalido(limit, capsys):
    cfg = SensorsConfig(limit_values={} if limit is None else {CH: limit},
                        sensors_table={CH: {"nombre": "n", "lado": "l", "tipo": "t"}})
    warned: set = set()
    pts = [(0, 0.0), (S, 100.0)]
    assert collect_violations(cfg, CH, pts, warned) == []
    assert collect_violations(cfg, CH, pts, warned) == []
    out = capsys.readouterr().out
    assert out.count(CH) == 1, "debe avisar UNA sola vez por canal"


@pytest.mark.parametrize("table", [{}, {CH: "texto"}, {CH: {"nombre": "n"}}])
def test_alr_05_sensors_table_ausente_o_incompleta(table, capsys):
    cfg = SensorsConfig(limit_values={CH: "1"}, sensors_table=table)
    warned: set = set()
    assert collect_violations(cfg, CH, [(0, 0.0), (S, 100.0)], warned) == []
    collect_violations(cfg, CH, [(0, 0.0), (S, 100.0)], warned)
    assert capsys.readouterr().out.count("sensors_table") == 1


def test_alr_05_serie_vacia():
    assert collect_violations(_cfg(), CH, [], set()) == []


@pytest.mark.xfail(reason="B-22: _fmt_num lanza ValueError/OverflowError con nan/inf")
@pytest.mark.parametrize("pp", [float("nan"), float("inf")])
def test_alr_06_render_con_nan_o_inf(pp):
    v = Violation(CH, "n", "l", "t", 1.0, pp, 0)
    assert "<table" in render_email_html([v])


def test_alr_06_render_normal_y_hora_peru():
    assert _fmt_peru(0) == "1969-12-31 19:00:00"
    v = Violation(CH, "Polea 04", "derecha", "flexión", 50.0, 100.5, 0)
    html = render_email_html([v])
    assert "Polea 04" in html and "100.5" in html and "1969-12-31 19:00:00" in html


# ---- send_email -------------------------------------------------------------

def _creds(**kw):
    base = dict(api_key_source="s", api_key_dest="d", source_device="S", dest_device="D",
                brevo_api_key="bk", brevo_sender_email="a@x.com", alert_recipients=["u@x.com"])
    base.update(kw)
    return Credentials(**base)


class _Resp:
    def __init__(self, code):
        self.status_code, self.text = code, ""


@pytest.fixture
def post(monkeypatch):
    calls = {"n": 0, "codes": []}

    def fake_post(url, json=None, headers=None, timeout=None):
        calls["n"] += 1
        code = calls["codes"].pop(0) if calls["codes"] else 201
        calls["last"] = (url, json, headers)
        return _Resp(code)

    monkeypatch.setattr(alerts.requests, "post", fake_post)
    return calls


V = [Violation(CH, "n", "l", "t", 1.0, 2.0, 0)]


def test_alr_07_exito_una_llamada(post):
    assert send_email(_creds(), V) is True
    assert post["n"] == 1
    url, payload, headers = post["last"]
    assert payload["to"] == [{"email": "u@x.com"}] and headers["api-key"] == "bk"


def test_alr_07_sin_violaciones_no_llama(post):
    assert send_email(_creds(), []) is False and post["n"] == 0


@pytest.mark.parametrize("kw", [{"brevo_api_key": None}, {"brevo_sender_email": None}, {"alert_recipients": []}])
def test_alr_07_faltan_datos_no_llama_a_la_red(post, kw):
    assert send_email(_creds(**kw), V) is False and post["n"] == 0


def test_alr_07_500_reintenta_y_falla(post):
    post["codes"] = [500] * 10
    assert send_email(_creds(), V) is False
    assert post["n"] == alerts.MAX_INTENTOS + 1


@pytest.mark.xfail(reason="B-21: reintenta también ante 4xx (400 nunca se arregla reintentando)")
def test_alr_07_400_no_reintenta(post):
    post["codes"] = [400] * 10
    assert send_email(_creds(), V) is False
    assert post["n"] == 1


def test_alr_08_process_violations_usa_valor_absoluto():
    from sensorcloud.pipeline import _collect_process_violations

    cfg = _cfg("5")
    out = _collect_process_violations(cfg, CH, [(1, -7.0), (2, 3.0), (3, 5.0)], set())
    assert [(v.t_start_ns, v.peak_to_peak) for v in out] == [(1, 7.0), (3, 5.0)]
