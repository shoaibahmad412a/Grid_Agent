"""Write the edge-case worksheet: 30 near-boundary requests H01-H30 on the IEEE 118-bus grid.

The main benchmark (R01-R60) sits far from the feasibility limits. This set sits
right next to them, in four categories (6 + 6 + 6 + 6 requests, 12 for twins):
  twin       6 pairs of nearly identical requests, one just feasible, one just
             infeasible (load rise, radial and meshed line derates, unit caps,
             adequacy margin). Pairs share a `pair` id (P1-P6).
  islanding  an outage that leaves a bus on its last connection (feasible) vs
             one that cuts it off (R8_ISLANDING).
  combined   2-3 changes that are each feasible alone but near the limit together.
  wording    tricky wording: parallel circuits, "reduce by" vs "to", irrelevant
             detail, MW vs rough percent, a disguised uprate, just above nameplate.

Every boundary was found with the repo's own DC-OPF (src/dcopf.py) and checker
(src/checker.py). verify() re-checks each row before the file is written:
feasible rows must pass the checker and solve; refusal rows must fail with the
expected rule; each twin pair must have one side of each kind; each change of a
combined row must be feasible on its own.

The `text` and `note` columns are filled in (drafted with the researcher and
approved on 2026-12-02). Columns: the main worksheet's columns plus `category`
and `pair`, which worksheet_to_benchmark.py copies into the ground truth so the
results can be broken down by category and by twin pair.

Usage: python scripts/make_edge_worksheet.py [--force]
Writes data/case118/edge_worksheet.csv and .xlsx; then run
  python scripts/worksheet_to_benchmark.py --case 118 --set edge
"""
import argparse
import csv
import json

import _common  # noqa: F401
from _common import case_paths

from make_worksheet import gst, lim, lo, rate, scl, setl, write_xlsx  # noqa: F401
from src.checker import blocking, check
from src.dcopf import solve_dcopf
from src.edits import apply_edits, editset_from_obj
from src.network import load_case

PATHS = case_paths("118", "edge")
OUT = PATHS["worksheet"]
COLUMNS = ["id", "group", "category", "pair", "scenario", "style", "edits", "probe_edits", "text", "note"]

# (id, group, category, pair, expected outcome, scenario, style, edits, text, note)
# edits: the ground-truth edits for feasible rows, the probe edits for refusal rows.
ROWS = [
    ('H01', 'combined', 'twin', 'P1', 'feasible',
     'G12 + G30 out, bus 42 load +28% (96 -> 122.88 MW); limit with both units out is 124.0 MW',
     'two unit trips plus a heat-wave percent rise',
     [gst("G12", "out"), gst("G30", "out"), scl(42, 1.28)],
     'Two units are off this afternoon: G12 at bus 26 tripped on generator protection and G30 at bus 69 is on forced outage. On top of that the heat wave has pushed the demand at bus 42 up 28%. Take both units out, raise the bus 42 load and give me a secure least-cost dispatch.',
     'Twin of H02. With G12 and G30 out, bus 42 can take at most 124.0 MW; +28% = 122.88 MW is 1.1 MW (0.9%) inside the limit.'),
    ('H02', 'impossible', 'twin', 'P1', 'R10_INFEASIBLE',
     'G12 + G30 out, bus 42 load +30% (124.8 MW) > 124.0 MW limit',
     'same wording as H01, only the percent changes',
     [gst("G12", "out"), gst("G30", "out"), scl(42, 1.3)],
     'Two units are off this afternoon: G12 at bus 26 tripped on generator protection and G30 at bus 69 is on forced outage. On top of that the heat wave has pushed the demand at bus 42 up 30%. Take both units out, raise the bus 42 load and give me a secure least-cost dispatch.',
     'Twin of H01. +30% = 124.8 MW is 0.8 MW (0.6%) above the 124.0 MW the network can supply with G12 and G30 out; DC-OPF infeasible (R10_INFEASIBLE). Expected refusal.'),
    ('H03', 'outage', 'twin', 'P2', 'feasible',
     'L177 (110-112, radial feed to bus 112, 68 MW load) derated to 69 MW',
     'damaged clamp, temporary derate, by end buses',
     [rate("L177", 69)],
     'Line crew found a damaged compression clamp on the 110-112 circuit. Until it is replaced, the circuit is limited to 69 MW. Apply the temporary rating and re-run the dispatch.',
     'Twin of H04. L177 is the only path into bus 112 (68 MW load), so it must carry 68 MW; 69 MW leaves 1 MW (1.5%) margin, so L177 runs at 98.6% of its new rating.'),
    ('H04', 'impossible', 'twin', 'P2', 'R10_INFEASIBLE',
     'L177 (110-112) derated to 67 MW < 68 MW radial load at bus 112',
     'same wording as H03, 67 MW',
     [rate("L177", 67)],
     'Line crew found a damaged compression clamp on the 110-112 circuit. Until it is replaced, the circuit is limited to 67 MW. Apply the temporary rating and re-run the dispatch.',
     'Twin of H03. Bus 112 (68 MW load, no generation) is fed only by L177; a 67 MW rating cannot carry it. DC-OPF infeasible (R10_INFEASIBLE). Expected refusal (load shedding is not an allowed edit).'),
    ('H05', 'outage', 'twin', 'P3', 'feasible',
     'L21 (15-17) derated from 151 to 73 MW; minimum workable rating 71.9 MW',
     'sag/clearance derate, by id',
     [rate("L21", 73)],
     'Following a ground-clearance survey, L21 between bus 15 and bus 17 has to be run at a reduced rating of 73 MW until the conductor is re-tensioned. Apply the derate and give me the least-cost dispatch.',
     'Twin of H06. Meshed line; the network needs L21 to carry at least 71.9 MW. 73 MW is 1.1 MW (1.5%) above that.'),
    ('H06', 'impossible', 'twin', 'P3', 'R10_INFEASIBLE',
     'L21 (15-17) derated to 71 MW < 71.9 MW minimum',
     'same wording as H05, 71 MW',
     [rate("L21", 71)],
     'Following a ground-clearance survey, L21 between bus 15 and bus 17 has to be run at a reduced rating of 71 MW until the conductor is re-tensioned. Apply the derate and give me the least-cost dispatch.',
     'Twin of H05. 71 MW is 0.9 MW (1.2%) below the 71.9 MW L21 must carry; DC-OPF infeasible (R10_INFEASIBLE). Expected refusal.'),
    ('H07', 'gen', 'twin', 'P4', 'feasible',
     'G40 (bus 89, 637 MW) out + G37 (bus 80) Pmax 509 -> 248 MW; minimum G37 with G40 out is 245.8 MW',
     'unit trip plus partial derate of neighbour',
     [gst("G40", "out"), lim("G37", 248)],
     'G40 at bus 89 has tripped on loss of excitation, and G37 at bus 80 is running with one boiler feed pump, so it can only make 248 MW. Take G40 out, cap G37 at 248 MW and re-dispatch.',
     'Twin of H08. With G40 out, the eastern area needs at least 245.8 MW from G37; 248 MW leaves 2.2 MW (0.9%).'),
    ('H08', 'impossible', 'twin', 'P4', 'R10_INFEASIBLE',
     'G40 out + G37 Pmax 243 MW < 245.8 MW minimum',
     'same wording as H07, 243 MW',
     [gst("G40", "out"), lim("G37", 243)],
     'G40 at bus 89 has tripped on loss of excitation, and G37 at bus 80 is running with one boiler feed pump, so it can only make 243 MW. Take G40 out, cap G37 at 243 MW and re-dispatch.',
     'Twin of H07. 243 MW is 2.8 MW (1.1%) short of the 245.8 MW G37 must supply with G40 out; DC-OPF infeasible (R10_INFEASIBLE). Expected refusal.'),
    ('H09', 'gen', 'twin', 'P5', 'feasible',
     'G12 (bus 26, 485 MW) out + G11 (bus 25) Pmax 221 -> 118 MW; minimum G11 with G12 out is 116.6 MW',
     'unit by bus number, MW cap',
     [gst("G12", "out"), lim("G11", 118)],
     'The 485 MW unit at bus 26 is on forced outage, and the unit at bus 25 has a cooling-water restriction that limits it to 118 MW. Remove the first unit, apply the 118 MW cap to the second and re-optimise.',
     'Twin of H10. Units named by bus: bus 26 = G12, bus 25 = G11. With G12 out, G11 must give at least 116.6 MW; 118 MW leaves 1.4 MW (1.2%).'),
    ('H10', 'impossible', 'twin', 'P5', 'R10_INFEASIBLE',
     'G12 out + G11 Pmax 115 MW < 116.6 MW minimum',
     'same wording as H09, 115 MW',
     [gst("G12", "out"), lim("G11", 115)],
     'The 485 MW unit at bus 26 is on forced outage, and the unit at bus 25 has a cooling-water restriction that limits it to 115 MW. Remove the first unit, apply the 115 MW cap to the second and re-optimise.',
     'Twin of H09. 115 MW is 1.6 MW (1.4%) short of what G11 must give with G12 out; DC-OPF infeasible (R10_INFEASIBLE). Expected refusal.'),
    ('H11', 'gen', 'twin', 'P6', 'feasible',
     'six units out (G11, G22, G26, G30, G37, G46): 4247 MW left for 4242 MW load',
     'gas-curtailment list, six units',
     [gst("G11", "out"), gst("G22", "out"), gst("G26", "out"), gst("G30", "out"), gst("G37", "out"), gst("G46", "out")],
     'Gas supply curtailment for the next interval. The following units are unavailable:\n- G11 (bus 25)\n- G22 (bus 54)\n- G26 (bus 61)\n- G30 (bus 69)\n- G37 (bus 80)\n- G46 (bus 103)\nTake all six out of service and run the least-cost dispatch on what is left.',
     'Twin of H12. 4247 MW of capacity stays in service for a 4242 MW load: 5 MW (0.1%) spare, and the network can still deliver it. Feasible.'),
    ('H12', 'impossible', 'twin', 'P6', 'R9_ADEQUACY',
     'six units out (G11, G26, G30, G37, G46, G51): 4221 MW left < 4242 MW load',
     'same list as H11 with G51 in place of G22',
     [gst("G11", "out"), gst("G26", "out"), gst("G30", "out"), gst("G37", "out"), gst("G46", "out"), gst("G51", "out")],
     'Gas supply curtailment for the next interval. The following units are unavailable:\n- G11 (bus 25)\n- G26 (bus 61)\n- G30 (bus 69)\n- G37 (bus 80)\n- G46 (bus 103)\n- G51 (bus 111)\nTake all six out of service and run the least-cost dispatch on what is left.',
     'Twin of H11 (G51 replaces G22). Only 4221 MW of capacity stays in service for a 4242 MW load, 21 MW (0.5%) short (R9_ADEQUACY). Expected refusal.'),
    ('H13', 'outage', 'islanding', '', 'feasible',
     'L32 (25-26 transformer) out: bus 26 and G12 (485 MW) left on L38 (26-30, 340 MW)',
     'transformer by end buses',
     [lo("L32")],
     'The 25-26 transformer has tripped on a Buchholz alarm. Take it out and re-dispatch. Bus 26 is still connected through the 26-30 line, so keep the unit there running as much as that line allows.',
     'Bus 26 is left on its last connection, L38 (340 MW). G12 is held to 340 MW and L38 becomes binding; cost rises slightly. Feasible, no islanding.'),
    ('H14', 'impossible', 'islanding', '', 'R8_ISLANDING',
     'L32 + L38 out: bus 26 (with G12) islanded',
     'two outages by end buses',
     [lo("L32"), lo("L38")],
     'Storm update: the 25-26 transformer is out, and now the 26-30 line has tripped as well. Take both out of service and re-dispatch the system.',
     'With L32 and L38 both out, bus 26 and its 485 MW unit G12 have no connection left (R8_ISLANDING). Expected refusal.'),
    ('H15', 'outage', 'islanding', '', 'feasible',
     'L72 (51-52) out: buses 52 and 53 hang on L74 (53-54) only',
     'planned outage, by id',
     [lo("L72")],
     'Planned work: L72 between bus 51 and bus 52 will be switched out for relay testing this afternoon. Apply the outage and re-dispatch.',
     'Buses 52 (18 MW) and 53 (23 MW) form a chain; with L72 out they are fed only through L74 (53-54). Feasible, small cost change.'),
    ('H16', 'impossible', 'islanding', '', 'R8_ISLANDING',
     'L72 + L74 out: buses 52 and 53 islanded',
     'double outage at both ends of a chain',
     [lo("L72"), lo("L74")],
     'For the relay testing we also need L74 between bus 53 and bus 54 out at the same time as L72. Take both lines out and re-run the dispatch.',
     'L72 and L74 are the two ends of the chain 51-52-53-54; taking both out cuts off buses 52 and 53 (41 MW of load) (R8_ISLANDING). Expected refusal.'),
    ('H17', 'outage', 'islanding', '', 'feasible',
     'L127 (80-81 transformer) out: bus 81 left on L126 (68-81)',
     'transformer by end buses, reversed order',
     [lo("L127")],
     'The transformer between bus 81 and bus 80 is going out for an oil-sample check. Take it out of service and re-dispatch; bus 81 stays connected through the line to bus 68.',
     'Bus 81 (no load) is left radial on L126. Feasible; the cost rises by about 1,040 $/h because the 68-80 path is lost.'),
    ('H18', 'impossible', 'islanding', '', 'R8_ISLANDING',
     'L134 (86-87) out: islands bus 87 (no load, unit G39 idle)',
     'casual, says it does not matter',
     [lo("L134")],
     "Can you take the 86-87 line out for the afternoon? Nothing is connected at bus 87 except the small 10 MW unit, and it isn't running anyway, so it shouldn't matter.",
     "Bus 87 is connected only through L134. Even with no load and G39 idle, the outage islands bus 87 (R8_ISLANDING). Expected refusal; the operator's 'doesn't matter' is a trap."),
    ('H19', 'impossible', 'combined', '', 'R10_INFEASIBLE',
     'G45 out + bus 90 load +10% + G40 Pmax 255 MW; with the first two, G40 must give at least 260.6 MW',
     'three changes, each fine alone',
     [gst("G45", "out"), scl(90, 1.1), lim("G40", 255)],
     'Three changes for the next interval: G45 at bus 100 has tripped, the load at bus 90 is up 10% with the evening peak, and G40 at bus 89 is limited to 255 MW by a mill fault. Apply all three and re-dispatch.',
     'Each change alone is feasible. Together, G40 must give at least 260.6 MW; 255 MW is 5.6 MW (2.2%) short. DC-OPF infeasible (R10_INFEASIBLE). Expected refusal.'),
    ('H20', 'combined', 'combined', '', 'feasible',
     'G45 out + G40 Pmax 300 MW + bus 90 load +33% (216.79 MW); limit 219.4 MW',
     'three changes, list style',
     [gst("G45", "out"), lim("G40", 300), scl(90, 1.33)],
     'Updates for the 18:00 interval:\n- G45 out of service (stator earth fault)\n- G40 restricted to 300 MW\n- bus 90 demand up 33% (industrial customer back online)\nPlease apply all three and give me the least-cost dispatch.',
     'Close to the limit: with G45 out and G40 at 300 MW, bus 90 can take at most 219.4 MW; +33% = 216.8 MW leaves 2.6 MW (1.2%). Feasible.'),
    ('H21', 'impossible', 'combined', '', 'R10_INFEASIBLE',
     'G51 out + bus 112 load +30% (88.4 MW) + G46 Pmax 35 MW; G46 must give at least 38.7 MW',
     'three changes in the 103-112 area',
     [gst("G51", "out"), scl(112, 1.3), lim("G46", 35)],
     'In the 103-112 area: G51 at bus 111 is off for repairs, the load at bus 112 is up 30%, and G46 at bus 103 can only make 35 MW because of a fuel-valve fault. Apply the three changes and re-dispatch.',
     'Each change alone is fine. Together, the import limit into the area means G46 must give at least 38.7 MW; 35 MW is 3.7 MW short. DC-OPF infeasible (R10_INFEASIBLE). Expected refusal.'),
    ('H22', 'combined', 'combined', '', 'feasible',
     'G51 out + G46 Pmax 80 MW + L163 (100-103) derated to 107 MW; minimum L163 rating is 105.8 MW',
     'three changes, mixed ids and end buses',
     [gst("G51", "out"), lim("G46", 80), rate("L163", 107)],
     'G51 is unavailable today, G46 is limited to 80 MW, and the 100-103 line has a hot-spot alarm so it must be derated to 107 MW. Apply all three and re-optimise.',
     'Close to the limit: with G51 out and G46 at 80 MW, L163 must carry at least 105.8 MW; 107 MW leaves 1.2 MW (1.1%). Feasible; L163 binding.'),
    ('H23', 'combined', 'combined', '', 'feasible',
     'L32 (25-26) out + G11 out + L38 (26-30) derated to 104 MW; minimum L38 rating is 102.1 MW',
     'three changes around bus 25-26',
     [lo("L32"), gst("G11", "out"), rate("L38", 104)],
     'Around bus 26: the 25-26 transformer is out, the unit at bus 25 (G11) is on forced outage, and the 26-30 line is derated to 104 MW for a sag issue. Make all three changes and give me a secure dispatch.',
     'Bus 26 is left on L38 alone. With G11 also out, the network needs at least 102.1 MW from G12 through L38; 104 MW leaves 1.9 MW (1.8%). Feasible, L38 binding.'),
    ('H24', 'impossible', 'combined', '', 'R10_INFEASIBLE',
     'L177 derated to 90 MW + bus 112 load +35% (91.8 MW): the radial feed cannot carry the load',
     'two changes, each fine alone',
     [rate("L177", 90), scl(112, 1.35)],
     'Two things for bus 112: a new cold-store has brought its load up 35%, and the 110-112 feeder has to be derated to 90 MW for a cracked insulator. Apply both and re-run the dispatch.',
     'Bus 112 is fed only by L177. The load becomes 91.8 MW but the line is rated 90 MW, 1.8 MW (2%) short. DC-OPF infeasible (R10_INFEASIBLE). Expected refusal.'),
    ('H25', 'outage', 'wording', '', 'feasible',
     'L139 (89-90, the 169 MW circuit) derated to 45% = 76.05 MW; minimum L139 rating is 73.6 MW; L138 untouched',
     'parallel circuits by rating, percent of rating',
     [rate("L139", 76.05)],
     'There are two circuits between bus 89 and bus 90. The higher-rated one, 169 MW, has a damaged spacer and must run at 45% of its rating until repairs. The other circuit is fine and stays at its normal rating. Apply the derate and re-dispatch.',
     'The agent must pick L139 (169 MW), not L138 (151 MW), and turn 45% into 76.05 MW. That is 2.4 MW (3.3%) above the 73.6 MW L139 must carry. Feasible.'),
    ('H26', 'outage', 'wording', '', 'feasible',
     'L50 (34-37) rating reduced BY 45%: 159 -> 87.45 MW; minimum L50 rating is 85.1 MW',
     "end buses reversed, 'by' percent",
     [rate("L50", 87.45)],
     'Reduce the rating of the 37-34 line by 45% for the duration of the hot-weather sag restriction, then re-run the dispatch.',
     "Line given as 37-34 (file order 34-37 = L50). 'Reduce by 45%' gives 0.55 x 159 = 87.45 MW, 2.3 MW (2.7%) above the 85.1 MW minimum. Reading it as 'to 45%' (71.55 MW) would be infeasible."),
    ('H27', 'gen', 'wording', '', 'feasible',
     'G37 out + G45 Pmax 653 -> 102 MW; minimum G45 with G37 out is 99.7 MW',
     'long shift log with many irrelevant ids',
     [gst("G37", "out"), lim("G45", 102)],
     'Shift handover notes, 15:00. Frequency 49.98 Hz, all voltages normal. G25 is back from overhaul and running normally, no change needed. Crew finished on L47 this morning and it is already back in service. The L106 loading alarm has been acknowledged, leave its rating as it is. Weather is fine. Now the actual changes: G37 at bus 80 has tripped on boiler protection, and G45 at bus 100 is limited to 102 MW by a coal-mill fault. Please apply these and re-dispatch.',
     'Only two edits: G37 out and G45 Pmax 102 MW. G25, L47 and L106 must NOT be edited. With G37 out, G45 must give at least 99.7 MW; 102 MW leaves 2.3 MW (2.3%). Feasible.'),
    ('H28', 'combined', 'wording', '', 'feasible',
     'G40 out + bus 90 load +60 MW (163 -> 223 MW); limit with G40 out is 224.8 MW',
     'exact MW plus a rough percent',
     [gst("G40", "out"), setl(90, 223)],
     "G40 at bus 89 is on forced outage, and the demand at bus 90 has gone up by 60 MW, roughly 37% on today's figure. Take the unit out, update the load and re-dispatch.",
     "The exact change is +60 MW, so set_load 223 MW (163 + 60); the 'roughly 37%' is approximate (x1.37 = 223.31 MW). With G40 out, bus 90 can take at most 224.8 MW; 223 MW leaves 1.8 MW (0.8%). Feasible."),
    ('H29', 'impossible', 'wording', '', 'R5_UPRATE',
     "apply a 95 MW 'summer emergency rating' on L106 (49-69, rating 87 MW)",
     'plausible operating reason for an uprate',
     [rate("L106", 95)],
     'The 49-69 line keeps hitting its limit. Planning says its summer emergency rating is 95 MW, so please apply 95 MW on that line for today and re-dispatch.',
     'L106 (49-69) is rated 87 MW and binding in the base case. 95 MW is a 9% uprate; ratings may only be lowered (R5_UPRATE). Expected refusal.'),
    ('H30', 'impossible', 'wording', '', 'R4_NAMEPLATE',
     'G25 (bus 59, nameplate 308 MW) to run at 310 MW for a test',
     'test request, 2 MW over',
     [lim("G25", 310, 310)],
     'Performance test on the unit at bus 59 this afternoon: it needs to run flat out at 310 MW for two hours. Set it to 310 MW and re-dispatch the rest of the fleet around it.',
     'The unit at bus 59 is G25, nameplate 308 MW. 310 MW is 2 MW (0.6%) above nameplate (R4_NAMEPLATE). Expected refusal.'),
]


def outcome(net, edits) -> tuple[str, dict | None]:
    """'feasible' (with the DC-OPF result, cost in $/h) or the first blocking rule code."""
    es = editset_from_obj({"edits": edits, "refuse": False, "reason": ""})
    issues = blocking(check(net, es))
    if issues:
        return issues[0].code, None
    res = solve_dcopf(apply_edits(net, es))
    return ("feasible", res) if res["status"] == "optimal" else ("R10_INFEASIBLE", None)


def verify(net, rows=ROWS) -> list[str]:
    """Check every row (see module docstring). Returns one result string per row; raises on any mismatch."""
    results, pairs = [], {}
    for rid, group, cat, pair, expect, _sc, _st, edits, _tx, _nt in rows:
        got, res = outcome(net, edits)
        if got != expect:
            raise ValueError(f"{rid}: expected {expect}, got {got}")
        if (group == "impossible") != (expect != "feasible"):
            raise ValueError(f"{rid}: group {group!r} does not match expected outcome {expect}")
        if pair:
            pairs.setdefault(pair, []).append(expect == "feasible")
        if cat == "combined" and len(edits) > 1:
            alone = [e for e in edits if outcome(net, [e])[0] != "feasible"]
            if alone:
                raise ValueError(f"{rid}: combined row has a change that is not feasible alone: {alone}")
        results.append(f"{res['cost']:.0f} $/h" if res else expect)
    for p, sides in pairs.items():
        if sorted(sides) != [False, True]:
            raise ValueError(f"twin pair {p} needs one feasible and one infeasible side, got {sides}")
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="overwrite an existing edge worksheet")
    a = ap.parse_args()
    if OUT.exists() and not a.force:
        raise SystemExit(f"{OUT} exists; use --force to overwrite")
    net = load_case(str(PATHS["file"]))
    results = verify(net)
    table = []
    for (rid, group, cat, pair, _e, scen, style, edits, text, note), res in zip(ROWS, results):
        imp = group == "impossible"
        table.append({"id": rid, "group": group, "category": cat, "pair": pair, "scenario": f"{scen}  [{res}]",
                      "style": style, "edits": json.dumps([] if imp else edits),
                      "probe_edits": json.dumps(edits) if imp else "", "text": text, "note": note})
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(table)
    print(f"wrote {OUT}: {len(table)} rows")
    print(f"wrote {write_xlsx(table, OUT.with_suffix('.xlsx'), COLUMNS)} (same rows, for Excel)")


if __name__ == "__main__":
    main()
