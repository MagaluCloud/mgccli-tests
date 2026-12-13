import pytest

from mgctests import settings
from mgctests.checks import fails, has_keys, items, missing_required, ok
from mgctests.wait import wait_for, wait_gone, wait_ready

C = settings.product("virtual_machine")
BS = settings.product("block_storage")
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


@pytest.mark.smoke
def test_custom_images_list(mgc):
    items(vm(mgc, "images", "custom", "list"), "images", "results")


def _state(want_state, want_status="completed"):
    return lambda r: r.ok and r.json.get("status") == want_status and r.json.get("state") == want_state


@pytest.mark.lifecycle
@pytest.mark.slow
def test_instance_lifecycle(mgc, resources, names, other_region):
    """VM (mais barata) com tudo que depende dela: rename, init-logs, stop/start/reboot/suspend, retype,
    interface de rede extra, volume de Block Storage (attach/detach) e snapshot (create, get, list,
    rename, copy para a outra regiao, restore em VM nova, delete). Apaga tudo no fim."""
    wait_vm = lambda iid, cond, what: wait_for(lambda: vm(mgc, "instances", "get", iid), until=cond, timeout=T,  # noqa: E731
                                               fail_if=lambda r: r.ok and r.json.get("status") in ("failed", "error"), what=what)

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
    got = wait_vm(inst.id, _state("running"), "VM rodando").json
    has_keys(got, "id", "name", "image", "machine_type", "network", "ssh_key_name", "state", "status")
    assert got["ssh_key_name"] == key_name
    assert any(i.get("id") == inst.id for i in items(vm(mgc, "instances", "list", f"--name={name}"), "instances"))

    renamed = names.name("vm-ren")
    ok(vm(mgc, "instances", "rename", inst.id, f"--name={renamed}"))
    wait_vm(inst.id, lambda r: r.ok and r.json.get("name") == renamed, "rename refletido")
    ok(vm(mgc, "instances", "init-logs", inst.id))

    # retype para o proximo tipo mais barato (fixado em config)
    ok(vm(mgc, "instances", "retype", inst.id, f"--machine-type.name={C['retype_machine_type']}"))
    got = wait_vm(inst.id, lambda r: _state("running")(r) and (r.json.get("machine_type") or {}).get("name") == C["retype_machine_type"],
                  "retype refletido").json

    # volume de Block Storage: attach, ler, detach, apagar
    bs = lambda *a: mgc.run("block-storage", *a, region=True)  # noqa: E731
    vname = names.name("vol")
    vol = resources.add_from("volume", bs("volumes", "create", f"--name={vname}", f"--size={BS['size_gb']}",
                                          f"--type.name={BS['volume_type']}"), name=vname)
    wait_ready(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume disponivel")
    ok(bs("volumes", "attach", vol.id, inst.id))
    wait_for(lambda: bs("volumes", "get", vol.id), until=lambda r: r.ok and inst.id in str(r.json.get("attachment")),
             timeout=T, what="volume anexado")
    ok(bs("volumes", "detach", vol.id))
    wait_for(lambda: bs("volumes", "get", vol.id), until=lambda r: r.ok and not r.json.get("attachment") and r.json.get("state") == "available",
             timeout=T, what="volume desanexado")
    ok(bs("volumes", "delete", vol.id, "--no-confirm"))
    wait_gone(lambda: bs("volumes", "get", vol.id), timeout=T, what="volume apagado")
    resources.mark_deleted(vol)

    # snapshot: criar, ler, listar, renomear (restore, copia e delete ficam no fim)
    sname = names.name("vmsnap")
    snap = resources.add_from("vm_snapshot", vm(mgc, "snapshots", "create", f"--name={sname}", f"--instance.id={inst.id}"),
                              name=sname)
    wait_for(lambda: vm(mgc, "snapshots", "get", snap.id), until=lambda r: r.ok and r.json.get("state") == "available",
             timeout=T, what="snapshot pronto")
    assert any(x.get("id") == snap.id for x in items(vm(mgc, "snapshots", "list"), "snapshots"))
    sren = names.name("vmsnap-ren")
    ok(vm(mgc, "snapshots", "rename", snap.id, f"--name={sren}"))
    assert ok(vm(mgc, "snapshots", "get", snap.id))["name"] == sren



    # por ultimo, o que o fake nao tem: restore do snapshot em VM nova
    rname = names.name("vm-rest")
    restored = resources.add_from("vm", vm(mgc, "snapshots", "restore", snap.id, f"--name={rname}",
                                           f"--machine-type.name={C['machine_type']}", f"--ssh-key-name={key_name}"),
                                  name=rname)
    wait_vm(restored.id, _state("running"), "VM restaurada rodando")
    ok(vm(mgc, "instances", "delete", restored.id, "--no-confirm"))
    wait_gone(lambda: vm(mgc, "instances", "get", restored.id), timeout=T, what="VM restaurada apagada")
    resources.mark_deleted(restored)

    # copia do snapshot para outra regiao (a primeira que a CLI aceita alem da escolhida)
    other = other_region
    ok(vm(mgc, "snapshots", "copy", snap.id, f"--destination-region={other}"))
    copies = wait_for(lambda: mgc.run("virtual-machine", "snapshots", "list", region=other),
                      until=lambda r: r.ok and any(x.get("name") == sren for x in items(r, "snapshots")),
                      timeout=T, what="copia na outra regiao")
    copy = next(x for x in items(copies, "snapshots") if x.get("name") == sren)
    copy_res = resources.add("vm_snapshot", copy["id"], name=sren, region=other)

    wait_for(lambda: mgc.run("virtual-machine", "snapshots", "get", copy["id"], region=other),
             until=lambda r: r.ok and r.json.get("state") == "available", timeout=T, what="copia pronta")
    ok(mgc.run("virtual-machine", "snapshots", "delete", copy["id"], "--no-confirm", region=other))
    resources.mark_deleted(copy_res)
    ok(vm(mgc, "snapshots", "delete", snap.id, "--no-confirm"))
    wait_gone(lambda: vm(mgc, "snapshots", "get", snap.id), timeout=T, what="snapshot apagado")
    resources.mark_deleted(snap)

    # interface de rede extra (a VPC da VM no fake e inventada): porta na VPC da VM, attach, detach, apaga a porta
    vpc_id = ((got.get("network") or {}).get("vpc") or {}).get("id") or next(
        v["id"] for v in items(mgc.run("network", "vpcs", "list", region=True), "vpcs") if v.get("is_default"))
    pname = names.name("nic")
    port = resources.add_from("port", mgc.run("network", "vpcs", "ports", "create", f"--vpc-id={vpc_id}", f"--name={pname}",
                                              region=True), name=pname)
    ok(vm(mgc, "instances", "network-interface", "attach", f"--instance.id={inst.id}", f"--network.interface.id={port.id}"))
    wait_vm(inst.id, lambda r: _state("running")(r) and port.id in str(r.json.get("network")), "interface anexada")
    ok(vm(mgc, "instances", "network-interface", "detach", f"--instance.id={inst.id}", f"--network.interface.id={port.id}"))
    wait_vm(inst.id, lambda r: _state("running")(r) and port.id not in str(r.json.get("network")), "interface removida")
    ok(mgc.run("network", "ports", "delete", port.id, "--no-confirm", region=True))
    resources.mark_deleted(port)

    # energia stop -> start -> reboot -> suspend -> start
    ok(vm(mgc, "instances", "stop", inst.id))
    wait_vm(inst.id, _state("stopped"), "VM parada")
    ok(vm(mgc, "instances", "start", inst.id))
    wait_vm(inst.id, _state("running"), "VM ligada")
    ok(vm(mgc, "instances", "reboot", inst.id))
    wait_vm(inst.id, _state("running"), "VM apos reboot")
    ok(vm(mgc, "instances", "suspend", inst.id))
    wait_vm(inst.id, _state("suspended"), "VM suspensa")
    ok(vm(mgc, "instances", "start", inst.id))
    wait_vm(inst.id, _state("running"), "VM retomada")

    # e (regra de negocio que o fake nao simula): create com nome repetido falha com erro formatado
    dup = vm(mgc, "instances", "create", f"--name={renamed}", f"--image.name={C['image']}",
             f"--machine-type.name={C['machine_type']}", f"--ssh-key-name={key_name}")
    if dup.ok and isinstance(dup.json, dict) and dup.json.get("id"):
        resources.add("vm", dup.json["id"], name=renamed)
    fails(dup)
    for field in ("Request ID", "Status"):
        assert field in dup.stderr, dup.why()

    ok(vm(mgc, "instances", "delete", inst.id, "--no-confirm"))
    wait_gone(lambda: vm(mgc, "instances", "get", inst.id), timeout=T, what="VM apagada")
    resources.mark_deleted(inst)

    ok(mgc.run("profile", "ssh-keys", "delete", key.id, "--no-confirm"))
    assert mgc.run("profile", "ssh-keys", "get", key.id).not_found
    resources.mark_deleted(key)
