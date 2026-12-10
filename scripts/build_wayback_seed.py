"""Write dbt/seeds/wayback_captures.csv from the Wayback download manifest.

The manifest (wayback_reports/manifest.csv, written by fetch_wayback_reports.py)
records every capture of DEEP's report PDF that was requested. The PDFs and the
manifest are gitignored; this seed is the committed record of them, so every
report date in the warehouse traces back to an archived copy anyone can fetch.

Adds pdf_sha256: the SHA-256 of each saved PDF. Wayback's own digest covers the
bytes as archived, which for some captures are gzip-compressed, so it can't
verify the PDF itself; this can.

Usage:
  python scripts/build_wayback_seed.py
"""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "wayback_reports"
TARGET = ROOT / "dbt" / "seeds" / "wayback_captures.csv"
COLUMNS = ["wayback_timestamp", "original_url", "wayback_digest", "archived_length", "report_file", "pdf_sha256"]


def main() -> None:
    with (REPORTS / "manifest.csv").open(newline="") as f:
        captures = list(csv.DictReader(f))
    out = []
    for c in captures:
        file = c["file"] or ""
        sha = hashlib.sha256((REPORTS / file).read_bytes()).hexdigest() if file else ""
        out.append({
            "wayback_timestamp": c["timestamp"],
            "original_url": c["original"],
            "wayback_digest": c["digest"],
            "archived_length": c["length"],
            "report_file": file,
            "pdf_sha256": sha,
        })
    out.sort(key=lambda r: (r["wayback_timestamp"], r["original_url"]))
    with TARGET.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(out)
    print(f"wrote {len(out)} captures to {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
