"""Build the dbt seeds for the PDF stocking-history backfill.

Inputs (from the one-off backfill, kept out of git under wayback_reports/):
  liteparse/*.rows.csv          liteparse_extract.py output, one file per report
  liteparse/site_matches.csv    match_pdf_sites.py output (rule-based matches)
  liteparse/crosswalk_review.csv  LLM suggestions with a reviewed decision per row

Outputs (committed; the service rebuilds from GitHub and has no PDFs):
  dbt/seeds/pdf_report_rows.csv    every table row of every report, cell text as printed
  dbt/seeds/pdf_site_crosswalk.csv one row per PDF (name, towns) spelling:
      site_source  'map' (matched to a stock_no) or 'pdf' (no single map site)
      stock_no     map site, when site_source = 'map'
      pdf_site_key natural key of the PDF-only site, when site_source = 'pdf'
      match_method exact / tagged / base_name (rules) or reviewed (LLM + review)
      note         the review decision note, if any

Fails if any spelling in the rows has no crosswalk entry or an undecided review.

Usage:
  python scripts/build_pdf_seeds.py --reports wayback_reports/liteparse --seeds dbt/seeds
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from match_pdf_sites import pdf_site_key

ROW_FIELDS = ["source_file", "as_of", "page", "y", "table", "name", "name_note", "town", "dates", "notes"]
XWALK_FIELDS = ["pdf_name", "pdf_towns", "site_source", "stock_no", "pdf_site_key", "match_method", "note"]
RULE_METHODS = {"exact", "tagged", "base_name"}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reports", type=Path, required=True, help="folder with *.rows.csv, site_matches.csv, crosswalk_review.csv")
    ap.add_argument("--seeds", type=Path, required=True, help="dbt seeds folder")
    args = ap.parse_args()

    rows = []
    for path in sorted(args.reports.glob("*.rows.csv")):
        with path.open() as f:
            rows += list(csv.DictReader(f))
    spellings = {(r["name"].strip(), r["town"].strip()) for r in rows}

    with (args.reports / "site_matches.csv").open() as f:
        matches = {(r["pdf_name"], r["pdf_towns"]): r for r in csv.DictReader(f)}
    with (args.reports / "crosswalk_review.csv").open() as f:
        reviewed = {(r["pdf_name"], r["pdf_towns"]): r for r in csv.DictReader(f)}

    xwalk, problems = [], []
    for name, towns in sorted(spellings):
        m = matches.get((name, towns))
        if m is None:
            problems.append(f"no match row: {name!r} | {towns!r}")
            continue
        if m["match_rule"] in RULE_METHODS:
            xwalk.append({"pdf_name": name, "pdf_towns": towns, "site_source": "map", "stock_no": m["stock_no"],
                          "pdf_site_key": "", "match_method": m["match_rule"], "note": ""})
            continue
        r = reviewed.get((name, towns))
        if r is None or not r["decision"]:
            problems.append(f"undecided: {name!r} | {towns!r}")
            continue
        if r["decision"] == "accept":
            xwalk.append({"pdf_name": name, "pdf_towns": towns, "site_source": "map",
                          "stock_no": r["decision_stock_no"], "pdf_site_key": "",
                          "match_method": "reviewed", "note": r["decision_note"]})
        elif r["decision"] == "pdf_only":
            xwalk.append({"pdf_name": name, "pdf_towns": towns, "site_source": "pdf", "stock_no": "",
                          "pdf_site_key": pdf_site_key(name, towns),
                          "match_method": "reviewed", "note": r["decision_note"]})
        else:
            problems.append(f"unknown decision {r['decision']!r}: {name!r} | {towns!r}")

    if problems:
        print("\n".join(problems), file=sys.stderr)
        sys.exit(f"{len(problems)} spellings can't be resolved; fix the review file first")

    args.seeds.mkdir(parents=True, exist_ok=True)
    for path, fields, data in [(args.seeds / "pdf_report_rows.csv", ROW_FIELDS, rows),
                               (args.seeds / "pdf_site_crosswalk.csv", XWALK_FIELDS, xwalk)]:
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(data)
        print(f"{len(data)} rows -> {path}")


if __name__ == "__main__":
    main()
