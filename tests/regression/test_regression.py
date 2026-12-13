"""Regressoes de bugs conhecidos. Cabecalho de cada bloco:

# KF ID: <id>
# PR ID: <link>
"""

import re

import pytest

from mgctests.checks import fails

ZERO_UUID = "00000000-0000-0000-0000-000000000000"

# KF ID: BUG-DCC3
# PR ID: https://github.com/MagaluCloud/magalu/pull/1445


@pytest.mark.parametrize("args", [["-a", "whatever"], ["-awhatever"]], ids=["separado", "colado"])
def test_invalid_shorthand_does_not_hang(mgc, args):
    r = mgc.run("virtual-machine", "instances", "create", *args, timeout=15, auth=False)
    fails(r)
    assert "unknown shorthand flag" in r.stderr, r.why()


def test_invalid_bool_flag_does_not_hang(mgc):
    r = mgc.run("--debug=teste", timeout=15, auth=False, json_output=False)
    fails(r)
    assert 'invalid argument "teste"' in r.stderr, r.why()


# KF ID: BUG-33F5
# PR ID: https://github.com/MagaluCloud/magalu/pull/1452
# Antes: este teste apagava ~/.config/magalu do usuario. Agora usa um config
# isolado sem auth.yaml (mgc_fresh) e a API key passada por flag.


def test_api_key_without_refresh_token(mgc_fresh, api_key_value):
    if not api_key_value:
        pytest.skip("precisa de API key (--mgc-api-key ou $MGC_API_KEY)")
    r = mgc_fresh.run("virtual-machine", "instances", "list", "--api-key", api_key_value, region=True, auth=False)
    assert "RefreshToken is not set" not in r.stderr, r.why()
    assert r.ok, r.why()


# --debug e --region


def test_debug_flag_logs_requests(mgc):
    r = mgc.run("virtual-machine", "instances", "list", "--debug", region=True)
    assert r.ok, r.why()
    assert re.search(r"https://api\.magalu\.cloud/", r.stderr), r.why()


@pytest.mark.parametrize("which", ["escolhida", "outra"])
def test_region_flag_changes_endpoint(mgc, mgc_session, which):
    region = mgc.region if which == "escolhida" else mgc_session.other_region
    if not region:
        pytest.skip("a CLI so conhece uma regiao")
    r = mgc.run("virtual-machine", "instances", "list", "--debug", region=region)
    assert r.ok, r.why()
    assert f"api.magalu.cloud/{region}/" in r.stderr, r.why()


# --no-confirm


def test_delete_without_no_confirm_does_not_call_api(mgc):
    """Sem TTY e sem --no-confirm, a CLI nao pode apagar nada: falha antes da API."""
    r = mgc.run("virtual-machine", "instances", "delete", ZERO_UUID, timeout=30, region=True, no_confirm=False)
    fails(r)
    assert "Request ID" not in r.stderr, r.why()


def test_delete_with_no_confirm_calls_api(mgc):
    r = mgc.run("virtual-machine", "instances", "delete", ZERO_UUID, "--no-confirm", region=True)
    fails(r)
    assert re.search(r"Status: (404|422)\b", r.stderr), r.why()
