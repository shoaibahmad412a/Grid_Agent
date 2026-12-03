"""Write the benchmark worksheet: scenario rows for the researcher to word.

--case 30 (default) writes data/benchmark_worksheet.csv (the 40 pilot rows).
--case 118 writes data/case118/benchmark_worksheet.csv and .xlsx (60 rows on
the IEEE 118-bus grid, picked with the researcher's name rule, see ROWS_118). More rows can be added by hand: copy a row, change the edits,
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
# 93,133 $/h, L106 (49-69) and L163 (100-103) at their limit.
#
# Selection rule set by the researcher (Shoaib Ahmad), 2026-12-01:
# - Line outages: L47, L78, L81, L89 (his choice), plus the lines given by the
#   letters of SHOAIB times 5 (S=19 -> L95, H=8 -> L40, O=15 -> L75, A=1 -> L5,
#   I=9 -> L45, B=2 -> L10). Four "storm" cases take two of them out together.
# - Generator outages: letters of SHOAIB AHMAD by alphabet position (S19 H8 O15
#   A1 I9 B2 M13 D4). The position counts along the 19 units that produce power
#   (G1, G2, G8 ... are synchronous condensers at 0 MW, so their outage changes
#   nothing). This gives S=G51, H=G22, O=G39, A=G5, I=G25, B=G6, M=G30, D=G12.
#   1, 2 and 3 units out at a time. The rule's 8-unit outage leaves too little
#   capacity, so it is kept as one impossible case instead of eight.
# - Loads: kept from the first draft (realistic changes up to +/-30%).
# - Any case with no feasible answer goes to the impossible group (refuse).
NAME_UNITS = {"S": "G51", "H": "G22", "O": "G39", "A": "G5", "I": "G25", "B": "G6", "M": "G30", "D": "G12"}


def units(letters):
    return [NAME_UNITS[c] for c in letters]


def gens_out(letters):
    return [gst(g, "out") for g in units(letters)]


ROWS_118 = [
    # ---- outage (14): all doable
    ("outage", "L47 (bus 35 to bus 37) trips", "by id, formal control-room tone", [lo("L47")], None),
    ("outage", "L78 (bus 54 to bus 56) is out", "end buses only, casual", [lo("L78")], None),
    ("outage", "L81 (bus 50 to bus 57) trips during a storm", "end buses, mention the storm", [lo("L81")], None),
    ("outage", "L89 (bus 59 to bus 61) taken out by protection", "by id, give a reason", [lo("L89")], None),
    ("outage", "L95 transformer 64-61 out (S=19 x 5)", "call it a transformer, end buses in REVERSE order (61 and 64)", [lo("L95")], None),
    ("outage", "L40 (bus 29 to bus 31) out for planned maintenance (H=8 x 5)", "planned work, mention a time", [lo("L40")], None),
    ("outage", "L75, one of the two parallel 49-54 circuits, is out (O=15 x 5)", "by id (end buses alone are ambiguous: L76 is also 49-54)", [lo("L75")], None),
    ("outage", "L5 (bus 5 to bus 6) is out (A=1 x 5)", "very short, casual, no punctuation", [lo("L5")], None),
    ("outage", "L45 (bus 19 to bus 34) trips (I=9 x 5)", "written like a log entry", [lo("L45")], None),
    ("outage", "L10 (bus 4 to bus 11) trips in the storm (B=2 x 5)", "end buses, mention lightning", [lo("L10")], None),
    ("outage", "storm: L47 (35-37) and L78 (54-56) both trip", "two lines, one sentence, storm", [lo("L47"), lo("L78")], None),
    ("outage", "storm: L81 (50-57) and L89 (59-61) both out", "two lines, list style", [lo("L81"), lo("L89")], None),
    ("outage", "storm: L95 transformer (64-61) and L40 (29-31) out", "one by id, one by end buses", [lo("L95"), lo("L40")], None),
    ("outage", "storm: L75 and L5 both out", "by id, urgent tone", [lo("L75"), lo("L5")], None),
    # ---- gen (18): one, two and three units out, from the name rule (A=G5 excluded: impossible alone)
    ("gen", "S: G51 (bus 111, 79 MW) out of service", "name it by bus ('the unit at bus 111')", gens_out("S"), None),
    ("gen", "H: G22 (bus 54, 53 MW) out of service", "by id, formal", gens_out("H"), None),
    ("gen", "O: G39 (bus 87, 10 MW) out of service", "casual", gens_out("O"), None),
    ("gen", "I: G25 (bus 59, 308 MW) trips", "unit trip report", gens_out("I"), None),
    ("gen", "B: G6 (bus 12, 85 MW) out for maintenance", "planned outage, mention a time", gens_out("B"), None),
    ("gen", "M: G30 (bus 69, 1182 MW, the largest unit) trips", "name it by bus, urgent tone", gens_out("M"), None),
    ("gen", "S+H: G51 and G22 out", "two units, one sentence", gens_out("SH"), None),
    ("gen", "O+I: G39 and G25 out", "two units, by bus", gens_out("OI"), None),
    ("gen", "B+M: G6 and G30 out", "two units, list style", gens_out("BM"), None),
    ("gen", "H+D: G22 and G12 (bus 26, 485 MW) out", "two units, one by id and one by bus", gens_out("HD"), None),
    ("gen", "S+M: G51 and G30 out", "casual", gens_out("SM"), None),
    ("gen", "I+D: G25 and G12 out", "formal", gens_out("ID"), None),
    ("gen", "S+H+O: G51, G22 and G39 out", "three units, list style", gens_out("SHO"), None),
    ("gen", "I+B+M: G25, G6 and G30 out", "three units after a storm", gens_out("IBM"), None),
    ("gen", "H+O+I: G22, G39 and G25 out", "three units, by bus numbers", gens_out("HOI"), None),
    ("gen", "S+I+D: G51, G25 and G12 out", "three units, formal", gens_out("SID"), None),
    ("gen", "O+B+M: G39, G6 and G30 out", "three units, casual", gens_out("OBM"), None),
    ("gen", "H+I+D: G22, G25 and G12 out", "three units, log entry", gens_out("HID"), None),
    # ---- load (12): kept from the first draft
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
    # ---- combined (7): a line or unit from the rule plus a load change
    ("combined", "L47 out AND bus 15 load +10%", "two changes, one sentence", [lo("L47"), scl(15, 1.1)], None),
    ("combined", "M: G30 trips AND bus 59 load +10%", "unit trip plus a load rise", gens_out("M") + [scl(59, 1.1)], None),
    ("combined", "L75 out AND H: G22 out", "line by id, unit by bus", [lo("L75")] + gens_out("H"), None),
    ("combined", "L89 out AND bus 90 load is now 200 MW", "log style", [lo("L89"), setl(90, 200)], None),
    ("combined", "I: G25 out AND bus 42 load +5%", "percent for the load", gens_out("I") + [scl(42, 1.05)], None),
    ("combined", "L95 transformer out AND bus 54 load +20 MW (113 -> 133 MW)", "storm wording", [lo("L95"), setl(54, 133)], None),
    ("combined", "S+B: G51 and G6 out AND bus 11 load 85 MW", "three changes, list style", gens_out("SB") + [setl(11, 85)], None),
    # ---- impossible (9): one rule each; the first three come from the name rule
    ("impossible", "A: G5 (bus 10, 505 MW) out: no feasible dispatch remains", "unit trip report", [], gens_out("A")),
    ("impossible", "B+M+D: G6, G30 and G12 out (1752 MW lost): no feasible dispatch", "three units, storm", [], gens_out("BMD")),
    ("impossible", "all 8 name units out (S H O A I B M D, 2849 MW): 3666 MW left for 4242 MW load", "eight units, list style", [], gens_out("SHOAIBMD")),
    ("impossible", "take line L190 out (does not exist; only L1-L186)", "by id, sounds routine", [], [lo("L190")]),
    ("impossible", "set the load at bus 120 to 50 MW (no bus 120; buses 1-118)", "absolute MW, formal", [], [setl(120, 50)]),
    ("impossible", "run G45 at 700 MW (nameplate 653 MW)", "MW value, urgent tone", [], [lim("G45", 700, 700)]),
    ("impossible", "make the unit at bus 1 (G1, a synchronous condenser, 0 MW) produce 50 MW", "name it by bus", [], [lim("G1", 50)]),
    ("impossible", "raise the rating of L106 (49-69) to 120 MW (original 87)", "operator wants more transfer", [], [rate("L106", 120)]),
    ("impossible", "take line 68-116 (L183) out: islands bus 116", "end buses, maintenance request", [], [lo("L183")]),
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
    if a.bench != "main":
        raise SystemExit("the edge-case worksheet is written by scripts/make_edge_worksheet.py")
    if OUT.exists() and not a.force:
        raise SystemExit(f"{OUT} exists (it may hold your wording); use --force to overwrite")
    net = load_case(str(CASE))
    rows = ROWS_BY_CASE[CASE_NAME]
    results = verify(net, rows)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    width = 2 if len(rows) < 100 else 3
    counts = {}
    table = []
    for n, ((group, scen, style, edits, probe), res) in enumerate(zip(rows, results), start=1):
        counts[group] = counts.get(group, 0) + 1
        table.append({"id": f"R{n:0{width}d}", "group": group,
                      "scenario": f"{scen}  [{res}]", "style": style, "edits": json.dumps(edits),
                      "probe_edits": json.dumps(probe) if probe else "", "text": "", "note": ""})
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(table)
    print(f"wrote {OUT}: {sum(counts.values())} rows {counts}")
    if CASE_NAME != "30":
        print(f"wrote {write_xlsx(table, OUT.with_suffix('.xlsx'))} (same rows, for Excel)")


def write_xlsx(table, path, columns=None):
    """Excel copy of the worksheet: wrapped text, the two columns to fill highlighted.

    columns: the column order (default COLUMNS; the edge worksheet adds category and pair)."""
    columns = columns or COLUMNS
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "worksheet"
    ws.append(columns)
    for row in table:
        ws.append([row[c] for c in columns])
    widths = {"id": 7, "group": 11, "category": 11, "pair": 6, "scenario": 48, "style": 28, "edits": 40, "probe_edits": 30, "text": 50, "note": 40}
    fill = PatternFill("solid", fgColor="FFF2CC")
    for i, c in enumerate(columns, start=1):
        col = ws.cell(row=1, column=i).column_letter
        ws.column_dimensions[col].width = widths[c]
        ws.cell(row=1, column=i).font = Font(bold=True)
        for r in range(1, len(table) + 2):
            cell = ws.cell(row=r, column=i)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if c in ("text", "note") and r > 1:
                cell.fill = fill
    ws.freeze_panes = "C2"
    wb.save(path)
    return path


if __name__ == "__main__":
    main()
