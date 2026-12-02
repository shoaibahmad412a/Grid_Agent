"""Turn the filled-in worksheet into the two benchmark files, then validate them.

Reads the worksheet (.csv, or the .xlsx copy if it is newer) after the researcher has filled the `text`
and `note` columns, and writes data/requests.jsonl and data/ground_truth.jsonl.
It copies the researcher's words exactly; it never writes or changes wording.
Refuses to run while any row has an empty text or note, and refuses to overwrite
existing benchmark files unless --force is given.

Usage: python scripts/worksheet_to_benchmark.py [--case 30|118] [--set main|edge] [--force]
(--case 118 reads and writes the files in data/case118/; --set edge reads
edge_worksheet.csv/.xlsx and writes edge_requests.jsonl and edge_ground_truth.jsonl.)
"""
import argparse
import csv
import json

import _common  # noqa: F401
from _common import REQUESTS, TRUTH, WORKSHEET, add_case_arg

from validate_benchmark import validate


def default_worksheet():
    """The worksheet to read: the Excel copy if it exists and is newer than the CSV, else the CSV."""
    xlsx = WORKSHEET.with_suffix(".xlsx")
    if xlsx.exists() and (not WORKSHEET.exists() or xlsx.stat().st_mtime > WORKSHEET.stat().st_mtime):
        return xlsx
    return WORKSHEET


def read_worksheet(path):
    """Rows of a worksheet in .csv or .xlsx form, as dicts of strings."""
    path = str(path)
    if path.endswith(".xlsx"):
        from openpyxl import load_workbook
        ws = load_workbook(path, read_only=True).active
        values = list(ws.iter_rows(values_only=True))
        header = [str(h) for h in values[0]]
        return [{h: ("" if v is None else str(v)) for h, v in zip(header, row)}
                for row in values[1:] if any(v is not None for v in row)]
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def convert(rows):
    """Worksheet rows -> (requests, ground truth) lists. Raises ValueError on empty cells."""
    missing = [r["id"] for r in rows if not r["text"].strip() or not r["note"].strip()]
    if missing:
        raise ValueError(f"fill in text and note for: {', '.join(missing)}")
    reqs, truth = [], []
    for r in rows:
        reqs.append({"id": r["id"], "group": r["group"], "text": r["text"].strip()})
        item = {"id": r["id"], "refuse": r["group"] == "impossible",
                "edits": json.loads(r["edits"] or "[]"), "note": r["note"].strip()}
        if r["probe_edits"].strip():
            item["probe_edits"] = json.loads(r["probe_edits"])
        for extra in ("category", "pair"):   # edge set only: for the by-category and twin-pair tables
            if (r.get(extra) or "").strip():
                item[extra] = r[extra].strip()
        truth.append(item)
    return reqs, truth


def main():
    ap = argparse.ArgumentParser()
    add_case_arg(ap)
    ap.add_argument("--worksheet", default=None, help="worksheet .csv or .xlsx (default: the newer of the two)")
    ap.add_argument("--force", action="store_true", help="overwrite existing benchmark files")
    a = ap.parse_args()
    a.worksheet = a.worksheet or str(default_worksheet())
    if (REQUESTS.exists() or TRUTH.exists()) and not a.force:
        raise SystemExit(f"{REQUESTS} or {TRUTH} exists; use --force to overwrite")
    rows = read_worksheet(a.worksheet)
    print(f"read {a.worksheet}")
    try:
        reqs, truth = convert(rows)
    except ValueError as exc:
        raise SystemExit(str(exc))
    for path, items in ((REQUESTS, reqs), (TRUTH, truth)):
        with open(path, "w", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print(f"wrote {REQUESTS} and {TRUTH} ({len(reqs)} items)\n")
    lines, flags = validate(REQUESTS, TRUTH)
    print("\n".join(lines))
    raise SystemExit(1 if flags else 0)


if __name__ == "__main__":
    main()
