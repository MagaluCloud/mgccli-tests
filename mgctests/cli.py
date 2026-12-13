"""Execucao do binario mgc com config isolado por teste."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .redact import redact, redact_argv

_VERSION_RE = re.compile(r"version\s+(\S+)")
_NOT_FOUND_RE = re.compile(r"\b404\b|not[ _-]?found", re.IGNORECASE)


@dataclass(frozen=True)
class MgcBinary:
    path: str
    version: str
    label: str
    primary: bool = False

    @classmethod
    def discover(cls, raw: str) -> "MgcBinary":
        raw = os.path.expanduser(raw)
        resolved = shutil.which(raw) if os.sep not in raw else raw
        if not resolved or not Path(resolved).exists():
            raise FileNotFoundError(f"binario mgc nao encontrado: {raw}")
        resolved = str(Path(resolved).resolve())
        try:
            proc = subprocess.run(
                [resolved, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
                env=child_env(None),
                stdin=subprocess.DEVNULL,
            )
            match = _VERSION_RE.search(proc.stdout + proc.stderr)
            version = match.group(1) if match else "desconhecida"
        except (OSError, subprocess.TimeoutExpired) as exc:
            version = f"erro ({exc.__class__.__name__})"
        return cls(path=resolved, version=version, label=version)


def child_env(config_home: Path | None) -> dict[str, str]:
    """Ambiente do subprocesso: sem nenhuma MGC_* herdada (evita que uma
    MGC_API_KEY do shell troque o modo de autenticacao sem ninguem ver)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("MGC_")}
    if config_home is not None:
        env["XDG_CONFIG_HOME"] = str(config_home)
    env["NO_COLOR"] = "1"
    return env


@dataclass
class Result:
    argv: list[str]
    rc: int
    stdout: str
    stderr: str
    duration: float
    timed_out: bool = False
    primary: bool = True
    _json: Any = field(default=None, repr=False)
    _parsed: bool = field(default=False, repr=False)

    @property
    def ok(self) -> bool:
        return self.rc == 0 and not self.timed_out

    @property
    def json(self) -> Any:
        if not self._parsed:
            self._parsed = True
            try:
                self._json = json.loads(self.stdout) if self.stdout.strip() else None
            except json.JSONDecodeError:
                self._json = None
        return self._json

    @property
    def not_found(self) -> bool:
        return self.rc != 0 and bool(_NOT_FOUND_RE.search(self.stderr))

    @property
    def command(self) -> str:
        return shlex.join(redact_argv(self.argv))

    def why(self, limit: int = 1500) -> str:
        """Mensagem para assert/relatorio, sempre mascarada."""
        out = redact(self.stdout.strip())[-limit:]
        err = redact(self.stderr.strip())[-limit:]
        state = "TIMEOUT" if self.timed_out else f"rc={self.rc}"
        return f"$ {self.command}\n{state} ({self.duration:.1f}s)\nstderr: {err}\nstdout: {out}"


class Mgc:
    """Um binario + um diretorio de config isolado + modo de autenticacao."""

    def __init__(
        self,
        binary: MgcBinary,
        config_home: Path,
        *,
        auth_mode: str,
        api_key: str | None,
        region: str,
        default_timeout: int,
        extra_env: dict[str, str] | None = None,
        require_local: bool = False,
    ) -> None:
        self.binary = binary
        self.config_home = config_home
        self.auth_mode = auth_mode
        self._api_key = api_key
        self.region = region
        self.default_timeout = default_timeout
        self.extra_env = dict(extra_env or {})
        self.require_local = require_local
        self.history: list[Result] = []

    def _env(self) -> dict[str, str]:
        env = {**child_env(self.config_home), **self.extra_env}
        if self.require_local:
            from .fakeproxy import assert_local_env

            assert_local_env(env)  # alvo fake: aborta antes de qualquer chamada
        return env

    @property
    def workspace_dir(self) -> Path:
        return self.config_home / "mgc" / "default"

    def run(
        self,
        *args: str | Iterable[str],
        json_output: bool = True,
        timeout: int | None = None,
        auth: bool = True,
        region: bool | str = False,
        no_confirm: bool = True,
    ) -> Result:
        """Roda `mgc <args>`.

        json_output: acrescenta `-o json --raw`.
        auth: em modo api-key acrescenta `--api-key` (em modo login o token vem do
              auth.yaml copiado para o config isolado).
        region: True usa a regiao da sessao; str usa a regiao dada. Comandos sem
                `--region` (profile, iam, auth, config...) devem deixar False.
        no_confirm: acrescenta `--no-confirm` (sem TTY um prompt sempre falha; o
                    `block-storage volumes create` da v0.69.0 pede confirmacao).
                    Passe False so para testar o proprio prompt.
        """
        argv: list[str] = [self.binary.path]
        for a in args:
            if isinstance(a, (list, tuple)):
                argv.extend(str(x) for x in a)
            else:
                argv.append(str(a))
        if region:
            argv += ["--region", self.region if region is True else str(region)]
        if no_confirm and "--no-confirm" not in argv:
            argv.append("--no-confirm")
        if json_output:
            argv += ["-o", "json", "--raw"]
        if auth and self.auth_mode == "api-key" and self._api_key:
            argv += ["--api-key", self._api_key]
        started = time.monotonic()
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout or self.default_timeout,
                env=self._env(),
                stdin=subprocess.DEVNULL,
            )
            result = Result(argv, proc.returncode, proc.stdout, proc.stderr, time.monotonic() - started,
                            primary=self.binary.primary)
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            result = Result(argv, 124, out, err, time.monotonic() - started, timed_out=True,
                            primary=self.binary.primary)
        self.history.append(result)
        return result

    def interactive(self, *args: str, region: bool = False) -> int:
        """Roda `mgc <args>` ligado ao terminal (stdin/stdout herdados), para os
        testes `manual` de comandos interativos. Mesmo config isolado e mesmas
        travas de ambiente do `run`."""
        argv = [self.binary.path, *map(str, args)]
        if region:
            argv += ["--region", self.region]
        return subprocess.run(argv, env=self._env(), timeout=self.default_timeout).returncode
