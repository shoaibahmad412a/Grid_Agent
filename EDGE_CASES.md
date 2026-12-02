# Edge cases: 30 near-boundary requests on the IEEE 118-bus grid

The main 118-bus benchmark (R01–R60) mostly sits far from the feasibility
limits. A reviewer could say the agent never has to find a boundary. The edge
set H01–H30 answers that. Every request sits within about 1–2% of a limit,
on one side of it or the other. All 30 were checked with the repo's own DC-OPF
(`src/dcopf.py`) and checker (`src/checker.py`).

| category | ids | what it tests | feasible / refuse |
|---|---|---|---|
| twin | H01–H12 (pairs P1–P6) | two nearly identical requests: one just feasible, one just infeasible (load rise, radial and meshed line derate, unit cap with a neighbour out, adequacy margin) | 6 / 6 |
| islanding | H13–H18 | an outage that leaves a bus on its last connection vs one that cuts it off (R8) | 3 / 3 |
| combined | H19–H24 | 2–3 changes, each feasible alone, near the limit together | 3 / 3 |
| wording | H25–H30 | parallel circuits named by rating, "reduce by" vs "to", irrelevant detail, MW vs rough percent, a disguised uprate (R5), just above nameplate (R4) | 4 / 2 |

The refusals are proven by R10_INFEASIBLE (8), R8_ISLANDING (3), R9_ADEQUACY,
R5_UPRATE and R4_NAMEPLATE (1 each).

## Files

- `data/case118/edge_worksheet.csv` and `.xlsx`: the 30 rows. They have the
  main worksheet's columns plus `category` and `pair`. The text and notes are
  filled in.
- `scripts/make_edge_worksheet.py`: holds the rows and re-checks every one
  before it writes the worksheet. Feasible rows must solve, and refusal rows
  must fail with the expected rule. Each twin pair must have one feasible and
  one infeasible side, and each change in a combined row must be feasible on
  its own.
- `data/case118/edge_requests.jsonl` and `edge_ground_truth.jsonl`:
  `worksheet_to_benchmark.py --set edge` creates these from the worksheet
  (step 1 below).
- Results: `results/case118/edge/`, with the same layout as the main results
  (`runs/`, `raw/`, `tables/`, `figures/`, one folder per model). They never mix
  with the main set's results.

## The `--set` option

Every script that takes `--case` also takes `--set main|edge`. The default is
`main`, so every earlier command still does exactly what it did before. With
`--set edge`, the requests, ground truth, worksheet and results all move to the
edge files above.

## Extra outputs for the edge set

- `tables/by_category.*`: the usual metrics for each category (twin,
  islanding, combined, wording) and mode.
- `tables/twin_pairs.*`: for each mode, the % of twin pairs where
  - both sides are right (the agent found the boundary),
  - both got a dispatch (it missed that one side is impossible), or
  - both were refused (it was over-cautious on the feasible side).
- Figure e (`e_edge_category_heatmap_<series>.png`): success by category,
  split into the feasible side and the refusal side, against mode.
- Figure f (`f_twin_pairs.png`): the twin-pair table as bars, one panel per
  model.

## Run it (PowerShell, from the repo folder)

```powershell
# 1. benchmark files from the worksheet (prints the validator report, expect FLAGS: 0)
python scripts/worksheet_to_benchmark.py --case 118 --set edge
python scripts/estimate_cost.py --case 118 --set edge

# 2. the four models, one at a time (3 repeats, all modes), and the rules baseline
python scripts/run_all.py --case 118 --set edge --modes all --backend api --models gpt-5-nano --all --repeats 3 --max-spend 0.25
python scripts/run_all.py --case 118 --set edge --modes all --backend api --models gpt-6-luna --all --repeats 3 --max-spend 0.25
python scripts/run_all.py --case 118 --set edge --modes all --backend api --models gpt-6.1-terra --all --repeats 3 --max-spend 1.60
python scripts/run_all.py --case 118 --set edge --modes all --backend api --models gpt-6.2-sol --all --repeats 3
python scripts/run_all.py --case 118 --set edge --modes 2,3,4 --backend rules --all

# 3. tables, figures and AC check per model, then all models together
foreach ($m in "gpt-5-nano", "gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol") {
  python scripts/evaluate_runs.py --case 118 --set edge --model $m
  python scripts/make_figures.py  --case 118 --set edge --model $m
  python scripts/ac_check.py      --case 118 --set edge --model $m
}
python scripts/evaluate_runs.py --case 118 --set edge
python scripts/make_figures.py  --case 118 --set edge
python scripts/ac_check.py      --case 118 --set edge
python scripts/export_failures.py --case 118 --set edge
```

The run is resume-safe. If it stops, run the same command again and it skips
the requests that are already done.
