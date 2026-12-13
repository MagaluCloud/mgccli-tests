"""Roda a CLI contra um servidor fake local em vez da MGC real.

    mgc --(HTTPS_PROXY)--> proxy local --(HTTP)--> servidor fake local

O servidor fake NAO faz parte deste repositorio. Configure-o por ambiente:

    MGCTESTS_FAKE_CMD    comando que sobe o servidor; placeholders:
                         {addr} (127.0.0.1:<porta>), {port}, {state} (diretorio
                         temporario de estado) e {log} (arquivo de log)
    MGCTESTS_FAKE_STATE  opcional: diretorio copiado para {state} antes de subir

- O proxy atende CONNECT so para api.magalu.cloud e termina o TLS com um
  certificado assinado por uma CA temporaria (openssl). O path chega inteiro
  (/br-se1/compute/v1/instances), sem reescrita de rota.
- Qualquer outro host e recusado com 403 e contado.
- A CLI recebe SSL_CERT_FILE apontando SO para a CA temporaria: mesmo que algo
  escapasse do proxy, o TLS com um host real falharia. Nenhuma chamada sai.

Uso avulso (ex.: rodar outra suite contra o fake):
    uv run python -m mgctests.fakeproxy -- uv run pytest tests/
"""

from __future__ import annotations

import argparse
import base64
import http.client
import http.server
import json
import os
import shlex
import shutil
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

ALLOWED_HOSTS = {"api.magalu.cloud"}
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "proxy-connection",
}
ENV_CMD = "MGCTESTS_FAKE_CMD"
ENV_STATE = "MGCTESTS_FAKE_STATE"

TARGET_FAKE = "fake"
TARGET_REAL = "mgc-real"
TARGETS = (TARGET_FAKE, TARGET_REAL)


class NotLocalError(RuntimeError):
    """O alvo e o servidor fake, mas a chamada nao iria para o proxy local."""


def assert_local_env(env: dict[str, str]) -> None:
    """Aborta se o ambiente de um processo mgc nao estiver preso ao proxy local.

    Exige HTTPS_PROXY em 127.0.0.1, NO_PROXY vazio (nada escapa do proxy) e
    SSL_CERT_FILE apontando so para a CA temporaria (um host real nao validaria).
    """
    proxy = env.get("HTTPS_PROXY") or env.get("https_proxy") or ""
    problems = []
    if not proxy.startswith("http://127.0.0.1:"):
        problems.append(f"HTTPS_PROXY={proxy!r} nao e o proxy local")
    if (env.get("NO_PROXY") or env.get("no_proxy") or "").strip():
        problems.append("NO_PROXY nao esta vazio")
    ca = env.get("SSL_CERT_FILE", "")
    if not ca or "mgccli-tests-fake-" not in ca:
        problems.append(f"SSL_CERT_FILE={ca!r} nao e a CA temporaria do fake")
    if any(k.startswith("MGC_") for k in env):
        problems.append("variavel MGC_* no ambiente (poderia trocar o endpoint)")
    if problems:
        raise NotLocalError("alvo fake, mas o endpoint nao e o local: " + "; ".join(problems))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _openssl(*args: str, cwd: Path) -> None:
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


def make_certs(workdir: Path, hosts: set[str]) -> tuple[Path, Path, Path]:
    """CA temporaria + certificado folha para os hosts permitidos (validade 2 dias)."""
    _openssl(
        "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
        "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=mgccli-tests CA local (temporaria)",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        cwd=workdir,
    )
    _openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key", "-out", "leaf.csr",
             "-subj", f"/CN={sorted(hosts)[0]}", cwd=workdir)
    san = ",".join(f"DNS:{h}" for h in sorted(hosts))
    (workdir / "leaf.ext").write_text(f"subjectAltName={san}\nextendedKeyUsage=serverAuth\n", encoding="utf-8")
    _openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
             "-out", "leaf.pem", "-days", "2", "-extfile", "leaf.ext", cwd=workdir)
    return workdir / "ca.pem", workdir / "leaf.pem", workdir / "leaf.key"


def fake_jwt(days: int = 3650) -> str:
    """JWT de mentira (nao assinado) para o auth.yaml do modo fake; o exp longo
    evita qualquer tentativa de refresh."""

    def b64(d: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")

    now = int(time.time())
    payload = {
        "iss": "https://idp.example.invalid/", "iat": now, "exp": now + days * 86400,
        "tenant": "FAKE.00000000-0000-4000-8000-000000000003", "email": "fake@example.invalid",
        "sub": "00000000-0000-4000-8000-000000000004", "scope": "openid",
    }
    return f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(payload)}.{b64({'sig': 'fake'})}"


class _Stats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.forwarded = Counter()
        self.blocked = Counter()

    def add(self, counter: Counter, key: str) -> None:
        with self.lock:
            counter[key] += 1


class FakeStack:
    def __init__(self, project: str = "mgccli-tests", workdir: Path | None = None) -> None:
        self.cmd_template = os.environ.get(ENV_CMD, "").strip()
        self.state_seed = os.environ.get(ENV_STATE, "").strip()
        self.project = project
        self.workdir = workdir or Path(tempfile.mkdtemp(prefix="mgccli-tests-fake-"))
        self.stats = _Stats()
        self._server_proc: subprocess.Popen | None = None
        self._proxy: socketserver.ThreadingTCPServer | None = None
        self.fake_port = 0
        self.proxy_port = 0
        self.ca_pem: Path | None = None

    # ---- servidor fake ----------------------------------------------------
    def _start_server(self) -> None:
        if not self.cmd_template:
            raise RuntimeError(
                f"{ENV_CMD} nao definida: configure o comando do servidor fake local "
                "(veja o README) ou rode contra a MGC real com --target=mgc-real")
        state = self.workdir / "state"
        if self.state_seed:
            shutil.copytree(Path(self.state_seed).expanduser(), state)
        else:
            state.mkdir()
        self.fake_port = _free_port()
        self.fake_log = self.workdir / "fake-access.log"
        argv = [part.format(addr=f"127.0.0.1:{self.fake_port}", port=self.fake_port, state=state, log=self.fake_log)
                for part in shlex.split(self.cmd_template)]
        self._server_out = (self.workdir / "fake.stderr").open("w")
        self._server_proc = subprocess.Popen(argv, cwd=self.workdir, stdout=self._server_out, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self._server_proc.poll() is not None:
                raise RuntimeError(f"servidor fake saiu: veja {self.workdir / 'fake.stderr'}")
            try:
                with socket.create_connection(("127.0.0.1", self.fake_port), timeout=1):
                    return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError("servidor fake nao respondeu em 30s")

    # ---- proxy ------------------------------------------------------------
    def _start_proxy(self) -> None:
        self.ca_pem, leaf, key = make_certs(self.workdir, ALLOWED_HOSTS)
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(leaf, key)
        stack = self

        class Inner(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):  # silencioso: o servidor fake tem o proprio log
                pass

            def _forward(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else None
                headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP and k.lower() != "host"}
                headers["Host"] = f"127.0.0.1:{stack.fake_port}"
                conn = http.client.HTTPConnection("127.0.0.1", stack.fake_port, timeout=120)
                try:
                    conn.request(self.command, self.path, body=body, headers=headers)
                    resp = conn.getresponse()
                    data = resp.read()
                finally:
                    conn.close()
                stack.stats.add(stack.stats.forwarded, f"{self.command} {resp.status}")
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    if k.lower() not in HOP_BY_HOP and k.lower() != "content-length":
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _forward

        class Outer(socketserver.StreamRequestHandler):
            def handle(self):
                line = self.rfile.readline(65537).decode("latin-1").strip()
                while True:  # descarta headers do CONNECT
                    h = self.rfile.readline(65537)
                    if h in (b"\r\n", b"\n", b""):
                        break
                parts = line.split()
                if len(parts) < 2:
                    return
                method, target = parts[0].upper(), parts[1]
                host = target.split(":")[0] if method == "CONNECT" else (target.split("/")[2] if "://" in target else target)
                if method != "CONNECT" or host not in ALLOWED_HOSTS:
                    stack.stats.add(stack.stats.blocked, host)
                    self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    return
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self.wfile.flush()
                try:
                    tls_sock = tls.wrap_socket(self.connection, server_side=True)
                except (ssl.SSLError, OSError):
                    stack.stats.add(stack.stats.blocked, f"{host} (TLS recusado)")
                    return
                try:
                    Inner(tls_sock, self.client_address, self.server)
                except (ConnectionError, ssl.SSLError, OSError):
                    pass

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.proxy_port = _free_port()
        self._proxy = Server(("127.0.0.1", self.proxy_port), Outer)
        threading.Thread(target=self._proxy.serve_forever, daemon=True).start()

    # ---- API --------------------------------------------------------------
    def start(self) -> "FakeStack":
        self._start_server()
        self._start_proxy()
        return self

    def env(self) -> dict[str, str]:
        url = f"http://127.0.0.1:{self.proxy_port}"
        return {
            "HTTPS_PROXY": url, "https_proxy": url, "HTTP_PROXY": url, "http_proxy": url,
            "NO_PROXY": "", "no_proxy": "",
            "SSL_CERT_FILE": str(self.ca_pem), "SSL_CERT_DIR": str(self.workdir / "no-system-certs"),
        }

    def write_auth_seed(self, root: Path) -> Path:
        """auth.yaml de mentira (token fake, sem refresh real possivel)."""
        ws = root / "default"
        ws.mkdir(parents=True, exist_ok=True)
        (root / "current").write_text("default", encoding="utf-8")
        path = ws / "auth.yaml"
        path.write_text(
            f"access_token: {fake_jwt()}\nrefresh_token: fake-refresh-token\ncurrent_environment: prod\n",
            encoding="utf-8",
        )
        os.chmod(path, 0o600)
        return path

    def verify(self, mgc_path: str, config_home: Path) -> None:
        """Sonda: uma leitura pela CLI tem de chegar ao servidor fake. Senao, aborta."""
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("MGC_")}, **self.env(),
               "XDG_CONFIG_HOME": str(config_home)}
        assert_local_env(env)
        before = sum(self.stats.forwarded.values())
        proc = subprocess.run([mgc_path, "profile", "ssh-keys", "list", "-o", "json", "--raw"],
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        if sum(self.stats.forwarded.values()) <= before:
            raise NotLocalError(
                "a sonda `mgc profile ssh-keys list` nao passou pelo proxy local "
                f"(rc={proc.returncode}): {proc.stderr.strip()[:300]}")

    def summary(self) -> str:
        fwd = sum(self.stats.forwarded.values())
        blocked = ", ".join(f"{h} x{n}" for h, n in self.stats.blocked.most_common()) or "nenhum"
        return (f"servidor fake em 127.0.0.1:{self.fake_port}, proxy 127.0.0.1:{self.proxy_port}: "
                f"{fwd} requests encaminhadas; hosts bloqueados: {blocked}")

    def stop(self, keep_logs_in: Path | None = None) -> None:
        if self._proxy:
            self._proxy.shutdown()
            self._proxy.server_close()
        if self._server_proc and self._server_proc.poll() is None:
            self._server_proc.terminate()
            try:
                self._server_proc.wait(10)
            except subprocess.TimeoutExpired:
                self._server_proc.kill()
        if keep_logs_in is not None:
            keep_logs_in.mkdir(parents=True, exist_ok=True)
            for name in ("fake-access.log", "fake.stderr"):
                if (self.workdir / name).exists():
                    shutil.copy(self.workdir / name, keep_logs_in / name)
        shutil.rmtree(self.workdir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=f"Sobe o servidor fake (${ENV_CMD}) + proxy e roda um comando apontado para eles.")
    ap.add_argument("--project", default=f"mgccli-{int(time.time())}")
    ap.add_argument("--logs", default=None, help="copia o log do servidor fake para este diretorio")
    ap.add_argument("--config-home", default=None,
                    help="XDG_CONFIG_HOME do comando (padrao: temporario com auth.yaml fake; nunca o do usuario)")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        ap.error("informe o comando depois de --")
    stack = FakeStack(project=args.project).start()
    try:
        config_home = Path(args.config_home) if args.config_home else stack.workdir / "xdg"
        stack.write_auth_seed(config_home / "mgc")
        env = {**os.environ, **stack.env(), "XDG_CONFIG_HOME": str(config_home), "MGCTESTS_TARGET": "fake"}
        print(f"[fakeproxy] {stack.summary()}", file=sys.stderr)
        rc = subprocess.call(cmd, env=env)
        print(f"[fakeproxy] {stack.summary()}", file=sys.stderr)
        return rc
    finally:
        stack.stop(Path(args.logs) if args.logs else None)


if __name__ == "__main__":
    sys.exit(main())
