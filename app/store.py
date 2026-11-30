"""Builds the warehouse with dbt and holds the DuckDB connection the API reads from.

A build downloads the raw snapshots, runs `dbt build` in a subprocess (so dbt's
memory is released when it exits), then swaps the new database in. Requests in
flight keep reading the old one; a failed build leaves the old one serving.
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


@dataclass(frozen=True)
class Build:
    commit: str
    built_at: datetime
    directory: Path
    conn: duckdb.DuckDBPyConnection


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
