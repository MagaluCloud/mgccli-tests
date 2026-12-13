import secrets

import pytest

from mgctests import settings
from mgctests.checks import has_keys, items, ok
from mgctests.wait import wait_for, wait_gone, wait_ready

C = settings.product("dbaas")
T = settings.timeout("dbaas")


def db(mgc, *a):
    return mgc.run("dbaas", *a, region=True)


def _engine(mgc) -> dict:
    """Engine fixado (por nome + versao; o ID e resolvido na hora, nunca fixado)."""
    engines = items(db(mgc, "engines", "list"), "results")
    match = [e for e in engines if (e.get("name"), e.get("version")) == (C["engine"], C["engine_version"])]
    assert match, f"engine {C['engine']} {C['engine_version']} sumiu; atualize config/resources.json"
    return match[0]


def _instance_type(mgc) -> dict:
    """Instance type fixado (por nome ou label; o ID e resolvido na hora)."""
    types = items(db(mgc, "instance-types", "list", "--status=ACTIVE", "--control.limit=200"), "results")
    wanted = {C["instance_type"], C["instance_type_label"]}
    match = [t for t in types if t.get("name") in wanted or t.get("label") in wanted]
    assert match, f"instance type {C['instance_type']} sumiu; atualize config/resources.json"
    return match[0]


def test_pinned_engine_is_active(mgc):
    assert _engine(mgc)["status"] == "ACTIVE"


def test_pinned_instance_type_is_active(mgc):
    assert _instance_type(mgc)["compatible_product"] == "SINGLE_INSTANCE"


@pytest.mark.smoke
def test_instances_list(mgc):
    items(db(mgc, "instances", "list"), "results")


@pytest.mark.parametrize("what", ["replicas", "clusters", "parameter-groups"])
def test_lists(mgc, what):
    ok(db(mgc, what, "list"))


@pytest.mark.lifecycle
@pytest.mark.slow
def test_single_instance_lifecycle(mgc, resources, names):
    name = names.name("db")
    engine_id, type_id = _engine(mgc)["id"], _instance_type(mgc)["id"]
    created = db(
        mgc, "instances", "create",
        f"--name={name}",
        f"--engine-id={engine_id}",
        f"--instance-type-id={type_id}",
        f"--volume.size={C['volume_size_gb']}",
        f"--volume.type={C['volume_type']}",
        "--user=mgcclitest",
        f"--password=Mgc{secrets.token_urlsafe(18)}",
        "--backup-retention-days=1",
    )
    inst = resources.add_from("dbaas_instance", created, name=name)

    got = wait_ready(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS ACTIVE", ready={"active"}).json
    has_keys(got, "id", "name", "engine_id", "instance_type_id", "status", "volume", "backup_retention_days")
    assert got["name"] == name and got["engine_id"] == engine_id

    ok(db(mgc, "instances", "update", inst.id, "--backup-retention-days=2"))
    got = wait_for(lambda: db(mgc, "instances", "get", inst.id),
                   until=lambda r: r.ok and r.json.get("backup_retention_days") == 2, timeout=600, what="update refletido").json
    assert got["backup_retention_days"] == 2

    wait_ready(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS livre para delete", ready={"active"})
    ok(db(mgc, "instances", "delete", inst.id, "--no-confirm"))
    wait_gone(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS apagada", interval=20)
    resources.mark_deleted(inst)
