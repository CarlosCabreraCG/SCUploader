"""SensorCloudClient con HTTP simulado (T-CLT-*)."""
from __future__ import annotations

import http.client

import pytest

from fakes import FakeConn, FakeResponse, decode_upload_body, xdr_auth_body, xdr_points_body
from sensorcloud.client import SensorCloudClient, SensorCloudError, parse_channel_path


def _client(monkeypatch, responses, authenticated=True):
    conn = FakeConn(responses)
    monkeypatch.setattr(SensorCloudClient, "_get_connection", lambda self, server=None: conn)
    c = SensorCloudClient("DEV1", "SECRET-API-KEY")
    if authenticated:
        c.is_authenticated, c.auth_token, c.server = True, "TOK", "srv.example.com"
    return c, conn


# ---- T-CLT-01 ---------------------------------------------------------------

def test_clt_01_authenticate_ok(monkeypatch, capsys):
    c, conn = _client(monkeypatch, [FakeResponse(200, xdr_auth_body("TK", "srv9"))], authenticated=False)
    assert c.authenticate() is True
    assert (c.auth_token, c.server, c.is_authenticated) == ("TK", "srv9", True)
    assert "SECRET-API-KEY" in conn.requests[0]["url"]  # viaja en la URL (así lo exige la API)
    assert "SECRET-API-KEY" not in capsys.readouterr().out  # pero nunca se imprime


def test_clt_01_authenticate_401(monkeypatch, capsys):
    c, _ = _client(monkeypatch, [FakeResponse(401, b"bad key")], authenticated=False)
    with pytest.raises(SensorCloudError, match="401"):
        c.authenticate()
    assert "SECRET-API-KEY" not in capsys.readouterr().out


def test_clt_01_sin_autenticar_lanza():
    with pytest.raises(RuntimeError, match="autentica"):
        SensorCloudClient("D", "K").download_data_xdr("s", "c", 0, 1)


# ---- T-CLT-02 / 03 ----------------------------------------------------------

def test_clt_02_download_n_puntos(monkeypatch):
    pts = [(1_000_000_000 * i, i * 1.5) for i in range(1, 4)]
    c, conn = _client(monkeypatch, [FakeResponse(200, xdr_points_body(pts))])
    assert c.download_data_xdr("s", "ch1", 5, 10) == pts
    assert "startTime=5" in conn.requests[0]["url"] and "endTime=10" in conn.requests[0]["url"]


def test_clt_02_download_vacio_y_errores(monkeypatch):
    c, _ = _client(monkeypatch, [FakeResponse(200, b"")])
    assert c.download_data_xdr("s", "c", 0, 1) == []
    c, _ = _client(monkeypatch, [FakeResponse(500, b"", "Server Error")])
    assert c.download_data_xdr("s", "c", 0, 1) == []
    c, _ = _client(monkeypatch, [FakeResponse(404, b"", "Not Found")])
    assert c.download_data_xdr("s", "c", 0, 1) == []


@pytest.mark.xfail(reason="B-19: respuesta truncada se ignora en silencio (except Exception: pass)")
def test_clt_03_respuesta_truncada_avisa_o_lanza(monkeypatch, capsys):
    body = xdr_points_body([(1, 1.0), (2, 2.0)]) + b"\x00\x00\x00\x01"  # 4 bytes sueltos
    c, _ = _client(monkeypatch, [FakeResponse(200, body)])
    try:
        c.download_data_xdr("s", "c", 0, 10)
    except Exception:
        return  # lanzar es aceptable
    out = capsys.readouterr().out.lower()
    assert any(w in out for w in ("trunc", "incomplet", "⚠", "sobran")), "debe avisar de los bytes sobrantes"


# ---- T-CLT-04 / 05 ----------------------------------------------------------

def test_clt_04_upload_cuerpo_xdr(monkeypatch):
    pts = [(1_000 + i, 0.5 * i) for i in range(5)]
    c, conn = _client(monkeypatch, [FakeResponse(201)])
    assert c.upload_data("s", "ch1", pts) is True
    req = conn.requests[0]
    assert req["method"] == "POST" and "/sensors/s/channels/ch1/streams/timeseries/data/" in req["url"]
    version, rate_type, rate, got = decode_upload_body(req["body"])
    assert (version, rate_type, rate) == (1, SensorCloudClient.HERTZ, 10)
    assert got == pts


def test_clt_04_upload_float32_pierde_precision(monkeypatch):
    """Documenta B-20: float32 -> 12452.0176 se guarda como ~12452.018."""
    c, conn = _client(monkeypatch, [FakeResponse(201)])
    c.upload_data("s", "c", [(1, 12452.0176)])
    got = decode_upload_body(conn.requests[0]["body"])[3][0][1]
    assert got != 12452.0176 and got == pytest.approx(12452.0176, abs=1e-2)


def test_clt_04_upload_vacio_no_hace_peticion(monkeypatch):
    c, conn = _client(monkeypatch, [])
    assert c.upload_data("s", "c", []) is False and conn.requests == []


def test_clt_04_upload_error_devuelve_false(monkeypatch):
    c, _ = _client(monkeypatch, [FakeResponse(500, b"boom")])
    assert c.upload_data("s", "c", [(1, 1.0)]) is False


@pytest.mark.xfail(reason="B-20: toda la serie se sube en un solo POST (D-12: límite de la API por confirmar)")
def test_clt_05_subida_en_lotes(monkeypatch):
    n = 120_000
    pts = [(i, float(i)) for i in range(n)]
    c, conn = _client(monkeypatch, [FakeResponse(201) for _ in range(10)])
    assert c.upload_data("s", "c", pts) is True
    assert len(conn.requests) > 1
    rebuilt = [p for r in conn.requests for p in decode_upload_body(r["body"])[3]]
    assert [t for t, _ in rebuilt] == [t for t, _ in pts]


# ---- T-CLT-06 / 07 ----------------------------------------------------------

def test_clt_06_conexion_con_timeout(monkeypatch):
    seen = {}

    class Rec:
        def __init__(self, *a, **kw):
            seen["kw"] = kw
            seen["a"] = a

        def request(self, *a, **k):
            pass

        def getresponse(self):
            return FakeResponse(200, b"")

        def close(self):
            seen["closed"] = True

    monkeypatch.setattr(http.client, "HTTPSConnection", Rec)
    c = SensorCloudClient("D", "K")
    c.is_authenticated, c.auth_token, c.server = True, "T", "srv"
    c.download_data_xdr("s", "c", 0, 1)
    assert seen["kw"].get("timeout") or len(seen["a"]) > 1, "HTTPSConnection debe recibir timeout"


def test_clt_06_conexion_se_cierra(monkeypatch):
    c, conn = _client(monkeypatch, [FakeResponse(200, b"")])
    c.download_data_xdr("s", "c", 0, 1)
    assert conn.closed


def test_clt_06b_get_con_error_de_red_reintenta_y_funciona(monkeypatch):
    sleeps = []
    monkeypatch.setattr("time.sleep", lambda s: sleeps.append(s))
    pts = [(1, 1.0)]
    c, conn = _client(monkeypatch, [OSError("timed out"), FakeResponse(200, xdr_points_body(pts))])
    assert c.download_data_xdr("s", "c", 0, 10) == pts
    assert len(conn.requests) == 2 and sleeps, "debe reintentar con espera"


def test_clt_06c_get_agota_los_reintentos_y_lanza(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    c, conn = _client(monkeypatch, [OSError("timed out")] * 3)
    with pytest.raises(SensorCloudError, match="red"):
        c.download_data_xdr("s", "c", 0, 10)
    assert len(conn.requests) == 3


def test_clt_06d_post_no_se_reintenta_ante_error_de_red(monkeypatch):
    """Una subida con respuesta desconocida podría haberse guardado: no se reenvía a ciegas."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    c, conn = _client(monkeypatch, [OSError("connection reset")])
    with pytest.raises(SensorCloudError, match="red"):
        c.upload_data("s", "c", [(1, 1.0)])
    assert len(conn.requests) == 1


def test_clt_06e_el_error_de_red_no_filtra_token_ni_api_key(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    c, _ = _client(monkeypatch, [OSError("boom")] * 3)
    with pytest.raises(SensorCloudError) as ei:
        c.download_data_xdr("s", "c", 0, 10)
    assert "TOK" not in str(ei.value) and "SECRET-API-KEY" not in str(ei.value)


def test_clt_06f_authenticate_con_timeout_y_cierre(monkeypatch):
    c, conn = _client(monkeypatch, [_auth_ok("T2")], authenticated=False)
    assert c.authenticate() is True and conn.closed


def test_clt_10_errores_registrados(monkeypatch):
    c, _ = _client(monkeypatch, [FakeResponse(201)])
    c.upload_data("s", "c", [(1, 1.0)])
    assert c.errors == []
    c, _ = _client(monkeypatch, [FakeResponse(500, b"x")])
    assert c.upload_data("s", "c", [(1, 1.0)]) is False and len(c.errors) == 1
    c, _ = _client(monkeypatch, [FakeResponse(500, b"x")])
    c.download_data_xdr("s", "c", 0, 1)
    assert len(c.errors) == 1
    c, _ = _client(monkeypatch, [FakeResponse(500, b"x")])
    c.get_latest_data_point("s", "c")
    assert len(c.errors) == 1


def test_clt_10b_sin_datos_no_es_un_error(monkeypatch):
    c, _ = _client(monkeypatch, [FakeResponse(404)])
    assert c.download_data_xdr("s", "c", 0, 1) == [] and c.errors == []
    c, _ = _client(monkeypatch, [FakeResponse(404)])
    assert c.get_latest_data_point("s", "c") is None and c.errors == []
    c, _ = _client(monkeypatch, [FakeResponse(200, b"")])
    assert c.download_data_xdr("s", "c", 0, 1) == [] and c.errors == []


def _auth_ok(token="NEW"):
    return FakeResponse(200, xdr_auth_body(token, "srv"))


def test_clt_07_reautentica_ante_401(monkeypatch):
    pts = [(1, 1.0)]
    c, conn = _client(monkeypatch, [
        FakeResponse(401, b"", "Unauthorized"),          # petición con token caducado
        FakeResponse(200, xdr_auth_body("NEW", "srv")),   # re-autenticación
        FakeResponse(200, xdr_points_body(pts)),          # reintento
    ])
    assert c.download_data_xdr("s", "c", 0, 10) == pts


def test_clt_07b_upload_con_token_invalido_reautentica_y_resube_lo_mismo(monkeypatch, capsys):
    """El caso de Modal: se autentica, descarga bien y la SUBIDA responde 'invalid token'."""
    pts = [(1, 1.0), (2, 2.0), (3, 3.0)]
    c, conn = _client(monkeypatch, [FakeResponse(401, b"invalid token"), _auth_ok("NEW"), FakeResponse(201)])
    assert c.upload_data("s", "ch1", pts) is True
    first, auth, retry = conn.requests
    assert first["method"] == retry["method"] == "POST" and "authenticate" in auth["url"]
    assert first["body"] == retry["body"], "debe resubir exactamente los mismos puntos"
    assert decode_upload_body(retry["body"])[3] == pts
    assert "auth_token=TOK" in first["url"] and "auth_token=NEW" in retry["url"]
    out = capsys.readouterr().out
    assert "TOK" not in out and "NEW" not in out and "SECRET-API-KEY" not in out, "nunca imprimir tokens/keys"


@pytest.mark.parametrize("status, body", [(401, b""), (403, b"Forbidden"), (400, b"auth_token expired"),
                                           (500, b"Invalid Token")])
def test_clt_07c_distintas_formas_de_token_invalido(monkeypatch, status, body):
    c, conn = _client(monkeypatch, [FakeResponse(status, body), _auth_ok(), FakeResponse(201)])
    assert c.upload_data("s", "c", [(1, 1.0)]) is True
    assert len(conn.requests) == 3


def test_clt_07d_solo_un_reintento(monkeypatch):
    c, conn = _client(monkeypatch, [FakeResponse(401), _auth_ok(), FakeResponse(401)])
    assert c.upload_data("s", "c", [(1, 1.0)]) is False
    assert len(conn.requests) == 3  # POST, auth, POST: no hay bucle infinito
    c, conn = _client(monkeypatch, [FakeResponse(401), _auth_ok(), FakeResponse(401)])
    assert c.download_data_xdr("s", "c", 0, 1) == [] and len(conn.requests) == 3


def test_clt_07e_si_la_reautenticacion_falla_se_propaga_el_error(monkeypatch):
    c, _ = _client(monkeypatch, [FakeResponse(401), FakeResponse(401, b"bad key")])
    with pytest.raises(SensorCloudError, match="autenticación"):
        c.upload_data("s", "c", [(1, 1.0)])


def test_clt_07f_errores_que_no_son_de_token_no_reautentican(monkeypatch):
    c, conn = _client(monkeypatch, [FakeResponse(500, b"boom")])
    assert c.upload_data("s", "c", [(1, 1.0)]) is False and len(conn.requests) == 1
    c, conn = _client(monkeypatch, [FakeResponse(404)])
    assert c.get_latest_data_point("s", "c") is None and len(conn.requests) == 1  # canal sin datos


def test_clt_07g_latest_y_add_channel_tambien_reautentican(monkeypatch):
    c, _ = _client(monkeypatch, [FakeResponse(401), _auth_ok(), FakeResponse(200, xdr_points_body([(7, 1.5)]))])
    assert c.get_latest_data_point("s", "c") == (7, 1.5)
    c, _ = _client(monkeypatch, [FakeResponse(403), _auth_ok(), FakeResponse(201)])
    assert c.add_channel("s", "c") is True


def test_clt_07h_pipeline_completo_con_token_caducado_en_la_subida(monkeypatch, tmp_path, frozen_now):
    from fakes import S, T0, FakeClient, continuous, simple_config, write_config
    from sensorcloud.config import load_sensors_config
    from sensorcloud.pipeline import transfer_complex_data_between_devices

    frozen_now(T0)
    cfg = load_sensors_config(str(write_config(tmp_path, simple_config())))
    raw = continuous(T0 - 600 * S, 20, 1.0, lambda i: i)
    src = FakeClient("SRC", source={("1", "ch1"): raw})
    dest, conn = _client(monkeypatch, [FakeResponse(401, b"invalid token"), _auth_ok(), FakeResponse(201)])
    transfer_complex_data_between_devices(src, dest, cfg, minutes_back=60, save_to_store=False,
                                          upload_to_simple=False)
    posts = [r for r in conn.requests if r["method"] == "POST"]
    assert len(posts) == 2
    assert decode_upload_body(posts[1]["body"])[3] == [(t, v * 2) for t, v in raw]


# ---- T-CLT-08 / 09 ----------------------------------------------------------

def test_clt_08_latest(monkeypatch):
    c, _ = _client(monkeypatch, [FakeResponse(200, xdr_points_body([(42, 3.5)]))])
    assert c.get_latest_data_point("s", "c") == (42, 3.5)
    c, _ = _client(monkeypatch, [FakeResponse(200, b"")])
    assert c.get_latest_data_point("s", "c") is None
    c, _ = _client(monkeypatch, [FakeResponse(404)])
    assert c.get_latest_data_point("s", "c") is None
    c, _ = _client(monkeypatch, [FakeResponse(500, b"", "err")])
    assert c.get_latest_data_point("s", "c") is None


def test_clt_09_parse_channel_path():
    assert parse_channel_path("57612F_ch1") == ("57612F", "ch1")
    assert parse_channel_path("sigma_x_ch1") == ("sigma_x", "ch1")
    with pytest.raises(ValueError):
        parse_channel_path("sinseparador")
