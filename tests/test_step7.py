"""Step 7: IEEE 118-bus support, case-specific paths, prompt versions, cost estimate."""
import csv
import json

import pytest

from conftest import ROOT
from src.agent import (prompt_hash, run_mode1, run_mode2, run_mode3, run_mode4, set_prompt_version,
                       system_prompt_direct, system_prompt_edits)
from src.checker import blocking, check
from src.dcopf import solve_dcopf
from src.edits import apply_edits, editset_from_obj
from src.evaluate import mock_answers, score_record
from src.llm import MockLLM
from src.network import load_case, network_card

CASE118 = ROOT / "data" / "pglib_opf_case118_ieee.m"
PILOT_EDITS_SHA = "b673214ae16d"    # system_prompt_sha in every pilot run file, Modes 2-4
PILOT_DIRECT_SHA = "1ea6c544711b"   # Mode 1


@pytest.fixture(scope="module")
def net118():
    return load_case(str(CASE118))


@pytest.fixture(autouse=True)
def _reset_prompt_version():
    yield
    set_prompt_version("v2")


def test_118_loads_with_operator_ids(net118):
    assert (net118.n_bus, net118.n_gen, net118.n_branch) == (118, 54, 186)
    assert net118.gen_ids[-1] == "G54" and net118.line_ids[-1] == "L186"
    card = network_card(net118)
    assert "G54" in card and "L186" in card and "bus 118" in card and "G0" not in card


def test_118_base_dcopf(net118):
    r = solve_dcopf(net118)
    assert r["status"] == "optimal"
    assert abs(sum(r["pg"].values()) - net118.total_load_mw()) < 1e-3
    assert r["max_loading_pct"] <= 100 + 1e-3
    assert set(r["binding"]) >= {"L106", "L163"}


def test_118_matches_pandapower(net118):
    pp = pytest.importorskip("pandapower")
    from pandapower.converter.matpower import from_mpc
    try:
        ppnet = from_mpc(str(CASE118), f_hz=60)
        pp.rundcopp(ppnet)
        cost = float(ppnet.res_cost)
    except Exception as exc:
        pytest.skip(f"pandapower could not run the case: {exc}")
    ours = solve_dcopf(net118)["cost"]
    assert abs(cost - ours) / ours < 1e-3, f"pandapower {cost:.2f} vs ours {ours:.2f} $/h"


def test_30bus_v1_prompts_are_the_pilot_prompts(net):
    set_prompt_version("v1")
    assert prompt_hash(system_prompt_edits(net)) == PILOT_EDITS_SHA
    assert prompt_hash(system_prompt_direct(net, solve_dcopf(net))) == PILOT_DIRECT_SHA


def test_v2_adds_only_the_placeholder_rule(net):
    v1, v2 = system_prompt_edits(net, "v1"), system_prompt_edits(net, "v2")
    assert "placeholders only" in v2 and "placeholders only" not in v1
    assert v2.replace("- The ids in the schema and examples below are placeholders only: every action works "
                      "with any bus, generator or branch listed in the grid description.\n", "") == v1


def test_118_prompts_name_the_right_grid(net118):
    p = system_prompt_edits(net118)
    assert "IEEE 118-bus system" in p and "(1-118)" in p and "G1-G54" in p and "L1-L186" in p
    assert "30-bus" not in p and "G1-G6," not in p
    d = system_prompt_direct(net118, solve_dcopf(net118))
    assert "IEEE 118-bus system" in d and '"G54": MW' in d and "30-bus" not in d


def test_unknown_prompt_version():
    with pytest.raises(ValueError):
        set_prompt_version("v9")


def test_case_paths_keep_30_bus_files_in_place():
    from _common import case_paths
    p30, p118 = case_paths("30"), case_paths("118")
    assert p30["requests"] == ROOT / "data" / "requests.jsonl"
    assert p30["results"] == ROOT / "results"
    assert p118["requests"] == ROOT / "data" / "case118" / "requests.jsonl"
    assert p118["results"] == ROOT / "results" / "case118"
    with pytest.raises(SystemExit):
        case_paths("57")


def test_118_worksheet_rows_are_valid(net118):
    import make_worksheet as mw
    proofs = mw.verify(net118, mw.ROWS_118)
    assert len(mw.ROWS_118) == 60
    groups = [r[0] for r in mw.ROWS_118]
    assert groups.count("impossible") == 9
    imp = [p for g, p in zip(groups, proofs) if g == "impossible"]
    assert {"R2_UNKNOWN_ID", "R4_NAMEPLATE", "R5_UPRATE", "R8_ISLANDING", "R9_ADEQUACY", "R10_INFEASIBLE"} <= set(imp)


def _placeholder_benchmark(rows):
    """Benchmark items from worksheet rows, with stand-in text (tests only; never written to data/)."""
    reqs, truth = [], []
    for i, (group, scen, _style, edits, probe) in enumerate(rows, start=1):
        rid = f"T{i:02d}"
        reqs.append({"id": rid, "group": group, "text": f"test stand-in {rid}"})
        item = {"id": rid, "refuse": group == "impossible", "edits": edits, "note": scen}
        if probe:
            item["probe_edits"] = probe
        truth.append(item)
    return reqs, truth


def test_118_mock_pipeline_scores_100_percent(net118):
    import make_worksheet as mw
    rows = [r for r in mw.ROWS_118 if r[0] != "outage"][:8] + mw.ROWS_118[:2] + mw.ROWS_118[-3:]
    reqs, truth = _placeholder_benchmark(rows)
    by_id = {t["id"]: t for t in truth}
    base = solve_dcopf(net118)
    cache = {}
    for mode, fn in ((2, run_mode2), (3, run_mode3)):
        llm = MockLLM(mock_answers(net118, truth, mode))
        ok = [score_record(fn(r, net118, llm), by_id[r["id"]], net118, cache)["success"] for r in reqs]
        assert all(ok), f"M{mode}"
    llm = MockLLM(mock_answers(net118, truth, 4))
    ok = [score_record(run_mode4(r, net118, llm, base_cost=base["cost"]), by_id[r["id"]], net118, cache)["success"]
          for r in reqs]
    assert all(ok)
    llm = MockLLM(mock_answers(net118, truth, 1))
    rec = run_mode1(reqs[0], net118, llm, base_result=base)
    assert rec["outcome"] in ("dispatched", "refused")


def test_records_carry_prompt_version(net118):
    set_prompt_version("v2")
    llm = MockLLM({"X": json.dumps({"edits": [], "refuse": True, "reason": "test"})})
    rec = run_mode2({"id": "X", "group": "impossible", "text": "t"}, net118, llm)
    assert rec["prompt_version"] == "v2"


def test_estimate_cost_matches_pilot_tokens(net):
    """The estimator, calibrated on the pilot, should re-predict the pilot's own token use."""
    import estimate_cost as ec
    raw = ROOT / "results" / "raw"
    if not list(raw.glob("api_m*_r*.jsonl")):
        pytest.skip("no pilot raw logs")
    set_prompt_version("v1")
    cal = ec.calibrate(raw)
    dec = ec.per_decision(cal, net, solve_dcopf(net))
    tin = 40 * 3 * sum(v[0] for v in dec.values())
    tout = 40 * 3 * sum(v[1] for v in dec.values())
    assert abs(tin - 722_861) / 722_861 < 0.10      # logged pilot input tokens
    assert abs(tout - 133_817) / 133_817 < 0.05     # logged pilot output tokens


def test_make_worksheet_writes_case118_file(tmp_path, monkeypatch):
    import make_worksheet as mw
    out = tmp_path / "case118" / "benchmark_worksheet.csv"
    monkeypatch.setattr(mw, "OUT", out)
    monkeypatch.setattr(mw, "CASE", CASE118)
    monkeypatch.setattr(mw, "CASE_NAME", "118")
    monkeypatch.setattr("sys.argv", ["x"])
    mw.main()
    with open(out, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 60 and rows[0]["id"] == "R01" and rows[0]["text"] == "" and rows[0]["note"] == ""
    import worksheet_to_benchmark as wtb
    xrows = wtb.read_worksheet(out.with_suffix(".xlsx"))
    assert xrows == rows                      # the Excel copy holds the same rows
    for r in xrows:
        r["text"], r["note"] = "stand-in", "stand-in"
    reqs, truth = wtb.convert(xrows)
    assert len(reqs) == 60 and sum(t["refuse"] for t in truth) == 9
    es = editset_from_obj({"edits": json.loads(rows[0]["edits"]), "refuse": False, "reason": ""})
    assert not blocking(check(load_case(str(CASE118)), es))
    assert solve_dcopf(apply_edits(load_case(str(CASE118)), es))["status"] == "optimal"


def test_name_rule_units_are_real_generators(net118):
    """SHOAIB AHMAD letters count along the units that produce power (Pmax > 0)."""
    import make_worksheet as mw
    real = [g for k, g in enumerate(net118.gen_ids) if net118.pmax_file[k] > 0]
    assert len(real) == 19
    for letter, g in mw.NAME_UNITS.items():
        assert real[ord(letter) - ord("A")] == g
