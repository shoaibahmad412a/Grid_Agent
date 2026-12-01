"""Estimate the API cost of a benchmark run before spending anything.

How it works (no API call is made):
1. Calibrate on logged calls (default: the 30-bus pilot in results/raw/api_*):
   per mode, tokens per prompt character, output tokens per call, and calls
   per decision (1 + retries).
2. Build the real system prompts for the chosen grid (--case) and count their
   characters, so the input tokens per call scale with the grid description.
3. Multiply by the number of requests, modes and repeats, and by each model's
   price per 1M tokens.

Output tokens are taken from the calibration model (gpt-5-nano in the pilot).
Other models, especially reasoning ones, can write more or fewer tokens, so
treat the numbers as a guide and run a few requests per model first
(run_all.py --ids R01,R02 --repeats 1), then recalibrate with --calibrate.

Prices: PRICES below, in $ per 1M tokens (input, output), checked on
2026-12-01 at https://developers.openai.com/api/docs/pricing. Override or add
one with --price name=input,output. Use scripts/list_models.py to see which
models your key can call.

Usage:
  python scripts/estimate_cost.py --case 118
  python scripts/estimate_cost.py --case 118 --requests 100 --repeats 3 --budget 5
  python scripts/estimate_cost.py --case 118 --models gpt-5-nano,gpt-6-luna --price gpt-5-nano=0.05,0.40
"""
import argparse
import glob
import json
import os
import statistics as st

import _common  # noqa: F401
from _common import CASE, REQUESTS, ROOT, WORKSHEET, add_case_arg

from src.agent import set_prompt_version, system_prompt_direct, system_prompt_edits
from src.dcopf import solve_dcopf
from src.network import load_case

# $ per 1M tokens (input, output), standard tier.
PRICES = {
    "gpt-5-nano": (0.05, 0.40),     # pilot model; launch price, no longer listed on the pricing page: check your dashboard
    "gpt-6-luna": (0.05, 0.25),
    "gpt-6.1-terra": (0.50, 2.50),
    "gpt-6.2-sol": (2.00, 10.00),
}
DEFAULT_CALIBRATION = ROOT / "results" / "raw"
JSON_TOKENS_PER_GEN = 7          # Mode 1 reply grows by about '"G12": 123.4, ' per generator
AVG_REQUEST_CHARS = 120          # a typical operator request in the pilot


def calibrate(raw_dir, backend="api") -> dict:
    """Per mode: tokens per prompt char, output tokens per call, calls per decision, gens seen."""
    out = {}
    for m in (1, 2, 3, 4):
        ratio, tout, calls = [], [], {}
        for f in glob.glob(os.path.join(str(raw_dir), f"{backend}_m{m}_r*.jsonl")):
            with open(f, encoding="utf-8") as fh:
                for line in fh:
                    r = json.loads(line)
                    if not r.get("tokens_in"):
                        continue
                    chars = sum(len(x["content"]) for x in r["prompt"])
                    ratio.append(r["tokens_in"] / chars)
                    tout.append(r["tokens_out"] or 0)
                    calls[(f, r["request_id"])] = calls.get((f, r["request_id"]), 0) + 1
        if ratio:
            out[m] = {"tok_per_char": st.mean(ratio), "tokens_out": st.mean(tout),
                      "calls": len(ratio) / len(calls), "n": len(ratio)}
    if not out:
        raise SystemExit(f"no logged {backend} calls with token counts in {raw_dir}")
    return out


def per_decision(cal: dict, net, base, pilot_gens: int = 6) -> dict:
    """Expected (tokens_in, tokens_out) per decision for each mode on this grid."""
    edits_chars = len(system_prompt_edits(net)) + AVG_REQUEST_CHARS
    direct_chars = len(system_prompt_direct(net, base)) + AVG_REQUEST_CHARS
    res = {}
    for m, c in cal.items():
        chars = direct_chars if m == 1 else edits_chars
        tin = c["tok_per_char"] * chars
        tout = c["tokens_out"] + (JSON_TOKENS_PER_GEN * (net.n_gen - pilot_gens) if m == 1 else 0)
        # a retry resends the conversation, so each extra call costs about one more prompt
        res[m] = (tin * c["calls"], tout * c["calls"])
    return res


def default_n_requests() -> int:
    for path in (REQUESTS, WORKSHEET):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                n = sum(1 for line in f if line.strip())
            return n - 1 if str(path).endswith(".csv") else n
    return 40


def main():
    ap = argparse.ArgumentParser()
    add_case_arg(ap)
    ap.add_argument("--requests", type=int, default=None, help="number of requests (default: the benchmark or worksheet size)")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--modes", default="all", help="all, or e.g. 2,3,4")
    ap.add_argument("--budget", type=float, default=5.0, help="$ available, to show how many requests fit")
    ap.add_argument("--models", default=",".join(PRICES), help="comma-separated model names")
    ap.add_argument("--price", action="append", default=[], help="name=input,output in $ per 1M tokens")
    ap.add_argument("--calibrate", default=str(DEFAULT_CALIBRATION), help="folder of raw call logs to calibrate on")
    ap.add_argument("--prompt", default="v2", choices=["v1", "v2"])
    a = ap.parse_args()

    prices = dict(PRICES)
    for p in a.price:
        name, vals = p.split("=", 1)
        i, o = (float(x) for x in vals.split(","))
        prices[name.strip()] = (i, o)
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    unknown = [m for m in models if m not in prices]
    if unknown:
        raise SystemExit(f"no price for {unknown}; add --price NAME=input,output")

    set_prompt_version(a.prompt)
    net = load_case(str(CASE))
    base = solve_dcopf(net)
    cal = calibrate(a.calibrate)
    modes = sorted(cal) if a.modes == "all" else [int(x) for x in a.modes.split(",")]
    dec = per_decision(cal, net, base)
    n_req = a.requests or default_n_requests()
    decisions = n_req * a.repeats * len(modes)

    print(f"Grid: {CASE.stem} ({net.n_bus} buses, {net.n_gen} generators, {net.n_branch} branches)")
    print(f"Calibrated on {a.calibrate} ({sum(c['n'] for c in cal.values())} calls)")
    print(f"Run: {n_req} requests x {a.repeats} repeats x modes {modes} = {decisions} decisions\n")
    print("Per decision (tokens):  " + "   ".join(f"M{m} in {dec[m][0]:,.0f} out {dec[m][1]:,.0f}" for m in modes))
    tin = n_req * a.repeats * sum(dec[m][0] for m in modes)
    tout = n_req * a.repeats * sum(dec[m][1] for m in modes)
    print(f"Whole run: {tin:,.0f} input + {tout:,.0f} output tokens\n")

    print(f"{'model':<16}{'$ in/1M':>9}{'$ out/1M':>10}{'run cost $':>12}{'requests in $' + format(a.budget, 'g'):>18}")
    for m in models:
        pi, po = prices[m]
        cost = (tin * pi + tout * po) / 1e6
        per_req = cost / n_req
        fit = int(a.budget / per_req) if per_req else 0
        print(f"{m:<16}{pi:>9.2f}{po:>10.2f}{cost:>12.2f}{fit:>18,}")
    print("\nThe last column: how many requests (with these repeats and modes) the budget pays for, one model alone.")


if __name__ == "__main__":
    main()
