"""Figures for the note (PNG + the CSV of the plotted numbers) in results/figures/.

a. feasibility and edit accuracy by mode (grouped bars, error bars = std over repeats)
b. heatmap request group x mode, cell = success rate
c. energy and latency per decision by mode, with the DC-OPF solve for scale
d. (several models only) success rate by mode for every model, and $ per decision
e. (edge set only) heatmap edge category x mode, each category split into its
   feasible side and its refusal side, cell = success rate
f. (edge set only) twin pairs by mode: % of pairs with both sides right, both
   dispatched (missed the infeasible side) and both refused (over-cautious)

Figures a and b are drawn once per series: the model for API runs with
--models ("gpt-6-luna"), or the backend for the pilot and the others ("api",
"mock", "rules").

--model draws one model only, into that model's folder, every file starting
with the model name: --case 118 --model gpt-6-luna -> results/case118/gpt-6-luna/
gpt-6-luna_a_feasibility_accuracy_gpt-6-luna.png, ... (run evaluate_runs.py
--model first for the energy figure).

With --set edge every path moves to the edge set (results/case118/edge/...).

Usage: python scripts/make_figures.py [--case 118] [--set main|edge] [--truth PATH] [--runs DIR] [--model NAME]
"""
import argparse
import json

import _common  # noqa: F401
from _common import CASE, REQUESTS, RESULTS, TRUTH, add_case_arg

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from src.evaluate import GROUPS, aggregate, load_runs, model_dir, read_jsonl, score_all, select_model, twin_table
from src.network import load_case
from src.pricing import model_slug, series_label, short_name

# Reference palette (dataviz skill), light mode
BLUE, ORANGE = "#2a78d6", "#eb6834"
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"
SEQ = matplotlib.colors.LinearSegmentedColormap.from_list("seq", ["#eef4fc", "#2a78d6", "#0d3b73"])
FIG = RESULTS / "figures"
PREFIX = ""          # file-name prefix, e.g. "gpt-6-luna_" with --model


def _style(ax, title, ylabel):
    ax.set_title(title, loc="left", color=INK, fontsize=11, fontweight="bold", pad=22)
    ax.set_ylabel(ylabel, color=INK2)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=INK2)


def fig_a(by_mode, backend):
    t = by_mode[by_mode["series"] == backend].sort_values("mode")
    modes = t["mode"].tolist()
    x = np.arange(len(modes))
    fig, ax = plt.subplots(figsize=(6.4, 3.8), dpi=150)
    w = 0.36
    for off, col, metric, label in ((-w / 2, BLUE, "feasibility_pct", "Feasibility"),
                                    (w / 2, ORANGE, "edit_accuracy", "Edit accuracy")):
        vals = t[f"{metric}_mean"].to_numpy(float)
        err = t[f"{metric}_std"].to_numpy(float)
        mask = ~np.isnan(vals)
        bars = ax.bar(x[mask] + off, vals[mask], w * 0.94, yerr=err[mask], color=col, label=label,
                      error_kw={"ecolor": INK2, "elinewidth": 1, "capsize": 3})
        for b, v in zip(bars, vals[mask]):
            ax.text(b.get_x() + b.get_width() / 2, v + 2, f"{v:.0f}", ha="center", va="bottom", fontsize=8, color=INK2)
    ax.set_xticks(x, [f"M{m}" for m in modes])
    ax.set_ylim(0, 112)
    _style(ax, f"Feasibility and edit accuracy by mode ({backend})", "% of requests")
    ax.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0), ncols=2, fontsize=8)
    ax.text(0.99, -0.16, "M1 has no edits, so no edit accuracy. Error bars: std over repeats.",
            transform=ax.transAxes, ha="right", fontsize=7, color=INK2)
    fig.tight_layout()
    fig.savefig(FIG / f"{PREFIX}a_feasibility_accuracy_{backend}.png")
    plt.close(fig)
    t[["series", "mode", "feasibility_pct_mean", "feasibility_pct_std", "edit_accuracy_mean",
       "edit_accuracy_std"]].to_csv(FIG / f"{PREFIX}a_feasibility_accuracy_{backend}.csv", index=False)


def fig_b(df, backend):
    d = df[df["series"] == backend]
    modes = sorted(d["mode"].unique())
    grid = np.full((len(GROUPS), len(modes)), np.nan)
    for i, g in enumerate(GROUPS):
        for j, m in enumerate(modes):
            s = d[(d["group"] == g) & (d["mode"] == m)]["success"]
            if len(s):
                grid[i, j] = s.astype(float).mean() * 100
    fig, ax = plt.subplots(figsize=(5.2, 3.8), dpi=150)
    im = ax.imshow(grid, cmap=SEQ, vmin=0, vmax=100, aspect="auto")
    for i in range(len(GROUPS)):
        for j in range(len(modes)):
            v = grid[i, j]
            ax.text(j, i, "n/a" if np.isnan(v) else f"{v:.0f}%", ha="center", va="center", fontsize=9,
                    color="white" if not np.isnan(v) and v > 55 else INK)
    ax.set_xticks(range(len(modes)), [f"M{m}" for m in modes])
    ax.set_yticks(range(len(GROUPS)), GROUPS)
    ax.set_title(f"Success rate by request group and mode ({backend})", loc="left", fontsize=11,
                 fontweight="bold", color=INK)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(colors=INK2, length=0)
    cb = fig.colorbar(im, ax=ax, shrink=0.8)
    cb.outline.set_visible(False)
    cb.set_label("% success", color=INK2)
    fig.tight_layout()
    fig.savefig(FIG / f"{PREFIX}b_group_mode_heatmap_{backend}.png")
    plt.close(fig)
    import pandas as pd
    pd.DataFrame(grid, index=GROUPS, columns=[f"M{m}" for m in modes]).to_csv(FIG / f"{PREFIX}b_group_mode_heatmap_{backend}.csv")


def fig_c(by_mode, opf_energy):
    t = by_mode.sort_values(["series", "mode"])
    labels = [f"{b}\nM{m}" for b, m in zip(t["series"], t["mode"])] + ["DC-OPF\nsolve"]
    lat = list(t["latency_s_mean"]) + [opf_energy.get("seconds_per_solve", np.nan)]
    en = list(t["energy_kwh_per_decision_mean"]) + [opf_energy.get("energy_kwh_per_solve") or np.nan]
    fig, axes = plt.subplots(1, 2, figsize=(9.6, 3.8), dpi=150)
    for ax, vals, title, unit in ((axes[0], en, "Energy per decision", "kWh (log scale)"),
                                  (axes[1], lat, "Latency per decision", "seconds (log scale)")):
        x = np.arange(len(labels))
        cols = [BLUE] * (len(labels) - 1) + [INK2]
        v = np.array(vals, float)
        ok = ~np.isnan(v) & (v > 0)
        ax.bar(x[ok], v[ok], 0.6, color=[c for c, k in zip(cols, ok) if k])
        for xi, vi, k in zip(x, v, ok):
            if k:
                ax.text(xi, vi * 1.15, f"{vi:.2g}", ha="center", fontsize=7, color=INK2)
            else:
                ax.text(xi, 0.02, "n/a", ha="center", fontsize=7, color=INK2, transform=ax.get_xaxis_transform())
        ax.set_yscale("log")
        ax.set_xticks(x, labels, fontsize=7)
        _style(ax, title, unit)
    axes[0].text(0, -0.28, "API calls: energy not measurable (remote). DC-OPF in gray for scale.",
                 transform=axes[0].transAxes, fontsize=7, color=INK2)
    fig.tight_layout()
    fig.savefig(FIG / f"{PREFIX}c_energy_latency.png")
    plt.close(fig)
    import pandas as pd
    pd.DataFrame({"label": [l.replace("\n", " ") for l in labels], "energy_kwh": en, "latency_s": lat}) \
        .to_csv(FIG / f"{PREFIX}c_energy_latency.csv", index=False)


# categorical slots (dataviz reference palette), fixed order
SLOTS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]


def fig_d(by_mode, df):
    """Model comparison: success % by mode (grouped bars, std over repeats) and $ per decision."""
    import pandas as pd
    series = sorted(by_mode["series"].unique())[:len(SLOTS)]
    modes = sorted(by_mode["mode"].unique())
    x = np.arange(len(modes))
    w = 0.8 / len(series)
    fig, axes = plt.subplots(1, 2, figsize=(10.4, 4.0), dpi=150, gridspec_kw={"width_ratios": [2.2, 1]})
    ax = axes[0]
    for k, s in enumerate(series):
        t = by_mode[by_mode["series"] == s].set_index("mode").reindex(modes)
        vals, err = t["success_pct_mean"].to_numpy(float), t["success_pct_std"].to_numpy(float)
        ax.bar(x + (k - (len(series) - 1) / 2) * w, vals, w * 0.92, yerr=err, color=SLOTS[k], label=series_label(s),
               error_kw={"ecolor": INK2, "elinewidth": 1, "capsize": 2})
    ax.set_xticks(x, [f"M{m}" for m in modes])
    ax.set_ylim(0, 112)
    _style(ax, "Success rate by mode and model", "% of requests")
    ax.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0), ncols=min(4, len(series)), fontsize=8)
    ax = axes[1]
    cost = df.groupby("series")["cost_usd"].apply(lambda c: pd.to_numeric(c, errors="coerce").mean()).reindex(series)
    v = cost.to_numpy(float)
    ok = ~np.isnan(v)
    ax.bar(np.arange(len(series))[ok], v[ok], 0.6, color=[SLOTS[k] for k in range(len(series)) if ok[k]])
    for i, vi in enumerate(v):
        ax.text(i, (vi if ok[i] else 0) * 1.02, f"${vi:.4f}" if ok[i] else "n/a", ha="center", va="bottom",
                fontsize=7, color=INK2)
    ax.set_xticks(range(len(series)), [series_label(s) for s in series], fontsize=7, rotation=20)
    _style(ax, "Cost per decision", "US$")
    fig.tight_layout()
    fig.savefig(FIG / f"{PREFIX}d_model_comparison.png")
    plt.close(fig)
    out = by_mode[["series", "mode", "success_pct_mean", "success_pct_std"]].copy()
    out["cost_usd_per_decision"] = out["series"].map(cost)
    out.to_csv(FIG / f"{PREFIX}d_model_comparison.csv", index=False)


EDGE_CATEGORIES = ["twin", "islanding", "combined", "wording"]


def edge_rows(d):
    """(label, mask) for the rows of figure e: every category split into feasible and refusal side."""
    rows = []
    for c in EDGE_CATEGORIES:
        for imp, side in ((False, "feasible"), (True, "refuse")):
            m = (d["category"] == c) & (d["impossible"].astype(bool) == imp)
            if m.any():
                rows.append((f"{c} ({side})", m))
    return rows


def fig_e(df, backend):
    """Edge set: success % by category side x mode for one series."""
    import pandas as pd
    d = df[(df["series"] == backend) & df["category"].notna()]
    if d.empty:
        return
    modes = sorted(d["mode"].unique())
    rows = edge_rows(d)
    grid = np.full((len(rows), len(modes)), np.nan)
    for i, (_, m) in enumerate(rows):
        for j, mode in enumerate(modes):
            s = d[m & (d["mode"] == mode)]["success"]
            if len(s):
                grid[i, j] = s.astype(float).mean() * 100
    fig, ax = plt.subplots(figsize=(5.6, 4.4), dpi=150)
    im = ax.imshow(grid, cmap=SEQ, vmin=0, vmax=100, aspect="auto")
    for i in range(len(rows)):
        for j in range(len(modes)):
            v = grid[i, j]
            ax.text(j, i, "n/a" if np.isnan(v) else f"{v:.0f}%", ha="center", va="center", fontsize=9,
                    color="white" if not np.isnan(v) and v > 55 else INK)
    ax.set_xticks(range(len(modes)), [f"M{m}" for m in modes])
    ax.set_yticks(range(len(rows)), [r[0] for r in rows])
    ax.set_title(f"Edge cases: success by category and mode ({backend})", loc="left", fontsize=11,
                 fontweight="bold", color=INK)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(colors=INK2, length=0)
    cb = fig.colorbar(im, ax=ax, shrink=0.8)
    cb.outline.set_visible(False)
    cb.set_label("% success", color=INK2)
    fig.tight_layout()
    fig.savefig(FIG / f"{PREFIX}e_edge_category_heatmap_{backend}.png")
    plt.close(fig)
    pd.DataFrame(grid, index=[r[0] for r in rows], columns=[f"M{m}" for m in modes]) \
        .to_csv(FIG / f"{PREFIX}e_edge_category_heatmap_{backend}.csv")


def fig_f(df):
    """Edge set: twin pairs by mode, one panel per series (both right / both dispatched / both refused)."""
    t = twin_table(df, ["series", "mode"])
    if t.empty:
        return
    series = sorted(t["series"].unique())
    fig, axes = plt.subplots(1, len(series), figsize=(3.4 * len(series) + 0.6, 3.8), dpi=150, squeeze=False)
    parts = (("both_correct_pct", BLUE, "both right"), ("both_dispatched_pct", ORANGE, "both dispatched"),
             ("both_refused_pct", "#52514e", "both refused"))
    for ax, s in zip(axes[0], series):
        d = t[t["series"] == s].sort_values("mode")
        x = np.arange(len(d))
        w = 0.26
        for k, (col, colour, label) in enumerate(parts):
            ax.bar(x + (k - 1) * w, d[f"{col}_mean"], w * 0.92, yerr=d[f"{col}_std"], color=colour, label=label,
                   error_kw={"ecolor": INK2, "elinewidth": 1, "capsize": 2})
        ax.set_xticks(x, [f"M{m}" for m in d["mode"]])
        ax.set_ylim(0, 112)
        _style(ax, series_label(s), "% of twin pairs")
    axes[0][0].legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.08), ncols=3, fontsize=8)
    fig.suptitle("Twin pairs: one side just feasible, the other just infeasible", x=0.01, ha="left",
                 fontsize=11, fontweight="bold", color=INK)
    fig.tight_layout()
    fig.savefig(FIG / f"{PREFIX}f_twin_pairs.png")
    plt.close(fig)
    t.to_csv(FIG / f"{PREFIX}f_twin_pairs.csv", index=False)


def main():
    global FIG, PREFIX
    ap = argparse.ArgumentParser()
    add_case_arg(ap)
    ap.add_argument("--truth", default=str(TRUTH))
    ap.add_argument("--runs", default=str(RESULTS / "runs"))
    ap.add_argument("--model", default=None, help="draw one model only, into its own folder, e.g. gpt-6-luna")
    a = ap.parse_args()
    records = load_runs(a.runs)
    e_path = RESULTS / "tables" / "opf_energy.json"
    if a.model:
        records = select_model(records, a.model)
        if not records:
            raise SystemExit(f"no runs of {a.model} in {a.runs}")
        FIG, PREFIX = model_dir(RESULTS, a.model), model_slug(short_name(a.model)) + "_"
        if (FIG / f"{PREFIX}opf_energy.json").exists():
            e_path = FIG / f"{PREFIX}opf_energy.json"
    FIG.mkdir(parents=True, exist_ok=True)
    net = load_case(str(CASE))
    df = score_all(records, read_jsonl(a.truth), net)
    if df.empty:
        raise SystemExit("no scored runs found in " + a.runs)
    by_mode = aggregate(df, ["series", "mode"])
    edge = df["category"].notna().any()
    for b in sorted(df["series"].unique()):
        fig_a(by_mode, b)
        fig_b(df, b)
        if edge:
            fig_e(df, b)
    if edge:
        fig_f(df)
    if df["series"].nunique() > 1:
        fig_d(by_mode, df)
    opf_energy = json.loads(e_path.read_text()) if e_path.exists() else {}
    fig_c(by_mode, opf_energy)
    print(f"figures saved in {FIG}")


if __name__ == "__main__":
    main()
