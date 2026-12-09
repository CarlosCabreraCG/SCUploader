"""Dobles de prueba: cliente SensorCloud falso, conexión HTTP falsa, series sintéticas, XDR."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, List, Tuple

import xdrlib3 as xdrlib

S = 1_000_000_000  # 1 segundo en ns
Point = Tuple[int, float]

# Instante "ahora" usado en los tests (valor arbitrario pero fijo).
T0 = 1_700_000_000 * S


# ---------------------------------------------------------------------------
# Series sintéticas
# ---------------------------------------------------------------------------

def continuous(t0: int, n: int, dt_s: float = 1.0, fn=lambda i: float(i)) -> List[Point]:
    """n puntos desde t0 (ns), separados dt_s segundos, valor fn(i)."""
    return [(t0 + int(i * dt_s * S), float(fn(i))) for i in range(n)]


def with_gaps(*intervals: List[Point]) -> List[Point]:
    out: List[Point] = []
    for iv in intervals:
        out.extend(iv)
    return out


def synthetic_channel(now_ns: int, phase: float = 0.0) -> List[Point]:
    """Dos intervalos de 10 min a 1 Hz separados por un gap de 5 min (golden)."""
    def fn(i):
        return 100.0 + 10.0 * math.sin(i / 37.0 + phase) + i * 0.01

    iv1 = continuous(now_ns - 1800 * S, 601, 1.0, fn)
    iv2 = continuous(now_ns - 900 * S, 601, 1.0, lambda i: fn(i + 700))
    return with_gaps(iv1, iv2)


# ---------------------------------------------------------------------------
# Cliente SensorCloud falso
# ---------------------------------------------------------------------------

class FakeClient:
    """Misma interfaz pública que SensorCloudClient, 100 % en memoria."""

    def __init__(self, device_id: str = "FAKE", source: Dict[Tuple[str, str], List[Point]] | None = None,
                 fail_upload: bool = False):
        self.device_id = device_id
        self.source = source or {}
        self.uploaded: Dict[Tuple[str, str], List[Point]] = {}
        self.upload_calls: List[Tuple[str, str, List[Point]]] = []
        self.download_calls: List[Tuple[str, str, int, int]] = []
        self.calls: List[Tuple] = []
        self.errors: List[str] = []
        self.fail_upload = fail_upload
        self.is_authenticated = False

    def authenticate(self):
        self.is_authenticated = True
        return True

    def download_data_xdr(self, sensor, channel, t0, t1):
        self.download_calls.append((sensor, channel, t0, t1))
        pts = self.source.get((sensor, channel), [])
        return [(t, v) for t, v in sorted(pts) if t0 <= t <= t1]

    def upload_data(self, sensor, channel, pts, sample_rate=10, sample_rate_type=None):
        pts = list(pts)
        self.upload_calls.append((sensor, channel, pts))
        if not pts:
            return False
        if self.fail_upload:
            self.errors.append(f"subida fallida {sensor}/{channel}")
            return False
        self.uploaded.setdefault((sensor, channel), []).extend(pts)
        return True

    def get_latest_data_point(self, sensor, channel):
        pts = self.uploaded.get((sensor, channel))
        if not pts:
            return None
        return max(pts, key=lambda p: p[0])

    def add_sensor(self, *a, **k):
        self.calls.append(("add_sensor", a, k))
        return True

    def add_channel(self, *a, **k):
        self.calls.append(("add_channel", a, k))
        return True

    def delete_channel(self, *a, **k):
        self.calls.append(("delete_channel", a, k))
        return True


# ---------------------------------------------------------------------------
# HTTP falso (para probar SensorCloudClient real)
# ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, status: int = 200, body: bytes = b"", reason: str = ""):
        self.status = status
        self.body = body
        self.reason = reason

    def read(self) -> bytes:
        return self.body


class FakeConn:
    """Devuelve respuestas en orden y registra las peticiones."""

    def __init__(self, responses: List[FakeResponse]):
        self.responses = list(responses)
        self.requests: List[dict] = []
        self.closed = False

    def request(self, method, url=None, body=None, headers=None):
        self.requests.append({"method": method, "url": url, "body": body, "headers": headers})

    def getresponse(self):
        if not self.responses:
            raise AssertionError("FakeConn: no quedan respuestas preparadas")
        item = self.responses.pop(0)
        if isinstance(item, BaseException):  # simula caída de red / timeout
            raise item
        return item

    def close(self):
        self.closed = True


def xdr_auth_body(token: str = "TOKEN", server: str = "srv.example.com") -> bytes:
    p = xdrlib.Packer()
    p.pack_string(token.encode())
    p.pack_string(server.encode())
    return p.get_buffer()


def xdr_points_body(points: List[Point]) -> bytes:
    p = xdrlib.Packer()
    for ts, val in points:
        p.pack_uhyper(int(ts))
        p.pack_float(float(val))
    return p.get_buffer()


def decode_upload_body(body: bytes):
    """Decodifica el cuerpo POST de upload_data -> (version, rate_type, rate, [(ts, val)])."""
    u = xdrlib.Unpacker(body)
    version = u.unpack_int()
    rate_type = u.unpack_enum()
    rate = u.unpack_int()
    n = u.unpack_int()
    pts = [(u.unpack_hyper(), u.unpack_float()) for _ in range(n)]
    return version, rate_type, rate, pts


# ---------------------------------------------------------------------------
# Configuración y entornos temporales (NUNCA se escribe en config/)
# ---------------------------------------------------------------------------

def simple_config(**overrides) -> dict:
    """JSON mínimo: canal fuente 1_ch1 -> var a -> nodo OUT_ch1 (composite a*2)."""
    cfg = {
        "options": {
            "minutes_back": 60,
            "minutes_back_end": 0,
            "interval_scheduler": 60,
            "moving_average": False,
            "demeaning": False,
            "ma_window": 5,
            "ma_max_gap_minutes": 1.0,
        },
        "sensors_channel": {"1_ch1": {"var": "a", "slope": 1.0, "offset": 0.0, "divisor": 1}},
        "composite_equations": {"a": "a * 2"},
        "output_nodes": {"OUT_ch1": "a"},
    }
    for k, v in overrides.items():
        if k == "options":
            cfg["options"].update(v)
        else:
            cfg[k] = v
    return cfg


def write_config(tmp_path: Path, cfg: dict, name: str = "cfg.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def write_env(tmp_path: Path, config_path: Path, simple: bool = True, extra: str = "",
              name: str = ".env.test", dest_device: str = "DEST1") -> Path:
    lines = [
        "API_KEY_SOURCE=src-key",
        "SOURCE_DEVICE=SRC1",
        "API_KEY_DEST=dest-key",
        f"DEST_DEVICE={dest_device}",
        f"CONFIG_FILE={config_path}",
    ]
    if simple:
        lines += ["API_KEY_DEST_SIMPLE=simple-key", "DEST_DEVICE_SIMPLE=SIMPLE1"]
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n" + extra, encoding="utf-8")
    return path
