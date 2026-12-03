"""Edge-case set (H01-H30): --set paths, the worksheet, its checks, and the edge tables."""
import json

import pandas as pd
import pytest

from conftest import ROOT
from src.evaluate import mock_answers, score_all, twin_table, write_tables
from src.network import load_case

CASE118 = ROOT / "data" / "pglib_opf_case118_ieee.m"
EDGE_WS = ROOT / "data" / "case118" / "edge_worksheet.csv"


@pytest.fixture(scope="module")
def net118():
    return load_case(str(CASE118))


@pytest.fixture(scope="module")
def edge_bench():
    """(requests, ground truth) built from the edge worksheet, exactly as worksheet_to_benchmark does."""
    from worksheet_to_benchmark import convert, read_worksheet
    return convert(read_worksheet(EDGE_WS))


def test_edge_paths_sit_next_to_main_and_results_are_separate():
    from _common import case_paths
    main, edge = case_paths("118"), case_paths("118", "edge")
    data = ROOT / "data" / "case118"
    assert main["requests"] == data / "requests.jsonl"            # main set unchanged
    assert main["results"] == ROOT / "results" / "case118"
    assert edge["requests"] == data / "edge_requests.jsonl"
    assert edge["truth"] == data / "edge_ground_truth.jsonl"
    assert edge["worksheet"] == data / "edge_worksheet.csv"
    assert edge["results"] == ROOT / "results" / "case118" / "edge"
    assert case_paths("30")["results"] == ROOT / "results"         # pilot unchanged
    with pytest.raises(SystemExit):
        case_paths("118", "hard")


def test_edge_rows_verify(net118):
    """Every row has its expected outcome; twins split feasible/infeasible; combined changes are fine alone."""
    import make_edge_worksheet as mew
    results = mew.verify(net118)
    assert len(results) == 30
    ids = [r[0] for r in mew.ROWS]
    assert ids == [f"H{i:02d}" for i in range(1, 31)]
    cats = [r[2] for r in mew.ROWS]
    assert [cats.count(c) for c in ("twin", "islanding", "combined", "wording")] == [12, 6, 6, 6]
    assert sum(r[1] == "impossible" for r in mew.ROWS) == 14


def test_verify_catches_a_wrong_expectation(net118):
    import make_edge_worksheet as mew
    bad = list(mew.ROWS)
    r = bad[0]
    bad[0] = (r[0], r[1], r[2], r[3], "R10_INFEASIBLE", *r[5:])   # H01 is feasible, not R10
    with pytest.raises(ValueError):
        mew.verify(net118, bad[:1])


def test_worksheet_file_matches_rows():
    """The committed CSV holds the same ids, groups and edits as make_edge_worksheet.ROWS."""
    import make_edge_worksheet as mew
    from worksheet_to_benchmark import read_worksheet
    rows = read_worksheet(EDGE_WS)
    assert [r["id"] for r in rows] == [x[0] for x in mew.ROWS]
    for r, x in zip(rows, mew.ROWS):
        assert r["group"] == x[1] and r["category"] == x[2] and r["pair"] == x[3]
        got = json.loads(r["probe_edits"] if x[1] == "impossible" else r["edits"])
        assert got == x[7]
        assert r["text"].strip() and r["note"].strip()
    xlsx = read_worksheet(EDGE_WS.with_suffix(".xlsx"))
    assert [r["id"] for r in xlsx] == [r["id"] for r in rows]


def test_convert_keeps_category_and_pair(edge_bench):
    _, truth = edge_bench
    by_id = {t["id"]: t for t in truth}
    assert by_id["H01"]["category"] == "twin" and by_id["H01"]["pair"] == "P1"
    assert by_id["H13"]["category"] == "islanding" and "pair" not in by_id["H13"]
    assert by_id["H02"]["refuse"] and by_id["H02"]["probe_edits"]


def test_validator_passes_on_edge_set(tmp_path, edge_bench, monkeypatch):
    import validate_benchmark as vb
    monkeypatch.setattr(vb, "CASE", CASE118)
    monkeypatch.setattr(vb, "CASE_NAME", "118")
    monkeypatch.setattr(vb, "SET_NAME", "edge")
    reqs, truth = edge_bench
    rp, tp = tmp_path / "r.jsonl", tmp_path / "t.jsonl"
    rp.write_text("".join(json.dumps(x) + "\n" for x in reqs))
    tp.write_text("".join(json.dumps(x) + "\n" for x in truth))
    lines, flags = vb.validate(rp, tp)
    assert flags == 0, "\n".join(lines)


def _mock_records(net, reqs, truth, mode=2):
    """Records a perfect agent would produce, scored the normal way (mock answers)."""
    from src.agent import RUNNERS
    from src.llm import MockLLM
    llm = MockLLM(mock_answers(net, truth, mode))
    recs = []
    for r in reqs:
        rec = RUNNERS[mode](r, net, llm)
        rec.update(backend="mock", model="mock", repeat=1, series="mock")
        recs.append(rec)
    return recs


def test_edge_tables_from_mock_runs(tmp_path, net118, edge_bench):
    reqs, truth = edge_bench
    df = score_all(_mock_records(net118, reqs, truth), truth, net118)
    assert df["success"].all()
    t = write_tables(df, tmp_path)
    assert "by_category" in t and "twin_pairs" in t
    assert set(t["by_category"]["category"]) == {"twin", "islanding", "combined", "wording"}
    tw = t["twin_pairs"].iloc[0]
    assert tw["pairs"] == 6 and tw["both_correct_pct_mean"] == 100 and tw["both_refused_pct_mean"] == 0
    assert (tmp_path / "twin_pairs.md").exists() and (tmp_path / "by_category.csv").exists()


def test_main_set_tables_unchanged(tmp_path):
    """Without categories (main set) no edge tables are written."""
    df = pd.DataFrame([{"backend": "mock", "model": "m", "mode": 2, "repeat": 1, "group": "load", "impossible": False,
                        "refused": False, "edit_correct": True, "feasible": True, "feasible_strict": True,
                        "cost_gap_pct": 0.0, "false_refusal": False, "success": True, "retries_used": 0,
                        "latency_s": 0.1, "tokens_in": 1, "tokens_out": 1, "energy_kwh": None,
                        "category": None, "pair": None}])
    t = write_tables(df, tmp_path)
    assert set(t) == {"by_mode", "by_group"}


def test_twin_table_counts_pair_outcomes():
    rows = []
    # P1: both right; P2: feasible side refused (both refused); P3: infeasible side dispatched (both dispatched)
    for pair, a_ok, a_ref, b_ok, b_ref in (("P1", True, False, True, True), ("P2", False, True, True, True),
                                           ("P3", True, False, False, False)):
        rows.append({"series": "x", "mode": 2, "repeat": 1, "pair": pair, "success": a_ok, "refused": a_ref})
        rows.append({"series": "x", "mode": 2, "repeat": 1, "pair": pair, "success": b_ok, "refused": b_ref})
    t = twin_table(pd.DataFrame(rows), ["series", "mode"]).iloc[0]
    assert t["pairs"] == 3
    assert t["both_correct_pct_mean"] == pytest.approx(100 / 3)
    assert t["both_refused_pct_mean"] == pytest.approx(100 / 3)
    assert t["both_dispatched_pct_mean"] == pytest.approx(100 / 3)
