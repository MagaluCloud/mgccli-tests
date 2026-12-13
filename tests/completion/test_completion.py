"""`mgc completion <shell>`: so gera script local, nao chama API."""

import pytest

pytestmark = [pytest.mark.local]

MARKERS = {"bash": "bash completion", "zsh": "#compdef", "fish": "complete -c", "powershell": "Register-ArgumentCompleter"}


@pytest.mark.parametrize("shell", list(MARKERS))
def test_completion_script(mgc_fresh, shell):
    r = mgc_fresh.run("completion", shell, json_output=False, auth=False, no_confirm=False)
    assert r.ok, r.why()
    assert MARKERS[shell] in r.stdout, r.stdout[:300]
    short = mgc_fresh.run("completion", shell, "--no-descriptions", json_output=False, auth=False, no_confirm=False)
    assert short.ok and short.stdout.strip(), short.why()
