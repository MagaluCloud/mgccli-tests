"""`make cleanup`: apaga o que sobrou de uma execucao, pelo ledger (reports/<run-id>/resources.jsonl).

    uv run python -m mgctests.cleanup                       # reports/latest
    uv run python -m mgctests.cleanup --run reports/2612130345-ab12

So toca em IDs que a propria suite registrou. Para buscar pelo prefixo no
tenant inteiro, use `make sweep`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .resources import Ledger, delete_with_retry, load_ledger


def main(argv: list[str] | None = None) -> int:
    from .standalone import add_common_args, runner

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_common_args(ap)
    ap.add_argument("--run", default="reports/latest", help="diretorio da execucao (padrao: reports/latest)")
    args = ap.parse_args(argv)
    run_dir = Path(args.run)
    path = run_dir / "resources.jsonl"
    if not path.is_file():
        print(f"sem ledger em {path}: nada a limpar")
        return 0
    pending = [r for r in load_ledger(path) if r.state != "deleted"]
    if not pending:
        print(f"{run_dir}: nada sobrou")
        return 0
    ledger = Ledger(run_dir, run_dir.resolve().name)
    ledger.resources = load_ledger(path)
    by_key = {(r.kind, r.id): r for r in ledger.resources}
    pending.sort(key=lambda r: -r.spec.sweep_order)
    print(f"{len(pending)} recurso(s) pendente(s) em {path}")
    with runner(args) as mgc:
        for r in pending:
            ok, err = delete_with_retry(mgc, r)
            entry = by_key[(r.kind, r.id)]
            entry.state, entry.error = ("deleted", "") if ok else ("leftover", err)
            ledger.update(entry)
            print(f"  {'apagado' if ok else 'FALHOU '} {r.spec.label} {r.id} {err[:200]}")
    report = ledger.write_report()
    left = ledger.leftovers()
    print(f"relatorio: {report}")
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
