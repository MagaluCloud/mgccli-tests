"""Nomes de recursos efemeros: mgccli-test-<run-id>-<sufixo>.

O prefixo `mgccli-test-` e o que `make sweep` procura. Recursos que nao aceitam
hifen (container registry: so minusculas e digitos) usam `mgcclitest<run-id>...`.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime

from . import settings

PREFIX = settings.load().get("name_prefix", "mgccli-test")
ALNUM_PREFIX = re.sub(r"[^a-z0-9]", "", PREFIX)


def new_run_id() -> str:
    return datetime.now().strftime("%y%m%d%H%M") + "-" + secrets.token_hex(2)


class Namer:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.prefix = f"{PREFIX}-{run_id}"

    def name(self, suffix: str, max_len: int = 63) -> str:
        """mgccli-test-2612130350-a1b2-vm-3f9c (minusculas, hifens)."""
        clean = re.sub(r"[^a-z0-9-]", "-", suffix.lower()).strip("-")
        value = f"{self.prefix}-{clean}-{secrets.token_hex(2)}"
        if len(value) > max_len:
            raise ValueError(f"nome {value!r} passa de {max_len} caracteres")
        return value

    def alnum(self, suffix: str, max_len: int = 45) -> str:
        """mgcclitest2612130350a1b2cr3f9c (para quem nao aceita hifen)."""
        clean = re.sub(r"[^a-z0-9]", "", suffix.lower())
        rid = re.sub(r"[^a-z0-9]", "", self.run_id)
        value = f"{ALNUM_PREFIX}{rid}{clean}{secrets.token_hex(2)}"
        return value[:max_len]


def is_test_name(name: str | None) -> bool:
    return bool(name) and (name.startswith(PREFIX + "-") or name.startswith(ALNUM_PREFIX))
