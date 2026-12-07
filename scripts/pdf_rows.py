"""Rebuild DEEP stocking report table rows from liteparse text positions.

liteparse's table blocks are right on most pages but fail in a few repeatable
ways: rows merged in pairs (fall 2023), rows dropped into paragraph blocks
(spring 2025, Sept 2025), the Pequonnock/Twin Brooks permit note splitting a
row in two (2022 on), and wrapped date lines attached to the wrong row
(Jan 2026). So rows are rebuilt from the positioned text items instead, and
liteparse is only used to read the PDF.

How rows are found (all measured across every report from Oct 2020 on):
- Columns come from each bold table header ("Town(s)", "Stocked", "Notes").
  Table 2 can start mid-page with its own column positions.
- Cells are bottom-aligned. Wrapped lines inside a cell are <= 2.43pt apart
  (whitespace, using the font size); rows have >= 2.6pt of padding between
  them. A gap above ROW_GAP starts a new row.
- A rare cell sits a little off its row; those cases are fixed by explicit,
  narrow rules and logged as review items so each one gets looked at.

Validation: on every report with both tables, Table 1 (by waterbody) and
Table 2 (by town) agree row for row except for DEEP's own inconsistencies
between the two tables (spelling, date typos, sites printed in only one).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FOOTER_Y = 740          # page footer ("CT DEEP -Fisheries Division ... Page n of m")
NOTE_MAX_PT = 9.0       # 8pt permit/notice lines in the name column
LINE_TOL = 2.5          # items within this many pt share a line
ROW_GAP = 2.52          # whitespace (pt) between lines: <=2.43 inside a cell, >=2.6 between rows
FRACTIONS = {"¼": "1/4", "½": "1/2", "¾": "3/4"}   # Word autocorrect: "¾" is 3/4 (March 4)
CELL_COLS = ("town", "dates", "notes")


def font_size(t) -> float:
    """Point size of a text item.

    Some April 2025 PDFs draw text with a scaled transform, so pdf.js reports
    font_size 1.0; there the item height is the size times Calibri's
    ascent+descent ratio (1.338 regular, 1.302 italic).
    """
    if t.font_size >= 4:
        return t.font_size
    return t.height / (1.302 if "Italic" in t.font_name else 1.338)


def clean(s: str) -> str:
    for k, v in FRACTIONS.items():
        s = s.replace(k, v)
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class Cols:
    """Left x of each column, from the table header."""
    town: float
    dates: float
    notes: float | None = None   # 2020-era reports only

    def which(self, x: float) -> str:
        if self.notes is not None and x >= self.notes - 4:
            return "notes"
        if x >= self.dates - 4:
            return "dates"
        if x >= self.town - 4:
            return "town"
        return "name"


@dataclass
class Row:
    page: int
    y: float                                   # y of the name line (provenance)
    name: list[str] = field(default_factory=list)
    name_notes: list[str] = field(default_factory=list)
    items: dict = field(default_factory=lambda: {c: [] for c in CELL_COLS})
    table: int = 1

    def as_dict(self) -> dict:
        return {
            "page": self.page,
            "y": round(self.y, 2),
            "table": self.table,
            "name": clean(" ".join(self.name)),
            "name_note": clean(" ".join(self.name_notes)),
            **{c: clean(" ".join(t.text for t in self.items[c])) for c in CELL_COLS},
        }


@dataclass
class Review:
    """Something a rule decided that a person should look at once."""
    page: int
    kind: str
    detail: str


def find_headers(page) -> list[tuple[Cols, float, float]]:
    """Every table header on the page as (columns, top y, bottom y), top to bottom.

    A header is a bold "Town(s)" with a bold "Stocked" within 15pt vertically
    (2020 headers wrap onto two lines).
    """
    bold = [t for t in page.text_items if "Bold" in t.font_name]
    out: list[tuple[Cols, float, float]] = []
    for town in (t for t in bold if t.text.strip().startswith("Town")):
        same = [t for t in bold if abs(t.y - town.y) < 15]
        stocked = [t for t in same if t.text.strip().startswith("Stocked")]
        notes = [t for t in same if t.text.strip().startswith("Notes")]
        if not stocked:
            continue
        top = min(t.y for t in same)
        if any(abs(top - h[1]) < 15 for h in out):
            continue
        out.append((Cols(town.x, stocked[0].x, notes[0].x if notes else None), top, max(t.y for t in same)))
    return sorted(out, key=lambda h: h[1])


def _group_by_gap(items) -> list[list]:
    groups, bottom = [], None
    for t in items:
        if bottom is None or t.y - bottom > ROW_GAP:
            groups.append([])
            bottom = None
        groups[-1].append(t)
        b = t.y + font_size(t)
        bottom = b if bottom is None else max(bottom, b)
    return groups


def _split_group(g, cols: Cols, page_num: int) -> list[Row]:
    """One gap group is normally one row; split it where a new row starts.

    Some 2020 tables have no padding between rows, and in April 2025 the
    Pequonnock rows' towns sit on the permit note's last line. A name line
    starts a new row when it has a town on the same line, or when a small-print
    note comes between it and the previous name line (a note ends a name).
    Any other extra name line is a wrapped name.
    """
    in_name = [t for t in g if cols.which(t.x) == "name"]
    names = [t for t in in_name if font_size(t) >= NOTE_MAX_PT]
    notes_y = [t.y for t in in_name if font_size(t) < NOTE_MAX_PT]
    towns_y = [t.y for t in g if cols.which(t.x) == "town"]

    def starts_row(t, prev) -> bool:
        if abs(t.y - prev.y) < LINE_TOL:
            return False
        if any(abs(t.y - ty) < LINE_TOL for ty in towns_y):
            return True
        return any(prev.y < ny < t.y for ny in notes_y)

    anchors = [names[0]] + [t for p, t in zip(names, names[1:]) if starts_row(t, p)]
    rows = [Row(page_num, a.y) for a in anchors]

    def owner(t) -> Row:
        above = [r for r in rows if r.y <= t.y + LINE_TOL]
        return above[-1] if above else rows[0]

    for t in g:
        c, r = cols.which(t.x), owner(t)
        if c == "name":
            (r.name if font_size(t) >= NOTE_MAX_PT else r.name_notes).append(t.text)
        else:
            r.items[c].append(t)
    return rows


def _move_offset_lines(rows: list[Row], reviews: list[Review], page_num: int) -> None:
    """Move a cell line drawn just above its own row back to that row.

    July 2025: Farmington West Branch's dates sit 2.75pt above its name line,
    inside the row above. Moved only when the line is within 4pt of the next
    row's name line, the line before it doesn't continue (no trailing , ; or (),
    and the next row's cell in that column is empty. Ordinary wraps below a
    row (top-aligned 2020/21 notes) are ~12pt away and are left alone.
    """
    for r, nxt in zip(rows, rows[1:]):
        for c in CELL_COLS:
            its = r.items[c]
            if len(its) < 2 or nxt.items[c]:
                continue
            k = next((j for j, t in enumerate(its) if t.y > r.y + LINE_TOL), None)
            if k is None or k == 0 or its[k - 1].text.rstrip().endswith((",", ";", "(")):
                continue
            if nxt.y - its[k].y > 4:
                continue
            r.items[c], nxt.items[c] = its[:k], its[k:]
            reviews.append(Review(page_num, "line_moved_to_next_row",
                                  f"{c}: {' '.join(t.text for t in its[k:])} -> {' '.join(nxt.name)}"))


def rows_from_region(page, cols: Cols, top: float, bottom: float) -> tuple[list[Row], list[Review]]:
    """Rows from the body text between two y positions on a page."""
    items = sorted((t for t in page.text_items
                    if top < t.y < bottom and t.text.strip() and "Bold" not in t.font_name),
                   key=lambda t: (t.y, t.x))
    rows: list[Row] = []
    reviews: list[Review] = []
    carry: list = []
    for g in _group_by_gap(items):
        if not any(cols.which(t.x) == "name" and font_size(t) >= NOTE_MAX_PT for t in g):
            # A tall cell can sit above its row with a row-sized gap (a 3-line
            # dates cell, Dec 2025). Every case in the corpus belongs to the
            # row below.
            reviews.append(Review(page.page_num, "lines_joined_to_next_row", " | ".join(t.text for t in g)))
            carry += g
            continue
        sub = _split_group(sorted(carry + g, key=lambda t: (t.y, t.x)), cols, page.page_num)
        carry = []
        reviews += [Review(page.page_num, "wrapped_name", r.as_dict()["name"]) for r in sub if len(r.name) > 1]
        rows += sub
    if carry:
        reviews.append(Review(page.page_num, "lines_dropped_no_row", " | ".join(t.text for t in carry)))
    _move_offset_lines(rows, reviews, page.page_num)
    return rows, reviews


def document_rows(result) -> tuple[list[Row], list[Review]]:
    """All table rows in a liteparse result, tagged Table 1 or Table 2.

    Table 2 ("SORTED BY TOWN") mostly repeats Table 1, but some sites and
    dates appear in only one table, so keep both; events are distinct
    (site, date), so the repeats collapse downstream.
    """
    cols: Cols | None = None
    in_table2 = False
    rows: list[Row] = []
    reviews: list[Review] = []
    for page in result.pages:
        t2_y = [t.y for t in page.text_items if re.match(r"\s*table\s*2", t.text, re.I)]
        headers = find_headers(page)
        # Before a page's first header, the previous page's table continues.
        regions = []
        if cols is not None:
            regions.append((cols, 40.0, headers[0][1] if headers else FOOTER_Y))
        for i, (c, _top, hdr_bottom) in enumerate(headers):
            nxt = headers[i + 1][1] if i + 1 < len(headers) else FOOTER_Y
            regions.append((c, hdr_bottom + LINE_TOL, nxt))
            cols = c
        for c, top, bottom in regions:
            region_rows, region_reviews = rows_from_region(page, c, top, bottom)
            for r in region_rows:
                r.table = 2 if in_table2 or any(r.y > y for y in t2_y) else 1
            rows += region_rows
            reviews += region_reviews
        in_table2 = in_table2 or bool(t2_y)
    return rows, reviews
