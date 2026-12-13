"""Comandos interativos de `mgc auth`: MANUAIS (um humano responde ao prompt).

Rode num terminal com `-s` (sem captura), senao pulam:
    uv run --frozen pytest -m manual -s --target=mgc-real tests/auth/test_auth_interactive.py
Tudo acontece no config isolado do teste; o seu ~/.config/mgc nao muda."""

from __future__ import annotations

import sys

import pytest

from mgctests.checks import ok, ok_json

pytestmark = [pytest.mark.auth, pytest.mark.manual]


def _need_tty() -> None:
    if not sys.stdin.isatty():
        pytest.skip("interativo: rode com -s num terminal")


def test_login_in_isolated_config(mgc_fresh):
    """auth login (abre o navegador) -> auth access-token. Config isolado, sem token antes."""
    _need_tty()
    assert mgc_fresh.interactive("auth", "login") == 0
    token = mgc_fresh.run("auth", "access-token")
    assert token.ok and token.stdout.strip(), "login concluido, mas sem access-token no config isolado"


@pytest.mark.requires_login
def test_tenant_select(mgc):
    """auth tenant select (escolha qualquer tenant da lista) -> tenant current esta na lista."""
    _need_tty()
    assert mgc.interactive("auth", "tenant", "select") == 0
    current = ok(mgc.run("auth", "tenant", "current"))
    tenants = ok_json(mgc.run("auth", "tenant", "list"), list)
    assert any(t.get("uuid") == current.get("uuid") for t in tenants)
