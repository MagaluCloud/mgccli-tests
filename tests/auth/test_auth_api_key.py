"""API keys (mgc auth api-key): os 7 testes antigos de api-key (create x3, list x3, get)
viraram 3 ciclos completos e independentes. Antes as chaves nunca eram revogadas."""

from datetime import datetime, timedelta, timezone

import pytest

from mgctests.checks import has_keys, items, ok

pytestmark = [pytest.mark.auth, pytest.mark.requires_login, pytest.mark.lifecycle]

VARIANTS = {
    "com-validade-e-descricao": {"description": True, "expiration": True},
    "sem-validade": {"description": True, "expiration": False},
    "sem-validade-e-sem-descricao": {"description": False, "expiration": False},
}


def _listed(mgc, key_id, *extra):
    return next((k for k in items(mgc.run("auth", "api-key", "list", *extra)) if k.get("id") == key_id), None)


@pytest.mark.parametrize("variant", list(VARIANTS))
def test_api_key_lifecycle(mgc, resources, names, variant):
    opts = VARIANTS[variant]
    name = names.name("apikey")
    args = ["auth", "api-key", "create", f"--name={name}", '--scopes=["dbaas.read"]']
    if opts["description"]:
        args.append("--description=mgccli-tests: chave efemera")
    if opts["expiration"]:
        # data em UTC e com folga: a API le a data como meia-noite UTC, e "amanha" pelo
        # relogio local ja pode ser hoje (ou passado) em UTC; chave vencida some do `list`
        args.append(f"--expiration={(datetime.now(timezone.utc).date() + timedelta(days=2)).isoformat()}")

    # criar (registra antes de qualquer assert)
    created = mgc.run(*args)
    key = resources.add_from("auth_api_key", created, name=name, id_key="uuid")

    # ler
    got = ok(mgc.run("auth", "api-key", "get", key.id))
    has_keys(got, "id", "name", "scopes", "start_validity")
    assert got["id"] == key.id and got["name"] == name
    if opts["expiration"]:
        assert got.get("end_validity"), "end_validity ausente com --expiration"
    else:
        assert not got.get("end_validity"), "end_validity presente sem --expiration"
    if opts["description"]:
        assert got.get("description"), "description ausente"

    # (sem update na CLI) ler pela listagem
    listed = _listed(mgc, key.id)
    assert listed is not None, "chave criada fora de `auth api-key list`"
    has_keys(listed, "id", "name", "start_validity")

    # apagar (revogar) e ler de novo
    ok(mgc.run("auth", "api-key", "revoke", key.id, "--no-confirm"))
    resources.mark_deleted(key)
    assert _listed(mgc, key.id) is None, "chave revogada ainda aparece em `api-key list`"
