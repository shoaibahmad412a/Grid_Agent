"""Shared paths for the scripts (makes `python scripts/x.py` work from the repo root).

Every script also takes `--set main` (default: the original benchmark) or
`--set edge` (the 30 near-boundary edge cases H01-H30). The edge set has its
own files next to the main ones (data/case118/edge_worksheet.csv/.xlsx,
edge_requests.jsonl, edge_ground_truth.jsonl) and its own results folder
(results/case118/edge/), so edge results never mix with the main results.

Every script takes `--case 30` (default, the original pilot) or `--case 118`.
The 30-bus files keep their original places (data/, results/); every other
case has its own folders, data/case<N>/ and results/case<N>/, so the two
studies never mix.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CASES = {
    "30": {"file": ROOT / "data" / "pglib_opf_case30_ieee.m", "data": ROOT / "data", "results": ROOT / "results"},
    "118": {"file": ROOT / "data" / "pglib_opf_case118_ieee.m", "data": ROOT / "data" / "case118",
            "results": ROOT / "results" / "case118"},
}


SETS = ("main", "edge")


def case_paths(case: str, bench: str = "main") -> dict:
    """Paths for one case and benchmark set: file, data dir, results dir, requests, truth, worksheet.

    bench "main" is the original benchmark; "edge" is the near-boundary set, with
    files prefixed "edge_" in the same data folder and results in <results>/edge."""
    if case not in CASES:
        raise SystemExit(f"unknown --case {case!r}; choose from {', '.join(CASES)}")
    if bench not in SETS:
        raise SystemExit(f"unknown --set {bench!r}; choose from {', '.join(SETS)}")
    p = dict(CASES[case])
    pre = "" if bench == "main" else f"{bench}_"
    p["requests"] = p["data"] / f"{pre}requests.jsonl"
    p["truth"] = p["data"] / f"{pre}ground_truth.jsonl"
    p["worksheet"] = p["data"] / ("benchmark_worksheet.csv" if bench == "main" else f"{pre}worksheet.csv")
    if bench != "main":
        p["results"] = p["results"] / bench
    return p


def _selected() -> tuple[str, str]:
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--case", default="30")
    pre.add_argument("--set", dest="bench", default="main")
    known, _ = pre.parse_known_args()
    return str(known.case), str(known.bench)


def add_case_arg(ap: argparse.ArgumentParser) -> None:
    """Declare --case on a script's own parser (the value is already applied below)."""
    ap.add_argument("--case", default="30", choices=list(CASES),
                    help="grid: 30 (IEEE 30-bus, default) or 118 (IEEE 118-bus)")
    ap.add_argument("--set", dest="bench", default="main", choices=list(SETS),
                    help="benchmark set: main (default) or edge (near-boundary cases H01-H30, "
                         "own files edge_*.jsonl and own results folder <results>/edge)")


CASE_NAME, SET_NAME = _selected()
_P = case_paths(CASE_NAME, SET_NAME)
CASE = _P["file"]
DATA = _P["data"]
REQUESTS = _P["requests"]
TRUTH = _P["truth"]
WORKSHEET = _P["worksheet"]
RESULTS = _P["results"]
