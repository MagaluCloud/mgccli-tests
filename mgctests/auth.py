"""Token do `mgc auth login` compartilhado entre testes com config isolado.

Por que isto existe: o refresh token do login e de USO UNICO. Cada refresh
devolve um par novo e invalida o anterior; reusar o antigo da `invalid_grant`.
Se cada teste copiasse o auth.yaml do usuario e renovasse por conta propria, o
segundo teste ja usaria um refresh token morto e o login local do usuario
tambem morreria ao fim da execucao.

Fluxo:
  1. prepare(): copia ~/.config/mgc/<workspace>/auth.yaml para uma semente
     privada (fora do repositorio, 0700).
  2. install(dir): cada teste recebe uma copia da semente no config isolado.
  3. absorb(dir): ao fim do teste, se o mgc renovou o token, a copia do teste
     vira a nova semente (o proximo teste ja recebe o par valido).
  4. writeback: quando a semente muda, as linhas access_token/refresh_token do
     auth.yaml do usuario sao atualizadas (so essas linhas; o resto do arquivo
     nao e tocado), exatamente como o proprio mgc faz ao renovar. Desligue com
     --no-token-writeback (o login local provavelmente ficara invalido).
     O writeback para sozinho se o arquivo do usuario mudar por fora durante a
     execucao (ex.: ele rodou `mgc auth login` em outro terminal) ou se o tenant
     do token final for diferente do tenant de origem.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

TOKEN_KEYS = ("access_token", "refresh_token")
_LINE_RE = {k: re.compile(rf"^{k}:.*$", re.MULTILINE) for k in TOKEN_KEYS}


def user_config_root() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "mgc"


def current_workspace(root: Path) -> str:
    current = root / "current"
    if current.is_file():
        name = current.read_text(encoding="utf-8").strip()
        if name:
            return name
    return "default"


def _read_flat_yaml(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line and not line.startswith((" ", "#")):
            key, _, value = line.partition(":")
            out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def _sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".auth-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass
class TokenStore:
    mode: str  # "login" | "api-key"
    workspace: str | None = None
    writeback: bool = True
    root: Path = field(default_factory=user_config_root)
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.workspace = self.workspace or current_workspace(self.root)
        self.source = self.root / self.workspace / "auth.yaml"
        self._seed_dir = Path(tempfile.mkdtemp(prefix="mgccli-tests-auth-"))
        os.chmod(self._seed_dir, stat.S_IRWXU)
        self.seed = self._seed_dir / "auth.yaml"
        self._source_hash: str | None = None
        self._origin_tenant: str | None = None
        self._writeback_stopped = False
        self.writebacks = 0
        self.seed_changed = False

    # ---- ciclo de vida -------------------------------------------------
    def prepare(self) -> None:
        if not self.source.is_file():
            if self.mode == "login":
                raise RuntimeError(
                    f"modo login: {self.source} nao existe. Rode `mgc auth login` "
                    "(ou use --mgc-auth=api-key)."
                )
            return
        text = self.source.read_text(encoding="utf-8")
        values = _read_flat_yaml(text)
        if self.mode == "login" and not values.get("refresh_token"):
            raise RuntimeError(
                f"modo login: {self.source} nao tem refresh_token. Rode `mgc auth login`."
            )
        _write_private(self.seed, text)
        self._source_hash = _sha(self.source)
        self._origin_tenant = jwt_claims(values.get("access_token", "")).get("tenant")

    def install(self, workspace_dir: Path) -> None:
        workspace_dir.mkdir(parents=True, exist_ok=True)
        if self.seed.is_file():
            shutil.copyfile(self.seed, workspace_dir / "auth.yaml")
            os.chmod(workspace_dir / "auth.yaml", stat.S_IRUSR | stat.S_IWUSR)

    def absorb(self, workspace_dir: Path) -> None:
        """Se o teste renovou o token, ele vira a nova semente."""
        candidate = workspace_dir / "auth.yaml"
        if self.mode != "login" or not candidate.is_file() or not self.seed.is_file():
            return
        new = _read_flat_yaml(candidate.read_text(encoding="utf-8"))
        old = _read_flat_yaml(self.seed.read_text(encoding="utf-8"))
        if not new.get("refresh_token") or new.get("refresh_token") == old.get("refresh_token"):
            return
        _write_private(self.seed, candidate.read_text(encoding="utf-8"))
        self.seed_changed = True
        self._writeback()

    # ---- writeback no config do usuario --------------------------------
    def _writeback(self) -> None:
        if not self.writeback or self._writeback_stopped:
            return
        if _sha(self.source) != self._source_hash:
            self._writeback_stopped = True
            self.notes.append(
                f"{self.source} mudou por fora durante a execucao; o token renovado NAO foi "
                "gravado de volta (o arquivo atual foi preservado)."
            )
            return
        seed_text = self.seed.read_text(encoding="utf-8")
        seed_vals = _read_flat_yaml(seed_text)
        tenant = jwt_claims(seed_vals.get("access_token", "")).get("tenant")
        if self._origin_tenant and tenant and tenant != self._origin_tenant:
            self.notes.append(
                "o token atual da execucao esta em outro tenant (um teste de `tenant set` nao "
                "restaurou?); writeback suspenso ate voltar ao tenant de origem."
            )
            return
        text = self.source.read_text(encoding="utf-8")
        for key in TOKEN_KEYS:
            line = next((l for l in seed_text.splitlines() if l.startswith(f"{key}:")), None)
            if line is None:
                continue
            if _LINE_RE[key].search(text):
                text = _LINE_RE[key].sub(lambda _m, l=line: l, text, count=1)
            else:
                text = text.rstrip("\n") + "\n" + line + "\n"
        _write_private(self.source, text)
        self._source_hash = _sha(self.source)
        self.writebacks += 1

    def finish(self) -> list[str]:
        notes = list(self.notes)
        if self.mode == "login":
            if self.writebacks:
                notes.append(
                    f"token renovado {self.writebacks}x; linhas access_token/refresh_token de "
                    f"{self.source} atualizadas (resto do arquivo intacto)."
                )
            elif not self.writeback and self.seed_changed:
                notes.append(
                    "--no-token-writeback: se o token foi renovado, o login local em "
                    f"{self.source} provavelmente ficou invalido (refresh token e de uso unico)."
                )
        shutil.rmtree(self._seed_dir, ignore_errors=True)
        return notes
