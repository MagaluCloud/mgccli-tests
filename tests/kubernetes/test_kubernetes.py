import json

import pytest

from mgctests import settings
from mgctests.checks import items, ok
from mgctests.wait import wait_for, wait_gone, wait_ready

C = settings.product("kubernetes")
T = settings.timeout("kubernetes")


def k8s(mgc, *a):
    return mgc.run("kubernetes", *a, region=True)


def test_pinned_version_is_supported(mgc):
    versions = items(k8s(mgc, "version", "list"), "results")
    match = [v for v in versions if v["version"] == C["version"]]
    assert match, f"versao {C['version']} sumiu; atualize config/resources.json"
    assert not match[0].get("deprecated"), f"{C['version']} esta deprecada"


def test_pinned_nodepool_flavor_exists(mgc):
    flavors = items(k8s(mgc, "flavor", "list"), "results")
    nodepool = flavors[0].get("nodepool", []) if flavors else []
    assert any(f["name"] == C["nodepool_flavor"] for f in nodepool), f"flavor {C['nodepool_flavor']} sumiu"


@pytest.mark.smoke
def test_cluster_list(mgc):
    items(k8s(mgc, "cluster", "list"), "results")


@pytest.mark.lifecycle
@pytest.mark.slow
def test_cluster_one_node_lifecycle(mgc, resources, names):
    name = names.name("k8s", max_len=63)
    pools = [{"name": "np1", "flavor": C["nodepool_flavor"], "replicas": C["replicas"]}]
    created = k8s(
        mgc, "cluster", "create",
        f"--name={name}",
        f"--version={C['version']}",
        "--description=mgccli-tests",
        f"--node-pools={json.dumps(pools)}",
    )
    cluster = resources.add_from("k8s_cluster", created, name=name)

    got = wait_ready(lambda: k8s(mgc, "cluster", "get", cluster.id), timeout=T, what="cluster running", ready={"running"}).json
    assert got.get("name") == name

    ok(k8s(mgc, "cluster", "update", cluster.id, "--description=mgccli-tests atualizado"))
    got = wait_for(lambda: k8s(mgc, "cluster", "get", cluster.id),
                   until=lambda r: r.ok and r.json.get("description") == "mgccli-tests atualizado",
                   timeout=900, what="update refletido").json
    assert got["description"] == "mgccli-tests atualizado"

    pools_now = ok(k8s(mgc, "nodepool", "list", cluster.id))
    assert "np1" in json.dumps(pools_now)

    ok(k8s(mgc, "cluster", "delete", cluster.id, "--no-confirm"))
    wait_gone(lambda: k8s(mgc, "cluster", "get", cluster.id), timeout=T, what="cluster apagado", interval=30)
    resources.mark_deleted(cluster)
