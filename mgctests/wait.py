"""Espera com tempo limite (substitui os `while status == ...` sem fim)."""

from __future__ import annotations

import time
from typing import Any, Callable

from .cli import Result

# Fator aplicado aos intervalos de polling (o modo --fake usa 0.05: o servidor fake
# avanca o lifecycle por leitura/tempo escalado, nao ha por que esperar 10s).
INTERVAL_SCALE = 1.0
# Teto dos tempos limite de espera (o modo --fake usa 120s; None = sem teto).
TIMEOUT_CAP: int | None = None

TRANSITIONAL = {
    "pending",
    "processing",
    "creating",
    "provisioning",
    "building",
    "starting",
    "updating",
    "extending",
    "retyping",
    "attaching",
    "detaching",
    "backing_up",
    "resizing",
    "restarting",
    "deleting",
    "deleting_pending",
    "in_progress",
    "inprogress",
    "scaling",
}
FAILED = {"error", "failed", "failure", "error_deleting", "deleted_error"}
GONE = {"deleted", "terminated"}


def status_of(data: Any) -> str:
    """Extrai o estado de respostas de produtos diferentes, em minusculas."""
    if not isinstance(data, dict):
        return ""
    for key in ("status", "state", "provisioning_status"):
        value = data.get(key)
        if isinstance(value, dict):
            value = value.get("state") or value.get("status") or value.get("phase")
        if isinstance(value, str) and value:
            return value.lower()
    return ""


class WaitTimeout(AssertionError):
    pass


def wait_for(
    poll: Callable[[], Result],
    *,
    until: Callable[[Result], bool],
    timeout: int,
    interval: float = 10,
    fail_if: Callable[[Result], bool] | None = None,
    what: str = "condicao",
) -> Result:
    if TIMEOUT_CAP is not None:
        timeout = min(timeout, TIMEOUT_CAP)
    deadline = time.monotonic() + timeout
    last: Result | None = None
    while True:
        last = poll()
        if until(last):
            return last
        if fail_if and fail_if(last):
            raise AssertionError(f"{what}: estado de falha\n{last.why()}")
        if time.monotonic() >= deadline:
            raise WaitTimeout(f"{what}: nao aconteceu em {timeout}s\n{last.why()}")
        time.sleep(max(0.05, interval * INTERVAL_SCALE))


def wait_ready(poll: Callable[[], Result], *, timeout: int, what: str, ready: set[str] | None = None) -> Result:
    """Espera sair de estados transitorios. Com `ready`, exige um desses estados."""

    def done(r: Result) -> bool:
        if not r.ok:
            return False
        st = status_of(r.json)
        if ready is not None:
            return st in ready
        return bool(st) and st not in TRANSITIONAL

    return wait_for(
        poll,
        until=done,
        timeout=timeout,
        fail_if=lambda r: r.ok and status_of(r.json) in FAILED,
        what=what,
    )


def wait_gone(poll: Callable[[], Result], *, timeout: int, what: str, interval: float = 10) -> Result:
    """Espera a leitura responder 'nao encontrado' (ou estado deleted)."""
    return wait_for(
        poll,
        until=lambda r: r.not_found or (r.ok and status_of(r.json) in GONE),
        timeout=timeout,
        interval=interval,
        what=what,
    )
