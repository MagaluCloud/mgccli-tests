import pytest

from mgctests import settings
from mgctests.checks import has_keys, items, ok
from mgctests.wait import status_of, wait_for, wait_gone, wait_ready

C = settings.product("block_storage")
T = settings.timeout("block_storage")


def test_pinned_volume_type_is_active(mgc):
    types = items(mgc.run("block-storage", "volume-types", "list", region=True), "types")
    match = [t for t in types if t["name"] == C["volume_type"]]
    assert match, f"{C['volume_type']} sumiu de volume-types list; atualize config/resources.json"
    assert match[0]["status"] == "active", match[0]


@pytest.mark.smoke
def test_volume_types_list(mgc):
    types = items(mgc.run("block-storage", "volume-types", "list", region=True), "types")
    assert types, "volume-types list vazio"
    has_keys(types[0], "id", "name", "status")


@pytest.mark.smoke
def test_volumes_list(mgc):
    items(mgc.run("block-storage", "volumes", "list", region=True), "volumes")


def test_snapshots_list(mgc):
    items(mgc.run("block-storage", "snapshots", "list", region=True), "snapshots")


@pytest.mark.smoke
def test_schedulers_list(mgc):
    items(mgc.run("block-storage", "schedulers", "list", region=True), "schedulers")


@pytest.mark.lifecycle
def test_scheduler_lifecycle(mgc, resources, names):
    """create -> get -> list -> delete -> get 404. A CLI nao tem update de
    scheduler (so attach/detach de volume), entao o ciclo nao tem a etapa de update."""
    bs = lambda *a: mgc.run("block-storage", *a, region=True)  # noqa: E731
    sc = C["scheduler"]
    name = names.name("sched")
    sched = resources.add_from(
        "bs_scheduler",
        bs("schedulers", "create", f"--name={name}", "--description=mgccli-tests",
           f"--policy.frequency.daily.start-time={sc['start_time']}",
           f"--policy.retention-in-days={sc['retention_in_days']}",
           f"--snapshot.type={sc['snapshot_type']}"),
        name=name,
    )
    got = wait_ready(lambda: bs("schedulers", "get", sched.id), timeout=T, what="scheduler disponivel").json
    has_keys(got, "id", "name", "policy", "snapshot", "state")
    assert got["name"] == name
    assert got["policy"]["retention_in_days"] == sc["retention_in_days"]
    assert got["snapshot"]["type"] == sc["snapshot_type"]
    assert any(x.get("id") == sched.id for x in items(bs("schedulers", "list"), "schedulers"))

    ok(bs("schedulers", "delete", sched.id, "--no-confirm"))
    wait_gone(lambda: bs("schedulers", "get", sched.id), timeout=T, what="scheduler apagado")
    resources.mark_deleted(sched)


@pytest.mark.lifecycle
def test_volume_and_snapshot_lifecycle(mgc, resources, names):
    bs = lambda *a: mgc.run("block-storage", *a, region=True)  # noqa: E731

    name = names.name("vol")
    vol = resources.add_from(
        "volume",
        bs("volumes", "create", f"--name={name}", f"--size={C['size_gb']}", f"--type.name={C['volume_type']}"),
        name=name,
    )
    got = wait_ready(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume disponivel").json
    has_keys(got, "id", "name", "size", "status", "state", "type")
    assert got["size"] == C["size_gb"]
    assert any(x.get("id") == vol.id for x in items(bs("volumes", "list", f"--name={name}"), "volumes"))

    renamed = names.name("vol-ren")
    ok(bs("volumes", "rename", vol.id, f"--name={renamed}"))
    got = wait_ready(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume apos rename").json
    assert got["name"] == renamed

    # extend (muda o custo so pelos minutos do teste; o retype fica no fim)
    ok(bs("volumes", "extend", vol.id, f"--size={C['extend_to_gb']}"))
    got = wait_for(lambda: bs("volumes", "get", vol.id),
                   until=lambda r: r.ok and r.json.get("size") == C["extend_to_gb"] and r.json.get("state") == "available",
                   timeout=T, what="extend refletido").json

    # agendamento de snapshot: anexar o volume, ler, desanexar
    sc = C["scheduler"]
    sched_name = names.name("sched")
    sched = resources.add_from(
        "bs_scheduler",
        bs("schedulers", "create", f"--name={sched_name}", f"--policy.frequency.daily.start-time={sc['start_time']}",
           f"--policy.retention-in-days={sc['retention_in_days']}", f"--snapshot.type={sc['snapshot_type']}"),
        name=sched_name,
    )
    wait_ready(lambda: bs("schedulers", "get", sched.id), timeout=T, what="scheduler disponivel")
    ok(bs("schedulers", "attach", sched.id, f"--volume.id={vol.id}"))
    assert vol.id in str(ok(bs("schedulers", "get", sched.id)).get("volumes"))
    ok(bs("schedulers", "detach", sched.id, f"--volume.id={vol.id}"))
    assert vol.id not in str(ok(bs("schedulers", "get", sched.id)).get("volumes"))
    ok(bs("schedulers", "delete", sched.id, "--no-confirm"))
    wait_gone(lambda: bs("schedulers", "get", sched.id), timeout=T, what="scheduler apagado")
    resources.mark_deleted(sched)

    # dependencia: snapshot do volume (criar, ler, renomear, ler, apagar, 404)
    snap_name = names.name("snap")
    snap = resources.add_from(
        "bs_snapshot",
        bs("snapshots", "create", f"--name={snap_name}", "--description=mgccli-tests", f"--volume.id={vol.id}", f"--type={C['snapshot_type']}"),
        name=snap_name,
    )
    wait_ready(lambda: bs("snapshots", "get", snap.id), timeout=T, what="snapshot pronto")
    assert any(x.get("id") == snap.id for x in items(bs("snapshots", "list"), "snapshots"))
    snap_ren = names.name("snap-ren")
    ok(bs("snapshots", "rename", snap.id, f"--name={snap_ren}"))
    assert ok(bs("snapshots", "get", snap.id))["name"] == snap_ren
    ok(bs("snapshots", "delete", snap.id, "--no-confirm"))
    wait_gone(lambda: bs("snapshots", "get", snap.id), timeout=T, what="snapshot apagado")
    resources.mark_deleted(snap)

    # retype por ultimo: o fake aceita o pedido mas nao troca o tipo
    ok(bs("volumes", "retype", vol.id, f"--new-type.name={C['retype_volume_type']}"))
    wait_for(lambda: bs("volumes", "get", vol.id, "--expand=volume_type"),
             until=lambda r: r.ok and C["retype_volume_type"] in str(r.json.get("type")) and r.json.get("state") == "available",
             timeout=T, what="retype refletido")

    # o volume so aceita delete fora de estados transitorios
    wait_ready(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume livre")
    ok(bs("volumes", "delete", vol.id, "--no-confirm"))
    last = wait_gone(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume apagado")
    assert last.not_found or status_of(last.json) == "deleted"
    resources.mark_deleted(vol)
