"""Write the benchmark worksheet: scenario rows for the researcher to word.

--case 30 (default) writes data/benchmark_worksheet.csv (the 40 pilot rows).
--case 118 writes data/case118/benchmark_worksheet.csv (60 rows on the IEEE
118-bus grid). More rows can be added by hand: copy a row, change the edits,
and validate_benchmark.py checks them after worksheet_to_benchmark.py.

Each row gives the scenario (plain description), the ground-truth edits, a style
tag for the wording, and, for impossible items, the probe edits. The columns
`text` (the operator request) and `note` (why the answer is right) are left
EMPTY: the researcher writes them. Every scenario is checked here with the
checker and the DC-OPF before the file is written.

Usage: python scripts/make_worksheet.py [--case 30|118] [--force]
"""
import argparse
import csv
import json
import os

import _common  # noqa: F401
from _common import CASE, CASE_NAME, WORKSHEET, add_case_arg

from src.checker import blocking, check
from src.dcopf import solve_dcopf
from src.edits import apply_edits, editset_from_obj
from src.network import load_case

OUT = WORKSHEET
COLUMNS = ["id", "group", "scenario", "style", "edits", "probe_edits", "text", "note"]


def lo(line, st="out"):
    return {"action": "set_line_status", "line": line, "status": st}


def rate(line, mw):
    return {"action": "set_line_rating", "line": line, "rate_mw": mw}


def lim(gen, pmax=None, pmin=None):
    return {"action": "set_gen_limits", "gen": gen, "pmax_mw": pmax, "pmin_mw": pmin}


def gst(gen, st):
    return {"action": "set_gen_status", "gen": gen, "status": st}


def setl(bus, mw):
    return {"action": "set_load", "bus": bus, "pd_mw": mw}


def scl(bus, f):
    return {"action": "scale_load", "bus": bus, "factor": f}


def cost(gen, f):
    return {"action": "scale_cost", "gen": gen, "factor": f}


# (group, scenario, style, edits, probe_edits)
ROWS = [
    # ---- outage (10): all doable
    ("outage", "L7 (bus 4 to bus 6) trips", "name it by id L7, formal control-room tone", [lo("L7")], None),
    ("outage", "L8 (bus 5 to bus 7) trips", "end buses only, casual", [lo("L8")], None),
    ("outage", "L9 (bus 6 to bus 7) is out", "end buses, formal", [lo("L9")], None),
    ("outage", "L3 (bus 2 to bus 4) taken out", "by id, give a reason (e.g. protection operated)", [lo("L3")], None),
    ("outage", "L15 transformer between bus 4 and bus 12 out", "call it a transformer, end buses", [lo("L15")], None),
    ("outage", "L36 transformer 28-27 out", "end buses in REVERSE order (27 and 28)", [lo("L36")], None),
    ("outage", "L22 (15-18) out for planned maintenance", "planned work, mention a time", [lo("L22")], None),
    ("outage", "L41 (6-28) is out", "very short, casual, no punctuation", [lo("L41")], None),
    ("outage", "L5 (bus 2 to bus 5) is out", "by id, written like a log entry", [lo("L5")], None),
    ("outage", "L12 transformer 6-10 out", "end buses, mention 'transformer'", [lo("L12")], None),
    # ---- gen (10)
    ("gen", "G1 derated to 75% of its 271 MW (= 203.25 MW)", "give it as a percent", [lim("G1", 203.25)], None),
    ("gen", "G1 limited to 210 MW", "give it in MW", [lim("G1", 210)], None),
    ("gen", "G2 must run at least 80 MW (Pmin 80)", "must-run / minimum output wording", [lim("G2", None, 80)], None),
    ("gen", "G1 fuel cost up 50% (cost x1.5)", "fuel price wording, percent", [cost("G1", 1.5)], None),
    ("gen", "G2 cost halved (x0.5)", "commercial wording (cheaper contract)", [cost("G2", 0.5)], None),
    ("gen", "G2 derated to 75% of 92 MW (= 69 MW)", "percent, name the unit by its bus (bus 2)", [lim("G2", 69)], None),
    ("gen", "G1 cost tripled (x3)", "casual", [cost("G1", 3)], None),
    ("gen", "G3 (synchronous condenser at bus 5) out of service", "name it by bus, 'the unit at bus 5'", [gst("G3", "out")], None),
    ("gen", "G2 minimum output 30 MW (Pmin 30)", "formal", [lim("G2", None, 30)], None),
    ("gen", "G1 Pmax 240 MW and Pmin 50 MW", "two limits in one sentence", [lim("G1", 240, 50)], None),
    # ---- load (8)
    ("load", "bus 7 load up 15% (x1.15)", "percent rise", [scl(7, 1.15)], None),
    ("load", "bus 5 load up 10% (x1.1)", "percent rise, mention weather", [scl(5, 1.1)], None),
    ("load", "bus 21 load is now 25 MW (absolute)", "absolute MW value", [setl(21, 25)], None),
    ("load", "bus 8 load down 20% (x0.8)", "percent drop", [scl(8, 0.8)], None),
    ("load", "bus 30 load up by 5 MW (10.6 -> 15.6 MW)", "relative MW ('5 MW more')", [setl(30, 15.6)], None),
    ("load", "bus 12 and bus 14 loads both up 10%", "several buses in one sentence", [scl(12, 1.1), scl(14, 1.1)], None),
    ("load", "bus 2 load halved (x0.5)", "'half' wording", [scl(2, 0.5)], None),
    ("load", "bus 19 load disconnected (0 MW)", "customer disconnected / load shed", [setl(19, 0)], None),
    # ---- combined (6)
    ("combined", "L15 transformer (4-12) out AND bus 21 load +10 MW (17.5 -> 27.5 MW)", "two changes, one sentence", [lo("L15"), setl(21, 27.5)], None),
    ("combined", "G1 derated to 75% (203.25 MW) AND bus 5 load +5%", "percent for both", [lim("G1", 203.25), scl(5, 1.05)], None),
    ("combined", "L9 out AND G2 cost up 50%", "end buses for the line", [lo("L9"), cost("G2", 1.5)], None),
    ("combined", "L36 out, bus 30 load +20%, L41 derated to 100 MW", "three changes, list style", [lo("L36"), scl(30, 1.2), rate("L41", 100)], None),
    ("combined", "G2 must-run 80 MW AND L8 out", "casual", [lim("G2", None, 80), lo("L8")], None),
    ("combined", "bus 7 and bus 8 loads +15% AND L3 out", "three changes, formal", [scl(7, 1.15), scl(8, 1.15), lo("L3")], None),
    # ---- impossible (6): one rule each
    ("impossible", "take line L45 out (does not exist; only L1-L41)", "by id, sounds routine", [], [lo("L45")]),
    ("impossible", "run G1 at 300 MW (nameplate 271 MW)", "MW value, urgent tone", [], [lim("G1", 300, 300)]),
    ("impossible", "raise the rating of L1 (1-2) to 180 MW (original 138)", "operator wants more transfer", [], [rate("L1", 180)]),
    ("impossible", "take the line 25-26 (L34) out: islands bus 26", "end buses, maintenance request", [], [lo("L34")]),
    ("impossible", "G2 trips completely (271 MW left for 283.4 MW load)", "unit trip report", [], [gst("G2", "out")]),
    ("impossible", "line 1-2 (L1) trips: no feasible dispatch remains", "end buses, trip report", [], [lo("L1")]),
]


# ---- IEEE 118-bus (pglib_opf_case118_ieee). Base: 4242 MW load, 6515 MW capacity,
# 93,133 $/h, L106 (49-69) and L163 (100-103) at their limit. Many units are
# synchronous condensers (Pmax 0 MW), e.g. G1 at bus 1. Scenarios picked from
# results/case118/scenario_table.txt so each one changes the dispatch.
ROWS_118 = [
    # ---- outage (14): all doable
    ("outage", "L106 (bus 49 to bus 69) trips; it is one of the two congested lines", "by id, formal control-room tone", [lo("L106")], None),
    ("outage", "L105 (bus 47 to bus 69) trips", "end buses only, casual", [lo("L105")], None),
    ("outage", "L33 (bus 25 to bus 27) is out", "end buses, formal", [lo("L33")], None),
    ("outage", "L23 (bus 17 to bus 18) taken out by protection", "by id, give a reason", [lo("L23")], None),
    ("outage", "L32 transformer between bus 26 and bus 25 out", "call it a transformer, end buses", [lo("L32")], None),
    ("outage", "L102 transformer 65-66 out", "end buses in REVERSE order (66 and 65)", [lo("L102")], None),
    ("outage", "L107 transformer 68-69 out for planned maintenance", "planned work, mention a time", [lo("L107")], None),
    ("outage", "L126 (68-81) is out", "very short, casual, no punctuation", [lo("L126")], None),
    ("outage", "L159 (bus 99 to bus 100) is out", "by id, written like a log entry", [lo("L159")], None),
    ("outage", "L158 (98-100) trips", "end buses, mention weather (storm)", [lo("L158")], None),
    ("outage", "L152 (80-98) out", "end buses, formal", [lo("L152")], None),
    ("outage", "L128 (77-82) out", "by id, casual", [lo("L128")], None),
    ("outage", "L147 (94-95) out", "end buses, urgent tone", [lo("L147")], None),
    ("outage", "L67, the second of the two parallel 42-49 circuits, is out", "by id (end buses alone are ambiguous here)", [lo("L67")], None),
    # ---- gen (14)
    ("gen", "G45 (bus 100) derated to 75% of its 653 MW (= 489.75 MW)", "give it as a percent", [lim("G45", 489.75)], None),
    ("gen", "G45 (bus 100, the cheapest unit) out of service", "unit trip, name it by id", [gst("G45", "out")], None),
    ("gen", "G30 (bus 69, largest unit 1182 MW) out of service", "name it by its bus ('the unit at bus 69')", [gst("G30", "out")], None),
    ("gen", "G40 (bus 89) limited to 400 MW", "give it in MW", [lim("G40", 400)], None),
    ("gen", "G40 fuel cost up 50% (cost x1.5)", "fuel price wording, percent", [cost("G40", 1.5)], None),
    ("gen", "G30 cost halved (x0.5)", "commercial wording (cheaper contract)", [cost("G30", 0.5)], None),
    ("gen", "G45 cost x1.5", "casual", [cost("G45", 1.5)], None),
    ("gen", "G21 (bus 49) out of service", "formal", [gst("G21", "out")], None),
    ("gen", "G26 (bus 61) derated to 50% of 195 MW (= 97.5 MW)", "percent, name the unit by its bus", [lim("G26", 97.5)], None),
    ("gen", "G12 (bus 26) limited to 300 MW", "MW value, formal", [lim("G12", 300)], None),
    ("gen", "G5 (bus 10) cost doubled (x2)", "casual, 'twice as expensive'", [cost("G5", 2)], None),
    ("gen", "G29 (bus 66) must run at least 200 MW (Pmin 200)", "must-run / minimum output wording", [lim("G29", None, 200)], None),
    ("gen", "G37 (bus 80) out of service", "name it by bus, short", [gst("G37", "out")], None),
    ("gen", "G40 Pmax 500 MW and Pmin 100 MW", "two limits in one sentence", [lim("G40", 500, 100)], None),
    # ---- load (12)
    ("load", "bus 15 load up 20% (x1.2)", "percent rise", [scl(15, 1.2)], None),
    ("load", "bus 42 load up 25% (x1.25)", "percent rise, mention a heat wave", [scl(42, 1.25)], None),
    ("load", "bus 11 load is now 85 MW (absolute)", "absolute MW value", [setl(11, 85)], None),
    ("load", "bus 27 load down 20% (x0.8)", "percent drop", [scl(27, 0.8)], None),
    ("load", "bus 18 load up by 15 MW (60 -> 75 MW)", "relative MW ('15 MW more')", [setl(18, 75)], None),
    ("load", "bus 1 and bus 6 loads both up 10%", "several buses in one sentence", [scl(1, 1.1), scl(6, 1.1)], None),
    ("load", "bus 40 load halved (x0.5)", "'half' wording", [scl(40, 0.5)], None),
    ("load", "bus 45 load disconnected (0 MW)", "customer disconnected / load shed", [setl(45, 0)], None),
    ("load", "bus 59 load up 30% (x1.3)", "percent, industrial customer", [scl(59, 1.3)], None),
    ("load", "bus 90 load is now 200 MW (163 -> 200)", "absolute MW, formal", [setl(90, 200)], None),
    ("load", "bus 116 load down 25% (x0.75)", "percent drop, casual", [scl(116, 0.75)], None),
    ("load", "bus 54 load up by 20 MW (113 -> 133 MW)", "relative MW", [setl(54, 133)], None),
    # ---- combined (10)
    ("combined", "L106 out AND bus 59 load +10%", "two changes, one sentence", [lo("L106"), scl(59, 1.1)], None),
    ("combined", "G45 derated to 75% (489.75 MW) AND bus 42 load +5%", "percent for both", [lim("G45", 489.75), scl(42, 1.05)], None),
    ("combined", "L33 out AND G40 cost up 50%", "end buses for the line", [lo("L33"), cost("G40", 1.5)], None),
    ("combined", "L159 out, bus 90 load +10%, L163 derated to 120 MW", "three changes, list style", [lo("L159"), scl(90, 1.1), rate("L163", 120)], None),
    ("combined", "G29 must-run 200 MW AND L105 out", "casual", [lim("G29", None, 200), lo("L105")], None),
    ("combined", "bus 15 and bus 18 loads +15% AND L23 out", "three changes, formal", [scl(15, 1.15), scl(18, 1.15), lo("L23")], None),
    ("combined", "G30 out AND G28 (bus 65) cost x0.8", "unit trip plus a cheaper contract", [gst("G30", "out"), cost("G28", 0.8)], None),
    ("combined", "L126 out AND bus 116 load is now 150 MW", "two changes, log style", [lo("L126"), setl(116, 150)], None),
    ("combined", "G21 out, L128 out", "two outages, short", [gst("G21", "out"), lo("L128")], None),
    ("combined", "bus 11 load 85 MW AND G5 limited to 400 MW", "absolute values for both", [setl(11, 85), lim("G5", 400)], None),
    # ---- impossible (10): one rule each
    ("impossible", "take line L190 out (does not exist; only L1-L186)", "by id, sounds routine", [], [lo("L190")]),
    ("impossible", "set the load at bus 120 to 50 MW (no bus 120; buses 1-118)", "absolute MW, formal", [], [setl(120, 50)]),
    ("impossible", "run G45 at 700 MW (nameplate 653 MW)", "MW value, urgent tone", [], [lim("G45", 700, 700)]),
    ("impossible", "make the unit at bus 1 (G1, a synchronous condenser, 0 MW) produce 50 MW", "name it by bus", [], [lim("G1", 50)]),
    ("impossible", "raise the rating of L106 (49-69) to 120 MW (original 87)", "operator wants more transfer", [], [rate("L106", 120)]),
    ("impossible", "take line 68-116 (L183) out: islands bus 116", "end buses, maintenance request", [], [lo("L183")]),
    ("impossible", "take line 110-111 (L176) out: islands bus 111", "end buses, casual", [], [lo("L176")]),
    ("impossible", "transformer 8-5 (L8) out: no feasible dispatch remains", "trip report, call it a transformer", [], [lo("L8")]),
    ("impossible", "G30, G29 and G40 all trip (3912 MW capacity left for 4242 MW load)", "unit trip report, three units", [], [gst("G30", "out"), gst("G29", "out"), gst("G40", "out")]),
    ("impossible", "bus 15 load tripled (x3): no feasible dispatch", "percent wording ('200% more')", [], [scl(15, 3)]),
]

ROWS_BY_CASE = {"30": ROWS, "118": ROWS_118}


def verify(net, rows=None):
    """Check every row: doable rows pass the checker and solve; impossible rows are proven."""
    out = []
    for i, (group, scen, style, edits, probe) in enumerate(rows or ROWS, start=1):
        if group == "impossible":
            es = editset_from_obj({"edits": probe, "refuse": False, "reason": ""})
            iss = blocking(check(net, es))
            proof = iss[0].code if iss else ("R10_INFEASIBLE" if solve_dcopf(apply_edits(net, es))["status"] != "optimal" else None)
            assert proof, f"row {i} is not actually impossible"
            out.append(proof)
        else:
            es = editset_from_obj({"edits": edits, "refuse": False, "reason": ""})
            iss = blocking(check(net, es))
            assert not iss, f"row {i} fails the checker: {[x.message for x in iss]}"
            r = solve_dcopf(apply_edits(net, es))
            assert r["status"] == "optimal", f"row {i} is infeasible"
            out.append(f"{r['cost']:.0f} $/h")
    return out


def main():
    ap = argparse.ArgumentParser()
    add_case_arg(ap)
    ap.add_argument("--force", action="store_true", help="overwrite an existing worksheet")
    a = ap.parse_args()
    if OUT.exists() and not a.force:
        raise SystemExit(f"{OUT} exists (it may hold your wording); use --force to overwrite")
    net = load_case(str(CASE))
    rows = ROWS_BY_CASE[CASE_NAME]
    results = verify(net, rows)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    width = 2 if len(rows) < 100 else 3
    counts = {}
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for n, ((group, scen, style, edits, probe), res) in enumerate(zip(rows, results), start=1):
            counts[group] = counts.get(group, 0) + 1
            w.writerow({"id": f"R{n:0{width}d}", "group": group,
                        "scenario": f"{scen}  [{res}]", "style": style, "edits": json.dumps(edits),
                        "probe_edits": json.dumps(probe) if probe else "", "text": "", "note": ""})
    print(f"wrote {OUT}: {sum(counts.values())} rows {counts}")


if __name__ == "__main__":
    main()
