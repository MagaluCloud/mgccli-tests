"""`mgc auth clients` (aplicacoes OAuth). A CLI nao apaga client, entao:
- update roda no automatico contra UMA aplicacao fixa de teste, lida de
  MGCTESTS_OAUTH_CLIENT_ID (o UUID do client, como `auth clients list` mostra).
  Sem ela, pula e diz por que. O teste muda so a descricao e a devolve no fim.
- create e manual: cria uma aplicacao que so sai pelo console."""

from __future__ import annotations

import os

import pytest

from mgctests.checks import ok, ok_json

pytestmark = [pytest.mark.auth, pytest.mark.requires_login]

ENV_CLIENT = "MGCTESTS_OAUTH_CLIENT_ID"


def _find(mgc, client_id: str) -> dict | None:
    for c in ok_json(mgc.run("auth", "clients", "list"), list):
        if client_id in (c.get("id"), c.get("uuid"), c.get("client_id")):
            return c
    return None


@pytest.mark.lifecycle
def test_client_update_fixed_app(mgc, names):
    """list -> update (descricao) -> list -> update (descricao original) -> list."""
    client_id = os.environ.get(ENV_CLIENT)
    if not client_id:
        pytest.skip(f"defina {ENV_CLIENT} com o UUID de uma aplicacao OAuth de teste: a CLI nao apaga "
                    "client, entao o teste so atualiza uma aplicacao fixa e nunca cria")
    before = _find(mgc, client_id)
    assert before is not None, f"{ENV_CLIENT} nao aparece em `auth clients list`"
    original = before.get("description") or ""
    new = f"mgccli-tests {names.name('desc')}"
    ok(mgc.run("auth", "clients", "update", client_id, f"--description={new}"))
    try:
        assert (_find(mgc, client_id) or {}).get("description") == new
    finally:
        ok(mgc.run("auth", "clients", "update", client_id, f"--description={original}"))
    assert (_find(mgc, client_id) or {}).get("description") == original


@pytest.mark.manual
@pytest.mark.lifecycle
def test_client_create(mgc, names):
    """MANUAL: cria uma aplicacao OAuth que a CLI nao consegue apagar (remova pelo console)."""
    name = names.name("oauth")
    created = ok(mgc.run(
        "auth", "clients", "create", f"--name={name}", "--description=mgccli-tests (apagar pelo console)",
        "--redirect-uris=https://example.invalid/callback",
        "--client-term-url=https://example.invalid/termos", "--client-privacy-term-url=https://example.invalid/privacidade",
    ))
    print(f"\nclient criado: {name}. Remova em console.magalu.cloud > conta > aplicacoes. Resposta: {created}")
    assert _find(mgc, created.get("uuid") or created.get("id") or created.get("client_id")) is not None
