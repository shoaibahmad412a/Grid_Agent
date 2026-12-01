"""Step 9: AC feasibility check of every dispatch, and the rule-based baseline."""
import copy
import json
import runpy

import pytest

from conftest import CASE, ROOT, benchmark_paths
from src.acpf import _base, ac_check
from src.agent import FEEDBACK
from src.baseline import RuleLLM, RuleParser
from src.dcopf import solve_dcopf
from src.edits import apply_edits as _apply, editset_from_obj
from src.evaluate import gt_editset, read_jsonl
from src.network import load_case

CASE118 = ROOT / "data" / "pglib_opf_case118_ieee.m"


def apply_edits(net, edits):
    return _apply(net, editset_from_obj({"edits": edits, "refuse": False, "reason": ""}))


@pytest.fixture(scope="module")
def net118():
    return load_case(str(CASE118))


# ---- AC power flow ------------------------------------------------------------
def _file_dispatch(path, net):
    """MW per gen id as stored in the case file (pandapower's converted gen table)."""
    base = _base(str(path))
    look = base._from_ppc_lookups["gen"]
    pg = {}
    for k, gid in enumerate(net.gen_ids):
        etype, el = look.element_type.iloc[k], int(look.element.iloc[k])
        if etype == "gen":
            pg[gid] = float(base.gen.loc[el, "p_mw"])
    return pg


@pytest.mark.parametrize("path", [CASE, CASE118])
def test_base_case_matches_plain_pandapower(path):
    import pandapower as pp
    net = load_case(str(path))
    plain = copy.deepcopy(_base(str(path)))
    pp.runpp(plain, numba=False)
    out = ac_check(str(path), net, _file_dispatch(path, net))
    assert out["ac_converged"] and out["ac_status"] == "ok"
    assert out["ac_slack_p_mw"] == pytest.approx(float(plain.res_ext_grid.p_mw.sum()), abs=1e-3)
    assert out["ac_vmin_pu"] == pytest.approx(float(plain.res_bus.vm_pu.min()), abs=1e-6)
    assert out["ac_losses_mw"] == pytest.approx(float(plain.res_line.pl_mw.sum() + plain.res_trafo.pl_mw.sum()
                                                      + (plain.res_impedance.pl_mw.sum() if len(plain.impedance)
                                                         else 0.0)), abs=1e-3)


def test_dc_optimum_of_case30_overloads_l1_in_ac(net):
    """A DC optimum loads its binding line to 100 % in MW; in AC (MVA, with losses) L1 is about 114 %."""
    sol = solve_dcopf(net)
    out = ac_check(str(CASE), net, sol["pg"])
    assert out["ac_converged"]
    assert "L1" in out["ac_overloads"] and 110 < out["ac_max_loading_pct"] < 120
    assert not out["ac_feasible"] and 10 < out["ac_losses_mw"] < 30
    assert out["ac_slack_gen"] == "G1"


def test_outage_is_applied_in_ac(net):
    edited = apply_edits(net, [{"action": "set_line_status", "line": "L7", "status": "out"}])
    sol = solve_dcopf(edited)
    out = ac_check(str(CASE), edited, sol["pg"])
    assert out["ac_converged"] and "L7" not in out["ac_overloads"]
    base = ac_check(str(CASE), net, sol["pg"])
    assert out["ac_losses_mw"] != pytest.approx(base["ac_losses_mw"], abs=1e-3)


def test_slack_moves_when_the_reference_unit_is_out(net118):
    """G30 (bus 69) is pandapower's ext_grid; with it out, another unit becomes the slack."""
    edited = apply_edits(net118, [{"action": "set_gen_status", "gen": "G30", "status": "out"}])
    sol = solve_dcopf(edited)
    assert sol["status"] == "optimal"
    out = ac_check(str(CASE118), edited, sol["pg"])
    assert out["ac_slack_gen"] not in (None, "G30")
    assert out["ac_converged"]


def test_scaled_load_raises_losses(net):
    sol = solve_dcopf(net)
    more = apply_edits(net, [{"action": "scale_load", "bus": 8, "factor": 1.5}])
    a, b = ac_check(str(CASE), net, sol["pg"]), ac_check(str(CASE), more, sol["pg"])
    assert b["ac_slack_p_mw"] > a["ac_slack_p_mw"] + 0.5 * float(net.pd[net.bus_index(8)])


# ---- scoring against the reference -----------------------------------------------
def test_as_good_as_reference_rules():
    from ac_check import as_good_as
    ref = {"ac_converged": True, "ac_max_loading_pct": 114.0, "ac_v_violations": [], "ac_slack_ok": True}
    ok = {"ac_converged": True, "ac_max_loading_pct": 114.9, "ac_v_violations": [], "ac_slack_ok": True}
    assert as_good_as(ok, ref)
    assert not as_good_as({**ok, "ac_max_loading_pct": 115.5}, ref)
    assert not as_good_as({**ok, "ac_v_violations": [5]}, ref)
    assert not as_good_as({**ok, "ac_slack_ok": False}, ref)
    assert as_good_as({**ok, "ac_slack_ok": False}, {**ref, "ac_slack_ok": False})
    assert not as_good_as({**ok, "ac_converged": False}, ref)
    assert not as_good_as(ok, None)


def test_check_runs_and_summary(net, benchmark):
    from ac_check import check_runs, reference, summarize
    _, truth = benchmark
    doable = [t for t in truth if not t.get("refuse")][:3]
    ref = reference(doable, net, str(CASE))
    refs = {r["id"]: r for r in ref.to_dict("records")}
    optimum = {t["id"]: solve_dcopf(_apply(net, gt_editset(t)))["pg"] for t in doable}
    recs = [{"series": "x", "mode": 2, "repeat": 1, "id": t["id"], "outcome": "solved", "pg": optimum[t["id"]]}
            for t in doable]
    recs.append({"series": "x", "mode": 2, "repeat": 1, "id": doable[0]["id"], "outcome": "refused", "refuse": True})
    df = check_runs(recs, doable, net, str(CASE), progress=False, refs=refs)
    assert df["dispatched"].tolist() == [True, True, True, False]
    assert df["ac_as_good_as_reference"].tolist() == [True, True, True, False]
    s = summarize(df).set_index("series").loc["x"]
    assert s["records"] == 4 and s["ac_as_good_as_reference_pct"] == pytest.approx(75.0)


# ---- rule-based parser ----------------------------------------------------------
PHRASES = [   # generic phrases (not benchmark text) -> expected edits on the 118-bus case
    ("Limit G40 to 400 MW.", [{"action": "set_gen_limits", "gen": "G40", "pmax_mw": 400.0, "pmin_mw": None}]),
    ("Fuel cost of G40 is up 50%.", [{"action": "scale_cost", "gen": "G40", "factor": 1.5}]),
    ("Run G45 at 700 MW.", [{"action": "set_gen_limits", "gen": "G45", "pmax_mw": 700.0, "pmin_mw": 700.0}]),
    ("Take L47 out of service for maintenance.", [{"action": "set_line_status", "line": "L47", "status": "out"}]),
    ("Line 78 is back in service.", [{"action": "set_line_status", "line": "L78", "status": "in"}]),
    ("The line between bus 5 and bus 6 tripped.", [{"action": "set_line_status", "line": "L5", "status": "out"}]),
    ("Derate L81 to 80% of its rating.", [{"action": "set_line_rating", "line": "L81", "rate_mw": 112.0}]),
    ("G10 tripped.", [{"action": "set_gen_status", "gen": "G10", "status": "out"}]),
    ("Reduce the load at bus 7 by 10%.", [{"action": "scale_load", "bus": 7, "factor": 0.9}]),
    ("Increase the load at bus 59 by 20 MW.", [{"action": "set_load", "bus": 59, "pd_mw": 297.0}]),
    ("Set the load at bus 90 to 200 MW.", [{"action": "set_load", "bus": 90, "pd_mw": 200.0}]),
    ("Double the cost of G12.", [{"action": "scale_cost", "gen": "G12", "factor": 2.0}]),
    ("G4 must run at least 50 MW.", [{"action": "set_gen_limits", "gen": "G4", "pmax_mw": None, "pmin_mw": 50.0}]),
    ("G3 limited to 50 MW and G5 out.", [{"action": "set_gen_limits", "gen": "G3", "pmax_mw": 50.0, "pmin_mw": None},
                                          {"action": "set_gen_status", "gen": "G5", "status": "out"}]),
    ("Loads at bus 1 and bus 6 up 10%.", [{"action": "scale_load", "bus": 1, "factor": 1.1},
                                           {"action": "scale_load", "bus": 6, "factor": 1.1}]),
    ("The unit at bus 69 is offline.", [{"action": "set_gen_status", "gen": "G30", "status": "out"}]),
]


@pytest.mark.parametrize("text,edits", PHRASES)
def test_rule_parser_generic_phrases(net118, text, edits):
    out = RuleParser(net118).parse(text)
    assert out == {"edits": edits, "refuse": False, "reason": ""}


def test_rule_parser_refuses_what_it_cannot_map(net118):
    p = RuleParser(net118)
    assert p.parse("Raise the voltage at bus 5 to 1.05 p.u.")["reason"].startswith("This request is outside")
    assert p.parse("Please keep the system secure tonight.")["refuse"] is True


def test_rule_parser_refuses_parallel_branches(net118):
    p = RuleParser(net118)
    pair = next(sorted(k) for k, v in p.pairs.items() if len(v) > 1)
    out = p.parse(f"The line between bus {pair[0]} and bus {pair[1]} tripped.")
    assert out["refuse"] and out["reason"].startswith("Ambiguous branch")


def test_rule_backend_refuses_on_checker_feedback(net118):
    llm = RuleLLM(net118)
    first = [{"role": "system", "content": "s"}, {"role": "user", "content": "Limit G40 to 400 MW."}]
    raw, meta = llm.complete(first, "X1")
    assert json.loads(raw)["edits"][0]["pmax_mw"] == 400.0
    assert meta["tokens_in"] == 0 and meta["tokens_out"] == 0 and meta["model"] == "rule-parser-v1"
    msg = "G40 pmax 9999 MW exceeds its nameplate 805.2 MW (R4 NAMEPLATE)."
    again = first + [{"role": "assistant", "content": raw}, {"role": "user", "content": FEEDBACK.format(messages=msg)}]
    out = json.loads(llm.complete(again, "X1")[0])
    assert out == {"edits": [], "refuse": True, "reason": msg}


# ---- run_all --backend rules, evaluate_runs --out ---------------------------------
def test_run_all_rules_backend(monkeypatch, tmp_path, capsys):
    import run_all
    rp, gp = benchmark_paths()
    monkeypatch.setattr("sys.argv", ["x", "--backend", "rules", "--modes", "all", "--all", "--requests", str(rp),
                                     "--truth", str(gp), "--out-dir", str(tmp_path / "out")])
    run_all.main()
    assert "Mode 1 is skipped" in capsys.readouterr().out
    runs = tmp_path / "out" / "runs"
    assert sorted(p.name for p in runs.iterdir()) == ["rules_m2_r1.jsonl", "rules_m3_r1.jsonl", "rules_m4_r1.jsonl"]
    recs = read_jsonl(runs / "rules_m3_r1.jsonl")
    assert len(recs) == len(read_jsonl(rp))
    assert {r["backend"] for r in recs} == {"rules"} and {r["cost_usd"] for r in recs} == {0.0}

    out = tmp_path / "tables"
    monkeypatch.setattr("sys.argv", ["x", "--runs", str(runs), "--truth", str(gp), "--out", str(out), "--no-energy"])
    runpy.run_path(str(ROOT / "scripts" / "evaluate_runs.py"), run_name="__main__")
    assert {"by_mode.csv", "scored.csv"} <= {p.name for p in out.iterdir()}


def test_rules_backend_takes_no_models(monkeypatch, tmp_path):
    import run_all
    rp, gp = benchmark_paths()
    monkeypatch.setattr("sys.argv", ["x", "--backend", "rules", "--mode", "2", "--all", "--models", "gpt-6-luna",
                                     "--requests", str(rp), "--truth", str(gp), "--out-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        run_all.main()
