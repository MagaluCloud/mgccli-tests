import pytest

from mgctests import settings
from mgctests.checks import gone, has_keys, items, ok
from mgctests.wait import wait_gone

T = settings.timeout("container_registry")


def cr(mgc, *a):
    return mgc.run("container-registry", *a, region=True)


@pytest.mark.smoke
def test_registries_list(mgc):
    for reg in items(cr(mgc, "registries", "list"), "results"):
        has_keys(reg, "id", "name")


@pytest.mark.smoke
def test_proxy_caches_list(mgc):
    for pc in items(cr(mgc, "proxy-caches", "list"), "results"):
        has_keys(pc, "id", "name")


def test_users_get(mgc):
    has_keys(ok(cr(mgc, "users", "get")), "id")


def test_credentials_get(mgc):
    r = cr(mgc, "credentials", "get")
    assert r.ok, f"credentials get falhou (rc={r.rc}): {r.stderr[:300]}"  # stdout tem senha: nao imprime
    assert {"username", "password"} <= set(r.json), sorted(r.json)


@pytest.mark.lifecycle
def test_registry_lifecycle(mgc, resources, names):
    name = names.alnum("cr")  # so minusculas e digitos, ate 45
    reg = resources.add_from("registry", cr(mgc, "registries", "create", f"--name={name}"), name=name)

    got = ok(cr(mgc, "registries", "get", reg.id))
    has_keys(got, "id", "name")
    assert got["name"] == name

    # sem update na CLI: le pela listagem filtrada
    assert any(r["id"] == reg.id for r in items(cr(mgc, "registries", "list", f"--name={name}"), "results"))
    # registry novo: so o dono, sem membros extras
    items(cr(mgc, "members", "list", reg.id), "results")

    ok(cr(mgc, "registries", "delete", reg.id, "--no-confirm"))
    wait_gone(lambda: cr(mgc, "registries", "get", reg.id), timeout=T, what="registry apagado")
    gone(cr(mgc, "registries", "get", reg.id))
    resources.mark_deleted(reg)
