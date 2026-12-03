"""Trial run: how many PDF site rows match a map site without any fuzzy matching?

Takes the site-row CSVs from liteparse_extract.py and the sites in one raw
ArcGIS snapshot, and tries three rules, strictest first. The first rule that
finds any candidate decides the row:

  1. exact       PDF name == map site_name (STOCKING_TABLE_NAME), after light
                 normalization: strip <u> markup, lowercase, collapse
                 whitespace, unify dashes.
  2. tagged      The PDF appends a management tag to many names ("Amos Lake -
                 TML", "Salmon River- TMA"). The bare name (tag removed) must
                 equal the map name with any suffix of its own removed ("Salmon
                 River TMA", "Naugatuck River (TMA)" -> the river's name). When
                 several map sites share that bare name, the tag's management
                 type picks between them: the map keeps TMAs and trout parks as
                 separate sites from the rest of the river. A sole candidate is
                 accepted even if its management differs, because designations
                 change over the years (Bunnells Pond is a Trout Park in 2020,
                 a CFW in 2025) and the map is today's snapshot; mgmt_agrees
                 flags those for review.
                 Untagged PDF names only drop a run-in "Permit required ..." note.
  3. base_name   The bare PDF name == the map site_name with a trailing town
                 parenthetical removed, e.g. "Black Pond" vs map "Black Pond
                 (Woodstock)". Only parentheticals made entirely of that site's
                 own towns are removed, so "(below TMA)" or "(Open-Fairfield)"
                 never are; those name different stretches. Accepts only sites
                 whose towns overlap the PDF row's.

Within a rule, if several map sites qualify, town overlap picks one ("+town"
is added to the rule name). If that still isn't exactly one site, the row is
"ambiguous". Unmatched rows go to a later, reviewed crosswalk.

Writes one row per distinct (PDF name, PDF towns) to --out with:
  match_rule     exact | tagged | base_name, each optionally +town;
                 or ambiguous | none
  pdf_key        normalized identity (bare name|sorted towns); spelling variants share it
  pdf_mgmt       management type read from the PDF tag, if any
  stock_no, map_site_name, map_towns, map_mgmt   (filled when matched)
  town_overlap   whether PDF and map share a town, as a check on every match
  mgmt_agrees    whether the PDF tag's management matches the map's (blank if no tag)
  candidates     stock_nos that qualified, for ambiguous rows
  seen_in        the report files that listed this name

Usage:
  python scripts/match_pdf_sites.py wayback_reports/liteparse/*.rows.csv \
      --snapshot ~/trout-data/data/raw/2026-12-01 --out wayback_reports/liteparse/site_matches.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

LAYERS = ["streams.json", "lakes.json"]

# PDF name tag -> the map's STOCKING_TABLE_MGT value. WTMA is compared by
# prefix: the PDF says "Class 3" for Morgan Brook, which the map has as class 1.
PDF_TAGS = [
    (r"tml", "Trout Management Lake"),
    (r"cfw", "Community Fishing Waters"),
    (r"tp|trout park", "Trout Park"),
    (r"tta", "Trophy Trout Area"),
    # "WTMA Class 3 & Open" is deliberately not a tag: it spans two map sites.
    (r"wtma(\s*class)?\s*\d?", "Wild Trout Management Area"),
    (r"tma", "Trout Management Area"),
    (r"fly fishing only", None),  # a rule, not a management type
]
PDF_TAG = re.compile(r"\s*-?\s*\b(" + "|".join(p for p, _ in PDF_TAGS) + r")\s*$")
MID_TAG = re.compile(r"\s-\s(" + "|".join(p for p, _ in PDF_TAGS) + r")\s*(?=\()")
PERMIT_NOTE = re.compile(r"\s*permit required.*$")
# Suffixes the map puts on its own names for the same designations:
# "Salmon River TMA", "Mianus River, TMA", "Naugatuck River (TMA)".
MAP_SUFFIX = re.compile(r"[\s,]*(\b(tma|wtma|trout park)|\((tma|wtma)\))\s*$")
# "Mianus River - outside TMA" names the stretch outside the TMA; not a tag.
NEGATED_TAG = re.compile(r"\b(outside|outside of)$")
TRAILING_PARENS = re.compile(r"\s*\(([^)]*)\)\s*$")
# Abbreviations DEEP uses in town lists ("N. Stonington", "E Granby").
TOWN_ABBREV = [(re.compile(r"^n\.?\s+"), "north "), (re.compile(r"^e\.?\s+"), "east "),
               (re.compile(r"^s\.?\s+"), "south "), (re.compile(r"^w\.?\s+"), "west ")]


def norm_name(s: str) -> str:
    """Formatting-only normalization. Never changes which words name the place.

    - strip <u> markup, unify dashes, lowercase, collapse whitespace
    - road abbreviations before a number: Route / Rte / RT / Rt. / RTS -> "rt"
    - spacing around a dash that has a space on either side -> " - "
      ("River- TMA", "River -TMA" -> "river - tma"; "Open-Fairfield" untouched)
    - no padding inside parentheses, no stray period before ")"
    """
    s = re.sub(r"</?u>", "", s)
    s = s.replace("–", "-").replace("—", "-")
    s = re.sub(r"\s+", " ", s).strip().lower()
    s = re.sub(r"\b(route|rte|rts|rt)\.?\s*(?=\d)", "rt ", s)
    s = re.sub(r"\s+-\s*|\s*-\s+", " - ", s)
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\.?\s+\)|\.\)", ")", s)
    return s


def towns(s: str) -> set[str]:
    """Split a town list on commas, ' - ' and '/'; DEEP uses all three."""
    out = set()
    for t in re.split(r",|\s-\s|/", re.sub(r"</?u>", "", s or "")):
        t = re.sub(r"\s+", " ", t).strip().lower()
        for pattern, full in TOWN_ABBREV:
            t = pattern.sub(full, t)
        if t:
            out.add(t)
    return out


def split_pdf_name(name: str) -> tuple[str, str | None]:
    """PDF name -> (bare name, management type from its tag or None)."""
    s = PERMIT_NOTE.sub("", norm_name(name))
    mgmt = None
    # A tag can also sit before a parenthetical: "farmington river - tma (lower ...)".
    if m := MID_TAG.search(s):
        mgmt = tag_mgmt(m.group(1))
        s = (s[: m.start()] + " " + s[m.end():]).strip()
    while m := PDF_TAG.search(s):  # loop in case tags stack ("x - TTA - TP")
        if NEGATED_TAG.search(s[: m.start()].rstrip(" -")):
            break
        mgmt = mgmt or tag_mgmt(m.group(1))
        s = s[: m.start()].strip()
    return s, mgmt


def tag_mgmt(tag: str) -> str | None:
    for pattern, value in PDF_TAGS:
        if re.fullmatch(pattern, tag):
            return value
    return None


def pdf_site_key(name: str, town: str) -> str:
    """Identity of a PDF site: bare normalized name | sorted towns | management type.

    Spelling variants of the same listing share a key ("- TP" and "- Trout Park"
    both read as Trout Park); this is the natural key a PDF-only site would get.
    The management type is part of the key because a tag can mark a different
    stretch ("Salmon Brook, E. Branch" vs "... - WTMA 3", two map sites).
    Splitting one place into two keys is fixed later with a crosswalk row;
    merging two places would mix their histories for good.
    """
    bare, mgmt = split_pdf_name(name)
    return f"{bare}|{','.join(sorted(towns(town)))}|{mgmt or 'none'}"


def map_bare_name(site: dict) -> str:
    return MAP_SUFFIX.sub("", norm_name(site["site_name"])).strip()


def map_base_name(site: dict) -> str | None:
    """Map name without a trailing town parenthetical, or None if it has none.

    "Black Pond (Meriden/Middlefield)" -> "black pond", because Meriden and
    Middlefield are both in that site's town list. "Hockanum River (below TMA)"
    -> None: the parenthetical names a stretch, not a town.
    """
    name = map_bare_name(site)
    m = TRAILING_PARENS.search(name)
    if not m or not towns(m.group(1)) <= towns(site["towns"]):
        return None
    return name[: m.start()].strip()


def mgmt_matches(site: dict, pdf_mgmt: str | None) -> bool:
    return pdf_mgmt is None or site["mgmt"].startswith(pdf_mgmt)


def load_map_sites(snapshot: Path) -> list[dict]:
    """Distinct sites in one snapshot (streams arrive as several segments each)."""
    sites = {}
    for file in LAYERS:
        for feature in json.loads((snapshot / file).read_text())["features"]:
            a = feature["attributes"]
            sites[a["STOCKING_TABLE_STOCK_NO"]] = {
                "stock_no": a["STOCKING_TABLE_STOCK_NO"],
                "site_name": (a["STOCKING_TABLE_NAME"] or "").strip(),
                "towns": (a["STOCKING_TABLE_TOWN"] or "").strip(),
                "mgmt": (a["STOCKING_TABLE_MGT"] or "").strip(),
            }
    return list(sites.values())


def load_pdf_sites(csv_paths: list[Path]) -> dict[tuple[str, str], set[str]]:
    """Distinct (name, towns) pairs across the reports, with the files that listed each."""
    seen: dict[tuple[str, str], set[str]] = defaultdict(set)
    for path in csv_paths:
        with path.open() as f:
            # Both tables: table 2 (sorted by town) mostly repeats table 1, but
            # DEEP prints a few sites in only one of them (e.g. Raymond Brook,
            # spring 2024, is only in table 2).
            for row in csv.DictReader(f):
                seen[(row["name"].strip(), row["town"].strip())].add(row["source_file"])
    return seen


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tables", nargs="+", type=Path, help="*.rows.csv from liteparse_extract.py")
    ap.add_argument("--snapshot", type=Path, required=True, help="raw snapshot folder (streams.json, lakes.json)")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    # Index map sites under each form of their name that a rule compares against.
    by_exact: dict[str, list[dict]] = defaultdict(list)
    by_bare: dict[str, list[dict]] = defaultdict(list)
    by_base: dict[str, list[dict]] = defaultdict(list)
    for site in load_map_sites(args.snapshot):
        by_exact[norm_name(site["site_name"])].append(site)
        by_bare[map_bare_name(site)].append(site)
        if (base := map_base_name(site)) is not None:
            by_base[base].append(site)

    def shares_town(site: dict, town: str) -> bool:
        return bool(towns(site["towns"]) & towns(town))

    out = []
    for (name, town), files in sorted(load_pdf_sites(args.tables).items()):
        bare, pdf_mgmt = split_pdf_name(name)
        if pdf_mgmt:
            tagged = by_bare.get(bare, [])
            if len(tagged) > 1:  # same-named sites: the tag picks the stretch
                tagged = [c for c in tagged if mgmt_matches(c, pdf_mgmt)]
        else:
            tagged = by_exact.get(bare, [])  # untagged: only the permit note was removed
        rules = [
            ("exact", by_exact.get(norm_name(name), [])),
            ("tagged", tagged),
            ("base_name", [c for c in by_base.get(bare, []) if shares_town(c, town)]),
        ]
        match, rule, candidates = None, "none", []
        for rule_name, candidates in rules:
            if len(candidates) == 1:
                match, rule = candidates[0], rule_name
            elif len(candidates) > 1:
                overlapping = [c for c in candidates if shares_town(c, town)]
                if len(overlapping) == 1:
                    match, rule = overlapping[0], f"{rule_name}+town"
                else:
                    rule = "ambiguous"
            if candidates:
                break
        out.append({
            "pdf_name": name,
            "pdf_towns": town,
            "pdf_key": pdf_site_key(name, town),
            "pdf_mgmt": pdf_mgmt or "",
            "match_rule": rule,
            "stock_no": match["stock_no"] if match else "",
            "map_site_name": match["site_name"] if match else "",
            "map_towns": match["towns"] if match else "",
            "map_mgmt": match["mgmt"] if match else "",
            "town_overlap": ("yes" if shares_town(match, town) else "no") if match else "",
            "mgmt_agrees": ("yes" if mgmt_matches(match, pdf_mgmt) else "no") if match and pdf_mgmt else "",
            "candidates": " ".join(str(c["stock_no"]) for c in candidates) if rule == "ambiguous" else "",
            "seen_in": " ".join(sorted(files)),
        })

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(out[0]))
        writer.writeheader()
        writer.writerows(out)

    counts = Counter(r["match_rule"] for r in out)
    print(f"{len(out)} distinct PDF (name, towns) rows: {dict(counts)}")
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
