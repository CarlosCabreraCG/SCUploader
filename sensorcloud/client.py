"""
Cliente HTTP para la API de MicroStrain SensorCloud.

Consolida en una sola clase la autenticación, gestión de sensores/canales
y subida/descarga/borrado de datos, que antes estaba duplicada casi
idénticamente en tres scripts distintos del proyecto.
"""
# sensorcloud/client.py
from __future__ import annotations

import http.client
import time
from typing import Dict, List, Optional, Tuple

import xdrlib3 as xdrlib


class SensorCloudError(Exception):
    """Error genérico al comunicarse con la API de SensorCloud."""


def _is_auth_error(status: int, body: bytes) -> bool:
    """True si la respuesta indica token inválido/caducado (hay que re-autenticar).

    - 401/403 siempre.
    - Otros errores 4xx/5xx solo si el cuerpo menciona el token (p. ej. "invalid token").
    - 404 nunca: en `latest` significa "canal sin datos", no "token malo".
    """
    if status in (http.client.UNAUTHORIZED, http.client.FORBIDDEN):
        return True
    if status >= 400 and status != http.client.NOT_FOUND:
        text = (body or b"").lower()
        return any(w in text for w in (b"token", b"expired", b"unauthor"))
    return False


class SensorCloudClient:
    """
    Cliente para interactuar con la API de SensorCloud.

    Maneja autenticación, creación de sensores/canales, subida de datos
    y descarga/borrado de datos existentes.
    """

    HERTZ = 1
    SECONDS = 0

    TIMEOUT_SECONDS = 120   # timeout de cada petición HTTP (antes: sin límite -> el job se colgaba)
    NETWORK_RETRIES = 2     # reintentos de errores de red SOLO en peticiones GET (idempotentes)

    def __init__(self, device_id: str, api_key: str, server: str = "sensorcloud.microstrain.com"):
        self.device_id = device_id
        self.api_key = api_key
        self.auth_server = server
        self.auth_token: Optional[str] = None
        self.server: Optional[str] = None
        self.is_authenticated = False
        # Fallos que no deben pasar desapercibidos (subidas/descargas rechazadas). main.py los
        # usa para terminar con código de salida distinto de 0.
        self.errors: List[str] = []

    def _record_error(self, message: str) -> None:
        self.errors.append(f"[{self.device_id}] {message}")

    # ------------------------------------------------------------------
    # Conexión / autenticación
    # ------------------------------------------------------------------

    def _get_connection(self, server: Optional[str] = None) -> http.client.HTTPSConnection:
        return http.client.HTTPSConnection(server or self.auth_server, timeout=self.TIMEOUT_SECONDS)

    def _exchange(self, server: Optional[str], method: str, url: str, body: Optional[bytes] = None,
                  headers: Optional[Dict[str, str]] = None, retries: int = 0) -> Tuple[int, str, bytes]:
        """Una petición HTTP completa: timeout, cierre de la conexión y reintentos de red.

        Los errores de red (timeout, conexión rechazada/cortada) se reintentan `retries` veces con
        espera exponencial; al agotarlos se lanza SensorCloudError. El mensaje NUNCA incluye la
        URL (lleva el token o la API key).
        """
        for attempt in range(retries + 1):
            conn = self._get_connection(server)
            try:
                conn.request(method, url=url, body=body, headers=headers or {})
                response = conn.getresponse()
                return response.status, response.reason, response.read()
            except (OSError, http.client.HTTPException) as e:
                if attempt >= retries:
                    raise SensorCloudError(
                        f"Error de red en {method} (dispositivo {self.device_id}) tras "
                        f"{attempt + 1} intento(s): {type(e).__name__}: {e}"
                    ) from e
                wait = 2 ** attempt
                print(f"  ⚠ Error de red ({type(e).__name__}: {e}); reintento {attempt + 1}/{retries} en {wait}s...")
                time.sleep(wait)
            finally:
                conn.close()
        raise AssertionError("inalcanzable")  # pragma: no cover

    def _check_authenticated(self) -> None:
        if not self.is_authenticated:
            raise RuntimeError("Cliente no autenticado. Llama a authenticate() primero.")

    def authenticate(self) -> bool:
        """Autentica contra SensorCloud y obtiene el auth_token y el servidor asignado."""
        headers = {"Accept": "application/xdr"}
        url = f"/SensorCloud/devices/{self.device_id}/authenticate/?version=1&key={self.api_key}"

        print(f"Autenticando con SensorCloud (dispositivo: {self.device_id})...")
        status, _, data = self._exchange(
            self.auth_server, "GET", url, headers=headers, retries=self.NETWORK_RETRIES
        )

        if status == http.client.OK:
            unpacker = xdrlib.Unpacker(data)
            self.auth_token = unpacker.unpack_string().decode("utf-8")
            self.server = unpacker.unpack_string().decode("utf-8")
            self.is_authenticated = True
            print(f"✓ Autenticación exitosa para dispositivo {self.device_id}")
            return True

        error_msg = data.decode("utf-8", errors="ignore")
        raise SensorCloudError(f"Error de autenticación ({status}): {error_msg}")

    def _request(self, method: str, make_url, body: Optional[bytes] = None,
                 headers: Optional[Dict[str, str]] = None) -> Tuple[int, str, bytes]:
        """Hace una petición autenticada y devuelve (status, reason, cuerpo).

        Si el servidor rechaza el token (caducado/inválido), se re-autentica y la
        petición se repite UNA sola vez con el token nuevo (el cuerpo no cambia, así
        que una subida se reenvía idéntica). `make_url` es un callable para que la URL
        se reconstruya con el token vigente. Si la re-autenticación falla, se propaga
        SensorCloudError; si el segundo intento también falla, se devuelve esa respuesta.
        """
        self._check_authenticated()
        retries = self.NETWORK_RETRIES if method == "GET" else 0  # un POST/PUT/DELETE no se reenvía a ciegas
        for attempt in (1, 2):
            status, reason, data = self._exchange(
                self.server, method, make_url(), body=body, headers=headers, retries=retries
            )
            if attempt == 1 and _is_auth_error(status, data):
                detail = data.decode("utf-8", errors="ignore")[:120].strip()
                print(f"  ⚠ Token rechazado por SensorCloud ({status} {detail}); "
                      f"re-autenticando y repitiendo la petición...")
                self.authenticate()
                continue
            return status, reason, data
        raise AssertionError("inalcanzable")  # pragma: no cover

    # ------------------------------------------------------------------
    # Gestión de sensores / canales
    # ------------------------------------------------------------------

    def add_sensor(self, sensor_name: str, sensor_type: str = "", sensor_label: str = "", sensor_desc: str = "") -> bool:
        self._check_authenticated()
        headers = {"Content-type": "application/xdr"}

        packer = xdrlib.Packer()
        packer.pack_int(1)
        packer.pack_string(sensor_type.encode("utf-8"))
        packer.pack_string(sensor_label.encode("utf-8"))
        packer.pack_string(sensor_desc.encode("utf-8"))

        print(f"  Creando sensor '{sensor_name}'...")
        status, _, data = self._request(
            "PUT",
            lambda: f"/SensorCloud/devices/{self.device_id}/sensors/{sensor_name}/?version=1&auth_token={self.auth_token}",
            body=packer.get_buffer(), headers=headers,
        )

        if status == http.client.CREATED:
            print(f"  ✓ Sensor '{sensor_name}' creado exitosamente")
            return True
        print(f"  ✗ Error creando sensor: {data.decode('utf-8', errors='ignore')}")
        return False

    def add_channel(self, sensor_name: str, channel_name: str, channel_label: str = "", channel_desc: str = "") -> bool:
        self._check_authenticated()
        headers = {"Content-type": "application/xdr"}

        packer = xdrlib.Packer()
        packer.pack_int(1)
        packer.pack_string(channel_label.encode("utf-8"))
        packer.pack_string(channel_desc.encode("utf-8"))

        print(f"  Creando canal '{channel_name}' en sensor '{sensor_name}'...")
        status, _, data = self._request(
            "PUT",
            lambda: (
                f"/SensorCloud/devices/{self.device_id}/sensors/{sensor_name}"
                f"/channels/{channel_name}/?version=1&auth_token={self.auth_token}"
            ),
            body=packer.get_buffer(), headers=headers,
        )

        if status == http.client.CREATED:
            print(f"  ✓ Canal '{channel_name}' creado exitosamente")
            return True
        print(f"  ✗ Error creando canal: {data.decode('utf-8', errors='ignore')}")
        return False

    def delete_channel(self, sensor_name: str, channel_name: str = "ch1") -> bool:
        self._check_authenticated()
        headers = {"Accept": "application/xdr"}

        print(f"  Eliminando canal '{channel_name}' del sensor '{sensor_name}'...")
        status, reason, _ = self._request(
            "DELETE",
            lambda: (
                f"/SensorCloud/devices/{self.device_id}/sensors/{sensor_name}"
                f"/channels/{channel_name}/?version=1&auth_token={self.auth_token}"
            ),
            headers=headers,
        )

        if status in (http.client.OK, http.client.NO_CONTENT):
            print(f"  ✓ Canal '{channel_name}' eliminado")
            return True
        print(f"  ✗ Error eliminando canal: {status} {reason}")
        return False

    # ------------------------------------------------------------------
    # Datos
    # ------------------------------------------------------------------

    def upload_data(
        self,
        sensor_name: str,
        channel_name: str,
        data_points: List[Tuple[int, float]],
        sample_rate: int = 10,
        sample_rate_type: Optional[int] = None,
    ) -> bool:
        """Sube una lista de puntos (timestamp_ns, valor) a un canal."""
        self._check_authenticated()
        if sample_rate_type is None:
            sample_rate_type = self.HERTZ
        if not data_points:
            print(f"  No hay datos para subir a {sensor_name}/{channel_name}")
            return False

        packer = xdrlib.Packer()
        packer.pack_int(1)
        packer.pack_enum(sample_rate_type)
        packer.pack_int(sample_rate)
        packer.pack_int(len(data_points))

        print(f"  Subiendo {len(data_points)} puntos a {sensor_name}/{channel_name}...")
        for ts, value in data_points:
            packer.pack_hyper(int(ts))
            packer.pack_float(float(value))

        headers = {"Content-type": "application/xdr"}
        status, _, data = self._request(
            "POST",
            lambda: (
                f"/SensorCloud/devices/{self.device_id}/sensors/{sensor_name}"
                f"/channels/{channel_name}/streams/timeseries/data/?version=1&auth_token={self.auth_token}"
            ),
            body=packer.get_buffer(), headers=headers,
        )

        if status == http.client.CREATED:
            print(f"  ✓ {len(data_points)} puntos subidos exitosamente")
            return True
        print(f"  ✗ Error subiendo datos ({status}): {data.decode('utf-8', errors='ignore')}")
        self._record_error(f"subida fallida {sensor_name}/{channel_name} (HTTP {status})")
        return False

    def download_data_xdr(
        self, sensor_name: str, channel_name: str, start_time_ns: int, end_time_ns: int
    ) -> List[Tuple[int, float]]:
        """Descarga datos en formato XDR (rápido, formato binario)."""
        self._check_authenticated()
        headers = {"Accept": "application/xdr"}

        print(f"  Descargando datos de {sensor_name}/{channel_name}...")
        status, reason, body = self._request(
            "GET",
            lambda: (
                f"/SensorCloud/devices/{self.device_id}/sensors/{sensor_name}"
                f"/channels/{channel_name}/streams/timeseries/data/"
                f"?version=1&auth_token={self.auth_token}"
                f"&startTime={start_time_ns}&endTime={end_time_ns}"
            ),
            headers=headers,
        )

        data: List[Tuple[int, float]] = []
        if status == http.client.OK:
            unpacker = xdrlib.Unpacker(body)
            try:
                while True:
                    timestamp = unpacker.unpack_uhyper()
                    value = unpacker.unpack_float()
                    data.append((timestamp, value))
            except Exception:
                pass
            print(f"  ✓ {len(data)} puntos descargados")
            return data

        print(f"  ✗ Error descargando datos: {status} {reason}")
        if status != http.client.NOT_FOUND:  # 404 = sin datos en el rango, no es un fallo
            self._record_error(f"descarga fallida {sensor_name}/{channel_name} (HTTP {status})")
        return []

    def download_data_csv(self, sensor_name: str, channel_name: str, start_time: int, end_time: int) -> Optional[str]:
        """Descarga datos en formato CSV ya generado por el servidor."""
        self._check_authenticated()

        selector_ts = f"{sensor_name}({channel_name})"
        headers = {"Accept": "text/csv"}

        print(f"  Descargando CSV de {sensor_name}/{channel_name}...")
        status, reason, body = self._request(
            "GET",
            lambda: (
                f"/SensorCloud/devices/{self.device_id}/download/timeseries/csv/"
                f"?selector_ts={selector_ts}&startTime={start_time}&endTime={end_time}"
                f"&nan=0&timeFmt=unix&version=1&auth_token={self.auth_token}"
            ),
            headers=headers,
        )

        if status == http.client.OK:
            raw_data = body.decode("utf-8")
            print("  ✓ Descarga CSV completa")
            return raw_data
        print(f"  ✗ Error descargando CSV: {status} {reason}")
        return None
    
    def get_latest_data_point(self, sensor_name: str, channel_name: str) -> Optional[Tuple[int, float]]:
        """Devuelve (timestamp_ns, valor) del último punto ya subido a un canal, o None si el canal no tiene datos todavía."""
        self._check_authenticated()
        headers = {"Accept": "application/xdr"}

        status, reason, data = self._request(
            "GET",
            lambda: (
                f"/SensorCloud/devices/{self.device_id}/sensors/{sensor_name}"
                f"/channels/{channel_name}/streams/timeseries/data/latest/"
                f"?version=1&auth_token={self.auth_token}"
            ),
            headers=headers,
        )

        if status == http.client.OK:
            if not data:
                return None
            unpacker = xdrlib.Unpacker(data)
            timestamp = unpacker.unpack_uhyper()
            value = unpacker.unpack_float()
            return timestamp, value

        if status == http.client.NOT_FOUND:
            return None

        print(f"  ✗ Error obteniendo último punto de {sensor_name}/{channel_name}: {status} {reason}")
        self._record_error(f"consulta del último punto fallida {sensor_name}/{channel_name} (HTTP {status})")
        return None

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def parse_channel_path(channel_path: str) -> Tuple[str, str]:
    """
    Parsea "sensor_canal" -> (sensor, canal).

    Usa el ÚLTIMO guión bajo como separador para soportar nombres de
    sensor que también contienen guiones bajos (p. ej. "sigma_ch1").
    """
    idx = channel_path.rfind("_")
    if idx == -1:
        raise ValueError(f"Formato de canal inválido: '{channel_path}'. Debe contener '_'.")
    return channel_path[:idx], channel_path[idx + 1:]


def create_sensors_and_channels(client: SensorCloudClient, channel_paths: List[str]) -> None:
    """Crea, en el dispositivo destino, los sensores y canales listados en `channel_paths`."""
    print("\n--- Creando estructura en dispositivo destino ---")
    sensors_created = set()
    for channel_path in channel_paths:
        sensor, channel = parse_channel_path(channel_path)
        if sensor not in sensors_created:
            client.add_sensor(sensor)
            sensors_created.add(sensor)
        client.add_channel(sensor, channel)
