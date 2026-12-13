"""`mgc workspace select` e interativo: MANUAL. Rode com `-s` num terminal.
Cria duas workspaces no config isolado; escolha a que comeca com `mgccli-test-`."""

from __future__ import annotations

import sys

import pytest

from mgctests.checks import ok

pytestmark = [pytest.mark.manual]


def test_workspace_select(mgc, names):
    if not sys.stdin.isatty():
        pytest.skip("interativo: rode com -s num terminal")
    target = names.name("ws")
    ok(mgc.run("workspace", "create", target, json_output=False))
    print(f"\nescolha a workspace {target}")
    assert mgc.interactive("workspace", "select") == 0
    assert target in mgc.run("workspace", "get", json_output=False).stdout
