"""`mgc auth` no modo login (token do `mgc auth login` local, sem --api-key).

Religa os testes de leitura do antigo tests/test_auth.py, que estava inteiro
desligado com `pytest.skip(allow_module_level=True)`.
"""

import pytest

from mgctests.auth import jwt_claims
from mgctests.checks import fails, has_keys, items, ok, ok_json
from mgctests.fakeproxy import TARGET_REAL

pytestmark = [pytest.mark.auth, pytest.mark.requires_login]

TENANT_FIELDS = ("uuid", "legal_name", "email", "is_delegated", "is_managed")


@pytest.mark.smoke
def test_access_token_validate(mgc):
    r = mgc.run("auth", "access-token", "--validate")
    assert r.ok, r.why()


def test_access_token_is_jwt_for_current_tenant(mgc):
    r = mgc.run("auth", "access-token")
    assert r.ok, r.why()
    token = r.json if isinstance(r.json, str) else r.stdout.strip().strip('"')
    claims = jwt_claims(token)
    assert claims.get("exp") and claims.get("tenant"), "access-token nao e um JWT com exp/tenant"
    current = ok_json(mgc.run("auth", "tenant", "current"), dict)
    # a claim pode vir com prefixo (ex.: "<org>.<uuid>")
    assert str(claims["tenant"]).endswith(current["uuid"]), "tenant do token difere de `auth tenant current`"


def test_tenant_list(mgc):
    tenants = items(mgc.run("auth", "tenant", "list"))
    assert tenants, "nenhum tenant"
    for t in tenants:
        has_keys(t, *TENANT_FIELDS)


@pytest.mark.smoke
def test_tenant_current_is_in_list(mgc):
    current = ok_json(mgc.run("auth", "tenant", "current"), dict)
    has_keys(current, *TENANT_FIELDS)
    uuids = {t["uuid"] for t in items(mgc.run("auth", "tenant", "list"))}
    assert current["uuid"] in uuids


@pytest.mark.parametrize("form", ["positional", "flag"])
def test_tenant_set_same_tenant(mgc, form):
    """`tenant set <uuid>` (v0.69.0; `select` e interativo e nao e testado)."""
    current = ok_json(mgc.run("auth", "tenant", "current"), dict)["uuid"]
    args = [current] if form == "positional" else [f"--uuid={current}"]
    ok(mgc.run("auth", "tenant", "set", *args))
    assert ok(mgc.run("auth", "tenant", "current"))["uuid"] == current
    assert mgc.run("auth", "access-token", "--validate").ok


def test_tenant_set_switch_and_restore(mgc):
    """Troca para outro tenant e volta. O restore fica em finally: o token que sai
    deste teste vira a semente dos proximos (e o writeback recusa tenant diferente)."""
    current = ok_json(mgc.run("auth", "tenant", "current"), dict)["uuid"]
    others = [t["uuid"] for t in items(mgc.run("auth", "tenant", "list")) if t["uuid"] != current]
    if not others:
        pytest.skip("usuario so tem um tenant")
    try:
        ok(mgc.run("auth", "tenant", "set", others[0]))
        assert ok(mgc.run("auth", "tenant", "current"))["uuid"] == others[0]
    finally:
        restore = mgc.run("auth", "tenant", "set", current)
    assert restore.ok, restore.why()
    assert ok(mgc.run("auth", "tenant", "current"))["uuid"] == current


def test_tenant_set_invalid_uuid_fails(mgc):
    current = ok_json(mgc.run("auth", "tenant", "current"), dict)["uuid"]
    fails(mgc.run("auth", "tenant", "set", "00000000-0000-0000-0000-000000000000"))
    # nao pode ter mudado de tenant
    assert ok(mgc.run("auth", "tenant", "current"))["uuid"] == current


def test_clients_list(mgc):
    """So leitura: a CLI nao tem delete de client, entao nao criamos nenhum."""
    clients = ok_json(mgc.run("auth", "clients", "list"), list)
    for c in clients:
        has_keys(c, "client_id", "name")


def test_api_key_list(mgc):
    """Leitura pura (sem criar chave): a listagem responde e cada item tem a forma esperada."""
    for k in items(mgc.run("auth", "api-key", "list")):
        has_keys(k, "id", "name", "start_validity")


def test_logout_clears_isolated_session(mgc, mgc_session):
    """`logout` apaga a sessao do config isolado: depois dele `access-token` falha.

    So roda com o token de mentira do servidor fake. Na MGC real o config isolado
    leva o token do login local, e o logout encerraria essa sessao: la e passo manual
    (com um login descartavel, ver o passo a passo)."""
    if mgc_session.target == TARGET_REAL:
        pytest.skip("logout na MGC real encerra a sessao do login local: passo manual com login descartavel")
    assert mgc.run("auth", "access-token").ok
    r = mgc.run("auth", "logout", json_output=False)
    assert r.ok, r.why()
    fails(mgc.run("auth", "access-token"))
