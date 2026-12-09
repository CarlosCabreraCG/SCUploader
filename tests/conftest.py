"""Configuración global de pytest.

- Bloquea TODA salida a la red (SensorCloud, Brevo). Un test que intente
  conectarse falla con un mensaje claro.
- Permite regenerar los golden con --update-golden.
- Omite los tests `live` salvo que SC_LIVE_OK=1.
"""
from __future__ import annotations

import http.client
import os
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def pytest_addoption(parser):
    parser.addoption(
        "--update-golden",
        action="store_true",
        default=False,
        help="Regenera tests/golden/*.json (solo en el commit que corrige un bug).",
    )


def pytest_collection_modifyitems(config, items):
    if os.environ.get("SC_LIVE_OK") == "1":
        return
    skip_live = pytest.mark.skip(reason="test live: requiere SC_LIVE_OK=1")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError(
            "RED BLOQUEADA: los tests automáticos nunca deben hablar con "
            "SensorCloud ni Brevo. Usa los fakes de tests/fakes.py."
        )

    monkeypatch.setattr(http.client.HTTPConnection, "connect", boom)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    try:
        import requests

        monkeypatch.setattr(requests.sessions.Session, "request", boom)
    except ImportError:  # B-01: requests puede no estar instalado
        pass


@pytest.fixture
def update_golden(request) -> bool:
    return bool(request.config.getoption("--update-golden"))


@pytest.fixture
def repo_root() -> Path:
    return ROOT


@pytest.fixture
def frozen_now(monkeypatch):
    """Congela time.time_ns(). Uso: now = frozen_now(ns); now.set(otro_ns)."""

    class _Clock:
        def __init__(self):
            self.value = 0

        def set(self, ns: int) -> None:
            self.value = int(ns)

        def __call__(self, ns: int | None = None):
            if ns is not None:
                self.set(ns)
            return self

    clock = _Clock()
    monkeypatch.setattr("time.time_ns", lambda: clock.value)
    return clock
