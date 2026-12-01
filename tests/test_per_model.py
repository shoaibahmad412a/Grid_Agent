"""One model at a time: the three study models, model-first run names, one results folder per model."""
import runpy

import pytest

from conftest import ROOT
from src.evaluate import load_runs, model_dir, select_model
from src.pricing import PRICES, STUDY_MODELS, backend_of, price, series_label
from test_step8 import CASE118, _run, bench118  # noqa: F401  (bench118 is a fixture)


def test_three_study_models_with_prices():
    assert STUDY_MODELS == ("gpt-5-nano", "gpt-6-luna", "gpt-6.1-terra")
    assert all(price(m) for m in STUDY_MODELS)
    assert set(PRICES) == set(STUDY_MODELS)          # gpt-6.2-sol is no longer listed


def test_list_models_marks_the_study_models():
    from list_models import study_check
    got = study_check(["gpt-5-nano-2025-08-07", "gpt-6-luna", "gpt-4o"])
    assert got == {"gpt-5-nano": True, "gpt-6-luna": True, "gpt-6.1-terra": False}


def test_backend_and_label_of_series():
    assert backend_of("gpt-6-luna") == backend_of("gpt-6.1-terra") == "api"
    assert backend_of("api") == backend_of("api-gpt-6-luna") == "api"
    assert backend_of("rules") == "rules" and backend_of("mock") == "mock"
    assert backend_of("ollama-gpt-oss-20b") == "ollama"
    assert series_label("api-gpt-6-luna") == series_label("gpt-6-luna") == "gpt-6-luna"
    assert series_label("rules") == "rules"


def test_model_dir():
    assert model_dir(ROOT / "results" / "case118", "gpt-6-luna-2026-10-01") == ROOT / "results" / "case118" / "gpt-6-luna"


def test_pilot_api_files_count_as_gpt_5_nano():
    recs = load_runs(ROOT / "results" / "runs")
    if not recs:
        pytest.skip("no pilot runs")
    nano = select_model(recs, "gpt-5-nano")
    assert len(nano) == 480 and {r["series"] for r in nano} == {"api"}
    assert select_model(recs, "gpt-6-luna") == []


def test_one_model_after_another(monkeypatch, tmp_path, bench118):
    """Run gpt-5-nano, then gpt-6-luna; each gets files that start with its name, and its own folder."""
    _run(monkeypatch, tmp_path, bench118, ["--models", "gpt-5-nano"])
    _run(monkeypatch, tmp_path, bench118, ["--models", "gpt-6-luna"])
    out = tmp_path / "out"
    assert sorted(p.name for p in (out / "runs").iterdir()) == ["gpt-5-nano_m2_r1.jsonl", "gpt-6-luna_m2_r1.jsonl"]
    assert sorted(p.name for p in (out / "raw").iterdir()) == ["gpt-5-nano_m2_r1.jsonl", "gpt-6-luna_m2_r1.jsonl"]
    _, tp, _ = bench118
    import _common
    monkeypatch.setattr(_common, "CASE", CASE118)       # the scripts read the grid from _common

    # tables of one model, in its own folder, every file starting with the model name
    folder = tmp_path / "gpt-6-luna"
    monkeypatch.setattr("sys.argv", ["x", "--case", "118", "--runs", str(out / "runs"), "--truth", str(tp),
                                     "--model", "gpt-6-luna", "--out", str(folder), "--no-energy"])
    runpy.run_path(str(ROOT / "scripts" / "evaluate_runs.py"), run_name="__main__")
    names = {p.name for p in folder.iterdir()}
    assert {"gpt-6-luna_by_mode.md", "gpt-6-luna_by_group.md", "gpt-6-luna_scored.csv", "gpt-6-luna_cost.md"} <= names
    assert all(n.startswith("gpt-6-luna_") for n in names)
    by_mode = (folder / "gpt-6-luna_by_mode.csv").read_text()
    assert "gpt-6-luna" in by_mode and "gpt-5-nano" not in by_mode

    # without --model: the comparison of both
    both = tmp_path / "all"
    monkeypatch.setattr("sys.argv", ["x", "--case", "118", "--runs", str(out / "runs"), "--truth", str(tp),
                                     "--out", str(both), "--no-energy"])
    runpy.run_path(str(ROOT / "scripts" / "evaluate_runs.py"), run_name="__main__")
    text = (both / "by_mode.csv").read_text()
    assert "gpt-6-luna" in text and "gpt-5-nano" in text

    # figures of one model go to <results>/<model>/ with the same prefix
    import make_figures as mf
    monkeypatch.setattr(mf, "CASE", CASE118)
    monkeypatch.setattr(mf, "RESULTS", out)
    monkeypatch.setattr(mf, "FIG", tmp_path / "unused")
    monkeypatch.setattr(mf, "PREFIX", "")
    monkeypatch.setattr("sys.argv", ["x", "--truth", str(tp), "--runs", str(out / "runs"), "--model", "gpt-6-luna"])
    mf.main()
    figs = {p.name for p in (out / "gpt-6-luna").iterdir()}
    assert "gpt-6-luna_a_feasibility_accuracy_gpt-6-luna.png" in figs
    assert all(n.startswith("gpt-6-luna_") for n in figs)

    # spend report reads the new names as API calls of each model
    import spend_report
    rows = spend_report.collect(out)
    assert {k[1:] for k in rows} == {("api", "gpt-5-nano"), ("api", "gpt-6-luna")}


def test_ac_check_of_one_model(monkeypatch, tmp_path, bench118):
    import ac_check
    _run(monkeypatch, tmp_path, bench118, ["--models", "gpt-5-nano,gpt-6-luna"])
    _, tp, _ = bench118
    folder = tmp_path / "ac"
    monkeypatch.setattr(ac_check, "CASE", CASE118)
    monkeypatch.setattr("sys.argv", ["x", "--runs", str(tmp_path / "out" / "runs"), "--truth", str(tp),
                                     "--model", "gpt-6-luna", "--out", str(folder)])
    ac_check.main()
    assert sorted(p.name for p in folder.iterdir()) == ["gpt-6-luna_ac_by_mode.csv", "gpt-6-luna_ac_by_mode.md",
                                                       "gpt-6-luna_ac_scored.csv"]
    text = (folder / "gpt-6-luna_ac_by_mode.csv").read_text()
    assert "gpt-6-luna" in text and "gpt-5-nano" not in text and "reference" in text


def test_unknown_model_is_flagged(monkeypatch, tmp_path, bench118, capsys):
    _run(monkeypatch, tmp_path, bench118, ["--models", "gpt-4o"])
    assert "not one of the study models" in capsys.readouterr().out
