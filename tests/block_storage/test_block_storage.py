import pytest

from mgctests import settings
from mgctests.checks import has_keys, items, ok
from mgctests.wait import status_of, wait_gone, wait_ready

C = settings.product("block_storage")
T = settings.timeout("block_storage")


def test_pinned_volume_type_is_active(mgc):
    types = items(mgc.run("block-storage", "volume-types", "list", region=True), "types")
    match = [t for t in types if t["name"] == C["volume_type"]]
    assert match, f"{C['volume_type']} sumiu de volume-types list; atualize config/resources.json"
    assert match[0]["status"] == "active", match[0]


@pytest.mark.smoke
def test_volumes_list(mgc):
    items(mgc.run("block-storage", "volumes", "list", region=True), "volumes")


def test_snapshots_list(mgc):
    items(mgc.run("block-storage", "snapshots", "list", region=True), "snapshots")


def test_schedulers_list(mgc):
    ok(mgc.run("block-storage", "schedulers", "list", region=True))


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

    renamed = names.name("vol-ren")
    ok(bs("volumes", "rename", vol.id, f"--name={renamed}"))
    got = wait_ready(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume apos rename").json
    assert got["name"] == renamed

    # dependencia: snapshot do volume (criar, ler, renomear, ler, apagar, 404)
    snap_name = names.name("snap")
    snap = resources.add_from(
        "bs_snapshot",
        bs("snapshots", "create", f"--name={snap_name}", "--description=mgccli-tests", f"--volume.id={vol.id}", f"--type={C['snapshot_type']}"),
        name=snap_name,
    )
    wait_ready(lambda: bs("snapshots", "get", snap.id), timeout=T, what="snapshot pronto")
    snap_ren = names.name("snap-ren")
    ok(bs("snapshots", "rename", snap.id, f"--name={snap_ren}"))
    assert ok(bs("snapshots", "get", snap.id))["name"] == snap_ren
    ok(bs("snapshots", "delete", snap.id, "--no-confirm"))
    wait_gone(lambda: bs("snapshots", "get", snap.id), timeout=T, what="snapshot apagado")
    resources.mark_deleted(snap)

    # o volume so aceita delete fora de estados transitorios
    wait_ready(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume livre")
    ok(bs("volumes", "delete", vol.id, "--no-confirm"))
    last = wait_gone(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume apagado")
    assert last.not_found or status_of(last.json) == "deleted"
    resources.mark_deleted(vol)
