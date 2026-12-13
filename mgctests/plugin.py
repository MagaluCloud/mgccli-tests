"""Plugin pytest do mgccli-tests.

Opcoes (todas tambem documentadas no README):
  --mgc-bin PATH        repetivel ou separado por virgula; o primeiro e o principal.
                        Padrao: $MGC_PATH ou `mgc` do PATH.
  --mgc-auth MODE       login (padrao, token do `mgc auth login` local) | api-key
  --mgc-api-key KEY     chave para o modo api-key (padrao: $MGC_API_KEY)
  --mgc-region REGION   OBRIGATORIA (sem padrao): br-se1, br-ne1... (as que a CLI aceita)
  --mgc-workspace NAME  workspace do config do usuario de onde vem o token
  --lifecycle           liga os testes que criam recursos reais
  --lifecycle-all-bins  roda lifecycle em todos os binarios (padrao: so no principal)
  --no-token-writeback  nao devolve o token renovado ao auth.yaml do usuario
  --run-id ID           padrao: AAMMDDhhmm-xxxx
  --reports-dir DIR     padrao: reports
  --iam-domain DOMAIN   dominio para os testes `manual` de federacao do IAM
  --target fake|mgc-real
                        PADRAO: fake = servidor fake local ($MGCTESTS_FAKE_CMD) via proxy; nenhuma
                        chamada sai para a MGC real e o token do usuario nao e lido. Antes do
                        primeiro teste uma sonda confirma que a CLI chega ao servidor fake, e
                        cada chamada confere o proxy local: se nao for local, aborta.
                        mgc-real = api.magalu.cloud; so com esta opcao explicita
                        (ou MGCTESTS_TARGET=mgc-real).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from . import regions, settings
from . import wait as wait_mod
from .fakeproxy import TARGET_FAKE, TARGET_REAL, TARGETS, FakeStack, NotLocalError
from .auth import TokenStore, user_config_root
from .cli import Mgc, MgcBinary
from .naming import Namer, new_run_id
from .redact import redact
from .resources import Ledger, Tracker

CATEGORY_MARKERS = {
    "smoke": "rapido e so leitura; roda em todos os binarios",
    "auth": "auth: login, token, tenant, clients, api-key e a arvore `mgc iam`",
    "iam": "produto IAM (`mgc iam`)",
    "lifecycle": "cria recursos reais (criar, ler, atualizar, ler, apagar, ler=404); precisa de --lifecycle",
    "slow": "lifecycle longo (dezenas de minutos)",
    "manual": "precisa de acao humana/externa (ex.: DNS); fora da execucao padrao, rode com -m manual",
    "requires_login": "so faz sentido com o token do `mgc auth login` (pulado em --mgc-auth=api-key)",
    "local": "nao fala com a API (config/workspace)",
}
# um marcador por produto = nome da pasta em tests/
PRODUCT_MARKERS = {
    "cli": "comandos gerais da CLI (versao, ajuda)",
    "config": "mgc config",
    "workspace": "mgc workspace",
    "auth": "mgc auth",
    "iam": "mgc iam",
    "profile": "mgc profile",
    "network": "mgc network",
    "block_storage": "mgc block-storage",
    "virtual_machine": "mgc virtual-machine",
    "dbaas": "mgc dbaas",
    "kubernetes": "mgc kubernetes",
    "load_balancer": "mgc load-balancer",
    "object_storage": "mgc object-storage",
    "container_registry": "mgc container-registry",
    "audit": "mgc audit",
    "tag": "mgc tag",
    "preview": "mgc preview (modulos alfa do tenant)",
    "completion": "mgc completion (scripts de autocompletar, so local)",
    "regression": "regressoes de bugs conhecidos (KF ID / PR)",
}


@dataclass
class MgcSession:
    binaries: list[MgcBinary]
    auth_mode: str
    api_key: str | None
    region: str
    run_id: str
    run_dir: Path
    lifecycle: bool
    lifecycle_all_bins: bool
    timeout: int
    tokens: TokenStore | None
    ledger: Ledger
    namer: Namer
    iam_domain: str | None
    other_region: str | None = None  # outra regiao da CLI (copia de snapshot etc.)
    fake: FakeStack | None = None
    fake_was_used: bool = False
    target: str = TARGET_FAKE
    extra_env: dict[str, str] = field(default_factory=dict)
    user_config_snapshot: dict[str, str | None] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def primary(self) -> MgcBinary:
        return self.binaries[0]

    def runner(self, binary: MgcBinary, config_home: Path, *, seed_auth: bool = True) -> Mgc:
        ws = config_home / "mgc" / "default"
        ws.mkdir(parents=True, exist_ok=True)
        (config_home / "mgc" / "current").write_text("default", encoding="utf-8")
        (ws / "cli.yaml").write_text(f"region: {self.region}\n", encoding="utf-8")
        if seed_auth and self.tokens is not None:
            self.tokens.install(ws)
        return Mgc(
            binary,
            config_home,
            auth_mode=self.auth_mode,
            api_key=self.api_key,
            region=self.region,
            default_timeout=self.timeout,
            extra_env=self.extra_env,
            require_local=self.target == TARGET_FAKE,
        )


SESSION_KEY = pytest.StashKey[MgcSession]()
RUNNER_KEY = pytest.StashKey[Mgc]()
RUNNERS_KEY = pytest.StashKey[list]()  # todos os runners do teste (mgc, mgc_fresh), para commands.jsonl


# ---------------------------------------------------------------------------
# opcoes
# ---------------------------------------------------------------------------
def pytest_addoption(parser: pytest.Parser) -> None:
    g = parser.getgroup("mgc", "MGC CLI")
    g.addoption("--mgc-bin", action="append", default=[], help="binario mgc (repetivel ou separado por virgula; o primeiro e o principal)")
    g.addoption("--mgc-auth", choices=("login", "api-key"), default=os.environ.get("MGCTESTS_AUTH", "login"))
    g.addoption("--mgc-api-key", default=None, help="API key para --mgc-auth=api-key (padrao: $MGC_API_KEY)")
    g.addoption("--mgc-region", default=None,
                help="regiao onde a suite roda (obrigatoria, sem padrao): br-se1, br-ne1... "
                     "(valida contra `mgc config get-schema region`)")
    g.addoption("--mgc-workspace", default=None)
    g.addoption("--mgc-timeout", type=int, default=None, help="tempo limite por comando (s)")
    g.addoption("--lifecycle", action="store_true", help="liga testes que criam recursos reais")
    g.addoption("--lifecycle-all-bins", action="store_true", help="lifecycle em todos os binarios")
    g.addoption("--no-token-writeback", action="store_true")
    g.addoption("--run-id", default=None)
    g.addoption("--reports-dir", default="reports")
    g.addoption("--iam-domain", default=None, help="dominio para testes manuais de federacao IAM")
    g.addoption("--target", choices=TARGETS, default=os.environ.get("MGCTESTS_TARGET") or TARGET_FAKE,
                help="fake (padrao: servidor fake local, aborta se o endpoint nao for local) | "
                     "mgc-real (api.magalu.cloud; so com esta opcao explicita)")


def _binaries(config: pytest.Config) -> list[MgcBinary]:
    raw: list[str] = []
    for value in config.getoption("mgc_bin") or []:
        raw += [os.path.expanduser(v.strip()) for v in value.split(",") if v.strip()]
    if not raw:
        raw = [os.environ.get("MGC_PATH") or "mgc"]
    found: list[MgcBinary] = []
    seen: set[str] = set()
    labels: dict[str, int] = {}
    for item in raw:
        try:
            b = MgcBinary.discover(item)
        except FileNotFoundError as exc:
            raise pytest.UsageError(str(exc)) from exc
        if b.path in seen:
            continue
        seen.add(b.path)
        n = labels.get(b.label, 0) + 1
        labels[b.label] = n
        label = b.label if n == 1 else f"{b.label}#{n}"
        found.append(MgcBinary(path=b.path, version=b.version, label=label, primary=not found))
    return found


def _snapshot_user_config() -> dict[str, str | None]:
    """Hash de tudo em ~/.config/mgc exceto auth.yaml (que so muda por writeback)."""
    root = user_config_root()
    out: dict[str, str | None] = {}
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != "auth.yaml" and ".preview" not in p.parts and "telemetry" not in p.name:
            out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    for name, desc in {**CATEGORY_MARKERS, **PRODUCT_MARKERS}.items():
        config.addinivalue_line("markers", f"{name}: {desc}")
    if config.getoption("help", default=False):
        return

    run_id = config.getoption("run_id") or new_run_id()
    run_dir = Path(config.getoption("reports_dir")).resolve() / run_id
    collect_only = config.getoption("collectonly", default=False)

    if not config.getoption("htmlpath", default=None) and not collect_only:
        config.option.htmlpath = str(run_dir / "report.html")
        config.option.self_contained_html = True

    binaries = _binaries(config)
    auth_mode = config.getoption("mgc_auth")
    api_key = config.getoption("mgc_api_key") or os.environ.get("MGC_API_KEY") or None
    target = config.getoption("target")
    if target not in TARGETS:
        raise pytest.UsageError(f"--target invalido: {target!r} (use {' ou '.join(TARGETS)})")
    is_fake = target == TARGET_FAKE
    if is_fake and auth_mode == "api-key":
        api_key = "fake-api-key"  # a chave real nunca vai para o fake
    if auth_mode == "api-key" and not api_key and not collect_only:
        raise pytest.UsageError("--mgc-auth=api-key precisa de --mgc-api-key ou $MGC_API_KEY")
    if auth_mode == "login":
        api_key = None  # nunca mistura os dois modos

    # regiao: escolhida por quem roda, sem padrao no codigo nem no config
    region = config.getoption("mgc_region") or ""
    if not collect_only:
        try:
            region = regions.require(region, binaries[0].path)
        except ValueError as exc:
            raise pytest.UsageError(str(exc)) from exc

    fake: FakeStack | None = None
    extra_env: dict[str, str] = {}
    if is_fake and not collect_only:
        try:
            fake = FakeStack(project=f"mgccli-{run_id}").start()
        except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
            raise pytest.UsageError(
                f"alvo fake (padrao): nao subiu o servidor fake/proxy: {exc}\n"
                "Para a MGC real, passe --target=mgc-real explicitamente.") from exc
        extra_env = fake.env()
        wait_mod.INTERVAL_SCALE = 0.05
        wait_mod.TIMEOUT_CAP = 120

    tokens: TokenStore | None = None
    if not collect_only:
        if fake is not None:
            # token de mentira numa raiz temporaria: o auth.yaml real nem e lido
            fake_root = fake.workdir / "user-config" / "mgc"
            fake.write_auth_seed(fake_root)
            tokens = TokenStore(mode=auth_mode, workspace="default", writeback=False, root=fake_root)
            probe_home = fake.workdir / "probe-xdg"
            (probe_home / "mgc" / "default").mkdir(parents=True)
            (probe_home / "mgc" / "current").write_text("default", encoding="utf-8")
            (probe_home / "mgc" / "default" / "auth.yaml").write_text(
                (fake_root / "default" / "auth.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            try:
                for b in binaries:
                    fake.verify(b.path, probe_home)
            except (NotLocalError, subprocess.TimeoutExpired) as exc:
                fake.stop()
                raise pytest.UsageError(f"ABORTADO: {exc}") from exc
        else:
            tokens = TokenStore(
                mode=auth_mode,
                workspace=config.getoption("mgc_workspace"),
                writeback=not config.getoption("no_token_writeback"),
            )
        try:
            tokens.prepare()
        except RuntimeError as exc:
            raise pytest.UsageError(str(exc)) from exc

    sess = MgcSession(
        binaries=binaries,
        auth_mode=auth_mode,
        api_key=api_key,
        region=region,
        other_region=regions.other(region, binaries[0].path) if region else None,
        run_id=run_id,
        run_dir=run_dir,
        lifecycle=bool(config.getoption("lifecycle")),
        lifecycle_all_bins=bool(config.getoption("lifecycle_all_bins")),
        timeout=config.getoption("mgc_timeout") or settings.timeout("command"),
        tokens=tokens,
        ledger=Ledger(run_dir, run_id),
        namer=Namer(run_id),
        iam_domain=config.getoption("iam_domain"),
        fake=fake,
        target=target,
        extra_env=extra_env,
        user_config_snapshot=_snapshot_user_config(),
    )
    sess.ledger.tenant_resolver = lambda: _resolve_tenant(sess)
    config.stash[SESSION_KEY] = sess

    try:
        from pytest_metadata.plugin import metadata_key

        md = config.stash[metadata_key]
        md["Binarios mgc"] = "; ".join(f"{b.label}{' (principal)' if b.primary else ''}: {b.path}" for b in binaries)
        md["Autenticacao"] = auth_mode
        md["Regiao"] = sess.region
        md["Run ID"] = run_id
        md["Lifecycle"] = "ligado" if sess.lifecycle else "desligado"
        md["Alvo"] = "servidor fake (proxy local)" if fake else "MGC real"
        for k in ("MGC_API_KEY", "MGC_OBJ_KEY_ID", "MGC_OBJ_KEY_SECRET"):
            md.pop(k, None)
        env = md.get("Environment") if isinstance(md.get("Environment"), dict) else None
        if env:
            for k in list(env):
                if k.startswith("MGC_"):
                    env.pop(k)
    except (ImportError, KeyError):
        pass


def _resolve_tenant(sess: MgcSession) -> str:
    home = Path(tempfile.mkdtemp(prefix="mgccli-tests-tenant-"))
    try:
        mgc = sess.runner(sess.primary, home)
        r = mgc.run("auth", "tenant", "current")
        if sess.tokens:
            sess.tokens.absorb(mgc.workspace_dir)
        if r.ok and isinstance(r.json, dict):
            return f"{r.json.get('legal_name', '?')} ({r.json.get('uuid', '?')})"
        return f"desconhecido ({sess.auth_mode})"
    finally:
        shutil.rmtree(home, ignore_errors=True)


def pytest_report_header(config: pytest.Config) -> list[str]:
    sess = config.stash.get(SESSION_KEY, None)
    if sess is None:
        return []
    lines = [f"mgc {b.label}{' [principal]' if b.primary else ''}: {b.path}" for b in sess.binaries]
    lines.append(
        f"auth={sess.auth_mode} regiao={sess.region} run-id={sess.run_id} "
        f"lifecycle={'on' if sess.lifecycle else 'off'}{' (todos os binarios)' if sess.lifecycle_all_bins else ''}"
    )
    lines.append(f"alvo: {'servidor fake via proxy local' if sess.fake else 'MGC real (api.magalu.cloud)'}")
    return lines


# ---------------------------------------------------------------------------
# parametrizacao por binario e marcadores
# ---------------------------------------------------------------------------
def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "mgc_binary" not in metafunc.fixturenames:
        return
    sess = metafunc.config.stash[SESSION_KEY]
    bins = sess.binaries
    if metafunc.definition.get_closest_marker("lifecycle") and not sess.lifecycle_all_bins:
        bins = [sess.primary]
    metafunc.parametrize("mgc_binary", bins, ids=[b.label for b in bins], scope="function")


def _fake_gaps() -> dict[str, str]:
    """{nome do teste: motivo} de config/fake_gaps.json."""
    path = Path(__file__).resolve().parents[1] / "config" / "fake_gaps.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {name: reason for reason, names in raw.items() if not reason.startswith("_") for name in names}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    sess = config.stash[SESSION_KEY]
    tests_root = Path(str(config.rootpath)) / "tests"
    markexpr = config.getoption("markexpr", default="") or ""
    keep: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    gaps = _fake_gaps() if config.getoption("target") == TARGET_FAKE else {}
    for item in items:
        try:
            folder = Path(str(item.path)).resolve().relative_to(tests_root).parts[0]
        except ValueError:
            folder = ""
        if folder in PRODUCT_MARKERS and not item.get_closest_marker(folder):
            item.add_marker(getattr(pytest.mark, folder))
        if item.get_closest_marker("manual") and "manual" not in markexpr:
            dropped.append(item)
            continue
        if item.get_closest_marker("lifecycle") and not sess.lifecycle:
            item.add_marker(pytest.mark.skip(reason="lifecycle desligado (cria recursos reais): rode com --lifecycle"))
        if item.get_closest_marker("requires_login") and sess.auth_mode != "login":
            item.add_marker(pytest.mark.skip(reason="precisa do token de `mgc auth login` (rodando em --mgc-auth=api-key)"))
        gap = gaps.get(getattr(item, "originalname", item.name))
        if gap:
            item.add_marker(pytest.mark.xfail(reason=f"lacuna do servidor fake: {gap}", strict=False))
        keep.append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = keep


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(scope="session")
def mgc_session(pytestconfig: pytest.Config) -> MgcSession:
    return pytestconfig.stash[SESSION_KEY]


@pytest.fixture(scope="session")
def cfg() -> dict:
    return settings.load()


@pytest.fixture(scope="session")
def other_region(mgc_session: MgcSession) -> str:
    """Uma regiao diferente da escolhida em --mgc-region (a primeira que a CLI aceita)."""
    if not mgc_session.other_region:
        pytest.skip(f"a CLI so conhece a regiao {mgc_session.region}: sem outra regiao para o teste")
    return mgc_session.other_region


@pytest.fixture(scope="session")
def names(mgc_session: MgcSession) -> Namer:
    return mgc_session.namer


@pytest.fixture
def mgc(mgc_session: MgcSession, mgc_binary: MgcBinary, tmp_path: Path, request: pytest.FixtureRequest):
    """Runner do binario com config isolado em tmp_path (nunca o ~/.config/mgc real)."""
    runner = mgc_session.runner(mgc_binary, tmp_path / "xdg")
    request.node.stash[RUNNER_KEY] = runner
    request.node.stash.setdefault(RUNNERS_KEY, []).append(runner)
    request.node.user_properties.append(("mgc_version", mgc_binary.label))
    request.node.user_properties.append(("mgc_path", mgc_binary.path))
    yield runner
    if mgc_session.tokens is not None:
        mgc_session.tokens.absorb(runner.workspace_dir)


@pytest.fixture
def mgc_fresh(mgc_session: MgcSession, mgc_binary: MgcBinary, tmp_path: Path, request: pytest.FixtureRequest):
    """Runner com config isolado SEM auth.yaml (para testar a CLI sem login)."""
    runner = mgc_session.runner(mgc_binary, tmp_path / "xdg-fresh", seed_auth=False)
    request.node.stash.setdefault(RUNNERS_KEY, []).append(runner)
    return runner


@pytest.fixture
def resources(mgc: Mgc, mgc_session: MgcSession, request: pytest.FixtureRequest):
    """Registra recursos na criacao e apaga o que sobrou, em ordem inversa, com retry."""
    tracker = Tracker(mgc, mgc_session.ledger, request.node.nodeid)
    yield tracker
    failed = tracker.teardown()
    if failed:
        lines = "\n".join(f"  {r.spec.label} {r.id}: {r.error[:200]}\n    {r.delete_cmd}" for r in failed)
        pytest.fail(f"teardown: {len(failed)} recurso(s) nao foram apagados:\n{lines}", pytrace=False)


@pytest.fixture
def api_key_value(mgc_session: MgcSession) -> str | None:
    """API key disponivel (opcao/env), mesmo no modo login, para testes que precisam dela."""
    cfg_key = mgc_session.api_key or os.environ.get("MGC_API_KEY")
    return cfg_key or None


# ---------------------------------------------------------------------------
# relatorio
# ---------------------------------------------------------------------------
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    report = outcome.get_result()
    callspec = getattr(item, "callspec", None)
    binary = callspec.params.get("mgc_binary") if callspec else None
    report.mgc_version = binary.label if isinstance(binary, MgcBinary) else "-"
    if report.when == "call" or (report.when == "setup" and not report.passed):
        _record_commands(item, report)
    runner = item.stash.get(RUNNER_KEY, None)
    if report.failed and runner is not None and runner.history:
        tail = runner.history[-6:]
        report.sections.append(("comandos mgc (ultimos, mascarados)", "\n\n".join(r.why(800) for r in tail)))


def _record_commands(item: pytest.Item, report) -> None:
    """reports/<run>/commands.jsonl: que comandos mgc cada teste rodou e com que rc.
    Base da matriz de cobertura (qual teste exercita qual comando)."""
    sess = item.config.stash.get(SESSION_KEY, None)
    if sess is None:
        return
    cmds = []
    for runner in item.stash.get(RUNNERS_KEY, []):
        for r in runner.history:
            cmds.append([redact(" ".join(r.argv[1:]))[:400], r.rc])
    outcome = "xfailed" if hasattr(report, "wasxfail") and report.skipped else report.outcome
    row = {"test": item.nodeid, "name": getattr(item, "originalname", item.name), "when": report.when,
           "outcome": outcome, "markers": sorted({m.name for m in item.iter_markers()}), "cmds": cmds,
           "reason": getattr(report, "wasxfail", "") or ""}
    sess.run_dir.mkdir(parents=True, exist_ok=True)
    with (sess.run_dir / "commands.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def pytest_html_results_table_header(cells: list[str]) -> None:
    cells.insert(2, "<th>mgc</th>")


def pytest_html_results_table_row(report, cells: list[str]) -> None:
    cells.insert(2, f"<td>{getattr(report, 'mgc_version', '-')}</td>")


def pytest_html_results_summary(prefix, summary, postfix, session) -> None:
    sess = session.config.stash.get(SESSION_KEY, None)
    if sess is None:
        return
    bins = ", ".join(f"{b.label}{' (principal)' if b.primary else ''}" for b in sess.binaries)
    alvo = "servidor fake (proxy local)" if sess.fake else "MGC real"
    prefix.append(f"<p>Alvo: {alvo} | Binarios: {bins} | auth: {sess.auth_mode} | regiao: {sess.region} | run-id: {sess.run_id}</p>")
    left = sess.ledger.leftovers()
    if sess.ledger.resources:
        prefix.append(
            f"<p>Recursos criados: {len(sess.ledger.resources)} | sobraram: {len(left)} "
            f"(detalhes em {sess.run_dir / 'leftovers.md'})</p>"
        )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    sess = session.config.stash.get(SESSION_KEY, None)
    if sess is None:
        return
    sess.ledger.write_report()
    if sess.fake is not None:
        sess.notes.append(sess.fake.summary())
        sess.notes.append(f"log do servidor fake: {sess.run_dir / 'fake-access.log'}")
        sess.fake.stop(keep_logs_in=sess.run_dir)
        sess.fake_was_used = True
    if sess.tokens is not None:
        sess.notes += sess.tokens.finish()
    after = _snapshot_user_config()
    changed = [p for p in set(after) | set(sess.user_config_snapshot) if after.get(p) != sess.user_config_snapshot.get(p)]
    if changed:
        sess.notes.append("ATENCAO: arquivos do config do usuario mudaram durante a execucao: " + ", ".join(sorted(changed)))
    if sess.run_dir.exists():
        latest = sess.run_dir.parent / "latest"
        try:
            if latest.is_symlink() or latest.exists():
                latest.unlink()
            latest.symlink_to(sess.run_dir.name)
        except OSError:
            pass


def pytest_terminal_summary(terminalreporter, exitstatus: int, config: pytest.Config) -> None:
    sess = config.stash.get(SESSION_KEY, None)
    if sess is None:
        return
    tr = terminalreporter
    if sess.ledger.resources:
        left = sess.ledger.leftovers()
        tr.section(f"recursos efemeros (run-id {sess.run_id})")
        tr.write_line(f"criados: {len(sess.ledger.resources)}  sobraram: {len(left)}  ledger: {sess.ledger.path}")
        for r in left:
            tr.write_line(f"SOBROU {r.spec.label} id={r.id} regiao={r.region or 'global'} tenant={r.tenant}", red=True)
            tr.write_line(f"  erro: {redact(r.error)[:300]}")
            tr.write_line(f"  apagar: {r.delete_cmd}")
            tr.write_line(f"  console: {r.spec.console}")
        if left:
            tr.write_line(f"relatorio: {sess.run_dir / 'leftovers.md'}  |  tentar de novo: make cleanup")
    if sess.notes:
        tr.section("mgccli-tests")
        for n in sess.notes:
            tr.write_line(n)
    html = config.getoption("htmlpath", default=None)
    if html:
        tr.write_line(f"relatorio HTML: {html}")


def pytest_unconfigure(config: pytest.Config) -> None:
    """Garante que servidor fake e proxy morrem mesmo se a sessao abortar."""
    sess = config.stash.get(SESSION_KEY, None)
    if sess is not None and sess.fake is not None and not sess.fake_was_used:
        sess.fake.stop()
