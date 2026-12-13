import random

import pytest

from mgctests import settings
from mgctests.checks import gone, has_keys, items, missing_required, ok
from mgctests.wait import wait_for, wait_gone, wait_ready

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

    # security group + attach/detach na porta
    sg_name = names.name("sg")
    sg = resources.add_from("security_group", net("security-groups", "create", f"--name={sg_name}"), name=sg_name)
    wait_ready(lambda: net("security-groups", "get", sg.id), timeout=T, what="security group pronto")
    ok(net("ports", "attach", f"--port-id={port.id}", f"--security-group-id={sg.id}"))
    ok(net("ports", "detach", f"--port-id={port.id}", f"--security-group-id={sg.id}"))

    # regra do security group: criar, listar, ler, apagar, 404
    rule = resources.add_from(
        "sg_rule",
        net("security-groups", "rules", "create", sg.id, "--direction=ingress", "--ethertype=IPv4", "--protocol=tcp",
            "--port-range-min=22", "--port-range-max=22", "--remote-ip-prefix=10.0.0.0/8", "--description=mgccli-tests"),
    )
    wait_ready(lambda: net("rules", "get", rule.id), timeout=T, what="regra pronta")
    assert any(r.get("id") == rule.id for r in items(net("security-groups", "rules", "list", sg.id), "rules"))
    got = ok(net("rules", "get", rule.id))
    assert got.get("port_range_min") == 22, got
    ok(net("rules", "delete", rule.id, "--no-confirm"))
    wait_gone(lambda: net("rules", "get", rule.id), timeout=T, what="regra apagada")
    resources.mark_deleted(rule)

    # IP publico (sem nome: a descricao carrega o prefixo para o sweep)
    ip = resources.add_from(
        "public_ip", net("vpcs", "public-ips", "create", f"--vpc-id={vpc.id}", f"--description={names.name('ip')}")
    )
    assert ok(net("public-ips", "get", ip.id))["id"] == ip.id
    wait_ready(lambda: net("public-ips", "get", ip.id), timeout=T, what="IP publico pronto")
    ok(net("public-ips", "attach", ip.id, port.id))
    wait_for(lambda: net("public-ips", "get", ip.id), until=lambda r: r.ok and r.json.get("port_id") == port.id,
             timeout=T, what="IP anexado a porta")
    ok(net("public-ips", "detach", ip.id, port.id))
    wait_for(lambda: net("public-ips", "get", ip.id), until=lambda r: r.ok and not r.json.get("port_id"),
             timeout=T, what="IP desanexado")

    # subnets pela VPC
    assert any(x.get("id") == sn.id for x in items(net("vpcs", "subnets", "list", vpc.id), "subnets"))

    # apagar em ordem inversa, conferindo 404
    for res, what in [(ip, "public-ips"), (sg, "security-groups"), (port, "ports"), (sn, "subnets"),
                      (sp, "subnetpools"), (vpc, "vpcs")]:
        if what == "public-ips":
            r = net("public-ips", "delete", res.id, "--no-confirm")
        elif what == "security-groups":
            r = net("security-groups", "delete", res.id, "--no-confirm")
        elif what == "ports":
            r = net("ports", "delete", res.id, "--no-confirm")
        elif what == "subnets":
            r = net("subnets", "delete", res.id, "--no-confirm")
        elif what == "subnetpools":
            r = net("subnetpools", "delete", res.id, "--no-confirm")
        else:
            r = net("vpcs", "delete", res.id, "--no-confirm")
        assert r.ok or r.not_found, r.why()
        wait_gone(lambda: net(what, "get", res.id), timeout=T, what=f"{res.kind} apagado")
        resources.mark_deleted(res)

    gone(net("vpcs", "get", vpc.id))


@pytest.mark.lifecycle
def test_vpc_peering_and_route_lifecycle(mgc, resources, names):
    """Duas VPCs -> peering (create, get, list, delete) -> rota pela peering (create, get, list, delete)."""
    net = lambda *a: mgc.run("network", *a, region=True)  # noqa: E731
    vpcs = []
    for tag_ in ("vpca", "vpcb"):
        n = names.name(tag_)
        v = resources.add_from("vpc", net("vpcs", "create", f"--name={n}", "--description=mgccli-tests"), name=n)
        wait_ready(lambda v=v: net("vpcs", "get", v.id), timeout=T, what="VPC pronta")
        vpcs.append(v)
    a, b = vpcs

    pname = names.alnum("peer", max_len=50)
    peer = resources.add_from("vpc_peering", net("vpcs", "peerings", "create", f"--name={pname}", "--description=mgccli-tests",
                                                 f"--vpcs.requester-vpc-id={a.id}", f"--vpcs.accepter-vpc-id={b.id}"), name=pname)
    got = wait_ready(lambda: net("vpcs", "peerings", "get", peer.id), timeout=T, what="peering ativo").json
    assert got.get("name") == pname
    assert any(p.get("id") == peer.id for p in items(net("vpcs", "peerings", "list", f"--vpc-id={a.id}"), "result", "results"))

    # rota na VPC A para o CIDR da B pela peering
    cidr = "10.{}.{}.0/24".format(random.randint(0, 254), random.randint(0, 254))
    route = resources.add_from(
        "vpc_route",
        net("vpcs", "route-table", "routes", "create", a.id, f"--cidr-destination={cidr}",
            f"--targets.id={peer.id}", "--targets.type=vpc_peering", "--description=mgccli-tests"),
        parent=a.id,
    )
    got = wait_ready(lambda: net("vpcs", "route-table", "routes", "get", a.id, route.id), timeout=T, what="rota pronta").json
    assert got.get("cidr_destination") == cidr, got
    assert any(r.get("id") == route.id for r in items(net("vpcs", "route-table", "routes", "list", a.id), "result", "results"))
    ok(net("vpcs", "route-table", "routes", "delete", a.id, route.id, "--no-confirm"))
    wait_gone(lambda: net("vpcs", "route-table", "routes", "get", a.id, route.id), timeout=T, what="rota apagada")
    resources.mark_deleted(route)

    ok(net("vpcs", "peerings", "delete", peer.id, "--no-confirm"))
    wait_gone(lambda: net("vpcs", "peerings", "get", peer.id), timeout=T, what="peering apagado")
    resources.mark_deleted(peer)
    for v in (b, a):
        ok(net("vpcs", "delete", v.id, "--no-confirm"))
        wait_gone(lambda v=v: net("vpcs", "get", v.id), timeout=T, what="VPC apagada")
        resources.mark_deleted(v)


@pytest.mark.lifecycle
def test_nat_gateway_lifecycle(mgc, resources, names):
    """VPC -> NAT gateway (create, get, list pela VPC, delete, 404). NAT e cobrado: apaga no fim."""
    net = lambda *a: mgc.run("network", *a, region=True)  # noqa: E731
    vname = names.name("vpc")
    vpc = resources.add_from("vpc", net("vpcs", "create", f"--name={vname}", "--description=mgccli-tests"), name=vname)
    wait_ready(lambda: net("vpcs", "get", vpc.id), timeout=T, what="VPC pronta")
    zone = f"{mgc.region}-{settings.product('network')['nat_gateway_zone_suffix']}"
    nname = names.name("nat")
    nat = resources.add_from("nat_gateway", net("nat-gateways", "create", f"--name={nname}", f"--vpc-id={vpc.id}",
                                                f"--zone={zone}", "--description=mgccli-tests"), name=nname)
    got = wait_ready(lambda: net("nat-gateways", "get", nat.id), timeout=T, what="NAT pronto").json
    assert got.get("name") == nname
    assert any(n.get("id") == nat.id for n in items(net("nat-gateways", "list", f"--vpc-id={vpc.id}"), "result", "results"))
    ok(net("nat-gateways", "delete", nat.id, "--no-confirm"))
    wait_gone(lambda: net("nat-gateways", "get", nat.id), timeout=T, what="NAT apagado")
    resources.mark_deleted(nat)
    ok(net("vpcs", "delete", vpc.id, "--no-confirm"))
    wait_gone(lambda: net("vpcs", "get", vpc.id), timeout=T, what="VPC apagada")
    resources.mark_deleted(vpc)


@pytest.mark.lifecycle
def test_vpc_ports_list_and_cidr_booking(mgc, resources, names):
    """VPC + porta: `vpcs ports list` e `ports list` acham a porta, `vpcs public-ips list` responde; subnetpool: reserva e libera um /28. Apaga tudo."""
    net = lambda *a: mgc.run("network", *a, region=True)  # noqa: E731
    vname = names.name("vpc")
    vpc = resources.add_from("vpc", net("vpcs", "create", f"--name={vname}", "--description=mgccli-tests"), name=vname)
    wait_ready(lambda: net("vpcs", "get", vpc.id), timeout=T, what="VPC pronta")
    pname = names.name("port")
    port = resources.add_from("port", net("vpcs", "ports", "create", f"--vpc-id={vpc.id}", f"--name={pname}"), name=pname)
    spname = names.name("sp")
    cidr = "10.{}.{}.0/24".format(random.randint(0, 254), random.randint(0, 254))
    sp = resources.add_from("subnetpool", net("subnetpools", "create", f"--name={spname}", "--description=mgccli-tests",
                                              f"--cidr={cidr}", "--type=default"), name=spname)

    assert any(p["id"] == port.id for p in items(net("vpcs", "ports", "list", f"--vpc-id={vpc.id}"), "ports"))
    assert any(x.get("id") == port.id for x in items(net("ports", "list"), "ports"))
    items(net("vpcs", "public-ips", "list", vpc.id), "public_ips")
    booked = ok(net("subnetpools", "create-book-cidr", sp.id, "--mask=28"))
    booked_cidr = booked.get("cidr") if isinstance(booked, dict) else None
    assert booked_cidr, booked
    ok(net("subnetpools", "create-unbook-cidr", sp.id, f"--cidr={booked_cidr}"))

    for res, what in [(port, "ports"), (sp, "subnetpools"), (vpc, "vpcs")]:
        r = net(what, "delete", res.id, "--no-confirm")
        assert r.ok or r.not_found, r.why()
        wait_gone(lambda: net(what, "get", res.id), timeout=T, what=f"{res.kind} apagado")
        resources.mark_deleted(res)

