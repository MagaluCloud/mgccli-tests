"""`make sweep`: acha recursos com o prefixo de teste em todo o tenant e, so com --yes, apaga.

    uv run python -m mgctests.sweep                 # lista (nao apaga nada)
    uv run python -m mgctests.sweep --yes           # apaga, na ordem de dependencia
    uv run python -m mgctests.sweep --region br-ne1 --region br-se1

Pega so nomes que comecam com `mgccli-test-` (ou o prefixo alfanumerico de
registries). Recursos que o teste nao conseguiu nomear (porta/subnet de uma VPC
de teste) entram como filhos da VPC.
"""

from __future__ import annotations

import argparse
import sys

from .cli import Mgc
from .naming import PREFIX, is_test_name
from .resources import KINDS, Resource, _items, delete_with_retry


def _children_of_vpc(mgc: Mgc, vpc: Resource) -> list[Resource]:
    found: list[Resource] = []
    for kind, argv, keys in (
        ("port", ["network", "vpcs", "ports", "list", f"--vpc-id={vpc.id}"], ("ports", "results")),
        ("subnet", ["network", "vpcs", "subnets", "list", vpc.id], ("subnets", "results")),
    ):
        r = mgc.run(*argv, region=vpc.region or True)
        for item in _items(r.json, *keys) if r.ok else []:
            rid = KINDS[kind].item_id(item)
            if rid:
                found.append(Resource(kind, rid, KINDS[kind].item_name(item), vpc.region, "", "sweep", mgc.binary.label, parent=vpc.id))
    return found


def _use_first_os_key(mgc: Mgc) -> bool:
    keys = _items(mgc.run("object-storage", "api-key", "list").json, "results")
    keys = [k for k in keys if isinstance(k, dict) and k.get("uuid") and not k.get("revoked_at")]
    return bool(keys) and mgc.run("object-storage", "api-key", "set", keys[0]["uuid"]).ok


def find(mgc: Mgc, regions: list[str]) -> tuple[list[Resource], list[str]]:
    found: list[Resource] = []
    problems: list[str] = []
    os_key_ok: bool | None = None
    for kind in KINDS.values():
        if not kind.list_argv:
            continue
        if kind.key == "bucket":
            # buckets so listam com uma API key de object storage ativa (no config isolado)
            if os_key_ok is None:
                os_key_ok = _use_first_os_key(mgc)
            if not os_key_ok:
                problems.append(f"{kind.label}: a conta nao tem API key de object storage; buckets nao listados")
                continue
        for region in regions if kind.regional else [None]:
            items, r = kind.list_items(mgc, region)
            if r is not None and not r.ok:
                err = " ".join(r.stderr.split())[:160] or f"rc={r.rc}"
                problems.append(f"{kind.label} ({region or 'global'}): {err}")
                continue
            for item in items:
                name = kind.item_name(item)
                rid = kind.item_id(item)
                if rid and is_test_name(name):
                    res = Resource(kind.key, rid, name, region, "", "sweep", mgc.binary.label)
                    found.append(res)
                    if kind.key == "vpc":
                        found.extend(_children_of_vpc(mgc, res))
    found.sort(key=lambda r: -r.spec.sweep_order)
    return found, problems


def main(argv: list[str] | None = None) -> int:
    from .standalone import add_common_args, runner

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_common_args(ap)
    ap.add_argument("--yes", action="store_true", help="apaga de verdade (sem isso, so lista)")
    args = ap.parse_args(argv)
    regions = args.region or []

    with runner(args) as mgc:
        target = "servidor fake" if getattr(mgc, "fake", None) else "MGC real"
        print(f"sweep de `{PREFIX}-*` em {', '.join(regions)} ({target}, {mgc.binary.label})")
        found, problems = find(mgc, regions)
        for p in problems:
            print(f"  [aviso] nao listou {p}")
        if not found:
            print("nada com o prefixo de teste.")
            return 0
        print(f"\n{len(found)} recurso(s):")
        for r in found:
            print(f"  {r.spec.label:28} {r.id:40} {r.name or '':45} {r.region or 'global':8}  {r.delete_cmd}")
        if not args.yes:
            print("\nNada apagado. Para apagar: make sweep SWEEP_ARGS=--yes")
            return 0
        failed = 0
        for r in found:
            ok, err = delete_with_retry(mgc, r)
            print(f"  {'apagado' if ok else 'FALHOU '} {r.spec.label} {r.id} {err[:200]}")
            failed += not ok
        print(f"\n{len(found) - failed} apagado(s), {failed} falha(s)")
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
