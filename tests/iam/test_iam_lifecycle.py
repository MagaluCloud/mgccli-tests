"""Ciclos de IAM: grupo, role e service account (+ API key da SA como dependencia)."""

import pytest

from mgctests.checks import items, ok

pytestmark = [pytest.mark.auth, pytest.mark.lifecycle]


def _find(rows, key, value):
    return next((r for r in rows if r.get(key) == value), None)


def _group_id(row):
    return row.get("uuid") or row.get("id")


def test_group_lifecycle(mgc, resources, names):
    name = names.name("grp")
    created = mgc.run("iam", "groups", "create", f"--name={name}", f"--identifier={name}", "--description=mgccli-tests")
    group = resources.add_from("iam_group", created, name=name)

    row = _find(items(mgc.run("iam", "groups", "list"), "items"), "name", name)
    assert row and _group_id(row) == group.id, "grupo criado fora da listagem"

    ok(mgc.run("iam", "groups", "update", group.id, "--description=mgccli-tests atualizado"))
    row = _find(items(mgc.run("iam", "groups", "list"), "items"), "name", name)
    assert row and row.get("description") == "mgccli-tests atualizado", row

    ok(mgc.run("iam", "groups", "members", "list", group.id))

    ok(mgc.run("iam", "groups", "delete", group.id, "--no-confirm"))
    assert _find(items(mgc.run("iam", "groups", "list"), "items"), "name", name) is None
    resources.mark_deleted(group)


def test_role_lifecycle(mgc, resources, names):
    perms = [p for p in ok(mgc.run("iam", "permissions", "list")) if isinstance(p, dict) and p.get("name")]
    if len(perms) < 2:
        pytest.skip("`iam permissions list` nao devolveu permissoes suficientes")
    first, second = perms[0]["name"], perms[1]["name"]
    name = names.name("role")

    created = mgc.run("iam", "roles", "create", f"--name={name}", "--description=mgccli-tests", f'--permissions=["{first}"]')
    assert created.ok, created.why()
    role = resources.add("iam_role", name, name=name)

    assert _find(items(mgc.run("iam", "roles", "list")), "name", name), "role fora da listagem"

    ok(mgc.run("iam", "roles", "permissions", "update", name, f'--add=["{second}"]'))
    current = ok(mgc.run("iam", "roles", "permissions", "list", name))
    assert second in str(current), f"permissao {second} nao adicionada: {current}"

    ok(mgc.run("iam", "roles", "delete", name, "--no-confirm"))
    assert _find(items(mgc.run("iam", "roles", "list")), "name", name) is None
    resources.mark_deleted(role)


def test_service_account_lifecycle(mgc, resources, names):
    name = names.name("sa")
    created = mgc.run("iam", "service-accounts", "create", f"--name={name}", f"--email={name}", "--description=mgccli-tests")
    sa = resources.add_from("iam_service_account", created, name=name, id_key="uuid")

    row = _find(items(mgc.run("iam", "service-accounts", "list")), "uuid", sa.id)
    assert row and row["name"] == name, row

    ok(mgc.run("iam", "service-accounts", "update", sa.id, "--description=mgccli-tests atualizado"))
    row = _find(items(mgc.run("iam", "service-accounts", "list")), "uuid", sa.id)
    assert row and row.get("description") == "mgccli-tests atualizado", row

    # dependencia: API key da SA (apagada antes da SA)
    key_name = names.name("sakey")
    kc = mgc.run("iam", "service-accounts", "api-keys", "create", sa.id, f"--name={key_name}", "--description=mgccli-tests")
    key = resources.add_from("iam_sa_api_key", kc, name=key_name, parent=sa.id, id_key="uuid")
    sa_keys = items(mgc.run("iam", "service-accounts", "api-keys", "list", sa.id), "results", "items")
    assert any(key.id in (k.get("uuid"), k.get("id")) for k in sa_keys), "API key da SA fora da listagem"
    ok(mgc.run("iam", "service-accounts", "api-keys", "update", sa.id, key.id, "--description=mgccli-tests atualizado"))
    ok(mgc.run("iam", "service-accounts", "api-keys", "delete", sa.id, key.id, "--no-confirm"))
    resources.mark_deleted(key)

    ok(mgc.run("iam", "service-accounts", "delete", sa.id, "--no-confirm"))
    assert _find(items(mgc.run("iam", "service-accounts", "list")), "uuid", sa.id) is None
    resources.mark_deleted(sa)
