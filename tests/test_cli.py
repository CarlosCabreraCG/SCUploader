"""CLI (main.py) con clientes falsos (T-CLI-*)."""
from __future__ import annotations

import socket
import sys

import pytest

import main
from fakes import S, T0, FakeClient, continuous, simple_config, write_config, write_env
from sensorcloud.client import SensorCloudClient


@pytest.fixture
def env(monkeypatch, tmp_path, frozen_now):
    """Prepara .env/JSON temporales y parchea los constructores de clientes de main."""
    frozen_now(T0)

    class Env:
        pass

    e = Env()
    e.tmp = tmp_path
    e.cfg = write_config(tmp_path, simple_config())
    e.src = FakeClient("SRC", source={("1", "ch1"): continuous(T0 - 1800 * S, 600, 1.0, lambda i: i % 5)})
    e.dest, e.simple = FakeClient("DEST"), FakeClient("SIMPLE")
    e.emails = []

    monkeypatch.setattr(main, "_build_source_client", lambda creds: e.src)
    monkeypatch.setattr(main, "_build_dest_clients", lambda creds: e.dest)
    monkeypatch.setattr(main, "_build_dest_simple_client", lambda creds: e.simple)
    monkeypatch.setattr(main, "send_email", lambda creds, v: e.emails.append(list(v)) or True)

    def env_file(simple=True, **kw):
        return str(write_env(tmp_path, e.cfg, simple=simple, **kw))

    def run_main(*argv):
        """Ejecuta main.main() y devuelve el código de salida (0 si termina normal)."""
        monkeypatch.setattr(sys, "argv", ["main.py", *argv])
        try:
            main.main()
        except SystemExit as ex:
            return ex.code if isinstance(ex.code, int) else 1
        return 0

    e.env_file, e.run = env_file, run_main
    return e


def _uploaded(c):
    return bool(c.uploaded)


# ---- matriz de flags de transfer -------------------------------------------

def test_cli_01_por_defecto_sube_solo_al_completo(env):
    assert env.run("--env-file", env.env_file(), "transfer") == 0
    assert _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_01b_upload_simple_sube_a_completo_y_simple(env):
    assert env.run("--env-file", env.env_file(), "transfer", "--upload-simple") == 0
    assert _uploaded(env.dest) and _uploaded(env.simple)


def test_cli_01c_upload_simple_sin_credenciales_es_error(env):
    assert env.run("--env-file", env.env_file(simple=False), "transfer", "--upload-simple") != 0
    assert not _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_01d_upload_simple_y_dont_upload_simple_son_excluyentes(env):
    assert env.run("--env-file", env.env_file(), "transfer", "--upload-simple", "--dont-upload-simple") != 0
    assert not _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_01e_upload_simple_con_no_upload_no_escribe_nada(env):
    assert env.run("--env-file", env.env_file(), "transfer", "--upload-simple", "--no-upload") == 0
    assert not _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_02_no_upload_no_sube_a_nada(env):
    env.run("--env-file", env.env_file(), "transfer", "--no-upload")
    assert not _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_02c_no_upload_con_fromlastpoint_solo_lee_el_destino(env):
    """--no-upload es un modo en seco, pero --fromlastpoint sigue consultando el último punto (solo lectura)."""
    last = T0 - 1500 * S
    env.dest.uploaded[("OUT", "ch1")] = [(last, 1.0)]
    assert env.run("--env-file", env.env_file(), "transfer", "--no-upload", "--fromlastpoint") == 0
    assert env.src.download_calls[0][2] == last, "la ventana debe empezar en el último punto del destino"
    assert env.dest.uploaded[("OUT", "ch1")] == [(last, 1.0)] and not _uploaded(env.simple)


def test_cli_02b_no_upload_con_dont_upload_simple_no_sube_a_nada(env):
    """Combinación segura para pruebas manuales mientras B-06 siga abierto."""
    assert env.run("--env-file", env.env_file(), "transfer", "--no-upload", "--dont-upload-simple") == 0
    assert not _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_03_sin_destino_simple_sube_solo_al_completo(env):
    assert env.run("--env-file", env.env_file(simple=False), "transfer") == 0
    assert _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_04_only_simple_sin_credenciales_es_error(env):
    assert env.run("--env-file", env.env_file(simple=False), "transfer", "--only-simple") != 0
    assert not _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_04b_only_simple_solo_sube_al_simple(env):
    assert env.run("--env-file", env.env_file(), "transfer", "--only-simple") == 0
    assert not _uploaded(env.dest) and _uploaded(env.simple)


def test_cli_05_flags_mutuamente_excluyentes(env):
    rc = env.run("--env-file", env.env_file(), "transfer", "--only-simple", "--dont-upload-simple")
    assert rc != 0 and not _uploaded(env.dest) and not _uploaded(env.simple)


def test_cli_05b_dont_upload_simple_solo_completo(env):
    assert env.run("--env-file", env.env_file(), "transfer", "--dont-upload-simple") == 0
    assert _uploaded(env.dest) and not _uploaded(env.simple)


@pytest.mark.xfail(reason="B-16 / D-11: con varios --env-file solo se usa el destino del primero, sin avisar")
def test_cli_06_destinos_distintos_son_error(env):
    e1 = env.env_file(name=".env.a", dest_device="DEST_A")
    e2 = env.env_file(name=".env.b", dest_device="DEST_B")
    assert env.run("--env-file", e1, "--env-file", e2, "transfer") != 0


def test_cli_06b_varios_env_file_mismo_destino_procesan_ambos(env):
    e1 = env.env_file(name=".env.a")
    e2 = env.env_file(name=".env.b")
    calls = []
    orig = main.transfer_complex_data_between_devices

    def spy(*a, **k):
        calls.append(1)
        return orig(*a, **k)

    main.transfer_complex_data_between_devices = spy
    try:
        assert env.run("--env-file", e1, "--env-file", e2, "transfer") == 0
    finally:
        main.transfer_complex_data_between_devices = orig
    assert len(calls) == 2


# ---- otros subcomandos ------------------------------------------------------

def test_cli_07_show_config(env, capsys):
    assert env.run("--env-file", env.env_file(), "show-config") == 0
    assert "Destino simple" in capsys.readouterr().out


def test_cli_08_delete_points_existe_completo_o_no_existe():
    if hasattr(SensorCloudClient, "delete_data_points"):
        return
    with pytest.raises(SystemExit):
        main.build_parser().parse_args(["delete-points", "--sensor", "s", "--channel", "c"])


def test_cli_14_download_a_csv(env, tmp_path):
    out = tmp_path / "d.csv"
    rc = env.run("--env-file", env.env_file(), "download", "--device", "source",
                 "--sensor", "1", "--channel", "ch1", "--minutes-back", "40", "--output", str(out))
    assert rc == 0 and out.exists()
    lines = [ln for ln in out.read_text().splitlines() if ln and not ln.startswith("#")]
    assert lines[0].startswith("timestamp_ns") and len(lines) - 1 == 600


def test_cli_16_setup_nodes_crea_sensor_y_canal(env, monkeypatch):
    import sensorcloud.client as client_mod

    created = []
    monkeypatch.setattr(main, "create_sensors_and_channels", lambda c, paths: created.append(list(paths)))
    assert env.run("--env-file", env.env_file(), "setup-nodes") == 0
    assert created == [["OUT_ch1"]]


# ---- errores y códigos de salida -------------------------------------------

def test_cli_10_subida_fallida_da_codigo_distinto_de_cero(env, capsys):
    env.dest.fail_upload = True
    assert env.run("--env-file", env.env_file(), "transfer", "--dont-upload-simple") != 0
    out = capsys.readouterr().out
    assert "ERRORES" in out and "OUT/ch1" in out, "el resumen final debe nombrar el canal fallido"
    assert "completado exitosamente" not in out


def test_cli_10b_error_registrado_en_la_fuente_da_codigo_1(env, capsys):
    env.src.errors.append("descarga fallida 1/ch1")
    assert env.run("--env-file", env.env_file(), "transfer", "--dont-upload-simple") != 0
    assert "descarga fallida" in capsys.readouterr().out


def test_cli_10c_sin_errores_codigo_0_y_mensaje_de_exito(env, capsys):
    assert env.run("--env-file", env.env_file(), "transfer") == 0
    assert "completado exitosamente" in capsys.readouterr().out


def test_cli_10d_con_violaciones_el_email_se_envia_aunque_haya_errores(env):
    _alerts_cfg(env)
    env.dest.fail_upload = True
    assert env.run("--env-file", env.env_file(), "transfer", "--upload-simple", "--send-email") != 0
    assert len(env.emails) == 1


def test_cli_11_timeout_de_la_fuente_termina_con_error(env, capsys):
    def boom(*a, **k):
        raise socket.timeout("timed out")

    env.src.download_data_xdr = boom
    assert env.run("--env-file", env.env_file(), "transfer", "--dont-upload-simple") != 0
    assert "timed out" in capsys.readouterr().err


# ---- alertas por email ------------------------------------------------------

def _alerts_cfg(env):
    env.cfg = write_config(env.tmp, simple_config(
        composite_equations={"a": "a"},
        limit_values={"OUT_ch1": "50"},
        sensors_table={"OUT_ch1": {"nombre": "Polea 04", "lado": "derecha", "tipo": "flexión"}},
    ))
    env.src.source[("1", "ch1")] = continuous(T0 - 300 * S, 40, 1.0, lambda i: 100.0 if i == 10 else 0.0)


def test_cli_12_send_email_sin_violaciones_no_envia(env):
    assert env.run("--env-file", env.env_file(), "transfer", "--send-email") == 0
    assert env.emails == []


def test_cli_12b_send_email_con_violacion_envia_un_email_agregado(env):
    _alerts_cfg(env)
    assert env.run("--env-file", env.env_file(), "transfer", "--upload-simple", "--send-email") == 0
    assert len(env.emails) == 1 and len(env.emails[0]) == 1
    assert env.emails[0][0].peak_to_peak == 100.0


def test_cli_13b_send_email_sin_upload_simple_se_ignora(env, capsys):
    _alerts_cfg(env)
    assert env.run("--env-file", env.env_file(), "transfer", "--send-email") == 0
    assert env.emails == [] and "se ignora" in capsys.readouterr().out


def test_cli_13_send_email_con_dont_upload_simple_se_ignora(env, capsys):
    _alerts_cfg(env)
    assert env.run("--env-file", env.env_file(), "transfer", "--send-email", "--dont-upload-simple") == 0
    assert env.emails == []
    assert "se ignora" in capsys.readouterr().out


# ---- T-CLI-15: simulación del workflow de GitHub Actions --------------------

def test_cli_15_workflow_diario_simulado(env):
    """python main.py --env-file .env.p1 transfer --fromlastpoint (con un .env sin destino simple)."""
    assert env.run("--env-file", env.env_file(simple=False), "transfer", "--fromlastpoint") == 0
    assert _uploaded(env.dest)
