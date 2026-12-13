"""Container Registry: casos MANUAIS (fora da execucao padrao; rode com -m manual).

Cada teste diz o que precisa. Sem o que pede, pula e explica.
- membros: um segundo usuario da organizacao (MGCTESTS_SECOND_USER_ID, UUID)
- troca de senha: invalida o `docker login` atual de quem usa o registry
- users create/delete: mexe no usuario do registry da propria conta
- proxy-cache: credenciais de um registro externo (MGCTESTS_EXT_REGISTRY_*)
"""

from __future__ import annotations

import os

import pytest

from mgctests.checks import has_keys, items, ok
from mgctests.wait import wait_gone

pytestmark = [pytest.mark.manual]


def cr(mgc, *a):
    return mgc.run("container-registry", *a, region=True)


def _env(name: str, why: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"defina {name} ({why})")
    return value


@pytest.mark.lifecycle
def test_registry_members_lifecycle(mgc, resources, names):
    """members create -> get -> update -> get -> delete. Precisa de outro usuario."""
    user_id = _env("MGCTESTS_SECOND_USER_ID", "UUID de outro usuario da organizacao")
    reg_name = names.alnum("cr")
    reg = resources.add_from("registry", cr(mgc, "registries", "create", f"--name={reg_name}"), name=reg_name)

    member = ok(cr(mgc, "members", "create", reg.id, f"--user-id={user_id}", "--role=guest"))
    member_id = member.get("id") or member.get("member_id")
    got = ok(cr(mgc, "members", "get", reg.id, member_id))
    has_keys(got, "role")
    ok(cr(mgc, "members", "update", reg.id, member_id, "--role=developer"))
    assert ok(cr(mgc, "members", "get", reg.id, member_id))["role"].lower() == "developer"
    assert any(m.get("id") == member_id for m in items(cr(mgc, "members", "list", reg.id), "results"))
    ok(cr(mgc, "members", "delete", reg.id, member_id, "--no-confirm"))
    assert not cr(mgc, "members", "get", reg.id, member_id).ok

    ok(cr(mgc, "registries", "delete", reg.id, "--no-confirm"))
    wait_gone(lambda: cr(mgc, "registries", "get", reg.id), timeout=300, what="registry apagado")
    resources.mark_deleted(reg)


def test_credentials_password_reset(mgc):
    """ATENCAO: troca a senha do registry e derruba todo `docker login` atual da conta."""
    _env("MGCTESTS_ALLOW_REGISTRY_PASSWORD_RESET", "=1 para confirmar que pode trocar a senha")
    before = cr(mgc, "credentials", "get")
    assert before.ok, before.stderr[:300]
    reset = cr(mgc, "credentials", "password")
    assert reset.ok, reset.stderr[:300]
    after = cr(mgc, "credentials", "get")
    assert after.ok, after.stderr[:300]
    assert after.json["password"] != before.json["password"], "a senha nao mudou"


@pytest.mark.lifecycle
def test_registry_user_recreate(mgc):
    """users get -> delete -> create -> get. Recria o usuario do registry da conta."""
    _env("MGCTESTS_ALLOW_REGISTRY_USER_RECREATE", "=1 para confirmar que pode recriar o usuario do registry")
    current = ok(cr(mgc, "users", "get"))
    ok(cr(mgc, "users", "delete", current["id"], "--no-confirm"))
    ok(cr(mgc, "users", "create"))
    assert ok(cr(mgc, "users", "get"))["id"]


@pytest.mark.lifecycle
def test_proxy_cache_with_external_registry(mgc, names):
    """proxy-caches status create (valida credenciais) -> create -> get -> list -> update -> get
    -> status list -> delete -> get 404. get/update/status/delete dependem do create, por isso manuais."""
    url = _env("MGCTESTS_EXT_REGISTRY_URL", "URL do registro externo, ex.: https://registry-1.docker.io")
    provider = _env("MGCTESTS_EXT_REGISTRY_PROVIDER", "provider aceito pela API, ex.: dockerhub")
    key = _env("MGCTESTS_EXT_REGISTRY_KEY", "usuario/chave do registro externo")
    secret = _env("MGCTESTS_EXT_REGISTRY_SECRET", "senha/token do registro externo")
    creds = [f"--provider={provider}", f"--url={url}", f"--access-key={key}", f"--access-secret={secret}"]
    status = cr(mgc, "proxy-caches", "status", "create", *creds)
    assert status.ok, status.stderr[:300]
    name = names.alnum("pc")
    pc = ok(cr(mgc, "proxy-caches", "create", f"--name={name}", *creds))
    try:
        assert ok(cr(mgc, "proxy-caches", "get", pc["id"]))["name"] == name
        assert any(p.get("id") == pc["id"] for p in items(cr(mgc, "proxy-caches", "list"), "results"))
        ok(cr(mgc, "proxy-caches", "update", pc["id"], "--description=mgccli-tests atualizado"))
        assert ok(cr(mgc, "proxy-caches", "get", pc["id"])).get("description") == "mgccli-tests atualizado"
        ok(cr(mgc, "proxy-caches", "status", "list", pc["id"]))
    finally:
        ok(cr(mgc, "proxy-caches", "delete", pc["id"], "--no-confirm"))
    assert not cr(mgc, "proxy-caches", "get", pc["id"]).ok
