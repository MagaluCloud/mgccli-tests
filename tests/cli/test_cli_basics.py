import re

import pytest

from mgctests.checks import fails

pytestmark = [pytest.mark.smoke]


def test_version(mgc):
    r = mgc.run("--version", json_output=False, auth=False)
    assert r.ok, r.why()
    assert re.search(r"mgc version v?\d+\.\d+\.\d+", r.stdout), r.why()
    # o binario parametrizado e o que diz ser
    assert mgc.binary.version in r.stdout, r.why()


def test_help_lists_products(mgc):
    r = mgc.run("--help", json_output=False, auth=False)
    assert r.ok, r.why()
    for product in ("auth", "iam", "config", "network", "virtual-machine", "block-storage", "dbaas", "kubernetes"):
        assert re.search(rf"^\s+{re.escape(product)}\s", r.stdout, re.MULTILINE), f"{product} fora da ajuda\n{r.why()}"


def test_unknown_command_fails(mgc):
    fails(mgc.run("comando-que-nao-existe", auth=False))
