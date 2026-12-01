"""Score all runs and write results/tables/{by_mode,by_group,scored}.{csv,md}.

Also measures the energy of one DC-OPF solve (results/tables/opf_energy.json)
so the LLM's energy can be compared with the solver's.
Usage: python scripts/evaluate_runs.py [--truth PATH] [--runs DIR] [--out DIR] [--model NAME] [--no-energy]

--model scores one model only and writes its own folder, every file starting
with the model name: --case 118 --model gpt-6-luna -> results/case118/gpt-6-luna/
gpt-6-luna_by_mode.md, _by_group, _scored.csv, _cost. Without it, all runs are
scored together (the comparison of all models).

--out writes the tables somewhere else (default results/tables), e.g. to
compare the rule baseline with the pilot without touching the pilot's tables.
"""
import argparse
import json
from pathlib import Path

import _common  # noqa: F401
from _common import CASE, RESULTS, TRUTH, add_case_arg

from src.energy import measure_opf_energy
from src.evaluate import load_runs, model_dir, read_jsonl, score_all, select_model, to_markdown, write_tables
from src.network import load_case
from src.pricing import model_slug, short_name

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    add_case_arg(ap)
    ap.add_argument("--truth", default=str(TRUTH))
    ap.add_argument("--runs", default=str(RESULTS / "runs"))
    ap.add_argument("--out", default=None, help="output folder (default results/tables, or the model's folder)")
    ap.add_argument("--model", default=None, help="score one model only, e.g. gpt-6-luna")
    ap.add_argument("--no-energy", action="store_true")
    a = ap.parse_args()
    net = load_case(str(CASE))
    records = load_runs(a.runs)
    prefix = ""
    if a.model:
        records = select_model(records, a.model)
        if not records:
            raise SystemExit(f"no runs of {a.model} in {a.runs}")
        prefix = model_slug(short_name(a.model)) + "_"
    df = score_all(records, read_jsonl(a.truth), net)
    if df.empty:
        raise SystemExit("no runs found in " + a.runs)
    out = Path(a.out) if a.out else (model_dir(RESULTS, a.model) if a.model else RESULTS / "tables")
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / f"{prefix}scored.csv", index=False)
    t = write_tables(df, out, prefix)
    print(to_markdown(t["by_mode"]))
    if not a.no_energy:
        e = measure_opf_energy(net)
        (out / f"{prefix}opf_energy.json").write_text(json.dumps(e, indent=2), encoding="utf-8")
        print("DC-OPF solve:", e)
    print(f"tables saved in {out}")
