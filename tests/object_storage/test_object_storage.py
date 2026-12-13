"""Object Storage usa a API key de OS configurada na workspace
(`mgc object-storage api-key set`), nao o token de login. Sem ela, pula com motivo.
As variaveis MGC_OBJ_KEY_* do workflow antigo nunca foram lidas pelos testes."""

import pytest

from mgctests.checks import ok


def os_(mgc, *a):
    return mgc.run("object-storage", *a, region=True)


def _require_os_key(r):
    if not r.ok and "api-key not set" in r.stderr:
        pytest.skip("object-storage sem API key configurada na workspace (`mgc object-storage api-key set`)")


def _bucket_names(data):
    if isinstance(data, dict):
        rows = data.get("Buckets") or data.get("buckets") or []
    else:
        rows = data or []
    return {b.get("name") or b.get("Name") for b in rows if isinstance(b, dict)}


@pytest.mark.smoke
def test_buckets_list(mgc):
    r = os_(mgc, "buckets", "list")
    _require_os_key(r)
    ok(r)


@pytest.mark.lifecycle
def test_bucket_lifecycle(mgc, resources, names):
    probe = os_(mgc, "buckets", "list")
    _require_os_key(probe)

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
