"""Download archived copies of CT DEEP's stocking report PDF from the Wayback Machine.

DEEP republishes one rolling PDF per season (spring, fall) at the same URL. Each
version lists every stocking date for the season so far, so archived copies
recover stocking history from before our daily ArcGIS pulls began.

Requests made (all are printed as they run):
  1. CDX index, one per known URL form of the report:
       https://web.archive.org/cdx/search/cdx?url=<report url>&matchType=prefix
         &filter=statuscode:200&output=json&fl=timestamp,original,digest,length
     matchType=prefix also catches query-string variants (?rev=..., ?la=en, ?fbclid=...).
  2. Raw capture, one per unique digest (identical PDFs archived twice are fetched once):
       https://web.archive.org/web/<timestamp>id_/<original url>
     The "id_" suffix returns the original bytes, without the Wayback toolbar.

Each download is checked against its CDX digest (base32 SHA-1 of the content)
before it is kept, so every saved file is the exact capture Wayback indexed.

Usage:
  python scripts/fetch_wayback_reports.py              # index + download
  python scripts/fetch_wayback_reports.py --dry-run    # index only, list captures
  python scripts/fetch_wayback_reports.py --out DIR --delay 5

Only uses the standard library. Re-running skips files already downloaded.
"""

from __future__ import annotations

import argparse
import base64
import csv
import gzip
import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPORT_URLS = [
    # Current location (2020 onward).
    "portal.ct.gov/-/media/deep/fishing/weekly_reports/currentstockingreport.pdf",
    # Pre-2020 location on the old ct.gov site.
    "www.ct.gov/deep/lib/deep/fishing/weekly_reports/currentstockingreport.pdf",
]

CDX_ENDPOINT = "https://web.archive.org/cdx/search/cdx"
USER_AGENT = "trout-api-wayback-fetch/1.0 (personal research script)"
GZIP_MAGIC = b"\x1f\x8b"
DEFAULT_OUT =Path(__file__).resolve().parent.parent / "wayback_reports"


def http_get(url: str, *, retries: int = 5, base_wait: float = 10.0) -> bytes:
    """GET with exponential backoff. Wayback refuses connections when hit too fast."""
    for attempt in range(1, retries + 1):
        print(f"GET {url}" + (f"  (attempt {attempt})" if attempt > 1 else ""))
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if attempt == retries:
                raise
            wait = base_wait * 2 ** (attempt - 1)
            print(f"  error: {exc}; retrying in {wait:.0f}s")
            time.sleep(wait)
    raise AssertionError("unreachable")


def list_captures(report_url: str) -> list[dict]:
    params = {
        "url": report_url,
        "matchType": "prefix",
        "filter": "statuscode:200",
        "output": "json",
        "fl": "timestamp,original,digest,length",
    }
    rows = json.loads(http_get(f"{CDX_ENDPOINT}?{urllib.parse.urlencode(params)}") or b"[]")
    if not rows:
        return []
    header, *data = rows
    return [dict(zip(header, r)) for r in data]


def wayback_digest(content: bytes) -> str:
    return base64.b32encode(hashlib.sha1(content).digest()).decode()


def is_pdf(path: Path) -> bool:
    if not path.exists():
        return False
    with path.open("rb") as f:
        return f.read(5) == b"%PDF-"


def download(cap: dict, path: Path) -> str:
    """Fetch one capture, verify it, and save it. Returns the manifest status."""
    try:
        content = http_get(f"https://web.archive.org/web/{cap['timestamp']}id_/{cap['original']}")
    except Exception as exc:  # keep going; the manifest records the failure
        print(f"  FAILED: {exc}")
        return "failed"
    if wayback_digest(content) != cap["digest"]:
        print("  digest mismatch, not saved")
        return "digest_mismatch"
    if content.startswith(GZIP_MAGIC):
        # Some captures were archived as the server's gzip-encoded bytes. The
        # digest covers those bytes, so verify first, then decompress.
        content = gzip.decompress(content)
    if not content.startswith(b"%PDF-"):
        print("  not a PDF, not saved")
        return "not_pdf"
    path.write_bytes(content)
    return "downloaded"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"output folder (default: {DEFAULT_OUT})")
    ap.add_argument("--delay", type=float, default=5.0, help="seconds to wait between downloads (default: 5)")
    ap.add_argument("--dry-run", action="store_true", help="list captures without downloading")
    args = ap.parse_args()

    # 1. Index every capture, keep the earliest capture of each unique digest.
    by_digest: dict[str, dict] = {}
    for url in REPORT_URLS:
        caps = list_captures(url)
        print(f"  {len(caps)} captures")
        for cap in caps:
            seen = by_digest.get(cap["digest"])
            if seen is None or cap["timestamp"] < seen["timestamp"]:
                by_digest[cap["digest"]] = cap
    captures = sorted(by_digest.values(), key=lambda c: c["timestamp"])
    print(f"\n{len(captures)} unique report versions\n")

    if args.dry_run:
        for c in captures:
            print(f"{c['timestamp']}  {c['digest']}  {c['original']}")
        return 0

    # 2. Download each unique version and verify it against its digest.
    args.out.mkdir(parents=True, exist_ok=True)
    manifest = []
    failures = 0
    for i, cap in enumerate(captures, 1):
        path = args.out / f"{cap['timestamp']}.pdf"
        # Files are only ever written after passing verification, so an existing
        # PDF is a verified one (gzip captures are stored decompressed, so their
        # bytes no longer match the CDX digest and can't be re-checked by hash).
        status = "existing"
        if not is_pdf(path):
            print(f"[{i}/{len(captures)}] ", end="")
            status = download(cap, path)
            if status != "downloaded":
                failures += 1
            time.sleep(args.delay)
        manifest.append({**cap, "file": path.name if status in ("existing", "downloaded") else "", "status": status})

    with open(args.out / "manifest.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["timestamp", "original", "digest", "length", "file", "status"])
        writer.writeheader()
        writer.writerows(manifest)

    ok = len(manifest) - failures
    print(f"\n{ok} saved, {failures} failed. Manifest: {args.out / 'manifest.csv'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
