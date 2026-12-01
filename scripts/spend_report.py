"""How much the API runs have cost so far, from the logged calls.

Reads every raw call log (results/raw/ and results/case*/raw/), prices each
call with src/pricing.py, and prints tokens and dollars per grid and model,
plus the total against a budget. Mock and rules-baseline calls are left out; local (ollama) calls
cost $0.
Compare with your OpenAI usage dashboard: the logs only see calls made by
this code.

Usage: python scripts/spend_report.py [--budget 4] [--since 2026-12-01]
"""
import argparse
import json
from collections import defaultdict

import _common  # noqa: F401
from _common import ROOT

from src.pricing import backend_of, cost_usd, short_name


def collect(results_root=ROOT / "results", since: str | None = None) -> dict:
    """{(grid, backend, model): {"calls", "tokens_in", "tokens_out", "tokens_cached", "cost", "unpriced"}}"""
    rows = defaultdict(lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0,
                                "cost": 0.0, "unpriced": 0})
    dirs = [("case30", results_root / "raw")] + [(p.parent.name, p) for p in sorted(results_root.glob("case*/raw"))]
    for grid, d in dirs:
        for path in sorted(d.glob("*_m*_r*.jsonl")):
            backend = backend_of(path.stem.rsplit("_m", 1)[0])
            if backend in ("mock", "rules"):
                continue
            with open(path, encoding="utf-8") as f:
                for line in f:
                    e = json.loads(line)
                    if since and str(e.get("time") or "") < since:
                        continue
                    r = rows[(grid, backend, short_name(e.get("model")))]
                    r["calls"] += 1
                    r["tokens_in"] += e.get("tokens_in") or 0
                    r["tokens_out"] += e.get("tokens_out") or 0
                    r["tokens_cached"] += e.get("tokens_cached") or 0
                    c = cost_usd(e.get("model"), e.get("tokens_in"), e.get("tokens_out"),
                                 e.get("tokens_cached"), backend=backend)
                    if c is None:
                        r["unpriced"] += 1
                    else:
                        r["cost"] += c
    return dict(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=float, default=None, help="$ budget to compare with")
    ap.add_argument("--since", default=None, help="only calls on or after this date, e.g. 2026-12-01")
    a = ap.parse_args()
    rows = collect(since=a.since)
    if not rows:
        print("no logged API or local calls yet")
        return
    print(f"{'grid':<9}{'backend':<8}{'model':<18}{'calls':>7}{'tokens in':>12}{'cached':>10}{'tokens out':>12}{'$':>9}")
    total = 0.0
    for (grid, backend, model), r in sorted(rows.items()):
        total += r["cost"]
        note = f"  ({r['unpriced']} calls without a price)" if r["unpriced"] else ""
        print(f"{grid:<9}{backend:<8}{model:<18}{r['calls']:>7,}{r['tokens_in']:>12,}{r['tokens_cached']:>10,}"
              f"{r['tokens_out']:>12,}{r['cost']:>9.4f}{note}")
    print(f"\ntotal spent: ${total:.4f}" + (f" of ${a.budget:.2f} (${a.budget - total:.4f} left)" if a.budget else ""))


if __name__ == "__main__":
    main()
