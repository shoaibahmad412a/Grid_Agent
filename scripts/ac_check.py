"""AC feasibility of every dispatch in the run files (Step 9).

For every record with a dispatch on a doable request, the dispatch is run
through an AC power flow (src/acpf.py) on the true network, which is the
network after the ground-truth edits, the same one the DC grading uses.
The DC-OPF optimum of every doable request is checked too ("reference"): it
shows how often even the best DC dispatch fails in AC, which is the ceiling
for any agent that plans with a DC model.

Because a DC optimum loads its binding lines to exactly 100 % in MW, it is
usually a few percent over the MVA limit in AC (reactive flow and losses).
So besides strict AC feasibility, each dispatch is compared with the
reference of the same request: "as good as the reference" means the AC
power flow converges, the worst branch
loading is at most 1 percentage point above the reference's, no more buses
are outside their voltage limits than in the reference, and the slack unit
stays within its limits whenever it does so in the reference (losses can push
the slack over its Pmax even for the optimum).

Writes ac_scored.csv (one row per checked dispatch) and ac_by_mode.csv/.md
to --out (default <results>/tables). --model checks one model only and writes
<results>/<model>/<model>_ac_scored.csv and <model>_ac_by_mode.csv/.md.
Percentages are of all records on doable requests, so a refusal or a failed
run counts as not AC-feasible, as in the DC success rate.

Usage: python scripts/ac_check.py [--case 30|118] [--runs DIR] [--out DIR] [--model NAME]
"""
import argparse
import os
from pathlib import Path

import _common  # noqa: F401
from _common import CASE, RESULTS, TRUTH, add_case_arg

import pandas as pd

from src.acpf import ac_check
from src.dcopf import solve_dcopf
from src.edits import apply_edits
from src.evaluate import gt_editset, load_runs, model_dir, read_jsonl, select_model, to_markdown
from src.pricing import model_slug, short_name

HAS_DISPATCH = ("solved", "dispatched", "VERIFY_FAILED")


REF_LOADING_PP = 1.0   # percentage points of slack allowed against the reference


def as_good_as(row: dict, ref: dict | None) -> bool:
    """AC result of a dispatch is no worse than the reference (DC-OPF optimum) of its request."""
    if not row.get("ac_converged") or not ref or not ref.get("ac_converged"):
        return False
    return (row["ac_max_loading_pct"] <= ref["ac_max_loading_pct"] + REF_LOADING_PP
            and len(row.get("ac_v_violations") or []) <= len(ref.get("ac_v_violations") or [])
            and (bool(row.get("ac_slack_ok")) or not ref.get("ac_slack_ok")))


def check_runs(records, truth, net, case_path, progress=True, refs=None) -> pd.DataFrame:
    """One row per record on a doable request: series, mode, repeat, id, dispatched, AC fields."""
    by_id = {t["id"]: t for t in truth}
    nets, cache, rows = {}, {}, []
    todo = [r for r in records if r["id"] in by_id and not by_id[r["id"]].get("refuse")]
    for i, rec in enumerate(todo, start=1):
        item = by_id[rec["id"]]
        if item["id"] not in nets:
            nets[item["id"]] = apply_edits(net, gt_editset(item))
        pg = rec.get("pg")
        dispatched = bool(pg) and not rec.get("refuse") and rec.get("outcome") in HAS_DISPATCH
        row = {"series": rec.get("series") or rec.get("backend"), "model": rec.get("model"), "mode": rec["mode"],
               "repeat": rec.get("repeat"), "id": rec["id"], "group": item.get("group", rec.get("group")),
               "dispatched": dispatched}
        if dispatched:
            key = (rec["id"], tuple(round(float(pg[g]), 4) for g in sorted(pg)))
            if key not in cache:
                cache[key] = ac_check(case_path, nets[rec["id"]], pg)
            row.update(cache[key])
        row["ac_as_good_as_reference"] = dispatched and as_good_as(row, (refs or {}).get(rec["id"]))
        rows.append(row)
        if progress and i % 200 == 0:
            print(f"  {i}/{len(todo)} records ({len(cache)} distinct dispatches)", flush=True)
    return pd.DataFrame(rows)


def reference(truth, net, case_path) -> pd.DataFrame:
    """AC check of the DC-OPF optimum of every doable request."""
    rows = []
    for item in truth:
        if item.get("refuse"):
            continue
        edited = apply_edits(net, gt_editset(item))
        sol = solve_dcopf(edited)
        row = {"series": "reference (DC-OPF optimum)", "model": "-", "mode": 0, "repeat": 1, "id": item["id"],
               "group": item.get("group"), "dispatched": sol["status"] == "optimal"}
        if row["dispatched"]:
            row.update(ac_check(case_path, edited, sol["pg"]))
        row["ac_as_good_as_reference"] = row["dispatched"] and bool(row.get("ac_converged"))
        rows.append(row)
    return pd.DataFrame(rows)


def summarize(df: pd.DataFrame) -> pd.DataFrame:
    """Per series and mode: % of doable records that converge / are AC-feasible / near-feasible."""
    out = []
    for (series, mode), g in df.groupby(["series", "mode"], sort=True):
        n = len(g)
        d = g[g["dispatched"]]
        pct = lambda col: 100.0 * sum(v is True for v in d[col]) / n if n else float("nan")  # noqa: E731
        out.append({"series": series, "mode": int(mode), "records": n, "dispatched": len(d),
                    "ac_converged_pct": pct("ac_converged") if len(d) else 0.0,
                    "ac_feasible_pct": pct("ac_feasible") if len(d) else 0.0,
                    "ac_near_feasible_pct": pct("ac_near_feasible") if len(d) else 0.0,
                    "ac_as_good_as_reference_pct": pct("ac_as_good_as_reference") if len(d) else 0.0,
                    "median_max_loading_pct": float(d["ac_max_loading_pct"].median()) if len(d) else float("nan"),
                    "median_losses_mw": float(d["ac_losses_mw"].median()) if len(d) else float("nan")})
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser()
    add_case_arg(ap)
    ap.add_argument("--truth", default=str(TRUTH))
    ap.add_argument("--runs", default=str(RESULTS / "runs"))
    ap.add_argument("--out", default=None, help="output folder (default results/tables, or the model's folder)")
    ap.add_argument("--model", default=None, help="check one model only, e.g. gpt-6-luna")
    a = ap.parse_args()
    from src.network import load_case
    net = load_case(str(CASE))
    truth = read_jsonl(a.truth)
    records = load_runs(a.runs)
    if not records:
        raise SystemExit(f"no run files in {a.runs}")
    prefix = ""
    if a.model:
        records = select_model(records, a.model)
        if not records:
            raise SystemExit(f"no runs of {a.model} in {a.runs}")
        prefix = model_slug(short_name(a.model)) + "_"
    print(f"AC check of {len(records)} records on {CASE.stem} ...")
    ref = reference(truth, net, CASE)
    refs = {r["id"]: r for r in ref.to_dict("records")}
    df = pd.concat([ref, check_runs(records, truth, net, CASE, refs=refs)], ignore_index=True)
    out = Path(a.out) if a.out else (model_dir(RESULTS, a.model) if a.model else RESULTS / "tables")
    os.makedirs(out, exist_ok=True)
    keep = [c for c in df.columns if c not in ("ac_v_violations", "ac_q_violations", "ac_overloads")]
    flat = df[keep].copy()
    for c in ("ac_overloads", "ac_v_violations", "ac_q_violations"):
        if c in df:
            flat[c] = df[c].apply(lambda v: " ".join(map(str, v)) if isinstance(v, list) else "")
    flat.to_csv(out / f"{prefix}ac_scored.csv", index=False, encoding="utf-8")
    s = summarize(df).round(2)
    s.to_csv(out / f"{prefix}ac_by_mode.csv", index=False, encoding="utf-8")
    (out / f"{prefix}ac_by_mode.md").write_text(to_markdown(s), encoding="utf-8")
    print(to_markdown(s))
    print(f"saved {out / (prefix + 'ac_by_mode.md')} and {prefix}ac_scored.csv")


if __name__ == "__main__":
    main()
