"""scheduler.py (T-SCH-01)."""
from __future__ import annotations

import threading

import pytest

from fakes import FakeClient, simple_config, write_config
from sensorcloud import scheduler
from sensorcloud.config import load_sensors_config


def _start(monkeypatch, tmp_path, recorder):
    done = threading.Event()
    forever = threading.Event()

    def fake_sleep(seconds):
        done.set()
        forever.wait()  # el hilo es daemon: se queda aparcado y muere con el proceso

    monkeypatch.setattr(scheduler, "transfer_complex_data_between_devices", recorder)
    monkeypatch.setattr(scheduler.time, "sleep", fake_sleep)
    cfg = load_sensors_config(str(write_config(tmp_path, simple_config())))
    scheduler.run_scheduler(FakeClient("S"), FakeClient("D"), cfg, interval_seconds=1, minutes_back=5)
    assert done.wait(5), "el scheduler no llegó a dormir tras el primer ciclo"


def test_sch_01_una_excepcion_no_mata_el_hilo(monkeypatch, tmp_path, capsys):
    calls = []

    def boom(*a, **k):
        calls.append(k)
        raise RuntimeError("fallo simulado")

    _start(monkeypatch, tmp_path, boom)
    assert len(calls) == 1
    assert "fallo simulado" in capsys.readouterr().out


def test_sch_01_pasa_la_ventana_al_pipeline(monkeypatch, tmp_path):
    calls = []
    _start(monkeypatch, tmp_path, lambda *a, **k: calls.append(k) or [])
    assert calls[0]["minutes_back"] == 5 and calls[0]["from_last_point"] is False


@pytest.mark.xfail(reason="B-15: schedule usa save_to_store=True por defecto y no sube al destino simple")
def test_sch_01_mismas_opciones_que_transfer(monkeypatch, tmp_path):
    calls = []
    _start(monkeypatch, tmp_path, lambda *a, **k: calls.append(k) or [])
    assert calls[0].get("save_to_store") is False
    assert "dest_client_simple" in calls[0]
