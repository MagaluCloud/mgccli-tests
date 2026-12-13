"""Runner fora do pytest (sweep, cleanup): mesmo isolamento de config e token da suite."""

from __future__ import annotations

import argparse
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import regions, settings
from .auth import TokenStore
from .cli import Mgc, MgcBinary
from .fakeproxy import TARGET_FAKE, TARGETS, FakeStack


def add_common_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--mgc-bin", default=os.environ.get("MGC_BIN", "mgc").split()[0] if os.environ.get("MGC_BIN") else "mgc",
                    help="binario mgc (so o primeiro, se vier lista)")
    ap.add_argument("--mgc-auth", choices=["login", "api-key"], default=os.environ.get("MGCTESTS_AUTH", "login"))
    ap.add_argument("--mgc-api-key", default=os.environ.get("MGC_API_KEY"))
    ap.add_argument("--region", action="append", default=None,
                    help="regiao (repetivel, obrigatoria; sem padrao): br-se1, br-ne1...")
    ap.add_argument("--target", choices=TARGETS, default=os.environ.get("MGCTESTS_TARGET") or TARGET_FAKE,
                    help="fake (padrao, servidor fake local) | mgc-real (so com esta opcao explicita)")


@contextmanager
def runner(args: argparse.Namespace) -> Iterator[Mgc]:
    binary = MgcBinary.discover(args.mgc_bin)
    try:
        for r in args.region or [None]:
            regions.require(r, binary.path, option="--region")
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    binary = MgcBinary(binary.path, binary.version, binary.label, primary=True)
    work = Path(tempfile.mkdtemp(prefix="mgccli-tests-tool-"))
    fake: FakeStack | None = None
    tokens: TokenStore | None = None
    try:
        extra_env: dict[str, str] = {}
        if args.target == TARGET_FAKE:
            fake = FakeStack(project=os.environ.get("MGCTESTS_FAKE_PROJECT", "mgccli-tool")).start()
            extra_env = fake.env()
            root = work / "fake-user" / "mgc"
            fake.write_auth_seed(root)
            tokens = TokenStore(mode=args.mgc_auth, workspace="default", writeback=False, root=root)
            probe = work / "probe-xdg" / "mgc"
            fake.write_auth_seed(probe)
            fake.verify(binary.path, probe.parent)  # aborta se a CLI nao chegar ao fake
            args.mgc_api_key = "fake-api-key" if args.mgc_auth == "api-key" else None
        else:
            tokens = TokenStore(mode=args.mgc_auth)
        if args.mgc_auth == "api-key" and not args.mgc_api_key:
            raise SystemExit("--mgc-auth=api-key exige --mgc-api-key ou MGC_API_KEY")
        tokens.prepare()
        config_home = work / "xdg"
        ws = config_home / "mgc" / "default"
        ws.mkdir(parents=True)
        (config_home / "mgc" / "current").write_text("default", encoding="utf-8")
        region = args.region[0]
        (ws / "cli.yaml").write_text(f"region: {region}\n", encoding="utf-8")
        tokens.install(ws)
        mgc = Mgc(binary, config_home, auth_mode=args.mgc_auth,
                  api_key=args.mgc_api_key if args.mgc_auth == "api-key" else None,
                  region=region, default_timeout=settings.timeout("command"), extra_env=extra_env,
                  require_local=fake is not None)
        mgc.fake = fake  # type: ignore[attr-defined]
        yield mgc
        tokens.absorb(ws)
    finally:
        if tokens is not None:
            for note in tokens.finish():
                print(f"[token] {note}")
        if fake is not None:
            print(f"[fake] {fake.summary()}")
            fake.stop()
        shutil.rmtree(work, ignore_errors=True)
