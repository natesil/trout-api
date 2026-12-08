"""Render the consumption-layer data dictionary from dbt/models/marts/_marts.yml.

The yml is the source of truth (dbt enforces its column types through model
contracts); this writes the same content as docs/data_dictionary.md for reading
on GitHub. Run after editing the yml:

  python scripts/gen_data_dictionary.py          # write the file
  python scripts/gen_data_dictionary.py --check  # exit 1 if the file is stale
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "dbt" / "models" / "marts" / "_marts.yml"
TARGET = ROOT / "docs" / "data_dictionary.md"


def one_line(text: str | None) -> str:
    return " ".join((text or "").split()).replace("|", "\\|")


def render() -> str:
    models = yaml.safe_load(SOURCE.read_text())["models"]
    out = [
        "# Data dictionary",
        "",
        "The tables the API reads (the dbt marts). Generated from "
        "`dbt/models/marts/_marts.yml` by `scripts/gen_data_dictionary.py`; edit the yml, not this file.",
        "Column types are enforced by dbt model contracts.",
        "",
        "| Table | Grain |",
        "|---|---|",
    ]
    for m in models:
        out.append(f"| [`{m['name']}`](#{m['name']}) | {one_line(m['config']['meta']['grain'])} |")
    for m in models:
        out += [
            "",
            f"## {m['name']}",
            "",
            one_line(m.get("description")),
            "",
            f"**Grain:** {one_line(m['config']['meta']['grain'])}",
            "",
            "| Column | Type | Description |",
            "|---|---|---|",
        ]
        for c in m["columns"]:
            out.append(f"| `{c['name']}` | `{c['data_type']}` | {one_line(c.get('description'))} |")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="fail if docs/data_dictionary.md is out of date")
    args = ap.parse_args()
    text = render()
    if args.check:
        if not TARGET.exists() or TARGET.read_text() != text:
            sys.exit(f"{TARGET.relative_to(ROOT)} is out of date; run scripts/gen_data_dictionary.py")
        print("data dictionary is up to date")
        return
    TARGET.parent.mkdir(exist_ok=True)
    TARGET.write_text(text)
    print(f"wrote {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
