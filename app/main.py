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
        "of DEEP's published data, saved each time DEEP updates it, plus DEEP's season stocking reports "
        "from October 2020 on, recovered from the Internet Archive. Check with DEEP before relying on it."
    ),
}

# Current sites with their latest stocking from either source (map or season
# report). Map sites must still be on the map; report-only sites are always
# current. Shared by /sites and /sites/{site_id}.
SITES_SQL = """
with last_event as (
    select site_id, max(stock_date) as last_stock_date
    from fct_stocking_event group by site_id
)
select
    s.site_id, s.site_source, s.stock_no, s.site_name, s.waterbody_name, s.site_type,
    s.towns_display,
    (select list(t.town_name order by b.town_order)
       from bridge_site_town b join dim_town t using (town_sk)
       where b.site_sk = s.site_sk) as towns,
    s.counties, s.deep_county, s.county_matches_deep,
    s.watershed, s.basin, s.management, s.is_active, s.fish_stamp_rule, s.map_url,
    e.last_stock_date,
    current_date - e.last_stock_date as days_since_stocked
from dim_site s
left join last_event e using (site_id)
where s.is_current and (s.is_listed or s.site_source = 'report')
"""

# Event columns returned by /sites/{site_id} and /events.
EVENT_COLUMNS = """
    e.stock_date, e.on_map, e.in_report, e.first_seen_date, e.detection_lag_days, e.prior_stock_date,
    e.is_baseline, e.is_possible_correction, e.first_reported_as_of, e.report_file, e.report_page,
    e.report_site_name, e.report_towns, e.covers_multiple_sites, e.is_ice_stocking, e.date_notes,
    e.source_conflict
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
                (select count(distinct snapshot_date) from stg_snapshots) as snapshot_count,
                (select count(distinct site_id) from dim_site where is_current and is_listed) as site_count,
                (select count(distinct site_id) from dim_site where site_source = 'report') as report_only_site_count,
                -- Events are per site: a report row covering several map sites
                -- counts once per site. stocking_count counts it once.
                (select count(distinct event_sk) from fct_stocking_event) as event_count,
                (select count(distinct case when covers_multiple_sites
                                            then 'row|' || report_site_name || '|' || report_towns || '|' || stock_date
                                            else event_sk end)
                   from fct_stocking_event) as stocking_count,
                (select count(distinct event_sk) from fct_stocking_event where on_map and not is_baseline) as detected_event_count,
                (select count(distinct event_sk) from fct_stocking_event where in_report) as report_event_count,
                (select min(stock_date) from fct_stocking_event) as history_start,
                (select count(distinct source_file) from stg_pdf_stockings) as report_count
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
        include_report_sites: bool = Query(
            False, description="Include waters found only in DEEP's season reports, not on its map"
        ),
    ) -> dict[str, Any]:
        require_data()
        cached(response)
        where, params = [], []
        if not include_report_sites:
            where.append("site_source = 'map'")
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

    @app.get("/sites/{site_id}")
    def site(site_id: str, response: Response) -> dict[str, Any]:
        """One site by DEEP stock number (e.g. 27) or report-only site id (e.g. hopeville-pond)."""
        require_data()
        cached(response)
        found = store.query(f"select * from ({SITES_SQL}) where site_id = ?", [site_id])
        if not found:
            raise HTTPException(404, "No such site.")
        events = store.query(
            f"select {EVENT_COLUMNS} from fct_stocking_event e where e.site_id = ? order by e.stock_date desc",
            [site_id],
        )
        history = store.query(
            """
            select valid_from, valid_to, site_name, management, is_active, fish_stamp_rule, towns_display
            from dim_site where site_id = ? order by valid_from
            """,
            [site_id],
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
            True, description="Include dates already present when a site was first seen on the map"
        ),
        source: Literal["map", "report"] | None = Query(
            None, description="Only events seen on the map, or only events printed in a season report"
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
        if source == "map":
            where.append("e.on_map")
        elif source == "report":
            where.append("e.in_report")
        sql = f"""
            select e.site_id, s.site_source, e.stock_no, s.site_name, s.site_type, s.towns_display, s.counties,
                   s.basin, s.management, {EVENT_COLUMNS}, d.season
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
