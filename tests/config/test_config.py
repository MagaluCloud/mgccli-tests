"""`mgc config` num config isolado por teste: nenhum teste depende de outro."""

import pytest

from mgctests.checks import fails, missing_required, ok

pytestmark = [pytest.mark.local]


@pytest.mark.smoke
def test_config_list_has_known_keys(mgc):
    data = ok(mgc.run("config", "list", auth=False))
    for key in ("chunkSize", "defaultOutput", "region", "workers"):
        assert key in data, f"{key} fora de `config list`: {sorted(data)}"


def test_get_schema_region(mgc):
    data = ok(mgc.run("config", "get-schema", "region", auth=False))
    assert mgc.region in data["enum"], data
    assert data["default"] in data["enum"], data


def test_get_schema_unknown_key_is_empty(mgc):
    r = mgc.run("config", "get-schema", "chave-inexistente", auth=False)
    assert r.ok, r.why()
    assert r.json in (None, {}), r.why()


@pytest.mark.parametrize(
    "key,value,expected",
    [
        ("workers", "7", 7),
        ("chunkSize", "16", 16),
        ("region", "<outra>", "<outra>"),
        ("defaultOutput", "table", "table"),
    ],
)
@pytest.mark.parametrize("form", ["positional", "flags"])
def test_set_then_get(mgc, mgc_session, key, value, expected, form):
    if value == "<outra>":  # regiao diferente da escolhida em --mgc-region
        if not mgc_session.other_region:
            pytest.skip("a CLI so conhece uma regiao")
        value = expected = mgc_session.other_region
    args = [key, value] if form == "positional" else [f"--key={key}", f"--value={value}"]
    ok(mgc.run("config", "set", *args, auth=False))
    assert ok(mgc.run("config", "get", key, auth=False)) == expected


@pytest.mark.parametrize(
    "key,value,message",
    [
        ("workers", "0", "at least 1"),
        ("workers", "abc", "integer"),
        ("chunkSize", "2", "at least 8"),
        ("chunkSize", "5121", "at most 5120"),
        ("region", "regiao-invalida", "allowed values"),
    ],
)
def test_set_rejects_invalid_value(mgc, key, value, message):
    before = mgc.run("config", "get", key, auth=False).json
    r = mgc.run("config", "set", key, value, auth=False)
    fails(r)
    assert message in r.stderr, r.why()
    after = mgc.run("config", "get", key, auth=False).json
    assert after == before, f"valor invalido gravado: {before!r} -> {after!r}"


@pytest.mark.parametrize(
    "args,flags",
    [
        (["set"], ["key", "value"]),
        (["set", "workers"], ["value"]),
        (["set", "--value=1"], ["key"]),
        (["get"], ["key"]),
        (["delete"], ["key"]),
    ],
    ids=["set", "set-sem-valor", "set-sem-chave", "get", "delete"],
)
def test_required_flags(mgc, args, flags):
    missing_required(mgc.run("config", *args, auth=False), *flags)


def test_delete(mgc):
    ok(mgc.run("config", "set", "workers", "9", auth=False))
    ok(mgc.run("config", "delete", "workers", auth=False))
    assert mgc.run("config", "get", "workers", auth=False).json in (None, {})


def test_get_unknown_key_is_empty(mgc):
    r = mgc.run("config", "get", "chave-inexistente", auth=False)
    assert r.ok, r.why()
    assert r.json in (None, {}), r.why()
