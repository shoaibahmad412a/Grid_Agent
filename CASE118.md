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

- `run_all.py --models a,b,c` runs the models one after the other. Each model
  gets its own files, `results/.../runs/api-gpt-6-luna_m2_r1.jsonl` and the
  matching raw log, so models never overwrite each other. Without `--models`,
  the pilot naming (`api_m2_r1`) and the model in `.env` are used as before.
- The open-weight model runs locally with Ollama at no API cost:
  `--backend ollama --models gpt-oss:20b`, giving the series
  `ollama-gpt-oss-20b`. Its energy is measured with CodeCarbon.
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

### Running the $4 plan

```bash
python scripts/list_models.py                                   # can the key use these models?
# 1. trial: 2 requests per model, then check the real cost
python scripts/run_all.py --case 118 --modes all --backend api --models gpt-5-nano,gpt-6-luna,gpt-6.1-terra --ids R01,R51 --max-spend 0.10
python scripts/spend_report.py --since 2026-12-01
# 2. main 118-bus run, cheapest model first
python scripts/run_all.py --case 118 --modes all --backend api --models gpt-5-nano,gpt-6-luna,gpt-6.1-terra --all --repeats 3 --max-spend 3.00
# 3. 30-bus comparison with the pilot prompt
python scripts/run_all.py --case 30 --modes all --backend api --models gpt-6-luna,gpt-6.1-terra --all --repeats 3 --max-spend 0.85
# open-weight model, free (needs Ollama on this computer)
python scripts/run_all.py --case 118 --modes all --backend ollama --models gpt-oss:20b --all --repeats 3
python scripts/evaluate_runs.py --case 118 && python scripts/make_figures.py --case 118
```
