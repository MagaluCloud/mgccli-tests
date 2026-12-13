import pytest

from mgctests.checks import items, ok


@pytest.fixture
def os_mgc(mgc):
    """Ativa no config ISOLADO do teste a primeira API key de object storage da conta."""
    keys = items(mgc.run("object-storage", "api-key", "list"))
    if not keys:
        pytest.skip("a conta nao tem API key de object storage (crie com `mgc object-storage api-key create`)")
    ok(mgc.run("object-storage", "api-key", "set", keys[0]["uuid"]))
    return mgc
