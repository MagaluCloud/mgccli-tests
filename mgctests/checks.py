"""Asserts reutilizaveis. Mensagens sempre passam por Result.why() (mascarado)."""

from __future__ import annotations

from typing import Any

import pytest

from .cli import Result


def skip_if_missing_command(r: Result) -> None:
    """Binario antigo (nao principal) sem o comando: pula. No principal e falha."""
    if not r.ok and not r.primary and "unknown command" in r.stderr:
        pytest.skip(f"este binario nao tem o comando: {r.stderr.strip().splitlines()[0]}")


def ok(r: Result) -> Any:
    skip_if_missing_command(r)
    assert r.ok, r.why()
    return r.json


def ok_json(r: Result, kind: type | tuple[type, ...] = (dict, list)) -> Any:
    data = ok(r)
    assert isinstance(data, kind), f"esperava JSON {kind}, veio {type(data).__name__}\n{r.why()}"
    return data


def items(r: Result, *keys: str) -> list[dict]:
    """Lista de itens de uma resposta de listagem (lista pura ou dict com a chave)."""
    data = ok_json(r)
    if isinstance(data, list):
        return data
    for k in keys:
        if isinstance(data.get(k), list):
            return data[k]
    raise AssertionError(f"listagem sem nenhuma das chaves {keys}\n{r.why()}")


def has_keys(obj: dict, *keys: str, r: Result | None = None) -> None:
    missing = [k for k in keys if k not in obj]
    assert not missing, f"faltam campos {missing} em {sorted(obj)}" + (f"\n{r.why()}" if r else "")


def fails(r: Result) -> None:
    assert not r.timed_out, f"travou (timeout)\n{r.why()}"
    assert r.rc != 0, f"esperava falha\n{r.why()}"


def missing_required(r: Result, *flags: str) -> None:
    """Validacao local de flag obrigatoria: falha, menciona cada flag, e nao chegou na API."""
    fails(r)
    err = r.stderr
    assert "required" in err.lower(), r.why()
    for f in flags:
        assert f"--{f}" in err, f"flag --{f} nao citada\n{r.why()}"
    assert "Request ID" not in err, f"chegou a chamar a API\n{r.why()}"


def gone(r: Result) -> None:
    assert r.not_found, f"esperava 'nao encontrado'\n{r.why()}"
