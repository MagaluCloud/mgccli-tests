"""Ciclos de IAM: grupo, role e service account (+ API key da SA como dependencia)."""

import pytest

from mgctests.checks import items, ok

pytestmark = [pytest.mark.auth, pytest.mark.lifecycle]


def _find(rows, key, value):
    return next((r for r in rows if r.get(key) == value), None)


def _group_id(row):
    return row.get("uuid") or row.get("id")


@pytest.mark.manual
def test_group_lifecycle(mgc, resources, names):
    """MANUAL na MGC real: a API de grupos so aceita escrita com o login de pessoa fisica
    da propria organizacao. Com o login de uma conta de organizacao (token com
    tenant_title=organization) o `iam groups create` responde 403 "The user is not
    accessing using their personal login", enquanto a leitura de grupos e o ciclo de
    service account funcionam com o mesmo token. Rode com o login pessoal do dono da
    organizacao: uv run --frozen pytest -m manual --lifecycle --target=mgc-real
    --mgc-region=<regiao> -k test_group_lifecycle"""
    name = names.name("grp")
    created = mgc.run("iam", "groups", "create", f"--name={name}", f"--identifier={name}", "--description=mgccli-tests")
    if not created.ok and "personal login" in created.stderr:
        pytest.skip("a API de grupos so aceita o login pessoal da propria organizacao (403 'not accessing "
                    "using their personal login'); rode com o login do dono da organizacao")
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


def _permission_names(data) -> list[str]:
    """`iam permissions list` devolve PRODUTOS com as permissoes dentro; o nome do
    produto (ex.: "aihub") nao e permissao. Junta os nomes das permissoes aninhadas."""
    rows = data if isinstance(data, list) else ((data or {}).get("results") or (data or {}).get("items") or [])
    names: list[str] = []
    for product in rows:
        if not isinstance(product, dict):
            continue
        for key in ("permissions", "items", "actions"):
            for p in product.get(key) or []:
                name = p.get("name") if isinstance(p, dict) else p
                if isinstance(name, str) and name and name not in names:
                    names.append(name)
    return names


def test_role_lifecycle(mgc, resources, names):
    data = ok(mgc.run("iam", "permissions", "list"))
    perms = _permission_names(data)
    sample = (data[0] if isinstance(data, list) and data else data)
    assert len(perms) >= 2, f"nenhuma permissao aninhada em `iam permissions list`; primeiro item: {str(sample)[:300]}"
    first, second = perms[0], perms[1]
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
