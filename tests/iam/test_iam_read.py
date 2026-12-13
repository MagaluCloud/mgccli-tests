"""Arvore `mgc iam`, so leitura. Faz parte da suite de auth (marcador auth)."""

import pytest

from mgctests.checks import has_keys, items, ok, ok_json

pytestmark = [pytest.mark.auth]


@pytest.mark.smoke
def test_members_list(mgc):
    members = items(mgc.run("iam", "members", "list"))
    assert members, "tenant sem membros?"
    for m in members:
        has_keys(m, "uuid", "email")


def test_members_list_filter_by_email(mgc):
    first = items(mgc.run("iam", "members", "list"))[0]
    found = items(mgc.run("iam", "members", "list", f"--email={first['email']}"))
    assert any(m["uuid"] == first["uuid"] for m in found)


@pytest.mark.manual  # grants: decisao de deixar manual (depende de outra pessoa)
def test_members_grants_list(mgc):
    first = items(mgc.run("iam", "members", "list"))[0]
    ok(mgc.run("iam", "members", "grants", "list", first["uuid"]))


def test_roles_list(mgc):
    roles = items(mgc.run("iam", "roles", "list"))
    assert roles, "nenhuma role"
    for role in roles:
        has_keys(role, "name")


def test_roles_permissions_and_members(mgc):
    role = items(mgc.run("iam", "roles", "list"))[0]["name"]
    ok(mgc.run("iam", "roles", "permissions", "list", role))
    ok(mgc.run("iam", "roles", "members", role))


def test_permissions_list(mgc):
    ok_json(mgc.run("iam", "permissions", "list"), list)


def test_scopes_list(mgc):
    scopes = items(mgc.run("iam", "scopes", "list"))
    for s in scopes:
        has_keys(s, "uuid", "name")


def test_groups_list(mgc):
    items(mgc.run("iam", "groups", "list"), "items")


def test_service_accounts_list(mgc):
    sas = items(mgc.run("iam", "service-accounts", "list"))
    for sa in sas:
        has_keys(sa, "uuid", "name", "email")


def test_service_account_api_keys_list(mgc):
    sas = items(mgc.run("iam", "service-accounts", "list"))
    if not sas:
        pytest.skip("tenant sem service accounts")
    ok(mgc.run("iam", "service-accounts", "api-keys", "list", sas[0]["uuid"]))


def test_access_control_list(mgc):
    data = ok_json(mgc.run("iam", "access-control", "list"), dict)
    has_keys(data, "tenant_id", "enabled", "enforce_mfa")


@pytest.mark.manual  # domains: decisao de deixar manual (dominio proprio e DNS)
def test_domains_list(mgc):
    data = ok(mgc.run("iam", "domains", "list"))
    assert isinstance(data, (dict, list)), data


def test_invitations_list(mgc):
    ok_json(mgc.run("iam", "invitations", "list"), list)
