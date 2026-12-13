"""Mascara segredos antes de qualquer texto ir para log, assert ou relatorio.

`mgc --debug` imprime headers HTTP; `auth api-key get` devolve a chave. Nada disso
pode parar no report.html, no pytest_output.txt (comentado em PR no monorepo) nem
no ledger de recursos.
"""

from __future__ import annotations

import re

_RULES: list[tuple[re.Pattern[str], str]] = [
    # JWT (access tokens)
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "<jwt>"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"), r"\1<redacted>"),
    # "chave": "valor" / chave: valor / chave=valor para campos sensiveis
    (
        re.compile(
            r"""(?ix)
            ("?(?:authorization|x-api-key|api[_-]?key|access[_-]?token|refresh[_-]?token|
                 secret[_-]?access[_-]?key|access[_-]?key[_-]?id|key[_-]?pair[_-]?secret|
                 client[_-]?secret|password|secret)"?
             \s*[:=]\s*"?)
            ([^"\s,}\]]+)
            """
        ),
        r"\1<redacted>",
    ),
    (re.compile(r"(--(?:api-key|password|client-secret|access-key|access-secret)[= ])\S+"), r"\1<redacted>"),
]


def redact(text: str | None) -> str:
    if not text:
        return ""
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    return text


def redact_argv(argv: list[str]) -> list[str]:
    out: list[str] = []
    hide_next = False
    for arg in argv:
        if hide_next:
            out.append("<redacted>")
            hide_next = False
            continue
        if arg in ("--api-key", "--password", "--client-secret"):
            out.append(arg)
            hide_next = True
            continue
        out.append(redact(arg))
    return out
