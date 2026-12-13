import base64
import json
import subprocess

import pytest

from mgctests import settings
from mgctests.checks import has_keys, items, ok
from mgctests.wait import wait_for, wait_gone, wait_ready

C = settings.product("load_balancer")
T = settings.timeout("load_balancer")


def lb(mgc, *a):
    return mgc.run("load-balancer", *a, region=True)


@pytest.mark.smoke
def test_network_loadbalancers_list(mgc):
    items(lb(mgc, "network-loadbalancers", "list"), "results")


@pytest.mark.lifecycle
@pytest.mark.slow
def test_network_loadbalancer_lifecycle(mgc, resources, names, tmp_path):
    vpc_id = _vpc(mgc, resources, names)
    _lifecycle(mgc, resources, names, vpc_id, tmp_path)


def _cert(tmp_path, cn: str) -> tuple[str, str]:
    """Certificado autoassinado de 1 dia (openssl local), em base64 como a CLI pede."""
    crt, key = tmp_path / f"{cn}.crt", tmp_path / f"{cn}.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", f"/CN={cn}.invalid", "-keyout", str(key), "-out", str(crt)],
                   check=True, capture_output=True, timeout=60)
    return base64.b64encode(crt.read_bytes()).decode(), base64.b64encode(key.read_bytes()).decode()


def _lifecycle(mgc, resources, names, vpc_id, tmp_path):

    name = names.name("nlb")
    backends = [{"name": "be1", "balance_algorithm": "round_robin", "targets_type": "raw", "port": 8080}]
    listeners = [{"name": "ls1", "backend_name": "be1", "port": 80, "protocol": "tcp"}]
    created = lb(
        mgc, "network-loadbalancers", "create",
        f"--name={name}",
        "--description=mgccli-tests",
        f"--visibility={C['visibility']}",
        f"--vpc-id={vpc_id}",
        f"--backends={json.dumps(backends)}",
        f"--listeners={json.dumps(listeners)}",
    )
    nlb = resources.add_from("nlb", created, name=name)

    got = wait_ready(lambda: lb(mgc, "network-loadbalancers", "get", nlb.id), timeout=T, what="NLB running", ready={"running"}).json
    has_keys(got, "id", "name", "backends", "listeners", "status", "visibility")
    assert got["visibility"] == C["visibility"]

    ok(lb(mgc, "network-loadbalancers", "replace", nlb.id, "--description=mgccli-tests atualizado"))
    got = wait_for(lambda: lb(mgc, "network-loadbalancers", "get", nlb.id),
                   until=lambda r: r.ok and r.json.get("description") == "mgccli-tests atualizado" and r.json.get("status") == "running",
                   timeout=T, what="update refletido").json
    assert got["description"] == "mgccli-tests atualizado"

    _children(mgc, nlb.id, tmp_path)

    ok(lb(mgc, "network-loadbalancers", "delete", nlb.id, "--no-confirm"))
    wait_gone(lambda: lb(mgc, "network-loadbalancers", "get", nlb.id), timeout=T, what="NLB apagado", interval=20)
    resources.mark_deleted(nlb)


def _children(mgc, lb_id, tmp_path):
    """Sub-recursos do NLB: backends, alvos, health checks, certificados, listeners e ACLs.
    Cada mudanca poe o NLB em atualizacao; `settle` espera voltar a running."""
    sub = lambda what, *a: lb(mgc, what, *a)  # noqa: E731

    def settle(what):
        wait_ready(lambda: lb(mgc, "network-loadbalancers", "get", lb_id), timeout=T, what=what, ready={"running"})

    # backends: listar, ler, alterar, ler
    be = next(b for b in items(sub("network-backends", "list", lb_id), "results") if b.get("name") == "be1")
    assert ok(sub("network-backends", "get", lb_id, be["id"]))["name"] == "be1"
    ok(sub("network-backends", "replace", lb_id, be["id"], "--panic-threshold=50"))
    settle("NLB apos replace de backend")
    assert ok(sub("network-backends", "get", lb_id, be["id"])).get("panic_threshold") == 50

    # backend e listener avulsos: criar, ler, apagar (listener antes, ele aponta para o backend)
    be2 = ok(sub("network-backends", "create", lb_id, "--name=be2", "--balance-algorithm=round_robin", "--targets-type=raw",
                 "--description=mgccli-tests"))
    settle("NLB apos criar backend")
    assert ok(sub("network-backends", "get", lb_id, be2["id"]))["name"] == "be2"
    ls2 = ok(sub("network-listeners", "create", lb_id, f"--backend-id={be2['id']}", "--name=ls2", "--protocol=tcp",
                 f"--port={C['extra_listener_port']}", "--description=mgccli-tests"))
    settle("NLB apos criar listener")
    assert ok(sub("network-listeners", "get", lb_id, ls2["id"]))["name"] == "ls2"
    ok(sub("network-listeners", "delete", lb_id, ls2["id"], "--no-confirm"))
    settle("NLB apos apagar listener")
    assert not sub("network-listeners", "get", lb_id, ls2["id"]).ok
    ok(sub("network-backends", "delete", lb_id, be2["id"], "--no-confirm"))
    settle("NLB apos apagar backend")
    assert not sub("network-backends", "get", lb_id, be2["id"]).ok

    # health check avulso: criar, ler, listar, alterar, ler, apagar
    hc = ok(sub("network-healthchecks", "create", lb_id, "--name=hc1", "--protocol=tcp", "--port=8080",
                "--description=mgccli-tests"))
    settle("NLB apos criar health check")
    assert ok(sub("network-healthchecks", "get", lb_id, hc["id"]))["name"] == "hc1"
    assert any(h.get("id") == hc["id"] for h in items(sub("network-healthchecks", "list", lb_id), "results"))
    ok(sub("network-healthchecks", "replace", lb_id, hc["id"], "--protocol=tcp", "--port=8081", "--interval-seconds=30"))
    settle("NLB apos alterar health check")
    assert ok(sub("network-healthchecks", "get", lb_id, hc["id"]))["port"] == 8081
    ok(sub("network-healthchecks", "delete", lb_id, hc["id"], "--no-confirm"))
    settle("NLB apos apagar health check")
    assert not sub("network-healthchecks", "get", lb_id, hc["id"]).ok

    # certificado TLS: criar, ler, listar, trocar, ler, apagar
    crt, key = _cert(tmp_path, "mgccli-tests-a")
    cert = ok(sub("network-certificates", "create", lb_id, "--name=cert1", f"--certificate={crt}", f"--private-key={key}",
                  "--description=mgccli-tests"))
    settle("NLB apos criar certificado")
    assert ok(sub("network-certificates", "get", lb_id, cert["id"]))["name"] == "cert1"
    assert any(c.get("id") == cert["id"] for c in items(sub("network-certificates", "list", lb_id), "results"))
    crt2, key2 = _cert(tmp_path, "mgccli-tests-b")
    ok(sub("network-certificates", "replace", lb_id, cert["id"], f"--certificate={crt2}", f"--private-key={key2}"))
    settle("NLB apos trocar certificado")
    ok(sub("network-certificates", "get", lb_id, cert["id"]))
    ok(sub("network-certificates", "delete", lb_id, cert["id"], "--no-confirm"))
    settle("NLB apos apagar certificado")
    assert not sub("network-certificates", "get", lb_id, cert["id"]).ok

    # listener: listar, ler, renomear, ler
    ls = next(x for x in items(sub("network-listeners", "list", lb_id), "results") if x.get("name") == "ls1")
    assert ok(sub("network-listeners", "get", lb_id, ls["id"]))["port"] == 80
    ok(sub("network-listeners", "replace", lb_id, ls["id"], "--name=ls1-ren"))
    settle("NLB apos renomear listener")
    assert ok(sub("network-listeners", "get", lb_id, ls["id"]))["name"] == "ls1-ren"

    # ACLs: criar, ler pelo NLB, apagar; depois trocar o conjunto inteiro
    created = ok(sub("network-acls", "create", lb_id, "--name=acl1", "--action=ALLOW", "--ethertype=IPv4",
                     "--protocol=tcp", "--remote-ip-prefix=10.0.0.0/8"))
    settle("NLB apos criar ACL")
    acl = created if isinstance(created, dict) and created.get("id") else next(
        a for a in ok(lb(mgc, "network-loadbalancers", "get", lb_id)).get("acls", []) if a.get("name") == "acl1")
    ok(sub("network-acls", "delete", lb_id, acl["id"], "--no-confirm"))
    settle("NLB apos apagar ACL")


def _vpc(mgc, resources, names):
    vpcs = items(mgc.run("network", "vpcs", "list", region=True), "vpcs")
    default = next((v for v in vpcs if v.get("is_default")), None)
    if default:
        return default["id"]
    # tenant sem VPC default (ex.: servidor fake): cria uma so para o teste
    vname = names.name("vpc")
    vpc = resources.add_from("vpc", mgc.run("network", "vpcs", "create", f"--name={vname}", region=True), name=vname)
    wait_ready(lambda: mgc.run("network", "vpcs", "get", vpc.id, region=True), timeout=T, what="VPC pronta")
    return vpc.id


def _create_nlb(mgc, resources, names, vpc_id):
    name = names.name("nlb")
    backends = [{"name": "be1", "balance_algorithm": "round_robin", "targets_type": "raw", "port": 8080}]
    listeners = [{"name": "ls1", "backend_name": "be1", "port": 80, "protocol": "tcp"}]
    created = lb(mgc, "network-loadbalancers", "create", f"--name={name}", "--description=mgccli-tests",
                 f"--visibility={C['visibility']}", f"--vpc-id={vpc_id}",
                 f"--backends={json.dumps(backends)}", f"--listeners={json.dumps(listeners)}")
    nlb = resources.add_from("nlb", created, name=name)
    wait_ready(lambda: lb(mgc, "network-loadbalancers", "get", nlb.id), timeout=T, what="NLB running", ready={"running"})
    return nlb


@pytest.mark.lifecycle
@pytest.mark.slow
def test_nlb_raw_targets_and_acl_replace(mgc, resources, names):
    """NLB proprio para os passos que o fake nao serve: troca do conjunto de ACLs e alvos raw do backend
    (criar, ler, trocar, apagar). Apaga o NLB no fim."""
    nlb = _create_nlb(mgc, resources, names, _vpc(mgc, resources, names))
    lb_id = nlb.id
    sub = lambda what, *a: lb(mgc, what, *a)  # noqa: E731

    def settle(what):
        wait_ready(lambda: lb(mgc, "network-loadbalancers", "get", lb_id), timeout=T, what=what, ready={"running"})

    be = next(b for b in items(sub("network-backends", "list", lb_id), "results") if b.get("name") == "be1")
    acls = [{"name": "acl2", "action": "ALLOW", "ethertype": "IPv4", "protocol": "tcp", "remote_ip_prefix": "192.168.0.0/16"}]
    ok(sub("network-acls", "replace", lb_id, f"--acls={json.dumps(acls)}"))
    settle("NLB apos trocar ACLs")
    names_now = [a.get("name") for a in ok(lb(mgc, "network-loadbalancers", "get", lb_id)).get("acls", [])]
    assert names_now == ["acl2"], names_now

    # alvos raw no backend: criar, ler, trocar, apagar
    ip1, ip2 = C["raw_target_ips"]
    ok(sub("network-backends", "targets", "create", lb_id, be["id"], "--targets-type=raw",
           f"--targets={json.dumps([{'ip_address': ip1, 'port': 8080}])}"))
    settle("NLB apos criar alvo")
    targets = ok(sub("network-backends", "get", lb_id, be["id"])).get("targets") or []
    assert any(t.get("ip_address") == ip1 for t in targets), targets
    ok(sub("network-backends", "targets", "replace", lb_id, be["id"], "--targets-type=raw",
           f"--targets={json.dumps([{'ip_address': ip2, 'port': 8080}])}"))
    settle("NLB apos trocar alvos")
    targets = ok(sub("network-backends", "get", lb_id, be["id"])).get("targets") or []
    assert [t.get("ip_address") for t in targets] == [ip2], targets
    ok(sub("network-backends", "targets", "delete", lb_id, be["id"], targets[0]["id"], "--no-confirm"))
    settle("NLB apos apagar alvo")
    assert not ok(sub("network-backends", "get", lb_id, be["id"])).get("targets")

    ok(lb(mgc, "network-loadbalancers", "delete", lb_id, "--no-confirm"))
    wait_gone(lambda: lb(mgc, "network-loadbalancers", "get", lb_id), timeout=T, what="NLB apagado", interval=20)
    resources.mark_deleted(nlb)

