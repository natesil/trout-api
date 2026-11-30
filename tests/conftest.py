"""Builds one warehouse for the whole test session from a real DEEP snapshot
(2026-11-29) plus two synthetic later days that exercise the history logic."""

from __future__ import annotations

import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

FIXTURE = Path(__file__).parent / "fixtures" / "raw" / "2026-11-29"
P = "STOCKING_TABLE_"

# Aspetuck River: stocked 2026-03-11 at baseline, restocked 2026-11-28, seen 2026-11-30.
RESTOCKED = 27
# Amos Lake: date fixed backwards from 2026-10-08 to 2026-10-06 on 2026-12-02.
CORRECTED = 5001
# Allyns Brook: management changes on 2026-12-02 -> second dim_site version.
RECLASSIFIED = 1


def ms(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


def write_day(raw: Path, day: str, edit) -> None:
    out = raw / day
    out.mkdir(parents=True)
    for name in ("streams", "lakes"):
        data = json.loads((FIXTURE / f"{name}.json").read_text())
        for f in data["features"]:
            edit(f["attributes"])
        (out / f"{name}.json").write_text(json.dumps(data))
    manifest = json.loads((FIXTURE / "manifest.json").read_text())
    manifest.update(date=day, fetched_at=f"{day}T23:00:00+00:00")
    (out / "manifest.json").write_text(json.dumps(manifest))


@pytest.fixture(scope="session")
def raw_dir(tmp_path_factory) -> Path:
    raw = tmp_path_factory.mktemp("raw")
    shutil.copytree(FIXTURE, raw / "2026-11-29")

    def day1(a):
        if a[P + "STOCK_NO"] == RESTOCKED:
            a[P + "STOCKDATE"] = ms(date(2026, 11, 28))

    def day3(a):
        day1(a)
        if a[P + "STOCK_NO"] == CORRECTED:
            a[P + "STOCKDATE"] = ms(date(2026, 10, 6))
        if a[P + "STOCK_NO"] == RECLASSIFIED:
            a[P + "MGT"] = "Trout Management Area"

    write_day(raw, "2026-11-30", day1)
    write_day(raw, "2026-12-02", day3)  # 12-01 deliberately missing
    return raw


@pytest.fixture(scope="session")
def settings(raw_dir, tmp_path_factory) -> Settings:
    return Settings(
        local_raw_path=raw_dir,
        work_dir=tmp_path_factory.mktemp("work"),
        rate_limit_per_ip=1000,
        rate_limit_global=1000,
    )


@pytest.fixture(scope="session")
def app(settings):
    app = create_app(settings)
    app.state.store.refresh()  # build synchronously; tests don't run the lifespan loop
    return app


@pytest.fixture(scope="session")
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture(scope="session")
def store(app):
    return app.state.store
