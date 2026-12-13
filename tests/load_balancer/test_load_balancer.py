import json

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
def test_network_loadbalancer_lifecycle(mgc, resources, names):
    vpcs = items(mgc.run("network", "vpcs", "list", region=True), "vpcs")
    default = next((v for v in vpcs if v.get("is_default")), None)
    if default is None:
        pytest.skip("tenant sem VPC default na regiao")

    name = names.name("nlb")
    backends = [{"name": "be1", "balance_algorithm": "round_robin", "targets_type": "instance", "port": 8080}]
    listeners = [{"name": "ls1", "backend_name": "be1", "port": 80, "protocol": "tcp"}]
    created = lb(
        mgc, "network-loadbalancers", "create",
        f"--name={name}",
        "--description=mgccli-tests",
        f"--visibility={C['visibility']}",
        f"--vpc-id={default['id']}",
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

    ok(lb(mgc, "network-loadbalancers", "delete", nlb.id, "--no-confirm"))
    wait_gone(lambda: lb(mgc, "network-loadbalancers", "get", nlb.id), timeout=T, what="NLB apagado", interval=20)
    resources.mark_deleted(nlb)
