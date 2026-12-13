"""Leitura de config/resources.json (tipos fixos e tempos limite)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = REPO_ROOT / "config" / "resources.json"


@lru_cache(maxsize=1)
def load() -> dict:
    with CONFIG_FILE.open(encoding="utf-8") as fh:
        return json.load(fh)


def product(name: str) -> dict:
    return load()[name]


def timeout(name: str) -> int:
    t = load()["timeouts_s"]
    return int(t.get(name, t["default"]))
