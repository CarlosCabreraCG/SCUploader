"""Higiene del repositorio: secretos versionados y dependencias."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.xfail(reason="SEC-01: .env.ca/.co/.mo/.p3/.p4 están versionados con API keys reales")
def test_sec_01_no_hay_env_versionados():
    """T-SEC-01: git ls-files '.env*' solo puede devolver .env.example."""
    try:
        out = subprocess.run(
            ["git", "ls-files", ".env*"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git no disponible o no es un repositorio")
    assert set(out) <= {".env.example"}, f"archivos .env versionados: {sorted(set(out) - {'.env.example'})}"


def _requirements() -> set[str]:
    names = set()
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line:
            names.add(re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0].lower())
    return names


def test_env_01_requirements_declara_requests():
    """T-ENV-01 (estático): lo que importa el código está en requirements.txt."""
    assert "requests" in _requirements()


def test_env_01_requirements_declara_tzdata():
    assert "tzdata" in _requirements()


@pytest.mark.local
@pytest.mark.xfail(strict=False, reason="B-17: .env.p4 apunta a config/sensors_config_4.json, que no existe")
def test_cfg_10_cada_env_local_apunta_a_json_existentes():
    """T-CFG-10 (solo local): CONFIG_FILE de cada .env.* existe. Lee solo CONFIG_FILE, nunca imprime claves."""
    from dotenv import dotenv_values

    envs = [p for p in ROOT.glob(".env*") if p.name != ".env.example"]
    if not envs:
        pytest.skip("no hay .env.* locales")
    missing = []
    for env in envs:
        raw = dotenv_values(env).get("CONFIG_FILE") or ""
        for cfg in (c.strip() for c in raw.split(",") if c.strip()):
            if not (ROOT / cfg).exists():
                missing.append(f"{env.name} -> {cfg}")
    assert not missing, missing
