import random

import pytest

from mgctests import settings
from mgctests.checks import gone, has_keys, items, missing_required, ok
from mgctests.wait import wait_gone, wait_ready

T = settings.timeout("network")


@pytest.mark.smoke
def test_vpcs_list(mgc):
    vpcs = items(mgc.run("network", "vpcs", "list", region=True), "vpcs")
    for v in vpcs:
        has_keys(v, "id", "name", "status")


@pytest.mark.parametrize(
    "args,key",
    [
        (["security-groups", "list"], "security_groups"),
        (["public-ips", "list"], "public_ips"),
        (["subnetpools", "list"], "results"),
    ],
    ids=["security-groups", "public-ips", "subnetpools"],
)
def test_lists(mgc, args, key):
    items(mgc.run("network", *args, region=True), key)


def test_subnetpools_pagination(mgc):
    data = ok(mgc.run("network", "subnetpools", "list", "--control.limit=1", region=True))
    assert len(data["results"]) <= 1
    assert data["meta"]["page"]["limit"] == 1


REQUIRED = [
    (["vpcs", "create"], ["name"]),
    (["vpcs", "get"], ["id"]),
    (["vpcs", "delete"], ["id"]),
    (["vpcs", "subnets", "list"], ["vpc-id"]),
    (["vpcs", "subnets", "create"], ["vpc-id", "name", "cidr-block", "ip-version"]),
    (["vpcs", "ports", "create"], ["vpc-id", "name"]),
    (["vpcs", "ports", "list"], ["vpc-id"]),
    (["vpcs", "public-ips", "create"], ["vpc-id"]),
    (["vpcs", "public-ips", "list"], ["vpc-id"]),
    (["subnetpools", "get"], ["subnetpool-id"]),
    (["subnetpools", "delete"], ["subnetpool-id"]),
    (["subnets", "get"], ["subnet-id"]),
    (["subnets", "update"], ["subnet-id"]),
    (["subnets", "delete"], ["subnet-id"]),
    (["ports", "get"], ["port-id"]),
    (["ports", "update"], ["port-id"]),
    (["ports", "delete"], ["port-id"]),
    (["ports", "attach"], ["port-id", "security-group-id"]),
    (["ports", "detach"], ["port-id", "security-group-id"]),
    (["public-ips", "get"], ["public-ip-id"]),
    (["public-ips", "delete"], ["public-ip-id"]),
    (["security-groups", "create"], ["name"]),
    (["security-groups", "get"], ["security-group-id"]),
    (["security-groups", "delete"], ["security-group-id"]),
    (["nat-gateways", "create"], ["name", "vpc-id", "zone"]),
    (["nat-gateways", "get"], ["id"]),
    (["nat-gateways", "list"], ["vpc-id"]),
    (["nat-gateways", "delete"], ["id"]),
]


@pytest.mark.parametrize("args,flags", REQUIRED, ids=["-".join(a) for a, _ in REQUIRED])
def test_required_flags(mgc, args, flags):
    missing_required(mgc.run("network", *args, region=True), *flags)


@pytest.mark.lifecycle
def test_vpc_stack_lifecycle(mgc, resources, names):
    """VPC -> subnetpool -> subnet -> porta -> security group -> IP publico.
    Cada passo: criar, ler, atualizar (quando existe), ler. Apaga em ordem inversa."""
    net = lambda *a: mgc.run("network", *a, region=True)  # noqa: E731
    cidr = "10.{}.{}.0/24".format(random.randint(0, 254), random.randint(0, 254))

    # VPC
    vpc_name = names.name("vpc")
    vpc = resources.add_from("vpc", net("vpcs", "create", f"--name={vpc_name}", "--description=mgccli-tests"), name=vpc_name)
    got = wait_ready(lambda: net("vpcs", "get", vpc.id), timeout=T, what="VPC pronta").json
    assert got["name"] == vpc_name

    # subnetpool
    sp_name = names.name("pool")
    sp = resources.add_from(
        "subnetpool",
        net("subnetpools", "create", f"--name={sp_name}", "--description=mgccli-tests", f"--cidr={cidr}", "--type=default"),
        name=sp_name,
    )
    assert ok(net("subnetpools", "get", sp.id))["id"] == sp.id

    # subnet (com update)
    sn_name = names.name("subnet")
    sn = resources.add_from(
        "subnet",
        net("vpcs", "subnets", "create", f"--vpc-id={vpc.id}", f"--subnetpool-id={sp.id}", f"--name={sn_name}", f"--cidr-block={cidr}", "--ip-version=4"),
        name=sn_name,
    )
    assert ok(net("subnets", "get", sn.id))["id"] == sn.id
    ok(net("subnets", "update", sn.id, "--dns-nameservers=8.8.8.8,8.8.4.4"))
    got = ok(net("subnets", "get", sn.id))
    assert "8.8.8.8" in str(got.get("dns_nameservers")), got

    # porta (com update)
    port_name = names.name("port")
    port = resources.add_from("port", net("vpcs", "ports", "create", f"--vpc-id={vpc.id}", f"--name={port_name}"), name=port_name)
    assert ok(net("ports", "get", port.id))["id"] == port.id
    ok(net("ports", "update", port.id, "--ip-spoofing-guard=true"))
    got = ok(net("ports", "get", port.id))
    assert got.get("ip_spoofing_guard") in (True, None), got
    assert any(p["id"] == port.id for p in items(net("vpcs", "ports", "list", f"--vpc-id={vpc.id}"), "ports"))

    # security group + attach/detach na porta
    sg_name = names.name("sg")
    sg = resources.add_from("security_group", net("security-groups", "create", f"--name={sg_name}"), name=sg_name)
    wait_ready(lambda: net("security-groups", "get", sg.id), timeout=T, what="security group pronto")
    ok(net("ports", "attach", f"--port-id={port.id}", f"--security-group-id={sg.id}"))
    ok(net("ports", "detach", f"--port-id={port.id}", f"--security-group-id={sg.id}"))

    # IP publico (sem nome: a descricao carrega o prefixo para o sweep)
    ip = resources.add_from(
        "public_ip", net("vpcs", "public-ips", "create", f"--vpc-id={vpc.id}", f"--description={names.name('ip')}")
    )
    assert ok(net("public-ips", "get", ip.id))["id"] == ip.id

    # apagar em ordem inversa, conferindo 404
    for res, getter in [
        (ip, lambda: net("public-ips", "get", ip.id)),
        (sg, lambda: net("security-groups", "get", sg.id)),
        (port, lambda: net("ports", "get", port.id)),
        (sn, lambda: net("subnets", "get", sn.id)),
        (sp, lambda: net("subnetpools", "get", sp.id)),
        (vpc, lambda: net("vpcs", "get", vpc.id)),
    ]:
        r = mgc.run(*res.delete_argv(), region=False)
        assert r.ok or r.not_found, r.why()
        wait_gone(getter, timeout=T, what=f"{res.kind} apagado")
        resources.mark_deleted(res)

    gone(net("vpcs", "get", vpc.id))
