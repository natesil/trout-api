"""Extract site rows from DEEP stocking report PDFs.

liteparse reads the PDF (text with positions); rows are rebuilt from those
positions by pdf_rows.py, because liteparse's own table blocks merge, drop
and split rows on some reports (see pdf_rows.py for the details).

For each input PDF it writes, to --out:
  <stem>.rows.csv     one row per table row, with provenance (file, the
                      report's "as of" date, page, y of the name line,
                      table 1 or 2) and the cell text, as printed:
                      name, name_note, town, dates, notes
  <stem>.review.csv   rows a narrow rule had to fix (lines joined to the next
                      row, a line moved, wrapped names); look at each once
  <stem>.md           liteparse's markdown rendering, for eyeballing

Table 2 ("SORTED BY TOWN") mostly repeats Table 1, but DEEP prints a few
sites and dates in only one of the two tables, so use both: stocking events
are distinct (site, date), so the repeats collapse. Comparing the two tables
is also the extraction's self-check.

Usage:
  python scripts/liteparse_extract.py wayback_reports/20201016231221.pdf \
      wayback_reports/20250629163745.pdf --out wayback_reports/liteparse
"""

from __future__ import annotations

import argparse
import csv
import re
from collections import Counter
from datetime import date
from pathlib import Path

from liteparse import LiteParse

from pdf_rows import document_rows

ROW_FIELDS = ["source_file", "as_of", "page", "y", "table", "name", "name_note", "town", "dates", "notes"]
REVIEW_FIELDS = ["source_file", "page", "kind", "detail"]

# "STOCKING UPDATE AS OF 09/29/2023:" on page 1 of every report from Oct 2020 on.
# Dates in the table are month/day only; their year comes from this date in
# staging (a date can't be after the report, give or take a late edit), so the
# season title, which DEEP formats inconsistently or leaves out, isn't needed.
AS_OF = re.compile(r"AS OF\s+(\d{1,2})/(\d{1,2})/(\d{4})", re.I)


def report_as_of(result) -> str | None:
    """The report's "as of" date (ISO) from page 1, or None if it isn't there."""
    text = " ".join(t.text for t in result.pages[0].text_items)
    m = AS_OF.search(text)
    if not m:
        return None
    month, day, year = (int(g) for g in m.groups())
    return date(year, month, day).isoformat()


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdfs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True, help="folder for the CSV and markdown output")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    # Born-digital PDFs: no OCR needed.
    parser = LiteParse(ocr_enabled=False, extract_blocks=True, output_format="markdown", quiet=True)

    for pdf in args.pdfs:
        try:
            result = parser.parse(pdf)
        except Exception as e:  # e.g. 20210507090934.pdf is truncated at 1 MiB by Wayback
            print(f"{pdf.name}: could not parse ({e})")
            continue
        rows, reviews = document_rows(result)
        as_of = report_as_of(result)
        if as_of is None:
            print(f"{pdf.name}: WARNING no 'AS OF' date on page 1; dates can't get a year")

        write_csv(args.out / f"{pdf.stem}.rows.csv", ROW_FIELDS,
                  [{"source_file": pdf.name, "as_of": as_of or "", **r.as_dict()} for r in rows])
        write_csv(args.out / f"{pdf.stem}.review.csv", REVIEW_FIELDS,
                  [{"source_file": pdf.name, "page": v.page, "kind": v.kind, "detail": v.detail} for v in reviews])
        (args.out / f"{pdf.stem}.md").write_text(
            "\n\n".join(f"<!-- page {p.page_num} -->\n{p.markdown}" for p in result.pages))

        per_table = Counter(r.table for r in rows)
        kinds = Counter(v.kind for v in reviews)
        print(f"{pdf.name}: as of {as_of}, {len(result.pages)} pages, table 1: {per_table[1]} rows, "
              f"table 2: {per_table[2]} rows, review: {dict(kinds) or 'none'}")


if __name__ == "__main__":
    main()
