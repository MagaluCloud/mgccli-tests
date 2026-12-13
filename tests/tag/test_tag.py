import json

import pytest

from mgctests.checks import has_keys, items, ok
from mgctests.wait import wait_ready


def tag(mgc, *a):
    return mgc.run("tag", *a)


@pytest.mark.smoke
def test_tag_list(mgc):
    ok(tag(mgc, "list", "--control.limit=5"))


@pytest.mark.smoke
def test_resource_types_list(mgc):
    types = items(tag(mgc, "resource-types", "list", "--control.limit=100"), "results")
    found = sorted(t.get("name") for t in types)
    assert "net.security-group" in found, f"net.security-group nao e taggeavel; tipos: {found}"


@pytest.mark.smoke
def test_resources_list(mgc):
    items(tag(mgc, "resources", "list", "--control.limit=5"), "results")


@pytest.mark.lifecycle
def test_tag_values_and_resource_lifecycle(mgc, resources, names):
    """tag: create -> get -> list -> update -> get; valores: create -> get -> list -> update -> get -> delete;
    recurso (security group, gratis): attach -> resources get/list -> detach -> get; apaga tag e SG."""
    name = names.name("tag")
    created = tag(mgc, "create", f"--name={name}", "--color=00aa00", "--description=mgccli-tests",
                  f"--values={json.dumps([{'name': 'v1'}])}")
    t = resources.add("tag", name, name=name) if created.ok else None
    ok(created)
    got = ok(tag(mgc, "get", name))
    has_keys(got, "name", "color")
    assert got["name"] == name and got["color"].lower() == "00aa00"
    assert any(x.get("name") == name for x in items(tag(mgc, "list", f"--name={name}"), "results"))
    ok(tag(mgc, "update", name, "--description=mgccli-tests atualizado", "--color=0000aa"))
    assert ok(tag(mgc, "get", name))["color"].lower() == "0000aa"

    # valores
    ok(tag(mgc, "values", "create", name, "--name=v2", "--description=mgccli-tests"))
    assert ok(tag(mgc, "values", "get", name, "v2"))["name"] == "v2"
    assert {"v1", "v2"} <= {v.get("name") for v in items(tag(mgc, "values", "list", name), "results")}
    ok(tag(mgc, "values", "update", name, "v2", "--new-name=v3", "--description=renomeado"))
    assert ok(tag(mgc, "values", "get", name, "v3"))["name"] == "v3"
    ok(tag(mgc, "values", "delete", name, "v3", "--no-confirm"))
    assert not tag(mgc, "values", "get", name, "v3").ok

    # anexar a um recurso proprio e gratis (security group)
    sg_name = names.name("sg")
    sg = resources.add_from("security_group", mgc.run("network", "security-groups", "create", f"--name={sg_name}",
                                                      region=True), name=sg_name)
    wait_ready(lambda: mgc.run("network", "security-groups", "get", sg.id, region=True), timeout=300, what="SG pronto")
    ok(tag(mgc, "resources", "attach", sg.id, f"--tags={json.dumps([{'name': name, 'value': 'v1'}])}"))
    attached = ok(tag(mgc, "resources", "get", sg.id))
    assert name in json.dumps(attached), attached
    assert any(r.get("external_id") == sg.id for r in items(tag(mgc, "resources", "list", f"--tag-name={name}"), "results"))
    ok(tag(mgc, "resources", "detach", sg.id, name, "--no-confirm"))
    assert name not in json.dumps(ok(tag(mgc, "resources", "get", sg.id)).get("tags", []))

    ok(mgc.run("network", "security-groups", "delete", sg.id, "--no-confirm", region=True))
    resources.mark_deleted(sg)
    ok(tag(mgc, "delete", name, "--no-confirm"))
    assert not tag(mgc, "get", name).ok
    resources.mark_deleted(t)
