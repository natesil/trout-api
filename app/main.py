"""Open, read-only API over CT DEEP trout stocking history."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import Settings
from .ratelimit import RateLimiter, RateLimitMiddleware
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("trout.api")

ATTRIBUTION = {
    "source": "Connecticut DEEP Inland Fisheries",
    "source_url": "https://experience.arcgis.com/experience/6c0723c5e1174e0c85197d0caee20bc7",
    "disclaimer": (
        "Unofficial; not affiliated with CT DEEP. Stocking history is derived from snapshots "
        "of DEEP's published data, saved each time DEEP updates it. Check with DEEP before relying on it."
    ),
}

# Current, still-listed sites with their latest stocking. Shared by /sites and /sites/{n}.
SITES_SQL = """
with last_event as (
    select stock_no, max(stock_date) as last_stock_date
    from fct_stocking_event group by stock_no
)
select
    s.stock_no, s.site_name, s.waterbody_name, s.site_type,
    s.towns_display,
    (select list(t.town_name order by b.town_order)
       from bridge_site_town b join dim_town t using (town_sk)
       where b.site_sk = s.site_sk) as towns,
    s.counties, s.deep_county, s.county_matches_deep,
    s.watershed, s.basin, s.management, s.is_active, s.fish_stamp_rule, s.map_url,
    e.last_stock_date,
    current_date - e.last_stock_date as days_since_stocked
from dim_site s
left join last_event e using (stock_no)
where s.is_current and s.is_listed
"""


async def refresher(store: Store) -> None:
    """Rebuild when trout-data gets a new commit; retry sooner while no data is loaded."""
    settings = store.settings
    while True:
        try:
            if await asyncio.to_thread(store.refresh):
                log.info("serving data from %s", store.current.commit[:12])
        except Exception:
            log.exception("refresh failed; %s", "keeping previous data" if store.ready else "no data yet")
        await asyncio.sleep(settings.refresh_seconds if store.ready else settings.retry_seconds)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = Store(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(refresher(store))
        yield
        task.cancel()

    app = FastAPI(
        title="CT Trout Stocking History",
        description=ATTRIBUTION["disclaimer"],
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.store = store
    # Added first = innermost, so 429 responses still get CORS headers.
    app.add_middleware(
        RateLimitMiddleware,
        limiter=RateLimiter(settings.rate_limit_per_ip, settings.rate_limit_global),
        exempt=frozenset({"/health"}),
    )
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_methods=["GET"])

    def cached(response: Response) -> None:
        response.headers["Cache-Control"] = f"public, max-age={settings.cache_max_age}"

    def require_data() -> None:
        if not store.ready:
            raise HTTPException(503, "Data is loading. Try again in a minute.", headers={"Retry-After": "30"})

    @app.get("/health", include_in_schema=False)
    def health() -> JSONResponse:
        if store.ready:
            return JSONResponse({"status": "ok", "data_commit": store.current.commit})
        return JSONResponse({"status": "loading"}, status_code=503)

    @app.get("/meta")
    def meta(response: Response) -> dict[str, Any]:
        require_data()
        cached(response)
        stats = store.query(
            """
            select
                (select min(snapshot_date) from stg_snapshots) as first_snapshot,
                (select max(snapshot_date) from stg_snapshots) as latest_snapshot,
                (select count(*) from stg_snapshots) as snapshot_count,
                (select count(*) from dim_site where is_current and is_listed) as site_count,
                (select count(*) from fct_stocking_event) as event_count,
                (select count(*) from fct_stocking_event where not is_baseline) as detected_event_count
            """
        )[0]
        build = store.current
        return {**stats, "data_commit": build.commit, "built_at": build.built_at, **ATTRIBUTION}

    @app.get("/sites")
    def sites(
        response: Response,
        type: Literal["stream", "lake"] | None = None,
        county: str | None = Query(None, description="Actual county, e.g. Litchfield"),
        basin: str | None = None,
        active: bool | None = None,
        stocked_within_days: int | None = Query(None, ge=0),
    ) -> dict[str, Any]:
        require_data()
        cached(response)
        where, params = [], []
        if type:
            where.append("site_type = ?"); params.append(type)
        if county:
            where.append("list_contains(counties, ?)"); params.append(county)
        if basin:
            where.append("basin = ?"); params.append(basin)
        if active is not None:
            where.append("is_active = ?"); params.append(active)
        if stocked_within_days is not None:
            where.append("days_since_stocked <= ?"); params.append(stocked_within_days)
        sql = f"select * from ({SITES_SQL}) {'where ' + ' and '.join(where) if where else ''} " \
              "order by last_stock_date desc nulls last, site_name"
        rows = store.query(sql, params)
        return {"count": len(rows), "sites": rows}

    @app.get("/sites/{stock_no}")
    def site(stock_no: int, response: Response) -> dict[str, Any]:
        require_data()
        cached(response)
        found = store.query(f"select * from ({SITES_SQL}) where stock_no = ?", [stock_no])
        if not found:
            raise HTTPException(404, "No such site.")
        events = store.query(
            """
            select stock_date, first_seen_date, detection_lag_days, prior_stock_date,
                   is_baseline, is_possible_correction
            from fct_stocking_event where stock_no = ? order by stock_date desc
            """,
            [stock_no],
        )
        history = store.query(
            """
            select valid_from, valid_to, site_name, management, is_active, fish_stamp_rule, towns_display
            from dim_site where stock_no = ? order by valid_from
            """,
            [stock_no],
        )
        return {**found[0], "events": events, "history": history}

    @app.get("/events")
    def events(
        response: Response,
        since: date | None = None,
        until: date | None = None,
        type: Literal["stream", "lake"] | None = None,
        county: str | None = None,
        basin: str | None = None,
        include_baseline: bool = Query(
            True, description="Include dates already present when a site was first seen"
        ),
    ) -> dict[str, Any]:
        require_data()
        cached(response)
        where, params = [], []
        if since:
            where.append("e.stock_date >= ?"); params.append(since)
        if until:
            where.append("e.stock_date <= ?"); params.append(until)
        if type:
            where.append("s.site_type = ?"); params.append(type)
        if county:
            where.append("list_contains(s.counties, ?)"); params.append(county)
        if basin:
            where.append("s.basin = ?"); params.append(basin)
        if not include_baseline:
            where.append("not e.is_baseline")
        sql = f"""
            select e.stock_no, s.site_name, s.site_type, s.towns_display, s.counties, s.basin,
                   s.management, e.stock_date, e.first_seen_date, e.detection_lag_days,
                   e.is_baseline, e.is_possible_correction, d.season
            from fct_stocking_event e
            join dim_site s using (site_sk)
            join dim_date d on d.date_day = e.stock_date
            {'where ' + ' and '.join(where) if where else ''}
            order by e.stock_date desc, s.site_name
        """
        rows = store.query(sql, params)
        return {"count": len(rows), "events": rows}

    return app


app = create_app()
