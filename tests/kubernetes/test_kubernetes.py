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
def test_flavor_and_version_list(mgc):
    assert items(k8s(mgc, "flavor", "list"), "results")
    assert items(k8s(mgc, "version", "list"), "results")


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

    kube = k8s(mgc, "cluster", "kubeconfig", cluster.id)
    assert kube.ok and "clusters" in kube.stdout, kube.why(300)

    # nodepool extra (mesmo flavor barato, 1 no): criar, ler, nos, ajustar autoscale, ler, apagar
    created_np = ok(k8s(mgc, "nodepool", "create", cluster.id, "--name=np2", f"--flavor={C['nodepool_flavor']}", "--replicas=1"))
    np_id = created_np["id"]
    got = wait_ready(lambda: k8s(mgc, "nodepool", "get", cluster.id, np_id), timeout=T, what="nodepool running",
                     ready={"running"}).json
    assert got.get("name") == "np2"
    ok(k8s(mgc, "nodepool", "nodes", cluster.id, np_id))
    ok(k8s(mgc, "nodepool", "update", cluster.id, np_id, "--auto-scale.min-replicas=1", "--auto-scale.max-replicas=2"))
    got = wait_for(lambda: k8s(mgc, "nodepool", "get", cluster.id, np_id),
                   until=lambda r: r.ok and (r.json.get("auto_scale") or {}).get("max_replicas") == 2,
                   timeout=900, what="autoscale refletido").json
    ok(k8s(mgc, "nodepool", "delete", cluster.id, np_id, "--no-confirm"))
    wait_gone(lambda: k8s(mgc, "nodepool", "get", cluster.id, np_id), timeout=T, what="nodepool apagado", interval=30)

    ok(k8s(mgc, "cluster", "delete", cluster.id, "--no-confirm"))
    wait_gone(lambda: k8s(mgc, "cluster", "get", cluster.id), timeout=T, what="cluster apagado", interval=30)
    resources.mark_deleted(cluster)
