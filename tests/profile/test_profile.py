import pytest

from mgctests.checks import fails, gone, has_keys, items, missing_required, ok

PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK0wmN/Cr3JXqmLW7u+g9pTh+wyqDHpSQEIQczXkVx9q not_really@a.key"


def test_availability_zones_list(mgc):
    regions = items(mgc.run("profile", "availability-zones", "list"), "results")
    assert any(r.get("region_id") == mgc.region for r in regions), regions


@pytest.mark.smoke
def test_ssh_keys_list(mgc):
    items(mgc.run("profile", "ssh-keys", "list"), "results")


def test_ssh_keys_list_pagination(mgc):
    assert len(items(mgc.run("profile", "ssh-keys", "list", "--control.limit=1"), "results")) <= 1


@pytest.mark.parametrize(
    "args,flags",
    [(["create"], ["key", "name"]), (["get"], ["key-id"]), (["delete"], ["key-id"])],
    ids=["create", "get", "delete"],
)
def test_ssh_keys_required_flags(mgc, args, flags):
    missing_required(mgc.run("profile", "ssh-keys", *args), *flags)


@pytest.mark.lifecycle
def test_ssh_key_lifecycle(mgc, resources, names):
    name = names.name("key")
    key = resources.add_from("ssh_key", mgc.run("profile", "ssh-keys", "create", f"--name={name}", f"--key={PUBLIC_KEY}"), name=name)

    for args in ([key.id], [f"--key-id={key.id}"]):
        got = ok(mgc.run("profile", "ssh-keys", "get", *args))
        has_keys(got, "id", "name", "key", "key_type")
        assert got["name"] == name

    # sem update na CLI: le pela listagem ordenada
    listed = items(mgc.run("profile", "ssh-keys", "list", "--control.limit=100", "--control.sort=name:asc"), "results")
    assert any(k["id"] == key.id for k in listed)

    ok(mgc.run("profile", "ssh-keys", "delete", key.id, "--no-confirm"))
    gone(mgc.run("profile", "ssh-keys", "get", key.id))
    resources.mark_deleted(key)


@pytest.mark.lifecycle
def test_ssh_key_invalid_name_rejected(mgc, resources, names):
    bad = names.name("key").replace("-", ".")
    r = mgc.run("profile", "ssh-keys", "create", f"--name={bad}", f"--key={PUBLIC_KEY}")
    if r.ok and isinstance(r.json, dict) and r.json.get("id"):
        resources.add("ssh_key", r.json["id"], name=bad)  # se a API aceitar, ainda limpamos
    fails(r)
    assert "422" in r.stderr, r.why()
