# Extension: IEEE 118-bus grid (Step 7)

The pilot ran on the IEEE 30-bus grid. This step adds the IEEE 118-bus grid
(PGLib-OPF `pglib_opf_case118_ieee`) so the study can be repeated on a larger
system and with more models. The 30-bus study is unchanged and still runs
exactly as before.

## Keeping the 30-bus pilot intact

- The branch `archive/pilot-30bus-v1` keeps the code exactly as it was when the
  pilot results were produced (`git checkout archive/pilot-30bus-v1`).
- On the current code, `--case 30` is the default for every script, and it reads
  and writes the same files as before (`data/`, `results/`).
- The 30-bus runs use prompt `v1` by default: the pilot prompt, word for word,
  with the same SHA as in the pilot run files (`b673214ae16d` for Modes 2–4 and
  `1ea6c544711b` for Mode 1). A test checks this.

## The 118-bus grid

| | 30-bus | 118-bus |
|---|---|---|
| Buses / generators / branches | 30 / 6 / 41 | 118 / 54 / 186 |
| Load / capacity (MW) | 283.4 / 363 | 4,242 / 6,515 |
| Base DC-OPF cost ($/h) | 7,504 | 93,133 |
| Lines at their limit in the base case | L1 | L106 (49–69), L163 (100–103) |
| Grid description in the prompt | ~400 tokens | ~2,100 tokens |

Many 118-bus "generators" are synchronous condensers (Pmax = 0 MW). The grid
description marks them, and asking one of them for MW is one of the impossible
requests.

## What changed in the code

- `--case 30|118` on every script. The 118-bus files live in their own folders:
  `data/case118/` (worksheet, requests, ground truth) and `results/case118/`.
- The prompts take the grid name and id ranges from the loaded grid, so
  nothing in `src/agent.py` is tied to 30-bus.
- Prompt `v2` (default for 118-bus) adds one rule: the ids in the schema and
  examples are placeholders. In the pilot, 5 of the 6 false refusals came from
  the model reading the `scale_cost` example's "G3" as the only generator whose
  cost could change. Choose with `run_all.py --prompt v1|v2`. Every run record
  now stores `prompt_version`.
- `make_worksheet.py --case 118` writes 60 checked scenarios, as CSV and as an
  Excel copy (`benchmark_worksheet.xlsx`): 14 outage, 18 gen, 12 load,
  7 combined and 9 impossible. The impossible ones cover R2, R4, R5, R8, R9
  and R10. `worksheet_to_benchmark.py` reads whichever of the two files was
  saved last.

## How the 118-bus cases were picked (Shoaib's name rule)

- **Lines:** L47, L78, L81 and L89, plus each letter of SHOAIB × 5:
  S=19 → L95, H=8 → L40, O=15 → L75, A=1 → L5, I=9 → L45, B=2 → L10.
  Each one is out alone, and four "storm" cases take two out together.
- **Generators:** each letter of SHOAIB AHMAD by its alphabet position, counted
  along the 19 units that produce power. This rule skips the synchronous
  condensers, whose outage changes nothing. It gives S=G51, H=G22, O=G39, A=G5,
  I=G25, B=G6, M=G30, D=G12. The cases take 1, 2 or 3 units out at a time.
- **Kept realistic:** cases with no feasible answer become refusal cases. These
  are G5 alone, G6+G30+G12, and all 8 name units out, which leaves 3,666 MW
  for a 4,242 MW load. The other 8-unit sets would have filled the benchmark
  with impossible cases, so they were dropped. The load changes stay within
  ±30%.
- **Cost effect:** the chosen lines are lightly loaded, so taking them out
  changes the cost by under 0.1%. The generator cases change it by up to +7.6%.
- `scripts/estimate_cost.py` estimates the API cost before a run. It is
  calibrated on the pilot's logged calls; re-predicting the pilot gives 754k
  input and 134k output tokens, against the 723k and 134k actually logged.
- `tests/test_step7.py` adds 13 tests, for 114 in total. On the 118-bus grid
  they check that our DC-OPF matches pandapower and that a mock run of
  Modes 1–4 scores 100%.

## Workflow for the 118-bus benchmark

```bash
python scripts/scenario_table.py --case 118          # what every single change does (reference)
python scripts/make_worksheet.py --case 118          # data/case118/benchmark_worksheet.csv
# -> Shoaib writes the `text` and `note` columns (human-only, as in the pilot).
#    More rows can be added: copy a row, change the edits, give it a new id.
python scripts/worksheet_to_benchmark.py --case 118  # writes requests.jsonl + ground_truth.jsonl, validates
python scripts/estimate_cost.py --case 118 --budget 5
python scripts/run_all.py --case 118 --modes all --backend api --ids R01,R02 --repeats 1   # small trial first
python scripts/run_all.py --case 118 --modes all --backend api --all --repeats 3
python scripts/evaluate_runs.py --case 118
python scripts/make_figures.py --case 118
python scripts/export_failures.py --case 118
```

## Step 8: several models

- The study's three models are listed once, in `src/pricing.py`
  (`STUDY_MODELS`): gpt-5-nano, gpt-6-luna and gpt-6.1-terra. One API key in
  `.env` serves all three. `python scripts/list_models.py` marks each one OK
  or NOT AVAILABLE for your key.
- `run_all.py --models gpt-6-luna` runs one model. Every file starts with the
  model name: `results/.../runs/gpt-6-luna_m2_r1.jsonl` and the matching raw
  log, so models never overwrite each other. (`--models a,b,c` also works and
  runs them one after the other.) Without `--models`, the pilot naming
  (`api_m2_r1`) and the model in `.env` are used as before.
- **One results folder per model:** add `--model gpt-6-luna` to
  `evaluate_runs.py`, `make_figures.py` and `ac_check.py`. Everything goes
  to `results/case118/gpt-6-luna/`, and every file name starts with
  `gpt-6-luna_`: `_by_mode.md`, `_by_group.md`, `_scored.csv`, `_cost.md`,
  the figures, and `_ac_by_mode.md`. Without `--model`, the scripts compare
  all models together, which is the table and figure d for the paper.
- The code can also run an open-weight model locally with Ollama
  (`--backend ollama --models gpt-oss:20b`, series `ollama-gpt-oss-20b`).
  This study does not use it: only the three OpenAI models are run.
- **Money:**
  - Every record stores `cost_usd`, worked out from its tokens and
    `src/pricing.py`, including OpenAI's cheaper cached-input tokens.
  - The run prints the money spent as it goes.
  - `--max-spend 1.00` stops before the next request once that much has been
    spent. Running the same command again continues where it stopped.
  - A client error from the API (unknown model, bad key, no credit) stops the
    run at once, and that request is not recorded.
  - `python scripts/spend_report.py --since 2026-12-01 --budget 4` totals what
    the logged calls have cost.
- **Tables:**
  - `evaluate_runs.py` adds `tables/cost_by_model.csv/.md` (tokens and $ per
    model).
  - `by_group` gets a model column once there is more than one model.
- **Figures:** `make_figures.py` draws figures a and b per model, plus
  `d_model_comparison.png`, which shows success by mode for every model next
  to $ per decision.
- `LLM_API_EFFORT=low` is sent as `reasoning_effort`. If a model rejects it,
  the run stops at the first request. Then clear `LLM_API_EFFORT` in `.env`
  and run again.

### Running the $4 plan, one model at a time

Estimated cost (`estimate_cost.py`, calibrated on the pilot): on 118-bus,
60 requests x 4 modes x 3 repeats, gpt-5-nano about $0.28, gpt-6-luna $0.24
and gpt-6.1-terra $2.38; on 30-bus, gpt-6-luna $0.07 and gpt-6.1-terra $0.71.
Together about $3.70. Each `--max-spend` below is a little above its
estimate, so a run cannot run away.

```bash
python scripts/list_models.py                    # all three study models should say OK
python scripts/run_all.py --case 118 --modes 2,3,4 --backend rules --all   # free baseline, once

# 1. trial: 2 requests per model, then check the real cost
python scripts/run_all.py --case 118 --modes all --backend api --models gpt-5-nano --ids R01,R51 --max-spend 0.05
python scripts/spend_report.py --since 2026-12-01

# 2. one model, the whole 118-bus run, then its own results folder
python scripts/run_all.py --case 118 --modes all --backend api --models gpt-5-nano --all --repeats 3 --max-spend 0.35
python scripts/evaluate_runs.py --case 118 --model gpt-5-nano
python scripts/make_figures.py --case 118 --model gpt-5-nano
python scripts/ac_check.py --case 118 --model gpt-5-nano
python scripts/spend_report.py --since 2026-12-01

# 3. the next model: the same commands, only the model name changes
#    gpt-6-luna: --max-spend 0.30      gpt-6.1-terra: --max-spend 2.60

# 4. 30-bus comparison with the pilot prompt (gpt-5-nano is the pilot itself)
python scripts/run_all.py --case 30 --modes all --backend api --models gpt-6-luna --all --repeats 3 --max-spend 0.10
python scripts/evaluate_runs.py --case 30 --model gpt-6-luna
#    then gpt-6.1-terra with --max-spend 0.80

# 5. all models together (comparison table, figure d, AC table)
python scripts/evaluate_runs.py --case 118 && python scripts/make_figures.py --case 118
python scripts/ac_check.py --case 118
```

If a run stops (budget or a network error), run the same command again: it
continues where it stopped.

## Step 9: AC check and rule-based baseline

### AC feasibility check

- **What it does:** `src/acpf.py` runs a full AC power flow (pandapower,
  Newton-Raphson) on each dispatch, using the true network after the
  ground-truth edits.
  - Every unit is fixed at its dispatched MW, except the slack unit, which
    picks up the losses.
  - The slack is the same unit as in the DC power flow.
  - A changed load keeps its power factor.
- **What it checks:**
  - Branch loading in MVA (max of the two ends) against RATE_A.
  - Bus voltage against the file's 0.94–1.06 p.u.
  - The slack unit against its Pmin and Pmax.
  - Generator Mvar limits are reported, but a plain power flow does not
    enforce them, so they are not part of the verdict.
- **The reference:** `scripts/ac_check.py` also checks the DC-OPF optimum of
  every doable request.
  - A DC optimum loads its binding lines to exactly 100 % in MW. In AC
    (MVA, with losses) the same lines sit a few percent higher.
  - So, besides strict AC feasibility, each dispatch is compared with that
    reference.
  - "As good as the reference" means all of these hold:
    - the power flow converges;
    - the worst loading is at most 1 point above the reference's;
    - no more voltage violations than the reference;
    - the slack unit stays within its limits whenever it does in the
      reference.
- **Output:** `ac_scored.csv` and `ac_by_mode.csv/.md`.
  - Percentages are of all records on doable requests, so a refusal counts as
    not feasible.
  - The run takes about 12 s for the whole pilot.

### Rule-based baseline

- **What it is:** `src/baseline.py` is a keyword and regex parser (no LLM)
  that writes the same edit JSON as the LLM.
- **How it runs:** `--backend rules` plugs it in, so it goes through the same
  checker, solver, verifier and grading.
  - It cannot write a dispatch, so it has no Mode 1.
  - When the checker rejects its edits (Modes 3–4), it refuses and passes the
    checker's message on.
  - Every run of it costs $0 and gives the same result.
- **How it was written and tested:**
  - Written from the edit schema and generic phrasing.
  - Tested on generic phrases in `tests/test_step9.py`.
  - Not tuned on benchmark results.
- **Caveat:** the 30-bus requests had been read during earlier work. The clean
  test is the 118-bus benchmark, whose text is written after the rules.

### Pilot results (30-bus, gpt-5-nano, 3 repeats; rules 1 run)

The pilot's own tables in `results/tables/` (the laptop originals) are left
unchanged. The Step 9 tables are in `results/tables/step9/`, made by
`evaluate_runs.py --out results/tables/step9 --no-energy` and
`ac_check.py --out results/tables/step9`.

| Series | Mode | DC success % | AC converged % | AC as good as reference % | Strictly AC-feasible % |
|---|---|---|---|---|---|
| gpt-5-nano | M1 (direct MW) | 38.3 | 97.1 | 61.8 | 4.9 |
| gpt-5-nano | M2 | 91.7 | 99.0 | 99.0 | 2.9 |
| gpt-5-nano | M3 | 95.8 | 96.1 | 96.1 | 2.0 |
| gpt-5-nano | M4 | 98.3 | 99.0 | 99.0 | 2.9 |
| rules | M2 | 80.0 | 100 | 91.2 | 2.9 |
| rules | M3 | 90.0 | 100 | 91.2 | 2.9 |
| rules | M4 | 90.0 | 100 | 91.2 | 2.9 |
| DC-OPF optimum | – | – | 100 | 100 | 2.9 |

What it shows:
- **DC optima are not AC-feasible.** On this grid, the DC-OPF optimum itself
  is strictly AC-feasible in only 1 of 34 doable requests. L1 (bus 1–2)
  reaches about 114 % in MVA, and losses are about 19 MW. Any agent that
  plans with a DC model has this ceiling, so the fair AC measure is
  "as good as the reference".
- **On that measure, the solver modes nearly reach the optimum.** M2–M4 score
  96–99 %. M1, where the model writes the MW values itself, scores 62 %.
- **The rules baseline is strong on the pilot.** It reaches 80 % in M2 and
  90 % in M3–M4, against 92–98 % for gpt-5-nano.
  - Its misses on doable requests are two phrasings: "75 % of its 271 MW
    maximum" (it takes 271 MW) and "stay at 80 MW or more" (it misses the
    minimum).
  - In M2 it lacks the checker, so it refuses only 2 of 6 impossible requests
    (33 %).
  - The 30-bus requests are short and regular. The 118-bus benchmark, with
    more varied wording, will show whether the gap to the LLM grows.

## Edge cases (H01-H30)

A second, harder set of 30 near-boundary requests lives next to the main
files. Every script takes `--set edge` to use it, and its results go to
`results/case118/edge/`. See [EDGE_CASES.md](EDGE_CASES.md).
