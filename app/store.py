"""Builds the warehouse with dbt and holds the DuckDB connection the API reads from.

A build downloads the raw snapshots, runs `dbt build` in a subprocess (so dbt's
memory is released when it exits), writes a downloadable copy of the database,
then swaps the new database in. Requests in flight keep reading the old one; a
failed build leaves the old one serving.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb

from . import source
from .config import Settings

log = logging.getLogger("trout.store")
DBT_DIR = Path(__file__).resolve().parent.parent / "dbt"

# The downloadable copy is written in DuckDB's v1.0 storage format, so any
# DuckDB from 1.0 on can open it, including DuckDB-Wasm in the browser (which
# trails the Python release). The API's own file is in the newer 2.x format.
EXPORT_NAME = "warehouse.duckdb"
EXPORT_STORAGE_VERSION = "v1.0.0"


def export_warehouse(db_path: Path, out_path: Path) -> None:
    """Copy every schema and table in db_path to out_path in the older storage format."""
    con = duckdb.connect()
    try:
        con.execute(f"attach '{db_path}' as src (read_only)")
        con.execute(f"attach '{out_path}' as out (storage_version '{EXPORT_STORAGE_VERSION}')")
        con.execute("copy from database src to out")
        con.execute("detach out")
    finally:
        con.close()


@dataclass(frozen=True)
class Build:
    commit: str
    built_at: datetime
    directory: Path
    conn: duckdb.DuckDBPyConnection

    @property
    def export_path(self) -> Path:
        return self.directory / EXPORT_NAME


class Store:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._build: Build | None = None
        self._lock = threading.Lock()  # one build at a time

    @property
    def ready(self) -> bool:
        return self._build is not None

    @property
    def current(self) -> Build:
        if self._build is None:
            raise RuntimeError("data not loaded yet")
        return self._build

    def query(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        cur = self.current.conn.cursor()  # cursor per call: safe across threads
        try:
            cur.execute(sql, params or [])
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        finally:
            cur.close()

    def latest_commit(self) -> str:
        if self.settings.local_raw_path:
            return "local"
        return source.latest_commit(self.settings.data_repo, self.settings.data_branch)

    def refresh(self, force: bool = False) -> bool:
        """Rebuild if the data repo has a new commit. Returns True if a new build was swapped in."""
        with self._lock:
            commit = self.latest_commit()
            if not force and self._build and self._build.commit == commit:
                return False
            self._swap(self._build_once(commit))
            return True

    def _build_once(self, commit: str) -> Build:
        started = time.monotonic()
        directory = self.settings.work_dir / "builds" / f"{commit[:12]}-{int(time.time())}"
        directory.mkdir(parents=True)
        try:
            if self.settings.local_raw_path:
                raw = self.settings.local_raw_path
            else:
                raw = directory / "raw"
                n = source.download_raw(self.settings.data_repo, commit, raw)
                log.info("downloaded %d raw files for %s", n, commit[:12])

            db_path = directory / "trout.duckdb"
            env = {
                **os.environ,
                "TROUT_RAW_PATH": str(raw.resolve()),
                "TROUT_DB_PATH": str(db_path),
                "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
            }
            dbt = Path(sys.executable).parent / "dbt"
            result = subprocess.run(
                [
                    str(dbt), "build",
                    "--project-dir", str(DBT_DIR),
                    "--profiles-dir", str(DBT_DIR),
                    "--target-path", str(directory / "target"),
                    "--log-path", str(directory / "logs"),
                    "--no-use-colors",
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=600,
            )
            if result.returncode != 0:
                tail = "\n".join((result.stdout + result.stderr).splitlines()[-40:])
                raise RuntimeError(f"dbt build failed:\n{tail}")

            if not self.settings.local_raw_path:
                shutil.rmtree(raw, ignore_errors=True)  # the database has everything now
            export_warehouse(db_path, directory / EXPORT_NAME)
            conn = duckdb.connect(str(db_path), read_only=True)
            log.info("built %s in %.1fs", commit[:12], time.monotonic() - started)
            return Build(commit, datetime.now(timezone.utc), directory, conn)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise

    def _swap(self, new: Build) -> None:
        old, self._build = self._build, new
        if old is not None:
            # In-flight cursors keep the old file open; on Linux deleting it is safe.
            shutil.rmtree(old.directory, ignore_errors=True)
