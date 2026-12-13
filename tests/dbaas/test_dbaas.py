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
def test_engines_list(mgc):
    engines = items(db(mgc, "engines", "list"), "results")
    assert engines, "engines list vazio"
    has_keys(engines[0], "id", "name", "version", "status")


def test_engines_get(mgc):
    engine = _engine(mgc)
    got = ok(db(mgc, "engines", "get", engine["id"]))
    has_keys(got, "id", "name", "version", "status")
    assert (got["id"], got["name"], got["version"]) == (engine["id"], C["engine"], C["engine_version"])


@pytest.mark.smoke
def test_instance_types_list(mgc):
    types = items(db(mgc, "instance-types", "list"), "results")
    assert types, "instance-types list vazio"
    has_keys(types[0], "id", "name", "label", "vcpu", "ram", "size")


def test_instance_types_get(mgc):
    it = _instance_type(mgc)
    got = ok(db(mgc, "instance-types", "get", it["id"]))
    has_keys(got, "id", "name", "label", "vcpu", "ram", "size")
    assert got["id"] == it["id"]


@pytest.mark.smoke
def test_instances_list(mgc):
    items(db(mgc, "instances", "list"), "results")


@pytest.mark.parametrize("what", ["replicas", "clusters", "parameter-groups"])
def test_lists(mgc, what):
    items(db(mgc, what, "list"), "results")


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

    # dependencia: snapshot da instancia (criar, ler, apagar, 404)
    snaps = lambda *a: db(mgc, "snapshots", "instances-snapshots", *a)  # noqa: E731
    snap_name = names.name("dbsnap")
    snap = resources.add_from(
        "dbaas_instance_snapshot",
        snaps("create", f"--instance-id={inst.id}", f"--name={snap_name}", "--description=mgccli-tests"),
        name=snap_name, parent=inst.id,
    )
    got = wait_ready(lambda: snaps("get", f"--instance-id={inst.id}", f"--snapshot-id={snap.id}"),
                     timeout=T, what="snapshot DBaaS disponivel").json
    assert got["name"] == snap_name
    ok(snaps("delete", f"--instance-id={inst.id}", f"--snapshot-id={snap.id}", "--no-confirm"))
    wait_gone(lambda: snaps("get", f"--instance-id={inst.id}", f"--snapshot-id={snap.id}"), timeout=T, what="snapshot DBaaS apagado")
    resources.mark_deleted(snap)

    # dependencia: replica (criar, ler, listar pela origem, apagar, 404)
    wait_ready(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS livre para replica", ready={"active"})
    rep_name = names.name("dbrep")
    replica = resources.add_from("dbaas_replica", db(mgc, "replicas", "create", f"--name={rep_name}", f"--source-id={inst.id}"),
                                 name=rep_name, parent=inst.id)
    got = wait_ready(lambda: db(mgc, "replicas", "get", replica.id), timeout=T, what="replica ACTIVE", ready={"active"}).json
    has_keys(got, "id", "name", "source_id", "status")
    assert got["name"] == rep_name and got["source_id"] == inst.id
    listed = items(db(mgc, "replicas", "list", f"--source-id={inst.id}"), "results")
    assert any(r.get("id") == replica.id for r in listed), "replica nao aparece em replicas list --source-id"
    ok(db(mgc, "replicas", "delete", replica.id, "--no-confirm"))
    wait_gone(lambda: db(mgc, "replicas", "get", replica.id), timeout=T, what="replica apagada", interval=20)
    resources.mark_deleted(replica)

    # por ultimo (no fake o delete protegido passa e apaga a instancia):
    # protecao contra delecao: liga, delete tem de falhar, desliga
    wait_ready(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS livre", ready={"active"})
    ok(db(mgc, "instances", "update", inst.id, "--deletion-protected=true"))
    wait_for(lambda: db(mgc, "instances", "get", inst.id),
             until=lambda r: r.ok and r.json.get("deletion_protected") is True, timeout=600, what="protecao ligada")
    protected = db(mgc, "instances", "delete", inst.id, "--no-confirm")
    assert not protected.ok, "delete de instancia protegida deveria falhar\n" + protected.why()
    assert ok(db(mgc, "instances", "get", inst.id))["id"] == inst.id
    ok(db(mgc, "instances", "update", inst.id, "--deletion-protected=false"))
    wait_for(lambda: db(mgc, "instances", "get", inst.id),
             until=lambda r: r.ok and r.json.get("deletion_protected") is False, timeout=600, what="protecao desligada")

    wait_ready(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS livre para delete", ready={"active"})
    ok(db(mgc, "instances", "delete", inst.id, "--no-confirm"))
    wait_gone(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS apagada", interval=20)
    resources.mark_deleted(inst)
