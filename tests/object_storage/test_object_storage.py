"""Object Storage usa uma API key propria de OS, guardada na workspace
(`mgc object-storage api-key set`), nao o token de login.

A fixture `os_mgc` lista as chaves de OS da conta e ativa uma delas no config
ISOLADO do teste (o config do usuario nao muda). Sem nenhuma chave na conta, os
testes de bucket pulam com motivo."""

import json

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
def test_api_key_create_get_current_revoke(mgc, resources, names):
    """API key de OS (gratis): criar, ler, ativar e conferir `current`, revogar; a lista nao a traz mais ativa."""
    name = names.name("oskey")
    created = ok(os_(mgc, "api-key", "create", f"--name={name}", "--description=mgccli-tests", region=False))
    key_id = created.get("uuid") or created.get("id")
    assert key_id, created
    key = resources.add("os_api_key", key_id, name=name)
    got = ok(os_(mgc, "api-key", "get", key_id, region=False))
    assert got.get("name") == name, got
    ok(os_(mgc, "api-key", "set", key_id, region=False))
    cur = os_(mgc, "api-key", "current", region=False)
    assert cur.ok and key_id in cur.stdout, cur.why()
    ok(os_(mgc, "api-key", "revoke", key_id, "--no-confirm", region=False))
    still = [k for k in _keys(mgc) if k.get("uuid") == key_id and not k.get("revoked_at")]
    assert not still, still
    resources.mark_deleted(key)


@pytest.mark.lifecycle
def test_bucket_lifecycle(os_mgc, resources, names, tmp_path):
    """Bucket privado: criar, listar, configuracoes (versionamento, ACL, CORS, label, policy, public-url),
    objetos (upload, list, head, download, acl, copy, move, presign, public-url, versions, upload-dir,
    sync, copy-all, download-all, move-dir, delete, delete-all) e apagar. Tudo sai no fim."""
    mgc = os_mgc
    name = names.name("bkt")
    r = os_(mgc, "buckets", "create", name)
    assert r.ok, r.why()
    bucket = resources.add("bucket", name, name=name)
    assert name in _bucket_names(ok(os_(mgc, "buckets", "list")))

    # versionamento: ligar, ler, suspender, ler
    ok(os_(mgc, "buckets", "versioning", "enable", name))
    assert "enabled" in str(ok(os_(mgc, "buckets", "versioning", "get", name))).lower()
    ok(os_(mgc, "buckets", "versioning", "suspend", name))
    assert "suspended" in str(ok(os_(mgc, "buckets", "versioning", "get", name))).lower()

    # ACL: publico-leitura, ler, volta a privado (nunca fica publico)
    ok(os_(mgc, "buckets", "acl", "set", name, "--public-read"))
    assert "READ" in str(ok(os_(mgc, "buckets", "acl", "get", name)))
    ok(os_(mgc, "buckets", "acl", "set", name, "--private"))
    assert "AllUsers" not in str(ok(os_(mgc, "buckets", "acl", "get", name)))

    # CORS
    cors = {"CORSRules": [{"AllowedMethods": ["GET"], "AllowedOrigins": ["https://example.invalid"]}]}
    ok(os_(mgc, "buckets", "cors", "set", name, f"--cors={json.dumps(cors)}"))
    assert "example.invalid" in str(ok(os_(mgc, "buckets", "cors", "get", name)))
    ok(os_(mgc, "buckets", "cors", "delete", name, "--no-confirm"))
    assert "example.invalid" not in os_(mgc, "buckets", "cors", "get", name).stdout

    # label
    ok(os_(mgc, "buckets", "label", "set", name, "mgccli-tests"))
    assert "mgccli-tests" in str(ok(os_(mgc, "buckets", "label", "get", name)))
    ok(os_(mgc, "buckets", "label", "delete", name, "mgccli-tests", "--no-confirm"))
    assert "mgccli-tests" not in os_(mgc, "buckets", "label", "get", name).stdout

    # policy: so nega (nunca abre o bucket)
    policy = {"Version": "2012-10-17", "Statement": [{"Effect": "Deny", "Principal": "*", "Action": "s3:DeleteBucket",
                                                      "Resource": f"{name}"}]}
    ok(os_(mgc, "buckets", "policy", "set", name, f"--policy={json.dumps(policy)}"))
    assert "Deny" in str(ok(os_(mgc, "buckets", "policy", "get", name)))
    ok(os_(mgc, "buckets", "policy", "delete", name, "--no-confirm"))
    assert "Deny" not in os_(mgc, "buckets", "policy", "get", name).stdout

    assert name in os_(mgc, "buckets", "public-url", name).stdout

    # objetos
    src = tmp_path / "hello.txt"
    src.write_text("mgccli-tests\n")
    obj = f"{name}/dir/hello.txt"
    ok(os_(mgc, "objects", "upload", str(src), obj))
    listed = str(ok(os_(mgc, "objects", "list", name, "--recursive")))
    assert "hello.txt" in listed
    ok(os_(mgc, "objects", "head", obj))
    out = tmp_path / "down.txt"
    ok(os_(mgc, "objects", "download", obj, str(out)))
    assert out.read_text() == src.read_text()
    ok(os_(mgc, "objects", "acl", "set", obj, "--private"))
    ok(os_(mgc, "objects", "acl", "get", obj))
    ok(os_(mgc, "objects", "versions", obj))
    assert "http" in os_(mgc, "objects", "presign", obj, "--expires-in=5m").stdout
    assert name in os_(mgc, "objects", "public-url", obj).stdout
    ok(os_(mgc, "objects", "copy", obj, f"{name}/copy/hello.txt"))
    ok(os_(mgc, "objects", "move", f"{name}/copy/hello.txt", f"{name}/moved/hello.txt"))
    listed = str(ok(os_(mgc, "objects", "list", name, "--recursive")))
    assert "moved/hello.txt" in listed and "copy/hello.txt" not in listed

    # diretorios: upload-dir, sync, copy-all, download-all, move-dir
    local = tmp_path / "local"
    local.mkdir()
    for i in range(2):
        (local / f"f{i}.txt").write_text(f"{i}\n")
    ok(os_(mgc, "objects", "upload-dir", str(local), f"{name}/up/"))
    (local / "f2.txt").write_text("2\n")
    ok(os_(mgc, "objects", "sync", str(local), f"{name}/up/"))
    assert "up/f2.txt" in str(ok(os_(mgc, "objects", "list", name, "--recursive")))
    ok(os_(mgc, "objects", "copy-all", f"{name}/up", f"{name}/up2/"))
    got_dir = tmp_path / "got"
    ok(os_(mgc, "objects", "download-all", f"{name}/up2", str(got_dir)))
    assert any(got_dir.rglob("f2.txt"))
    ok(os_(mgc, "objects", "move-dir", f"{name}/up2", f"{name}/up3"))
    ok(os_(mgc, "objects", "delete", obj, "--no-confirm"))
    ok(os_(mgc, "objects", "delete-all", name, "--no-confirm"))
    assert "f2.txt" not in str(ok(os_(mgc, "objects", "list", name, "--recursive")))

    ok(os_(mgc, "buckets", "delete", name, "--recursive", "--no-confirm"))
    assert name not in _bucket_names(ok(os_(mgc, "buckets", "list")))
    resources.mark_deleted(bucket)
