"""Regiao escolhida por quem roda (--mgc-region / --region), sem padrao fixo.

As regioes validas vem da propria CLI (`mgc config get-schema region`, que e
local e nao fala com nenhuma API), entao uma regiao nova passa a valer sem
mudar a suite. Testes que precisam de "outra regiao" (copia de snapshot,
troca de endpoint) usam other(): a primeira regiao da CLI diferente da escolhida.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache

EXEMPLO = "br-se1, br-ne1"


@lru_cache(maxsize=8)
def valid(binary_path: str) -> tuple[str, ...]:
    """Regioes que o binario aceita (enum do schema de config), em config isolado vazio."""
    home = tempfile.mkdtemp(prefix="mgccli-tests-regions-")
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("MGC_")}
        env["XDG_CONFIG_HOME"] = home
        p = subprocess.run([binary_path, "config", "get-schema", "region", "-o", "json", "--raw"],
                           capture_output=True, text=True, timeout=30, env=env, check=False)
        if p.returncode != 0:
            return ()
        enum = (json.loads(p.stdout) or {}).get("enum") or []
        return tuple(str(r) for r in enum)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ()
    finally:
        shutil.rmtree(home, ignore_errors=True)


def require(region: str | None, binary_path: str, option: str = "--mgc-region") -> str:
    """Devolve a regiao escolhida ou explica o que falta. Levanta ValueError."""
    known = valid(binary_path)
    lista = ", ".join(known) if known else EXEMPLO
    if not region:
        raise ValueError(f"escolha a regiao com {option}=<regiao> (a CLI aceita: {lista}); "
                         "a suite nao tem regiao padrao")
    if known and region not in known:
        raise ValueError(f"{option}={region}: regiao desconhecida para {binary_path} (aceitas: {lista})")
    return region


def other(region: str, binary_path: str) -> str | None:
    """Primeira regiao da CLI diferente da escolhida (None se a CLI so conhece uma)."""
    return next((r for r in valid(binary_path) if r != region), None)
