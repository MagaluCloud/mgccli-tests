"""Registro, teardown e relatorio de recursos efemeros.

Regra: todo ID e registrado no ledger IMEDIATAMENTE depois do create (antes de
qualquer assert), em reports/<run-id>/resources.jsonl, linha a linha. Se o
processo morrer no meio, `make cleanup` ainda sabe o que apagar.
"""

from __future__ import annotations

import json
import shlex
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .cli import Mgc, Result
from . import wait as _wait
from .wait import GONE, WaitTimeout, status_of, wait_for


# ---------------------------------------------------------------------------
# Catalogo de tipos
# ---------------------------------------------------------------------------
def _items(data: Any, *keys: str) -> list[dict]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for k in keys:
            v = data.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
    return []


def _first(d: dict, *keys: str) -> str | None:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v:
            return v
    return None


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    delete: Callable[["Resource"], list[str]]
    console: str
    regional: bool = True
    get: Callable[["Resource"], list[str]] | None = None
    list_argv: list[str] | None = None
    list_keys: tuple[str, ...] = ("results",)
    id_keys: tuple[str, ...] = ("id", "uuid")
    name_keys: tuple[str, ...] = ("name",)
    sweep_order: int = 50  # maior = apagado antes no sweep
    gone_timeout: int = 600
    note: str = ""

    def list_items(self, mgc: Mgc, region: str | None) -> tuple[list[dict], Result | None]:
        if not self.list_argv:
            return [], None
        r = mgc.run(*self.list_argv, region=(region or True) if self.regional else False)
        return (_items(r.json, *self.list_keys) if r.ok else []), r

    def item_id(self, item: dict) -> str | None:
        return _first(item, *self.id_keys)

    def item_name(self, item: dict) -> str | None:
        return _first(item, *self.name_keys)


def _a(*parts: str) -> Callable[["Resource"], list[str]]:
    """Template simples: '{id}' e '{parent}' sao trocados pelos valores do recurso."""

    def build(res: "Resource") -> list[str]:
        return [p.format(id=res.id, parent=res.parent or "", name=res.name or "") for p in parts]

    return build


KINDS: dict[str, Kind] = {
    k.key: k
    for k in [
        Kind(
            "k8s_cluster", "Cluster Kubernetes",
            get=_a("kubernetes", "cluster", "get", "{id}"),
            delete=_a("kubernetes", "cluster", "delete", "{id}"),
            list_argv=["kubernetes", "cluster", "list"],
            console="console.magalu.cloud > Kubernetes > Clusters",
            sweep_order=100, gone_timeout=2400,
        ),
        Kind(
            "nlb", "Load Balancer de rede",
            get=_a("load-balancer", "network-loadbalancers", "get", "{id}"),
            delete=_a("load-balancer", "network-loadbalancers", "delete", "{id}"),
            list_argv=["load-balancer", "network-loadbalancers", "list", "--control.limit=100"],
            console="console.magalu.cloud > Rede > Load Balancers",
            sweep_order=95, gone_timeout=1200,
        ),
        Kind(
            "dbaas_instance", "Instancia DBaaS",
            get=_a("dbaas", "instances", "get", "{id}"),
            delete=_a("dbaas", "instances", "delete", "{id}"),
            list_argv=["dbaas", "instances", "list", "--control.limit=25"],
            console="console.magalu.cloud > Banco de Dados > Instancias",
            sweep_order=95, gone_timeout=1800,
        ),
        Kind(
            "dbaas_cluster_snapshot", "Snapshot de cluster DBaaS",
            get=_a("dbaas", "snapshots", "clusters-snapshots", "get", "{parent}", "{id}"),
            delete=_a("dbaas", "snapshots", "clusters-snapshots", "delete", "{parent}", "{id}"),
            console="console.magalu.cloud > Banco de Dados > Clusters > (cluster) > Snapshots",
            sweep_order=98,
        ),
        Kind(
            "dbaas_cluster", "Cluster DBaaS",
            get=_a("dbaas", "clusters", "get", "{id}"),
            delete=_a("dbaas", "clusters", "delete", "{id}"),
            list_argv=["dbaas", "clusters", "list", "--control.limit=25"],  # a CLI aceita 1-25
            list_keys=("results",),
            console="console.magalu.cloud > Banco de Dados > Clusters",
            sweep_order=92, gone_timeout=1800,
        ),
        Kind(
            "dbaas_parameter_group", "Parameter group DBaaS",
            regional=True,
            get=_a("dbaas", "parameter-groups", "get", "{id}"),
            delete=_a("dbaas", "parameter-groups", "delete", "{id}"),
            list_argv=["dbaas", "parameter-groups", "list", "--type=USER", "--control.limit=25"],  # 1-25
            list_keys=("results",),
            console="console.magalu.cloud > Banco de Dados > Parameter groups",
            sweep_order=60,
        ),
        Kind(
            "dbaas_replica", "Replica DBaaS",
            get=_a("dbaas", "replicas", "get", "{id}"),
            delete=_a("dbaas", "replicas", "delete", "{id}"),
            list_argv=["dbaas", "replicas", "list", "--control.limit=25"],
            console="console.magalu.cloud > Banco de Dados > Instancias > (instancia) > Replicas",
            sweep_order=97, gone_timeout=1800,
        ),
        Kind(
            "dbaas_instance_snapshot", "Snapshot de instancia DBaaS",
            get=_a("dbaas", "snapshots", "instances-snapshots", "get", "--instance-id={parent}", "--snapshot-id={id}"),
            delete=_a("dbaas", "snapshots", "instances-snapshots", "delete", "--instance-id={parent}", "--snapshot-id={id}"),
            console="console.magalu.cloud > Banco de Dados > Instancias > (instancia) > Snapshots",
            sweep_order=96, gone_timeout=1200,
        ),
        Kind(
            "bs_scheduler", "Agendamento de snapshot (Block Storage)",
            get=_a("block-storage", "schedulers", "get", "{id}"),
            delete=_a("block-storage", "schedulers", "delete", "{id}"),
            list_argv=["block-storage", "schedulers", "list", "--control.limit=100"],
            list_keys=("schedulers",),
            console="console.magalu.cloud > Block Storage > Agendamentos",
            sweep_order=75,
        ),
        Kind(
            "vm_custom_image", "Imagem custom de VM",
            get=_a("virtual-machine", "images", "custom", "get", "{id}"),
            delete=_a("virtual-machine", "images", "custom", "delete", "{id}"),
            console="console.magalu.cloud > Virtual Machine > Imagens",
            sweep_order=88,
        ),
        Kind(
            "vm", "Instancia de VM",
            get=_a("virtual-machine", "instances", "get", "{id}"),
            delete=_a("virtual-machine", "instances", "delete", "{id}"),
            list_argv=["virtual-machine", "instances", "list", "--control.limit=200"],
            list_keys=("instances",),
            console="console.magalu.cloud > Virtual Machines > Instancias",
            sweep_order=90, gone_timeout=900,
        ),
        Kind(
            "vm_snapshot", "Snapshot de VM",
            get=_a("virtual-machine", "snapshots", "get", "{id}"),
            delete=_a("virtual-machine", "snapshots", "delete", "{id}"),
            list_argv=["virtual-machine", "snapshots", "list", "--control.limit=200"],
            list_keys=("snapshots",),
            console="console.magalu.cloud > Virtual Machines > Snapshots",
            sweep_order=85,
        ),
        Kind(
            "bs_snapshot", "Snapshot de Block Storage",
            get=_a("block-storage", "snapshots", "get", "{id}"),
            delete=_a("block-storage", "snapshots", "delete", "{id}"),
            list_argv=["block-storage", "snapshots", "list", "--control.limit=100"],
            list_keys=("snapshots",),
            console="console.magalu.cloud > Block Storage > Snapshots",
            sweep_order=80,
        ),
        Kind(
            "volume", "Volume de Block Storage",
            get=_a("block-storage", "volumes", "get", "{id}"),
            delete=_a("block-storage", "volumes", "delete", "{id}"),
            list_argv=["block-storage", "volumes", "list", "--control.limit=100"],
            list_keys=("volumes",),
            console="console.magalu.cloud > Block Storage > Volumes",
            sweep_order=70,
        ),
        Kind(
            "registry", "Container Registry",
            get=_a("container-registry", "registries", "get", "{id}"),
            delete=_a("container-registry", "registries", "delete", "{id}"),
            list_argv=["container-registry", "registries", "list", "--control.limit=100"],
            console="console.magalu.cloud > Container Registry",
            sweep_order=60,
        ),
        Kind(
            "cr_repository", "Repositorio de Container Registry",
            get=_a("container-registry", "repositories", "get", "{parent}", "{id}"),
            delete=_a("container-registry", "repositories", "delete", "{parent}", "{id}"),
            console="console.magalu.cloud > Container Registry > (registry) > Repositorios",
            sweep_order=61,
        ),
        Kind(
            "bucket", "Bucket de Object Storage",
            delete=_a("object-storage", "buckets", "delete", "{id}", "--recursive"),
            list_argv=["object-storage", "buckets", "list"],
            list_keys=("Buckets", "buckets", "results"),
            id_keys=("name", "Name"),
            name_keys=("name", "Name"),
            console="console.magalu.cloud > Object Storage > Buckets",
            sweep_order=60,
        ),
        Kind(
            "os_api_key", "API key de Object Storage",
            regional=False,
            get=_a("object-storage", "api-key", "get", "{id}"),
            delete=_a("object-storage", "api-key", "revoke", "{id}"),
            console="console.magalu.cloud > Object Storage > API Keys",
            sweep_order=59, note="revogada, nao apagada (a CLI so revoga)",
        ),
        Kind(
            "auth_api_key", "API key (auth)",
            regional=False,
            delete=_a("auth", "api-key", "revoke", "{id}"),
            list_argv=["auth", "api-key", "list"],
            console="console.magalu.cloud > Conta (avatar) > API Keys",
            sweep_order=60, note="revogada, nao apagada (a CLI so revoga)",
        ),
        Kind(
            "iam_sa_api_key", "API key de Service Account",
            regional=False,
            delete=_a("iam", "service-accounts", "api-keys", "delete", "{parent}", "{id}"),
            console="console.magalu.cloud > IAM > Service Accounts > API Keys",
            sweep_order=66,
        ),
        Kind(
            "iam_service_account", "Service Account (IAM)",
            regional=False,
            delete=_a("iam", "service-accounts", "delete", "{id}"),
            list_argv=["iam", "service-accounts", "list"],
            console="console.magalu.cloud > IAM > Service Accounts",
            sweep_order=64,
        ),
        Kind(
            "iam_group", "Grupo (IAM)",
            regional=False,
            delete=_a("iam", "groups", "delete", "{id}"),
            list_argv=["iam", "groups", "list"],
            list_keys=("items", "results"),
            console="console.magalu.cloud > IAM > Grupos",
            sweep_order=62,
        ),
        Kind(
            "iam_role", "Role (IAM)",
            regional=False,
            delete=_a("iam", "roles", "delete", "{id}"),
            list_argv=["iam", "roles", "list"],
            id_keys=("name",),
            console="console.magalu.cloud > IAM > Roles",
            sweep_order=62,
        ),
        Kind(
            "iam_domain", "Dominio federado (IAM)",
            regional=False,
            delete=_a("iam", "domains", "delete", "{id}"),
            console="console.magalu.cloud > IAM > Dominios",
            sweep_order=0, note="a CLI v0.69.0 nao tem `iam domains delete`: remova pelo console",
        ),
        Kind(
            "nat_gateway", "NAT Gateway",
            get=_a("network", "nat-gateways", "get", "{id}"),
            delete=_a("network", "nat-gateways", "delete", "{id}"),
            console="console.magalu.cloud > Rede > NAT Gateways",
            sweep_order=52, gone_timeout=900,
        ),
        Kind(
            "vpc_route", "Rota da VPC",
            get=_a("network", "vpcs", "route-table", "routes", "get", "{parent}", "{id}"),
            delete=_a("network", "vpcs", "route-table", "routes", "delete", "{parent}", "{id}"),
            console="console.magalu.cloud > Rede > VPCs > (vpc) > Rotas",
            sweep_order=51,
        ),
        Kind(
            "vpc_peering", "Peering de VPC",
            get=_a("network", "vpcs", "peerings", "get", "{id}"),
            delete=_a("network", "vpcs", "peerings", "delete", "{id}"),
            list_argv=["network", "vpcs", "peerings", "list"],
            list_keys=("result", "results", "peerings"),
            console="console.magalu.cloud > Rede > VPCs > Peerings",
            sweep_order=50,
        ),
        Kind(
            "sg_rule", "Regra de Security Group",
            get=_a("network", "rules", "get", "{id}"),
            delete=_a("network", "rules", "delete", "{id}"),
            console="console.magalu.cloud > Rede > Security Groups > (grupo) > Regras",
            sweep_order=42,
        ),
        Kind(
            "public_ip", "IP publico",
            get=_a("network", "public-ips", "get", "{id}"),
            delete=_a("network", "public-ips", "delete", "{id}"),
            list_argv=["network", "public-ips", "list"],
            list_keys=("public_ips",),
            name_keys=("description",),
            console="console.magalu.cloud > Rede > IPs publicos",
            sweep_order=48,
        ),
        Kind(
            "port", "Porta de rede",
            get=_a("network", "ports", "get", "{id}"),
            delete=_a("network", "ports", "delete", "{id}"),
            console="console.magalu.cloud > Rede > VPCs > (VPC) > Portas",
            sweep_order=45,
        ),
        Kind(
            "tag", "Tag",
            regional=False,
            get=_a("tag", "get", "{id}"),
            delete=_a("tag", "delete", "{id}"),
            list_argv=["tag", "list", "--control.limit=100"],
            list_keys=("results",),
            id_keys=("name",),
            console="console.magalu.cloud > Tags",
            sweep_order=45,
        ),
        Kind(
            "security_group", "Security Group",
            get=_a("network", "security-groups", "get", "{id}"),
            delete=_a("network", "security-groups", "delete", "{id}"),
            list_argv=["network", "security-groups", "list"],
            list_keys=("security_groups",),
            console="console.magalu.cloud > Rede > Security Groups",
            sweep_order=40,
        ),
        Kind(
            "subnet", "Subnet",
            get=_a("network", "subnets", "get", "{id}"),
            delete=_a("network", "subnets", "delete", "{id}"),
            console="console.magalu.cloud > Rede > VPCs > (VPC) > Subnets",
            sweep_order=35,
        ),
        Kind(
            "subnetpool", "Subnet pool",
            get=_a("network", "subnetpools", "get", "{id}"),
            delete=_a("network", "subnetpools", "delete", "{id}"),
            list_argv=["network", "subnetpools", "list", "--control.limit=100"],
            console="console.magalu.cloud > Rede > Subnet pools",
            sweep_order=25,
        ),
        Kind(
            "vpc", "VPC",
            get=_a("network", "vpcs", "get", "{id}"),
            delete=_a("network", "vpcs", "delete", "{id}"),
            list_argv=["network", "vpcs", "list"],
            list_keys=("vpcs",),
            console="console.magalu.cloud > Rede > VPCs",
            sweep_order=20, gone_timeout=900,
        ),
        Kind(
            "ssh_key", "Chave SSH",
            regional=False,
            get=_a("profile", "ssh-keys", "get", "{id}"),
            delete=_a("profile", "ssh-keys", "delete", "{id}"),
            list_argv=["profile", "ssh-keys", "list", "--control.limit=100"],
            console="console.magalu.cloud > Conta (avatar) > Chaves SSH",
            sweep_order=10,
        ),
    ]
}


# ---------------------------------------------------------------------------
# Recurso e operacoes
# ---------------------------------------------------------------------------
@dataclass
class Resource:
    kind: str
    id: str
    name: str | None
    region: str | None
    tenant: str
    test: str
    binary: str
    parent: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    state: str = "created"  # created | deleted | leftover
    error: str = ""

    @property
    def spec(self) -> Kind:
        return KINDS[self.kind]

    def delete_argv(self) -> list[str]:
        argv = self.spec.delete(self)
        if self.spec.regional and self.region:
            argv += ["--region", self.region]
        return argv + ["--no-confirm"]

    @property
    def delete_cmd(self) -> str:
        return shlex.join(["mgc", *self.delete_argv()])

    def as_report(self) -> dict:
        d = asdict(self)
        d["tipo"] = self.spec.label
        d["comando_delete"] = self.delete_cmd
        d["console"] = self.spec.console
        if self.spec.note:
            d["nota"] = self.spec.note
        return d


def exists(mgc: Mgc, res: Resource) -> bool | None:
    """True/False quando da para saber; None quando a leitura falhou por outro motivo."""
    spec = res.spec
    region: bool | str = (res.region or True) if spec.regional else False
    if spec.get:
        r = mgc.run(*spec.get(res), region=region)
        if r.not_found:
            return False
        if r.ok:
            return status_of(r.json) not in GONE
        return None
    if res.kind == "iam_sa_api_key":
        r = mgc.run("iam", "service-accounts", "api-keys", "list", res.parent or "")
        if not r.ok:
            return False if r.not_found else None
        return any(spec.item_id(i) == res.id for i in _items(r.json, "results", "items"))
    if spec.list_argv:
        items, r = spec.list_items(mgc, res.region)
        if r is None or not r.ok:
            return None
        return any(spec.item_id(i) == res.id for i in items)
    return None


def delete_with_retry(mgc: Mgc, res: Resource, *, attempts: int = 4, backoff: tuple[int, ...] = (5, 20, 45, 90)) -> tuple[bool, str]:
    last_err = ""
    for attempt in range(attempts):
        state = exists(mgc, res)
        if state is False:
            return True, ""
        r = mgc.run(*res.delete_argv(), region=False)
        if r.ok or r.not_found:
            try:
                wait_for(
                    lambda: _probe(mgc, res),
                    until=lambda p: p.rc == 0 and p.stdout == "gone",
                    timeout=res.spec.gone_timeout,
                    interval=10,
                    what=f"{res.kind} {res.id} sumir",
                )
                return True, ""
            except WaitTimeout as exc:
                last_err = str(exc).splitlines()[0]
        else:
            last_err = r.why(400)
        if attempt < attempts - 1:
            time.sleep(backoff[min(attempt, len(backoff) - 1)] * _wait.INTERVAL_SCALE)
    return False, last_err


def _probe(mgc: Mgc, res: Resource) -> Result:
    state = exists(mgc, res)
    return Result([], 0, "gone" if state is False else "present", "", 0.0)


# ---------------------------------------------------------------------------
# Ledger da execucao
# ---------------------------------------------------------------------------
class Ledger:
    def __init__(self, run_dir: Path, run_id: str) -> None:
        self.run_dir = run_dir
        self.run_id = run_id
        self.path = run_dir / "resources.jsonl"
        self.resources: list[Resource] = []
        self.tenant_resolver: Callable[[], str] = lambda: "desconhecido"
        self._tenant: str | None = None

    @property
    def tenant(self) -> str:
        if self._tenant is None:
            try:
                self._tenant = self.tenant_resolver()
            except Exception as exc:  # noqa: BLE001 - so para relatorio
                self._tenant = f"desconhecido ({exc.__class__.__name__})"
        return self._tenant

    def _append(self, res: Resource) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(res), ensure_ascii=False) + "\n")

    def register(self, res: Resource) -> Resource:
        self.resources.append(res)
        self._append(res)
        return res

    def update(self, res: Resource) -> None:
        self._append(res)

    def leftovers(self) -> list[Resource]:
        return [r for r in self.resources if r.state != "deleted"]

    def write_report(self) -> Path | None:
        left = self.leftovers()
        if not self.resources:
            return None
        self.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run_dir / "leftovers.json").write_text(
            json.dumps([r.as_report() for r in left], ensure_ascii=False, indent=2), encoding="utf-8"
        )
        lines = [
            f"# Recursos que sobraram - execucao {self.run_id}",
            "",
            f"Criados: {len(self.resources)} | apagados: {len(self.resources) - len(left)} | sobraram: {len(left)}",
            "",
        ]
        if left:
            lines += [
                "| Tipo | ID | Nome | Regiao | Tenant | Teste | Erro | Comando de delete | Onde no console |",
                "|---|---|---|---|---|---|---|---|---|",
            ]
            for r in left:
                err = (r.error or "").replace("\n", " ").replace("|", "/")[:300]
                note = f" ({r.spec.note})" if r.spec.note else ""
                lines.append(
                    f"| {r.spec.label} | `{r.id}` | {r.name or ''} | {r.region or 'global'} | {r.tenant} | "
                    f"{r.test} | {err}{note} | `{r.delete_cmd}` | {r.spec.console} |"
                )
            lines += ["", "Para tentar de novo: `make cleanup` (usa este ledger)."]
        else:
            lines.append("Nada sobrou.")
        out = self.run_dir / "leftovers.md"
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return out


def load_ledger(path: Path) -> list[Resource]:
    """Le o JSONL e devolve o ultimo estado de cada (kind, id)."""
    latest: dict[tuple[str, str], Resource] = {}
    order: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        data = json.loads(line)
        key = (data["kind"], data["id"])
        if key not in latest:
            order.append(key)
        latest[key] = Resource(**data)
    return [latest[k] for k in order]


# ---------------------------------------------------------------------------
# Rastreador por teste
# ---------------------------------------------------------------------------
class Tracker:
    """Fixture `resources`: registra na criacao; apaga o que sobrou em ordem inversa."""

    def __init__(self, mgc: Mgc, ledger: Ledger, test_id: str) -> None:
        self.mgc = mgc
        self.ledger = ledger
        self.test_id = test_id
        self.created: list[Resource] = []

    def add(self, kind: str, rid: str, *, name: str | None = None, parent: str | None = None, region: str | None = None) -> Resource:
        if kind not in KINDS:
            raise KeyError(f"tipo de recurso desconhecido: {kind}")
        if not rid:
            raise ValueError(f"create de {kind} nao devolveu ID")
        res = Resource(
            kind=kind,
            id=rid,
            name=name,
            region=(region or self.mgc.region) if KINDS[kind].regional else None,
            tenant=self.ledger.tenant,
            test=self.test_id,
            binary=self.mgc.binary.label,
            parent=parent,
        )
        self.created.append(self.ledger.register(res))
        return res

    def add_from(self, kind: str, result: Result, *, name: str | None = None, parent: str | None = None, id_key: str = "id") -> Resource:
        """Registra a partir da saida do create; falha com contexto se nao houver ID."""
        data = result.json if isinstance(result.json, dict) else {}
        rid = data.get(id_key) or data.get("uuid") or data.get("id")
        assert result.ok and rid, f"create de {kind} falhou ou nao devolveu ID\n{result.why()}"
        return self.add(kind, str(rid), name=name, parent=parent)

    def mark_deleted(self, res: Resource) -> None:
        res.state = "deleted"
        res.error = ""
        self.ledger.update(res)

    def teardown(self) -> list[Resource]:
        failed: list[Resource] = []
        for res in reversed(self.created):
            if res.state == "deleted":
                continue
            ok, err = delete_with_retry(self.mgc, res)
            res.state = "deleted" if ok else "leftover"
            res.error = err
            self.ledger.update(res)
            if not ok:
                failed.append(res)
        return failed
