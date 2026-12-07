"""Build the pdf_report_rows dbt seed from the backfill's extracted rows.

Input (from the one-off backfill, kept out of git under wayback_reports/):
  liteparse/*.rows.csv   liteparse_extract.py output, one file per report

Output (committed; the service rebuilds from GitHub and has no PDFs):
  dbt/seeds/pdf_report_rows.csv   every table row of every report, cell text as printed

The site mapping, dbt/seeds/pdf_site_crosswalk.csv, is maintained by hand and is
the source of truth: one row per (PDF name, towns) spelling and map site, so a
row that covers several map sites has several crosswalk rows. Report-only sites
(not on DEEP's map) point at dbt/seeds/report_sites.csv. This script never
writes the crosswalk; it checks that every spelling in the rows has an entry and
fails if not, listing the new spellings to add (match_pdf_sites.py can suggest
stock_nos for them).

Usage:
  python scripts/build_pdf_seeds.py --reports wayback_reports/liteparse --seeds dbt/seeds
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROW_FIELDS = ["source_file", "as_of", "page", "y", "table", "name", "name_note", "town", "dates", "notes"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reports", type=Path, required=True, help="folder with *.rows.csv")
    ap.add_argument("--seeds", type=Path, required=True, help="dbt seeds folder")
    args = ap.parse_args()

    rows = []
    for path in sorted(args.reports.glob("*.rows.csv")):
        with path.open() as f:
            rows += list(csv.DictReader(f))
    spellings = {(r["name"].strip(), r["town"].strip()) for r in rows}

    with (args.seeds / "pdf_site_crosswalk.csv").open() as f:
        mapped = {(r["pdf_name"], r["pdf_towns"]) for r in csv.DictReader(f)}
    missing = sorted(spellings - mapped)
    if missing:
        print("\n".join(f"{n!r} | {t!r}" for n, t in missing), file=sys.stderr)
        sys.exit(f"{len(missing)} spellings have no row in pdf_site_crosswalk.csv; add them first")

    out = args.seeds / "pdf_report_rows.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ROW_FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} rows -> {out}")


if __name__ == "__main__":
    main()
