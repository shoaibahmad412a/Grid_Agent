"""Step 8: several models per run, prices and spend limits, per-model tables and figures."""
import json

import pytest

from conftest import ROOT
from src.evaluate import cost_table, load_runs, mock_answers, read_jsonl, score_all
from src.llm import LLM, APILLM, _meta, make_llm
from src.network import load_case
from src.pricing import cost_usd, model_slug, price, short_name

CASE118 = ROOT / "data" / "pglib_opf_case118_ieee.m"


# ---- prices -----------------------------------------------------------------
def test_short_name_and_price_of_dated_ids():
    assert short_name("gpt-5-nano-2025-08-07") == "gpt-5-nano"
    assert price("gpt-5-nano-2025-08-07") == price("gpt-5-nano") == (0.05, 0.005, 0.40)
    assert price("gpt-6-luna-preview") == price("gpt-6-luna")
    assert price("some-unknown-model") is None


def test_cost_counts_cached_input_at_the_cached_price():
    # 1M input of which 0.5M cached, 1M output, gpt-6.1-terra: 0.5*0.50 + 0.5*0.025 + 2.50
    assert cost_usd("gpt-6.1-terra", 1_000_000, 1_000_000, 500_000) == pytest.approx(2.7625)
    assert cost_usd("gpt-6.1-terra", 1000, 0, None) == pytest.approx(0.0005)
    assert cost_usd("gpt-oss:20b", 10_000, 10_000, backend="ollama") == 0.0
    assert cost_usd("unknown", 10, 10) is None


def test_pilot_spend_matches_dashboard_scale():
    """The 500 logged pilot calls cost about 9 cents at gpt-5-nano prices."""
    import spend_report
    rows = spend_report.collect()
    key = ("case30", "api", "gpt-5-nano")
    if key not in rows:
        pytest.skip("no pilot raw logs")
    assert rows[key]["calls"] == 500
    assert rows[key]["cost"] == pytest.approx(0.722861 * 0.05 + 0.133817 * 0.40, rel=1e-3)


def test_model_slug():
    assert model_slug("gpt-oss:20b") == "gpt-oss-20b"
    assert model_slug("gpt-6.1-terra") == "gpt-6.1-terra"


# ---- backends ---------------------------------------------------------------
def test_make_llm_passes_the_model(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-test-not-real-0000")
    assert make_llm("api", model="gpt-6-luna").model == "gpt-6-luna"
    assert make_llm("ollama", model="gpt-oss:20b").model == "gpt-oss:20b"


def test_api_reports_cached_tokens(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-test-not-real-0000")

    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"model": "gpt-6-luna", "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 3000, "completion_tokens": 200,
                              "prompt_tokens_details": {"cached_tokens": 2048}}}

    monkeypatch.setattr("src.llm._post_with_retry", lambda url, h, p: (R(), None))
    _, meta = APILLM(model="gpt-6-luna").complete([{"role": "user", "content": "x"}])
    assert (meta["tokens_in"], meta["tokens_out"], meta["tokens_cached"]) == (3000, 200, 2048)


# ---- run_all with several models ----------------------------------------------
class FakeAPI(LLM):
    """Answers like the mock but reports API tokens, so costs are counted."""
    name = "api"

    def __init__(self, answers, model, error=None):
        self.answers, self.model, self.error = answers, model, error

    def complete(self, messages, request_id=None):
        if self.error:
            return "", _meta(self.model, 0.1, error=self.error)
        return self.answers[request_id], _meta(self.model, 0.1, 4000, 300, tcached=2000)


@pytest.fixture
def bench118(tmp_path):
    import make_worksheet as mw
    rows = mw.ROWS_118[:3] + mw.ROWS_118[-2:]
    reqs, truth = [], []
    for i, (group, scen, _s, edits, probe) in enumerate(rows, start=1):
        rid = f"T{i:02d}"
        reqs.append({"id": rid, "group": group, "text": f"test stand-in {rid}"})
        item = {"id": rid, "refuse": group == "impossible", "edits": edits, "note": scen}
        if probe:
            item["probe_edits"] = probe
        truth.append(item)
    rp, tp = tmp_path / "requests.jsonl", tmp_path / "truth.jsonl"
    rp.write_text("".join(json.dumps(r) + "\n" for r in reqs))
    tp.write_text("".join(json.dumps(t) + "\n" for t in truth))
    return rp, tp, truth


def _run(monkeypatch, tmp_path, bench, extra, error=None):
    import run_all
    rp, tp, truth = bench
    net = load_case(str(CASE118))
    monkeypatch.setattr(run_all, "CASE", CASE118)
    monkeypatch.setattr(run_all, "make_llm",
                        lambda backend, answers=None, model=None: FakeAPI(mock_answers(net, truth, 2), model, error))
    monkeypatch.setattr("sys.argv", ["x", "--case", "118", "--backend", "api", "--mode", "2", "--all",
                                     "--requests", str(rp), "--truth", str(tp), "--out-dir", str(tmp_path / "out"),
                                     *extra])
    run_all.main()


def test_each_model_gets_its_own_files_and_costs(monkeypatch, tmp_path, bench118, capsys):
    _run(monkeypatch, tmp_path, bench118, ["--models", "gpt-5-nano,gpt-6-luna"])
    runs = tmp_path / "out" / "runs"
    assert sorted(p.name for p in runs.iterdir()) == ["api-gpt-5-nano_m2_r1.jsonl", "api-gpt-6-luna_m2_r1.jsonl"]
    assert sorted(p.name for p in (tmp_path / "out" / "raw").iterdir()) == sorted(p.name for p in runs.iterdir())
    rec = read_jsonl(runs / "api-gpt-6-luna_m2_r1.jsonl")[0]
    assert rec["model"] == "gpt-6-luna" and rec["tokens_cached"] == 2000
    assert rec["cost_usd"] == pytest.approx(cost_usd("gpt-6-luna", 4000, 300, 2000))
    assert "this run spent $" in capsys.readouterr().out


def test_max_spend_stops_the_run(monkeypatch, tmp_path, bench118, capsys):
    one = cost_usd("gpt-6.1-terra", 4000, 300, 2000)
    _run(monkeypatch, tmp_path, bench118, ["--models", "gpt-6.1-terra", "--max-spend", str(one * 2.5)])
    recs = read_jsonl(tmp_path / "out" / "runs" / "api-gpt-6.1-terra_m2_r1.jsonl")
    assert len(recs) == 3                       # stops before the 4th request
    assert "stopped: spent" in capsys.readouterr().out


def test_max_spend_needs_a_price(monkeypatch, tmp_path, bench118):
    with pytest.raises(SystemExit, match="no price"):
        _run(monkeypatch, tmp_path, bench118, ["--models", "mystery-model", "--max-spend", "1"])


def test_client_error_stops_without_recording(monkeypatch, tmp_path, bench118):
    with pytest.raises(SystemExit, match="refused the call"):
        _run(monkeypatch, tmp_path, bench118, ["--models", "gpt-6-luna"], error="HTTP 404: model not found")
    path = tmp_path / "out" / "runs" / "api-gpt-6-luna_m2_r1.jsonl"
    assert not path.exists() or read_jsonl(path) == []


def test_no_models_keeps_pilot_file_names(monkeypatch, tmp_path, bench118):
    _run(monkeypatch, tmp_path, bench118, [])
    assert [p.name for p in (tmp_path / "out" / "runs").iterdir()] == ["api_m2_r1.jsonl"]


# ---- evaluation and figures ---------------------------------------------------
def test_tables_and_figures_per_model(monkeypatch, tmp_path, bench118):
    _run(monkeypatch, tmp_path, bench118, ["--models", "gpt-5-nano,gpt-6-luna"])
    _, tp, truth = bench118
    net = load_case(str(CASE118))
    recs = load_runs(tmp_path / "out" / "runs")
    assert {r["series"] for r in recs} == {"api-gpt-5-nano", "api-gpt-6-luna"}
    df = score_all(recs, truth, net)
    ct = cost_table(df).set_index("series")
    assert ct.loc["api-gpt-6-luna", "decisions"] == 5
    assert ct.loc["api-gpt-6-luna", "cost_usd"] == pytest.approx(5 * cost_usd("gpt-6-luna", 4000, 300, 2000), abs=1e-6)

    import make_figures as mf
    monkeypatch.setattr(mf, "FIG", tmp_path / "fig")
    monkeypatch.setattr(mf, "CASE", CASE118)
    monkeypatch.setattr(mf, "RESULTS", tmp_path / "out")
    monkeypatch.setattr("sys.argv", ["x", "--truth", str(tp), "--runs", str(tmp_path / "out" / "runs")])
    mf.main()
    names = {p.name for p in (tmp_path / "fig").iterdir()}
    assert {"a_feasibility_accuracy_api-gpt-6-luna.png", "d_model_comparison.png", "d_model_comparison.csv"} <= names


def test_rebuild_detects_prompt_version():
    from rebuild_runs import logged_prompt_version
    from src.agent import system_prompt_edits
    net = load_case(str(CASE118))
    for v in ("v1", "v2"):
        assert logged_prompt_version([{"prompt": [{"role": "system", "content": system_prompt_edits(net, v)}]}]) == v
