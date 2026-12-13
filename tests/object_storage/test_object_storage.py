"""Object Storage usa uma API key propria de OS, guardada na workspace
(`mgc object-storage api-key set`), nao o token de login.

A fixture `os_mgc` lista as chaves de OS da conta e ativa uma delas no config
ISOLADO do teste (o config do usuario nao muda). Sem nenhuma chave na conta, os
testes de bucket pulam com motivo."""

import pytest

from mgctests.checks import has_keys, items, ok

pytestmark = [pytest.mark.requires_login]


def os_(mgc, *a, region=True):
    return mgc.run("object-storage", *a, region=region)


def _keys(mgc) -> list[dict]:
    return items(os_(mgc, "api-key", "list", region=False))


def _bucket_names(data):
    if isinstance(data, dict):
        rows = data.get("Buckets") or data.get("buckets") or []
    else:
        rows = data or []
    return {b.get("name") or b.get("Name") for b in rows if isinstance(b, dict)}


@pytest.mark.smoke
def test_api_key_list(mgc):
    keys = _keys(mgc)
    for k in keys:
        has_keys(k, "uuid", "name")


def test_api_key_set_changes_current(mgc):
    """`set` so grava a chave escolhida no config isolado do teste."""
    keys = _keys(mgc)
    if not keys:
        pytest.skip("a conta nao tem API key de object storage")
    chosen = keys[-1]
    ok(os_(mgc, "api-key", "set", chosen["uuid"], region=False))
    current = ok(os_(mgc, "api-key", "current", region=False))
    assert chosen["uuid"] in str(current), f"api-key current nao mostra {chosen['uuid']}: {current}"


def test_api_key_set_unknown_uuid_fails(mgc):
    r = os_(mgc, "api-key", "set", "00000000-0000-0000-0000-000000000000", region=False)
    assert not r.ok, r.why()


@pytest.mark.smoke
def test_buckets_list(os_mgc):
    ok(os_(os_mgc, "buckets", "list"))


@pytest.mark.lifecycle
def test_bucket_lifecycle(os_mgc, resources, names):
    """create -> list -> update (versionamento) -> get -> delete -> list sem ele."""
    mgc = os_mgc
    name = names.name("bkt")
    r = os_(mgc, "buckets", "create", name)
    assert r.ok, r.why()
    bucket = resources.add("bucket", name, name=name)
    assert name in _bucket_names(ok(os_(mgc, "buckets", "list")))

    ok(os_(mgc, "buckets", "versioning", "enable", name))
    assert "enabled" in str(ok(os_(mgc, "buckets", "versioning", "get", name))).lower()

    ok(os_(mgc, "buckets", "delete", name, "--recursive", "--no-confirm"))
    assert name not in _bucket_names(ok(os_(mgc, "buckets", "list")))
    resources.mark_deleted(bucket)
