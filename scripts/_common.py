"""Shared paths for the scripts (makes `python scripts/x.py` work from the repo root).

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


def case_paths(case: str) -> dict:
    """Paths for one case: file, data dir, results dir, requests, truth, worksheet."""
    if case not in CASES:
        raise SystemExit(f"unknown --case {case!r}; choose from {', '.join(CASES)}")
    p = dict(CASES[case])
    p["requests"] = p["data"] / "requests.jsonl"
    p["truth"] = p["data"] / "ground_truth.jsonl"
    p["worksheet"] = p["data"] / "benchmark_worksheet.csv"
    return p


def _selected_case() -> str:
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--case", default="30")
    known, _ = pre.parse_known_args()
    return str(known.case)


def add_case_arg(ap: argparse.ArgumentParser) -> None:
    """Declare --case on a script's own parser (the value is already applied below)."""
    ap.add_argument("--case", default="30", choices=list(CASES),
                    help="grid: 30 (IEEE 30-bus, default) or 118 (IEEE 118-bus)")


CASE_NAME = _selected_case()
_P = case_paths(CASE_NAME)
CASE = _P["file"]
DATA = _P["data"]
REQUESTS = _P["requests"]
TRUTH = _P["truth"]
WORKSHEET = _P["worksheet"]
RESULTS = _P["results"]
