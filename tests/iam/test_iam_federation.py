"""Dominios e federacao no IAM: dependem de dominio proprio com registro TXT no
DNS e de um provedor de identidade externo (OIDC ou SAML) -> marcador manual.

Fora da execucao padrao. Para rodar:
    uv run --frozen pytest -m manual --lifecycle --target=mgc-real --iam-domain=meu.dominio.com.br
Federacao OIDC: MGCTESTS_OIDC_{AUTHORIZATION_ENDPOINT,TOKEN_ENDPOINT,USERINFO_ENDPOINT,
JWKS_URI,CLIENT_ID,CLIENT_SECRET}. Federacao SAML: MGCTESTS_SAML_{ENTITY_ID,SSO_URL,
IDP_CERTIFICATE} (o certificado em PEM, numa linha so ou com \n).
Atencao: a CLI v0.69.0 nao tem `iam domains delete`; o dominio criado aparece
no relatorio de sobras para remocao pelo console.
"""

import os

import pytest

from mgctests.checks import items, ok

pytestmark = [pytest.mark.auth, pytest.mark.manual, pytest.mark.lifecycle]


def test_domain_federation(mgc, resources, mgc_session):
    domain = mgc_session.iam_domain
    if not domain:
        pytest.skip("passe --iam-domain=<dominio que voce controla no DNS>")
    created = mgc.run("iam", "domains", "create", f"--domain={domain}")
    res = resources.add_from("iam_domain", created, name=domain)

    check = mgc.run("iam", "domains", "check-dns", res.id)
    assert check.ok, f"crie o TXT pedido no DNS e rode de novo\n{check.why()}"
    ok(mgc.run("iam", "domains", "federations", "list", res.id))

    listed = mgc.run("iam", "domains", "list")
    assert res.id in listed.stdout, "dominio criado fora de `iam domains list`"

    fed = lambda *a: mgc.run("iam", "domains", "federations", *a)  # noqa: E731
    oidc = {k: os.environ.get(f"MGCTESTS_OIDC_{k.upper()}") for k in
            ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri", "client_id", "client_secret")}
    if all(oidc.values()):
        ok(fed("oidc", res.id, "--name=mgccli-tests-oidc", '--scopes=["openid","email"]',
               *(f"--{k.replace('_', '-')}={v}" for k, v in oidc.items())))
    saml = {k: os.environ.get(f"MGCTESTS_SAML_{k.upper()}") for k in ("entity_id", "sso_url", "idp_certificate")}
    if all(saml.values()):
        ok(fed("saml", res.id, "--name=mgccli-tests-saml", *(f"--{k.replace('_', '-')}={v}" for k, v in saml.items())))
    feds = items(fed("list", res.id))
    if not feds:
        pytest.skip("sem MGCTESTS_OIDC_* nem MGCTESTS_SAML_*: dominio e check-dns testados, federacao nao")
    first = feds[0]
    kind = "oidc" if first.get("oidc") or all(oidc.values()) else "saml"
    ok(fed("update", res.id, first["id"], f"--{kind}.name=mgccli-tests-{kind}-ren"))
    assert f"mgccli-tests-{kind}-ren" in fed("list", res.id).stdout

