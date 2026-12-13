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


def test_engine_parameters(mgc):
    engine = _engine(mgc)
    params = items(db(mgc, "engines", "parameters", engine["id"], "--control.limit=50"), "results")
    assert params, "engine sem parametros listados"
    has_keys(params[0], "name", r=None)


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
    assert any(x.get("id") == snap.id for x in items(snaps("list", f"--instance-id={inst.id}"), "results"))
    ok(snaps("update", f"--instance-id={inst.id}", f"--snapshot-id={snap.id}", "--description=mgccli-tests-upd"))
    got = ok(snaps("get", f"--instance-id={inst.id}", f"--snapshot-id={snap.id}"))
    assert got.get("description") == "mgccli-tests-upd", got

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
    ok(db(mgc, "replicas", "resize", replica.id, f"--volume.size={C['resize_volume_size_gb']}"))
    wait_for(lambda: db(mgc, "replicas", "get", replica.id),
             until=lambda r: r.ok and (r.json.get("volume") or {}).get("size") == C["resize_volume_size_gb"]
             and str(r.json.get("status")).upper() == "ACTIVE", timeout=T, what="resize da replica refletido")

    # resize do volume (so cresce; o custo extra dura os minutos do teste)
    ok(db(mgc, "instances", "resize", inst.id, f"--volume.size={C['resize_volume_size_gb']}"))
    wait_for(lambda: db(mgc, "instances", "get", inst.id),
             until=lambda r: r.ok and (r.json.get("volume") or {}).get("size") == C["resize_volume_size_gb"]
             and str(r.json.get("status")).upper() == "ACTIVE", timeout=T, what="resize refletido")

    # por ultimo, o que o fake nao tem:
    # restore do snapshot em instancia nova (mesmo tipo barato), depois apaga a nova e o snapshot
    rest_name = names.name("dbrest")
    restored = resources.add_from(
        "dbaas_instance",
        snaps("restore", f"--instance-id={inst.id}", f"--snapshot-id={snap.id}", f"--name={rest_name}",
              f"--instance-type-id={type_id}", f"--volume.size={C['resize_volume_size_gb']}"),
        name=rest_name,
    )
    wait_ready(lambda: db(mgc, "instances", "get", restored.id), timeout=T, what="instancia restaurada ACTIVE", ready={"active"})
    ok(db(mgc, "instances", "delete", restored.id, "--no-confirm"))
    wait_gone(lambda: db(mgc, "instances", "get", restored.id), timeout=T, what="instancia restaurada apagada", interval=20)
    resources.mark_deleted(restored)
    ok(snaps("delete", f"--instance-id={inst.id}", f"--snapshot-id={snap.id}", "--no-confirm"))
    wait_gone(lambda: snaps("get", f"--instance-id={inst.id}", f"--snapshot-id={snap.id}"), timeout=T, what="snapshot DBaaS apagado")
    resources.mark_deleted(snap)

    # stop/start da replica, depois apaga
    ok(db(mgc, "replicas", "stop", replica.id))
    wait_ready(lambda: db(mgc, "replicas", "get", replica.id), timeout=T, what="replica parada", ready={"stopped"})
    ok(db(mgc, "replicas", "start", replica.id))
    wait_ready(lambda: db(mgc, "replicas", "get", replica.id), timeout=T, what="replica ligada", ready={"active"})
    ok(db(mgc, "replicas", "delete", replica.id, "--no-confirm"))
    wait_gone(lambda: db(mgc, "replicas", "get", replica.id), timeout=T, what="replica apagada", interval=20)
    resources.mark_deleted(replica)

    # stop/start da instancia
    ok(db(mgc, "instances", "stop", inst.id))
    wait_ready(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS parada", ready={"stopped"})
    ok(db(mgc, "instances", "start", inst.id))
    wait_ready(lambda: db(mgc, "instances", "get", inst.id), timeout=T, what="DBaaS ligada", ready={"active"})

    # (no fake o delete protegido passa e apaga a instancia):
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


@pytest.mark.lifecycle
def test_parameter_group_lifecycle(mgc, resources, names):
    """Parameter group (gratis): criar, ler, listar, atualizar, ler; parametro: criar, listar, atualizar, apagar; apagar o grupo."""
    engine_id = _engine(mgc)["id"]
    pg_name = names.name("pg").replace("-", "_")
    pg = resources.add_from("dbaas_parameter_group",
                            db(mgc, "parameter-groups", "create", f"--name={pg_name}", f"--engine-id={engine_id}",
                               "--description=mgccli-tests"), name=pg_name)
    got = ok(db(mgc, "parameter-groups", "get", pg.id))
    assert got["name"] == pg_name and got.get("engine_id") == engine_id
    assert any(x.get("id") == pg.id for x in items(db(mgc, "parameter-groups", "list"), "results"))
    ok(db(mgc, "parameter-groups", "update", pg.id, "--description=mgccli-tests-upd"))
    assert ok(db(mgc, "parameter-groups", "get", pg.id)).get("description") == "mgccli-tests-upd"

    prm = C["parameter"]
    params = lambda *a: db(mgc, "parameter-groups", "parameters", *a)  # noqa: E731
    created = ok(params("create", pg.id, f"--name={prm['name']}", f"--value={prm['value']}"))
    pid = created["id"]
    listed = items(params("list", pg.id), "results")
    assert any(x.get("id") == pid for x in listed), listed
    ok(params("update", pg.id, pid, f"--value={prm['new_value']}"))
    listed = items(params("list", pg.id), "results")
    assert any(x.get("id") == pid and str(x.get("value")) == str(prm["new_value"]) for x in listed), listed
    ok(params("delete", pg.id, pid, "--no-confirm"))
    assert not any(x.get("id") == pid for x in items(params("list", pg.id), "results"))

    ok(db(mgc, "parameter-groups", "delete", pg.id, "--no-confirm"))
    assert not db(mgc, "parameter-groups", "get", pg.id).ok
    resources.mark_deleted(pg)


def _cluster_type(mgc) -> dict:
    """Tipo de cluster: o mais barato ativo compativel com CLUSTER (o rotulo muda por regiao; regra fixada em config)."""
    types = items(db(mgc, "instance-types", "list", "--status=ACTIVE", "--control.limit=200"), "results")
    wanted = C["cluster_instance_type_label"]
    cl = [t for t in types if str(t.get("compatible_product", "")).upper() == "CLUSTER"]
    if wanted:
        cl = [t for t in cl if t.get("label") == wanted]
    assert cl, "nenhum instance type CLUSTER ativo; confira config/resources.json"
    return min(cl, key=lambda t: (float(t.get("vcpu") or 0), float(t.get("ram") or 0)))


@pytest.mark.lifecycle
@pytest.mark.slow
def test_cluster_lifecycle(mgc, resources, names):
    """Cluster (o mais barato): criar, ler, listar, atualizar, resize, snapshot (criar, ler, listar, atualizar,
    restore em cluster novo, apagar), stop/start, import mode, apagar. Cluster e caro: apaga tudo no fim."""
    engine_id, type_id = _engine(mgc)["id"], _cluster_type(mgc)["id"]
    name = names.name("dbcl")
    cl = resources.add_from("dbaas_cluster", db(
        mgc, "clusters", "create", f"--name={name}", f"--engine-id={engine_id}", f"--instance-type-id={type_id}",
        f"--volume.size={C['cluster_volume_size_gb']}", "--user=mgcclitest", f"--password=Mgc{secrets.token_urlsafe(18)}",
        "--backup-retention-days=1"), name=name)
    get = lambda: db(mgc, "clusters", "get", cl.id)  # noqa: E731
    got = wait_ready(get, timeout=T, what="cluster ACTIVE", ready={"active"}).json
    assert got["name"] == name and got["engine_id"] == engine_id
    assert any(x.get("id") == cl.id for x in items(db(mgc, "clusters", "list"), "results"))
    ok(db(mgc, "clusters", "update", cl.id, "--backup-retention-days=2"))
    wait_for(get, until=lambda r: r.ok and r.json.get("backup_retention_days") == 2, timeout=600, what="update refletido")
    ok(db(mgc, "clusters", "resize", cl.id, f"--volume.size={C['cluster_resize_volume_size_gb']}"))
    wait_for(get, until=lambda r: r.ok and (r.json.get("volume") or {}).get("size") == C["cluster_resize_volume_size_gb"]
             and str(r.json.get("status")).upper() == "ACTIVE", timeout=T, what="resize do cluster refletido")

    snaps = lambda *a: db(mgc, "snapshots", "clusters-snapshots", *a)  # noqa: E731
    sname = names.name("clsnap")
    snap = resources.add_from("dbaas_cluster_snapshot", snaps("create", cl.id, f"--name={sname}", "--description=mgccli-tests"),
                              name=sname, parent=cl.id)
    got = wait_ready(lambda: snaps("get", cl.id, snap.id), timeout=T, what="snapshot do cluster disponivel").json
    assert got["name"] == sname
    assert any(x.get("id") == snap.id for x in items(snaps("list", cl.id), "results"))
    ok(snaps("update", cl.id, snap.id, "--description=mgccli-tests-upd"))
    assert ok(snaps("get", cl.id, snap.id)).get("description") == "mgccli-tests-upd"

    rname = names.name("dbclrest")
    restored = resources.add_from("dbaas_cluster", snaps("restore", cl.id, snap.id, f"--name={rname}", f"--instance-type-id={type_id}",
                                                         f"--volume.size={C['cluster_resize_volume_size_gb']}"), name=rname)
    wait_ready(lambda: db(mgc, "clusters", "get", restored.id), timeout=T, what="cluster restaurado ACTIVE", ready={"active"})
    ok(db(mgc, "clusters", "delete", restored.id, "--no-confirm"))
    wait_gone(lambda: db(mgc, "clusters", "get", restored.id), timeout=T, what="cluster restaurado apagado", interval=20)
    resources.mark_deleted(restored)
    ok(snaps("delete", cl.id, snap.id, "--no-confirm"))
    wait_gone(lambda: snaps("get", cl.id, snap.id), timeout=T, what="snapshot do cluster apagado")
    resources.mark_deleted(snap)

    # por ultimo, o que o fake nao tem: stop/start e import mode
    ok(db(mgc, "clusters", "stop", cl.id))
    wait_ready(get, timeout=T, what="cluster parado", ready={"stopped"})
    ok(db(mgc, "clusters", "start", cl.id))
    wait_ready(get, timeout=T, what="cluster ligado", ready={"active"})
    ok(db(mgc, "clusters", "start-import-mode", cl.id))
    wait_for(get, until=lambda r: r.ok and str(r.json.get("status")).upper() == "ACTIVE", timeout=T, what="import mode ligado")
    ok(db(mgc, "clusters", "stop-import-mode", cl.id))
    wait_ready(get, timeout=T, what="import mode desligado", ready={"active"})

    ok(db(mgc, "clusters", "delete", cl.id, "--no-confirm"))
    wait_gone(get, timeout=T, what="cluster apagado", interval=20)
    resources.mark_deleted(cl)

