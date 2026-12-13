"""Federacao de dominio no IAM: depende de registro TXT no DNS -> marcador manual.

Fora da execucao padrao. Para rodar:
    uv run pytest -m manual --lifecycle --iam-domain=meu.dominio.com.br
Atencao: a CLI v0.69.0 nao tem `iam domains delete`; o dominio criado aparece
no relatorio de sobras para remocao pelo console.
"""

import pytest

from mgctests.checks import ok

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
