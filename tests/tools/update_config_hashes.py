"""Regenera tests/golden/config_hashes.json.

Úsalo SOLO cuando el dueño del proyecto cambie un config/*.json a propósito:

    python tests/tools/update_config_hashes.py

El hash es del JSON *canónico* (claves ordenadas, sin espacios), así que
cambios de formato/espacios no lo alteran; cambios de contenido, sí.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tests" / "golden" / "config_hashes.json"


def canonical_hash(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    canon = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def compute() -> dict:
    return {p.name: canonical_hash(p) for p in sorted((ROOT / "config").glob("*.json"))}


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    hashes = compute()
    OUT.write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(hashes)} hashes escritos en {OUT}", file=sys.stderr)
