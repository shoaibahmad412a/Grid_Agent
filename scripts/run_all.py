"""Run requests through the agent modes and save one record per request.

Usage examples:
  python scripts/run_all.py --mode 2 --backend mock --all
  python scripts/run_all.py --mode all --backend ollama --ids R01,R02
  python scripts/run_all.py --modes all --backend api --all --repeats 3
  python scripts/run_all.py --modes all --backend api --ids R17 --repeats 3 --redo
  python scripts/run_all.py --case 118 --modes all --backend api --all --repeats 3
  python scripts/run_all.py --case 118 --modes all --backend api --models gpt-5-nano,gpt-6-luna \
      --all --repeats 3 --max-spend 1.00
  python scripts/run_all.py --case 118 --modes all --backend ollama --models gpt-oss:20b --all
  python scripts/run_all.py --modes 2,3,4 --backend rules --all      # rule-based baseline (no LLM)
  python scripts/run_all.py --case 118 --set edge --modes all --backend api --models gpt-6-luna --all --repeats 3

--case 118 reads data/case118/ and writes results/case118/. --set edge runs the
edge cases H01-H30 (data/case118/edge_*.jsonl) and writes results/case118/edge/. --prompt picks the
system-prompt version (v1 for the 30-bus pilot by default, v2 otherwise).

Output: results/runs/<series>_m<k>_r<n>.jsonl (records) and
results/raw/<series>_m<k>_r<n>.jsonl (every LLM call). <series> is the model
name for API runs with --models (e.g. "gpt-6-luna_m2_r1.jsonl"), so every
file starts with its model and models never share a file. Without --models it
is the backend alone ("api", the pilot's naming); other backends are "mock",
"rules" and "ollama-<model>". The study's models are in src/pricing.py
(STUDY_MODELS); run them one at a time, then evaluate_runs.py --model <name>. Resume-safe: ids already in the
output file are skipped. Before any real backend runs, a mock sanity pass (in
memory) must score 100% in Modes 2-4, or the run stops.

--backend rules is the rule-based baseline (src/baseline.py): a keyword and
regex parser in place of the LLM, free and deterministic. It writes edits, so
it has no Mode 1; Mode 1 is skipped for it.

Money: every record's cost is computed from its token counts and
src/pricing.py and printed as the run goes. --max-spend stops the run before
the next request once this invocation has spent that many dollars. A client
error from the API (HTTP 4xx: unknown model, bad key, no credit) stops the run
at once and that request is not recorded. scripts/spend_report.py totals the
spend over all logged calls.
"""
import argparse
import json
import os
import time

import _common  # noqa: F401
from _common import CASE, REQUESTS, RESULTS, TRUTH, add_case_arg

from src.agent import (PROMPT_VERSIONS, RUNNERS, run_mode1, run_mode4, set_prompt_version,
                       system_prompt_direct, system_prompt_edits)
from src.dcopf import solve_dcopf
from src.evaluate import mock_answers, read_jsonl, score_record
from src.baseline import RuleLLM
from src.llm import CallLogger, MockLLM, make_llm
from src.pricing import STUDY_MODELS, cost_usd, model_slug, price, short_name
from src.network import load_case


def check_no_leakage(net, base, requests, truth) -> None:
    """Rule 9: no benchmark text or answer note may appear in any system prompt."""
    prompts = system_prompt_edits(net) + system_prompt_direct(net, base)
    for r in requests:
        if r["text"].strip() and r["text"].strip() in prompts:
            raise SystemExit(f"LEAKAGE: request {r['id']} text appears in a system prompt")
    for t in truth:
        note = (t.get("note") or "").strip()
        if len(note) > 10 and note in prompts:
            raise SystemExit(f"LEAKAGE: ground-truth note of {t['id']} appears in a system prompt")


def run_one(mode, req, net, llm, logger, base):
    if mode == 1:
        return run_mode1(req, net, llm, logger, base_result=base)
    if mode == 4:
        return run_mode4(req, net, llm, logger, base_cost=base["cost"])
    return RUNNERS[mode](req, net, llm, logger)


def drop_records(path, ids) -> int:
    """Remove the records with these ids from a run file; return how many were removed."""
    rows = read_jsonl(path)
    keep = [r for r in rows if r["id"] not in ids]
    with open(path, "w", encoding="utf-8") as f:
        for r in keep:
            f.write(json.dumps(r, default=str) + "\n")
    return len(rows) - len(keep)


def mock_sanity(net, base, requests, truth, modes=(2, 3, 4)) -> dict:
    """Run the mock backend in memory; return success % per mode."""
    by_id = {t["id"]: t for t in truth}
    out, cache = {}, {}
    for m in modes:
        llm = MockLLM(mock_answers(net, truth, m))
        ok = [score_record(run_one(m, r, net, llm, None, base), by_id[r["id"]], net, cache)["success"]
              for r in requests]
        out[m] = 100.0 * sum(ok) / max(len(ok), 1)
    return out


def series_name(backend: str, model: str | None) -> str:
    """Run-id prefix: the model for API runs ('gpt-6-luna'), the backend alone without a model
    ('api', pilot naming), or backend-model for local models ('ollama-gpt-oss-20b')."""
    if not model:
        return backend
    return model_slug(model) if backend == "api" else f"{backend}-{model_slug(model)}"


def record_cost(rec: dict) -> float | None:
    """Dollar cost of one record from its token counts (0 for mock/ollama, None if no price)."""
    return cost_usd(rec.get("model"), rec.get("tokens_in"), rec.get("tokens_out"),
                    rec.get("tokens_cached"), backend=rec.get("backend") or "api")


def is_client_error(rec: dict) -> bool:
    """An API error that will not go away by retrying (bad model, key, credit)."""
    err = rec.get("error") or ((rec.get("attempts") or [{}])[-1].get("error"))
    return rec.get("outcome") == "LLM_ERROR" and str(err or "").startswith("HTTP 4")


def main():
    ap = argparse.ArgumentParser()
    add_case_arg(ap)
    ap.add_argument("--mode", "--modes", dest="mode", default="2", help="1, 2, 3, 4, a list such as 2,3,4, or all")
    ap.add_argument("--backend", default="mock", choices=["mock", "ollama", "api", "rules"])
    ap.add_argument("--ids", default=None, help="comma-separated ids, e.g. R01,R02")
    ap.add_argument("--all", action="store_true", help="run every request")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--requests", default=str(REQUESTS))
    ap.add_argument("--truth", default=str(TRUTH))
    ap.add_argument("--out-dir", default=str(RESULTS))
    ap.add_argument("--redo", action="store_true",
                    help="delete the selected ids from existing run files first, so they run again "
                         "(old calls stay in results/raw)")
    ap.add_argument("--models", "--model", dest="models", default=None,
                    help="comma-separated model names, run one after the other (default: the model in .env, "
                         "pilot file naming)")
    ap.add_argument("--max-spend", type=float, default=None,
                    help="stop before the next request once this run has spent this many dollars")
    ap.add_argument("--prompt", default=None, choices=PROMPT_VERSIONS,
                    help="system-prompt version for Modes 2-4: v1 = the original pilot prompt "
                         "(default for --case 30), v2 = v1 plus the placeholder-id rule (default otherwise)")
    a = ap.parse_args()
    set_prompt_version(a.prompt or ("v1" if a.case == "30" else "v2"))
    if not a.all and not a.ids:
        ap.error("give --ids or --all")

    if not os.path.exists(a.requests) or not os.path.exists(a.truth):
        raise SystemExit(f"no benchmark at {a.requests}: fill in the text and note columns of the worksheet "
                         f"(make_worksheet.py --case {a.case}), then run worksheet_to_benchmark.py --case {a.case}")
    net = load_case(str(CASE))
    base = solve_dcopf(net)
    requests = read_jsonl(a.requests)
    truth = read_jsonl(a.truth)
    if a.ids:
        want = [i.strip() for i in a.ids.split(",")]
        requests = [r for r in requests if r["id"] in want]
        missing = set(want) - {r["id"] for r in requests}
        if missing:
            raise SystemExit(f"unknown ids: {sorted(missing)}")
    modes = [1, 2, 3, 4] if a.mode == "all" else [int(x) for x in a.mode.split(",") if x.strip()]
    if a.backend == "rules" and 1 in modes:
        print("the rules baseline writes edits, not a dispatch: Mode 1 is skipped")
        modes = [m for m in modes if m != 1]
    if a.backend == "rules" and a.models:
        ap.error("--models does not apply to --backend rules")
    check_no_leakage(net, base, requests, truth)

    sanity = mock_sanity(net, base, requests, truth)
    print("mock sanity (success %, modes 2-4): " + ", ".join(f"M{m} {v:.0f}%" for m, v in sanity.items()))
    if a.backend != "mock" and any(v < 100 for v in sanity.values()):
        raise SystemExit("mock sanity is below 100%: fix the pipeline or the ground truth before a real run")

    models = [x.strip() for x in a.models.split(",") if x.strip()] if a.models else [None]
    if a.backend == "api":
        for x in models:
            if x and short_name(x) not in STUDY_MODELS:
                print(f"note: {x} is not one of the study models {', '.join(STUDY_MODELS)} (src/pricing.py)")
    if a.backend == "api" and a.max_spend is not None:
        unpriced = [x for x in models if x and price(x) is None]
        if unpriced:
            raise SystemExit(f"no price for {unpriced} in src/pricing.py, so --max-spend cannot be enforced")

    runs_dir, raw_dir = f"{a.out_dir}/runs", f"{a.out_dir}/raw"
    jobs = [(model, m, rep) for model in models for rep in range(1, a.repeats + 1) for m in modes]
    total = len(jobs) * len(requests)
    done_calls, spent, t_start = 0, 0.0, time.time()
    for model, m, rep in jobs:
        series = series_name(a.backend, model if a.backend not in ("mock", "rules") else None)
        run_id = f"{series}_m{m}_r{rep}"
        out_path = f"{runs_dir}/{run_id}.jsonl"
        os.makedirs(runs_dir, exist_ok=True)
        if a.redo and os.path.exists(out_path):
            drop_records(out_path, {r["id"] for r in requests})
        done = {r["id"] for r in read_jsonl(out_path)} if os.path.exists(out_path) else set()
        llm = RuleLLM(net) if a.backend == "rules" else \
            make_llm(a.backend, mock_answers(net, truth, m) if a.backend == "mock" else None, model=model)
        logger = CallLogger(run_id, raw_dir)
        for req in requests:
            if req["id"] in done:
                total -= 1
                continue
            if a.max_spend is not None and spent >= a.max_spend:
                print(f"stopped: spent ${spent:.4f}, the --max-spend limit is ${a.max_spend:.2f}. "
                      "Run the same command again later to continue where it stopped.")
                return
            rec = run_one(m, req, net, llm, logger, base)
            rec.update(repeat=rep, run_id=run_id)
            if is_client_error(rec):
                err = rec.get("error") or rec["attempts"][-1].get("error")
                raise SystemExit(f"stopped: the API refused the call for {req['id']}: {err}\n"
                                 "Nothing was recorded for it. Check the model name (scripts/list_models.py), "
                                 "the key and the credit balance.")
            cost = record_cost(rec)
            rec["cost_usd"] = cost
            spent += cost or 0.0
            with open(out_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
            done_calls += 1
            el = time.time() - t_start
            eta = el / done_calls * (total - done_calls)
            money = "" if a.backend in ("mock", "rules") else f"  ${spent:.4f}"
            print(f"[{done_calls}/{total}] {run_id} {req['id']:<6} {rec['outcome']:<17} "
                  f"retries={rec['retries_used']} {rec['latency_s']:.1f}s  ETA {eta / 60:.1f} min{money}", flush=True)
    print("done" + ("" if a.backend in ("mock", "rules") else f": this run spent ${spent:.4f}"))


if __name__ == "__main__":
    main()
