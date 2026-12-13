import pytest

from mgctests import settings
from mgctests.checks import fails, has_keys, items, missing_required, ok
from mgctests.wait import wait_for, wait_gone

C = settings.product("virtual_machine")
T = settings.timeout("virtual_machine")
PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK0wmN/Cr3JXqmLW7u+g9pTh+wyqDHpSQEIQczXkVx9q not_really@a.key"


def vm(mgc, *a, **kw):
    return mgc.run("virtual-machine", *a, region=True, **kw)


def test_pinned_machine_type_is_active(mgc):
    mts = items(vm(mgc, "machine-types", "list"), "machine_types")
    match = [m for m in mts if m["name"] == C["machine_type"]]
    assert match, f"{C['machine_type']} sumiu; atualize config/resources.json"
    assert match[0]["status"] == "active", match[0]


def test_pinned_image_is_active(mgc):
    imgs = items(vm(mgc, "images", "list"), "images")
    match = [i for i in imgs if i["name"] == C["image"]]
    assert match and match[0]["status"] == "active", f"imagem {C['image']} indisponivel"


@pytest.mark.smoke
def test_instances_list(mgc):
    items(vm(mgc, "instances", "list"), "instances")


@pytest.mark.parametrize("what,key", [("images", "images"), ("machine-types", "machine_types"), ("snapshots", "snapshots")])
def test_list_pagination(mgc, what, key):
    data = ok(vm(mgc, what, "list", "--control.limit=1", "--control.offset=1"))
    assert len(data[key]) <= 1
    assert data["meta"]["page"]["limit"] == 1
    assert data["meta"]["page"]["offset"] == 1


@pytest.mark.parametrize(
    "args,flags",
    [(["snapshots", "create"], ["name", "instance"]), (["snapshots", "get"], ["id"]), (["snapshots", "rename"], ["id", "name"]), (["snapshots", "delete"], ["id"])],
    ids=["snap-create", "snap-get", "snap-rename", "snap-delete"],
)
def test_required_flags(mgc, args, flags):
    missing_required(vm(mgc, *args), *flags)


@pytest.mark.lifecycle
@pytest.mark.slow
def test_instance_lifecycle(mgc, resources, names):
    # dependencia: chave SSH (global, sem --region)
    key_name = names.name("key")
    key = resources.add_from(
        "ssh_key", mgc.run("profile", "ssh-keys", "create", f"--name={key_name}", f"--key={PUBLIC_KEY}"), name=key_name
    )

    name = names.name("vm")
    created = vm(
        mgc, "instances", "create",
        f"--name={name}",
        f"--image.name={C['image']}",
        f"--machine-type.name={C['machine_type']}",
        f"--ssh-key-name={key_name}",
        f"--network.associate-public-ip={'true' if C['associate_public_ip'] else 'false'}",
    )
    inst = resources.add_from("vm", created, name=name)

    def running(r):
        return r.ok and r.json.get("status") == "completed" and r.json.get("state") == "running"

    got = wait_for(lambda: vm(mgc, "instances", "get", inst.id), until=running, timeout=T,
                   fail_if=lambda r: r.ok and r.json.get("status") in ("failed", "error"), what="VM rodando").json
    has_keys(got, "id", "name", "image", "machine_type", "network", "ssh_key_name", "state", "status")
    assert got["ssh_key_name"] == key_name

    # create com nome repetido deve falhar com erro bem formatado (se passar, limpamos)
    dup = vm(mgc, "instances", "create", f"--name={name}", f"--image.name={C['image']}",
             f"--machine-type.name={C['machine_type']}", f"--ssh-key-name={key_name}")
    if dup.ok and isinstance(dup.json, dict) and dup.json.get("id"):
        resources.add("vm", dup.json["id"], name=name)
    fails(dup)
    for field in ("Request ID", "Status"):
        assert field in dup.stderr, dup.why()

    renamed = names.name("vm-ren")
    ok(vm(mgc, "instances", "rename", inst.id, f"--name={renamed}"))
    got = wait_for(lambda: vm(mgc, "instances", "get", inst.id), until=lambda r: r.ok and r.json.get("name") == renamed,
                   timeout=300, what="rename refletido")
    assert got.json["name"] == renamed

    ok(vm(mgc, "instances", "init-logs", inst.id))

    ok(vm(mgc, "instances", "delete", inst.id, "--no-confirm"))
    wait_gone(lambda: vm(mgc, "instances", "get", inst.id), timeout=T, what="VM apagada")
    resources.mark_deleted(inst)

    ok(mgc.run("profile", "ssh-keys", "delete", key.id, "--no-confirm"))
    assert mgc.run("profile", "ssh-keys", "get", key.id).not_found
    resources.mark_deleted(key)
