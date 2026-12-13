"""IAM: casos MANUAIS (fora da execucao padrao; rode com -m manual).

Dependem de uma segunda pessoa ou mexem na organizacao inteira. Cada teste diz
o que precisa e pula explicando quando falta.
- MGCTESTS_SECOND_USER_EMAIL: e-mail de outra pessoa que JA e membro da organizacao
- MGCTESTS_INVITE_EMAIL: e-mail que ainda NAO e membro (recebe o convite de verdade)
- MGCTESTS_GRANT_ROLE: role para dar e tirar nos testes de grants (padrao: a primeira de `iam roles list`)
- MGCTESTS_ALLOW_ACCESS_CONTROL=1: so em organizacao de teste (vale para a org inteira)
"""

from __future__ import annotations

import os

import pytest

from mgctests.checks import items, ok, ok_json

pytestmark = [pytest.mark.auth, pytest.mark.manual]


def _env(name: str, why: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"defina {name} ({why})")
    return value


def _member(mgc, email: str) -> dict:
    found = [m for m in items(mgc.run("iam", "members", "list", f"--email={email}")) if m.get("email") == email]
    if not found:
        pytest.skip(f"{email} nao e membro da organizacao")
    return found[0]


def _grant_role(mgc) -> str:
    return os.environ.get("MGCTESTS_GRANT_ROLE") or items(mgc.run("iam", "roles", "list"))[0]["name"]


@pytest.mark.lifecycle
def test_group_members_lifecycle(mgc, resources, names):
    """groups members create -> list -> update -> list -> delete -> list."""
    email = _env("MGCTESTS_SECOND_USER_EMAIL", "outra pessoa ja membro da organizacao")
    name = names.name("grp")
    group = resources.add_from("iam_group", mgc.run("iam", "groups", "create", f"--name={name}",
                                                    f"--identifier={name}", "--description=mgccli-tests"), name=name)
    gm = lambda *a: mgc.run("iam", "groups", "members", *a)  # noqa: E731
    ok(gm("create", group.id, f"--member-email={email}", "--profile=member"))
    row = next(m for m in items(gm("list", group.id)) if m.get("email") == email)
    ok(gm("update", group.id, row["id"], "--profile=admin"))
    assert next(m for m in items(gm("list", group.id)) if m.get("email") == email)["profile"] == "admin"
    ok(gm("delete", group.id, row["id"], "--no-confirm"))
    assert not any(m.get("email") == email for m in items(gm("list", group.id)))
    ok(mgc.run("iam", "groups", "delete", group.id, "--no-confirm"))
    resources.mark_deleted(group)


@pytest.mark.lifecycle
def test_member_grants_update_and_batch(mgc):
    """grants list -> update add -> list -> update remove -> batch add -> batch remove -> list.
    Volta as permissoes da outra pessoa ao estado inicial."""
    member = _member(mgc, _env("MGCTESTS_SECOND_USER_EMAIL", "outra pessoa ja membro da organizacao"))
    role = _grant_role(mgc)
    grants = lambda: ok(mgc.run("iam", "members", "grants", "list", member["uuid"]))  # noqa: E731
    before = grants()
    had_role = role in str(before)
    if had_role:
        pytest.skip(f"{member['email']} ja tem a role {role}; escolha outra em MGCTESTS_GRANT_ROLE")
    ok(mgc.run("iam", "members", "grants", "update", member["uuid"], "--operation=add", f'--roles=["{role}"]'))
    assert role in str(grants())
    ok(mgc.run("iam", "members", "grants", "update", member["uuid"], "--operation=remove", f'--roles=["{role}"]'))
    assert role not in str(grants())
    ids = f'--member-ids=["{member["uuid"]}"]'
    ok(mgc.run("iam", "members", "grants", "batch", ids, "--operation=add", f'--role-names=["{role}"]'))
    assert role in str(grants())
    ok(mgc.run("iam", "members", "grants", "batch", ids, "--operation=remove", f'--role-names=["{role}"]'))
    assert role not in str(grants())


@pytest.mark.lifecycle
def test_invitation_resend_and_cancel(mgc):
    """members create (convite) -> invitations list -> resend -> delete -> list. Manda e-mail de verdade."""
    email = _env("MGCTESTS_INVITE_EMAIL", "e-mail que ainda nao e membro; recebe o convite")
    ok(mgc.run("iam", "members", "create", f"--email={email}"))
    pending = [i for i in ok_json(mgc.run("iam", "invitations", "list"), list) if i.get("email") == email]
    assert pending, "convite nao aparece em invitations list"
    invite_id = pending[0]["id"]
    ok(mgc.run("iam", "invitations", "resend", invite_id))
    ok(mgc.run("iam", "invitations", "delete", invite_id, "--no-confirm"))
    left = [i for i in ok_json(mgc.run("iam", "invitations", "list"), list)
            if i.get("id") == invite_id and str(i.get("status", "")).lower() == "pending"]
    assert not left, "convite cancelado continua pendente"


@pytest.mark.lifecycle
def test_member_add_and_remove(mgc):
    """members create -> list -> delete -> list, com a outra pessoa. So rode se ela puder sair e voltar."""
    email = _env("MGCTESTS_REMOVABLE_MEMBER_EMAIL", "pessoa que pode ser removida e readicionada")
    ok(mgc.run("iam", "members", "create", f"--email={email}"))
    member = _member(mgc, email)
    ok(mgc.run("iam", "members", "delete", member["uuid"], "--no-confirm"))
    assert not any(m.get("email") == email for m in items(mgc.run("iam", "members", "list", f"--email={email}")))


@pytest.mark.lifecycle
def test_access_control_update_roundtrip(mgc):
    """access-control list -> (create se nao existir) -> update enforce-mfa -> list -> volta ao original."""
    _env("MGCTESTS_ALLOW_ACCESS_CONTROL", "=1, so em organizacao de teste: vale para a org inteira")
    current = ok_json(mgc.run("iam", "access-control", "list"), dict)
    if not current.get("tenant_id"):
        ok(mgc.run("iam", "access-control", "create", "--name=mgccli-tests", "--description=mgccli-tests"))
        current = ok_json(mgc.run("iam", "access-control", "list"), dict)
    original = bool(current.get("enforce_mfa"))
    flip = f"--enforce-mfa={'false' if original else 'true'}"
    ok(mgc.run("iam", "access-control", "update", flip))
    try:
        assert bool(ok_json(mgc.run("iam", "access-control", "list"), dict)["enforce_mfa"]) is not original
    finally:
        ok(mgc.run("iam", "access-control", "update", f"--enforce-mfa={'true' if original else 'false'}"))
    assert bool(ok_json(mgc.run("iam", "access-control", "list"), dict)["enforce_mfa"]) is original
