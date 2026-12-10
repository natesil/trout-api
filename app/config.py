from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    # Public data repo; read without credentials.
    data_repo: str = field(default_factory=lambda: os.environ.get("DATA_REPO", "natesil/trout-data"))
    data_branch: str = field(default_factory=lambda: os.environ.get("DATA_BRANCH", "main"))
    # For local dev and tests: build from this folder of snapshots instead of GitHub.
    local_raw_path: Path | None = field(
        default_factory=lambda: Path(p) if (p := os.environ.get("LOCAL_RAW_PATH")) else None
    )
    work_dir: Path = field(default_factory=lambda: Path(os.environ.get("WORK_DIR", "/tmp/trout-api")))
    refresh_seconds: int = field(default_factory=lambda: _env_int("REFRESH_SECONDS", 3600))
    retry_seconds: int = field(default_factory=lambda: _env_int("RETRY_SECONDS", 60))
    rate_limit_per_ip: int = field(default_factory=lambda: _env_int("RATE_LIMIT_PER_IP", 30))
    rate_limit_global: int = field(default_factory=lambda: _env_int("RATE_LIMIT_GLOBAL", 100))
    # /warehouse.duckdb has its own, higher limits: one browser query can make
    # several range requests, and they mustn't use up the API's shared budget.
    warehouse_rate_limit_per_ip: int = field(default_factory=lambda: _env_int("WAREHOUSE_RATE_LIMIT_PER_IP", 300))
    warehouse_rate_limit_global: int = field(default_factory=lambda: _env_int("WAREHOUSE_RATE_LIMIT_GLOBAL", 1000))
    cache_max_age: int = field(default_factory=lambda: _env_int("CACHE_MAX_AGE", 3600))
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip())
    )
