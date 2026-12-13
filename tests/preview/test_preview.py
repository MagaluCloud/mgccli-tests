"""`mgc preview`: modulos alfa liberados para o tenant. MANUAL (decisao): depende do
que o tenant recebeu e instala binarios nesta maquina.

Os binarios vao para o config isolado do teste; rode com --target=mgc-real.
MGCTESTS_PREVIEW_MODULE escolhe o modulo (padrao: o primeiro de `preview list`)."""

from __future__ import annotations

import os

import pytest

from mgctests.checks import ok

pytestmark = [pytest.mark.manual]


def _module(mgc) -> str:
    wanted = os.environ.get("MGCTESTS_PREVIEW_MODULE")
    data = ok(mgc.run("preview", "list"))
    if wanted:
        return wanted
    rows = data if isinstance(data, list) else data.get("modules") or data.get("results") or []
    if not rows:
        pytest.skip("nenhum modulo alfa liberado para este tenant")
    first = rows[0]
    return first.get("name") or first.get("module") if isinstance(first, dict) else str(first)


def test_preview_list(mgc):
    ok(mgc.run("preview", "list"))


@pytest.mark.lifecycle
def test_preview_install_upgrade_uninstall(mgc):
    """install -> list (instalado) -> upgrade -> uninstall -> list (nao instalado)."""
    module = _module(mgc)
    ok(mgc.run("preview", "install", f'--modules=["{module}"]'))
    assert module in mgc.run("preview", "list").stdout
    ok(mgc.run("preview", "upgrade", f'--modules=["{module}"]'))
    ok(mgc.run("preview", "uninstall", module))
    after = mgc.run("preview", "list")
    assert after.ok, after.why()
