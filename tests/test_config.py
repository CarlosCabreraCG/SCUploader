"""config.py: load_credentials / load_sensors_config / validación (T-CFG-*).

Todos usan archivos temporales; nunca los .env ni los JSON reales.
"""
from __future__ import annotations

import pytest

from fakes import simple_config, write_config
from sensorcloud.config import (
    DEFAULT_CONFIG_FILE,
    PipelineOptions,
    load_credentials,
    load_sensors_config,
)

ENV_VARS = [
    "API_KEY_SOURCE", "SOURCE_DEVICE", "API_KEY_DEST", "DEST_DEVICE", "CONFIG_FILE",
    "API_KEY_DEST_SIMPLE", "DEST_DEVICE_SIMPLE", "SENSORCLOUD_SERVER",
    "BREVO_API_KEY", "BREVO_SENDER_EMAIL", "BREVO_SENDER_NAME", "ALERT_RECIPIENTS",
]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for v in ENV_VARS:
        monkeypatch.delenv(v, raising=False)


def _env(tmp_path, text: str):
    p = tmp_path / ".env.t"
    p.write_text(text, encoding="utf-8")
    return str(p)


BASE = "API_KEY_DEST=dk\nDEST_DEVICE=D1\n"


def test_cfg_01_env_minimo_una_fuente(tmp_path):
    profiles = load_credentials(_env(tmp_path, BASE + "API_KEY_SOURCE=sk\nSOURCE_DEVICE=S1\n"))
    assert len(profiles) == 1
    c = profiles[0]
    assert (c.api_key_source, c.source_device, c.api_key_dest, c.dest_device) == ("sk", "S1", "dk", "D1")
    assert c.config_file == DEFAULT_CONFIG_FILE
    assert c.dest_device_simple is None and c.api_key_dest_simple is None


def test_cfg_02_faltan_variables_requeridas(tmp_path):
    with pytest.raises(EnvironmentError, match="API_KEY_DEST"):
        load_credentials(_env(tmp_path, "DEST_DEVICE=D1\nAPI_KEY_SOURCE=sk\nSOURCE_DEVICE=S1\n"))
    with pytest.raises(EnvironmentError, match="API_KEY_SOURCE"):
        load_credentials(_env(tmp_path, BASE))


@pytest.mark.xfail(reason="B-24: un --env-file inexistente cae en silencio a os.environ")
def test_cfg_02b_env_file_inexistente_no_usa_os_environ(tmp_path, monkeypatch):
    monkeypatch.setenv("API_KEY_DEST", "dk")
    monkeypatch.setenv("DEST_DEVICE", "D1")
    monkeypatch.setenv("API_KEY_SOURCE", "sk")
    monkeypatch.setenv("SOURCE_DEVICE", "S1")
    with pytest.raises((FileNotFoundError, EnvironmentError)):
        load_credentials(str(tmp_path / "no_existe.env"))


def test_cfg_03_listas_paralelas(tmp_path):
    env3 = BASE + "API_KEY_SOURCE=a,b,c\nSOURCE_DEVICE=1,2,3\n"
    ps = load_credentials(_env(tmp_path, env3 + "CONFIG_FILE=x.json,y.json,z.json\n"))
    assert [p.config_file for p in ps] == ["x.json", "y.json", "z.json"]
    assert [p.source_device for p in ps] == ["1", "2", "3"]

    ps = load_credentials(_env(tmp_path, env3 + "CONFIG_FILE=solo.json\n"))
    assert [p.config_file for p in ps] == ["solo.json"] * 3  # se replica

    with pytest.raises(EnvironmentError, match="CONFIG_FILE"):
        load_credentials(_env(tmp_path, env3 + "CONFIG_FILE=x.json,y.json\n"))


def test_cfg_04_fuentes_de_distinta_longitud(tmp_path):
    with pytest.raises(EnvironmentError, match="Deben coincidir"):
        load_credentials(_env(tmp_path, BASE + "API_KEY_SOURCE=a,b\nSOURCE_DEVICE=1\n"))


def test_cfg_04b_brevo_y_destino_simple(tmp_path):
    extra = (
        "API_KEY_SOURCE=a\nSOURCE_DEVICE=1\nAPI_KEY_DEST_SIMPLE=sk2\nDEST_DEVICE_SIMPLE=D2\n"
        "BREVO_API_KEY=bk\nBREVO_SENDER_EMAIL=a@x.com\nALERT_RECIPIENTS=u@x.com, v@x.com\n"
    )
    c = load_credentials(_env(tmp_path, BASE + extra))[0]
    assert (c.api_key_dest_simple, c.dest_device_simple) == ("sk2", "D2")
    assert c.alert_recipients == ["u@x.com", "v@x.com"]
    assert c.brevo_sender_name == "SensorCloud Alerts"


# ---- load_sensors_config / validación ------------------------------------

def _cfg(tmp_path, **kw):
    return load_sensors_config(str(write_config(tmp_path, simple_config(**kw))))


def test_cfg_05_process_equations_validas(tmp_path):
    cfg = _cfg(tmp_path, process_equations={"a_PP": "a_PP * 2"}, output_nodes={"OUT_ch1": "a_PP"},
               composite_equations={})
    assert cfg.process_equations == {"a_PP": "a_PP * 2"}


@pytest.mark.parametrize(
    "proc, match",
    [
        ({"a_FOO": "a_PP"}, "nombre inválido"),          # métrica no permitida en el grupo
        ({"zz_PP": "zz_PP"}, "no existe en sensors_channel"),  # variable principal desconocida
        ({"a_PP": "q_PP"}, "no existe en sensors_channel"),    # variable desconocida en la fórmula
        ({"a_PP": "a_XYZ"}, "no permitida"),             # métrica no permitida en la fórmula
        ({"a_PP": "a"}, "inválido"),                      # token sin métrica
    ],
)
def test_cfg_05_process_equations_invalidas(tmp_path, proc, match):
    with pytest.raises(ValueError, match=match):
        _cfg(tmp_path, process_equations=proc)


def test_cfg_06_grupo_en_composite_y_process(tmp_path):
    with pytest.raises(ValueError, match="a la vez"):
        _cfg(tmp_path, composite_equations={"a_PP": "a"}, process_equations={"a_PP": "a_PP"})


@pytest.mark.xfail(reason="B-23: la validación toma la 'e' de 1e-3 como token inválido")
def test_cfg_07_literal_con_exponente(tmp_path):
    cfg = _cfg(tmp_path, process_equations={"a_PP": "a_PP * 1e-3"})
    assert "a_PP" in cfg.process_equations


@pytest.mark.xfail(reason="B-23: las ecuaciones composite no se compilan al cargar")
def test_cfg_07b_composite_con_error_de_sintaxis_falla_al_cargar(tmp_path):
    with pytest.raises((ValueError, SyntaxError)):
        _cfg(tmp_path, composite_equations={"a": "a +* 2"})


def test_cfg_08_secciones_obligatorias(tmp_path):
    for missing in ("sensors_channel", "composite_equations", "output_nodes"):
        data = simple_config()
        del data[missing]
        with pytest.raises(ValueError, match=missing):
            load_sensors_config(str(write_config(tmp_path, data)))


def test_cfg_08b_archivo_inexistente(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_sensors_config(str(tmp_path / "nada.json"))


def test_cfg_11_ma_max_gap_ns():
    assert PipelineOptions(ma_max_gap_minutes=1.0).ma_max_gap_ns == 60_000_000_000
    assert PipelineOptions(ma_max_gap_minutes=0.5).ma_max_gap_ns == 30_000_000_000


def test_cfg_12_calibracion_y_valores_por_defecto(tmp_path):
    cfg = _cfg(tmp_path)
    assert cfg.channel_to_var == {"1_ch1": "a"}
    assert cfg.channel_calibration["1_ch1"] == {"slope": 1.0, "offset": 0.0, "divisor": 1}
    assert cfg.limit_values == {} and cfg.sensors_table == {} and cfg.process_equations == {}
    assert cfg.options.minutes_back == 60


# ---- seno_process -----------------------------------------------------------

def test_cfg_seno_process_valido_y_por_defecto_vacio(tmp_path):
    assert load_sensors_config(str(write_config(tmp_path, simple_config()))).seno_process == {}
    cfg = load_sensors_config(str(write_config(tmp_path, simple_config(seno_process={"a": 0.5}), "b.json")))
    assert cfg.seno_process == {"a": 0.5}


@pytest.mark.parametrize("bad", [{"zzz": 0.5}, {"a": 0}, {"a": -1}, {"a": "0.5"}, {"a": True}, {"a": None}])
def test_cfg_seno_process_invalido_es_error(tmp_path, bad):
    with pytest.raises(ValueError, match="seno_process"):
        load_sensors_config(str(write_config(tmp_path, simple_config(seno_process=bad))))


def test_cfg_minutes_back_menor_que_end_es_error(tmp_path):
    bad = simple_config(options={"minutes_back": 900, "minutes_back_end": 960})
    with pytest.raises(ValueError, match="minutes_back"):
        load_sensors_config(str(write_config(tmp_path, bad)))
