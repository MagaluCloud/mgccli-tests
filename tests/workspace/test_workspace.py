"""`mgc workspace` e local: cada teste tem seu proprio config isolado."""

import pytest

from mgctests.checks import fails, ok

pytestmark = [pytest.mark.local]


def _names(mgc):
    return {w["name"] for w in ok(mgc.run("workspace", "list", auth=False))}


def test_default_workspace_exists(mgc):
    assert "default" in _names(mgc)
    assert ok(mgc.run("workspace", "get", auth=False))["name"] == "default"


def test_workspace_lifecycle(mgc, names):
    ws = names.name("ws")
    before = _names(mgc)

    assert ok(mgc.run("workspace", "create", ws, auth=False))["name"] == ws
    assert _names(mgc) == before | {ws}

    assert ok(mgc.run("workspace", "set", ws, auth=False))["name"] == ws
    assert ok(mgc.run("workspace", "get", auth=False))["name"] == ws

    r = mgc.run("workspace", "delete", ws, "--no-confirm", auth=False)
    fails(r)
    assert "current" in r.stderr.lower(), r.why()

    ok(mgc.run("workspace", "set", "default", auth=False))
    assert ok(mgc.run("workspace", "delete", ws, "--no-confirm", auth=False))["name"] == ws
    assert _names(mgc) == before
