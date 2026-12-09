"""Open, read-only API over CT DEEP trout stocking history."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Response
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

# Headline numbers for a set of sites. {sites} is SITES_SQL filtered by
# SiteFilters, so the stats always describe exactly the sites listed.
STATS_SQL = """
with sites as ({sites}),
ev as (select e.* from fct_stocking_event e join sites using (site_id)),
spring_firsts as (
    -- Each site's first spring stocking in each complete spring (see
    -- SPRING_SQL), from the season reports only: they list every stocking, so
    -- a first date is right for every complete spring.
    select site_id, year(stock_date) as year, min(stock_date) as first_date
    from ev
    where in_report
      and year(stock_date) in (select unnest(?::integer[]))
      and strftime(stock_date, '%m-%d') between ? and '06-30'
    group by 1, 2
),
counts as (
    select site_id, count(distinct event_sk) as n from ev group by site_id
)
select
    (select count(*) from sites) as sites,
    (select count(*) from sites where days_since_stocked <= 30) as stocked_last_30_days,
    (select {{'date': last_stock_date, 'site_id': site_id, 'site_name': site_name}}
       from sites where last_stock_date is not null
       order by last_stock_date desc, site_name limit 1) as most_recent,
    -- A report row covering several map sites is one stocking (stocking_id).
    (select count(distinct stocking_id) from ev) as stockings_all_time,
    (select min(stock_date) from ev) as earliest_stock_date,
    (select min(stock_date) from ev where in_report) as reports_start,
    (select {{'site_id': c.site_id, 'site_name': s.site_name, 'stockings': c.n}}
       from counts c join sites s using (site_id)
       order by c.n desc, s.site_name limit 1) as most_stocked,
    -- When a typical site gets its first spring fish: the median over every
    -- (site, year) first date, with the middle half as a range, shown as
    -- month-day (MM-DD). Each date is moved onto one leap reference year
    -- (2000) before taking quantiles, so Feb 29 is a valid date and nothing
    -- after it shifts by a day (day-of-year counts differ in leap years).
    (select {{
        'typical': strftime(quantile_disc(make_date(2000, month(first_date), day(first_date)), 0.5), '%m-%d'),
        'early': strftime(quantile_disc(make_date(2000, month(first_date), day(first_date)), 0.25), '%m-%d'),
        'late': strftime(quantile_disc(make_date(2000, month(first_date), day(first_date)), 0.75), '%m-%d'),
        'site_years': count(*),
        'years': list(distinct year order by year)
     }} from spring_firsts having count(*) > 0) as spring_start
"""


# Site counts by attribute for the "current" charts, over the filtered sites.
# A site with towns in two counties counts in both.
BREAKDOWNS_SQL = """
with sites as ({sites})
select
    coalesce((select list({{'label': label, 'value': n}} order by n desc, label) from (
        select coalesce(basin, 'Not listed') as label, count(*) as n from sites group by 1)), []) as basin,
    coalesce((select list({{'label': label, 'value': n}} order by n desc, label) from (
        select label, count(*) as n from (select unnest(counties) as label from sites) group by 1)), []) as county,
    coalesce((select list({{'label': label, 'value': n}} order by n desc, label) from (
        select management as label, count(*) as n from sites where management is not null group by 1)), []) as management,
    coalesce((select list({{'label': label, 'value': n}} order by n desc, label) from (
        select site_type as label, count(*) as n from sites group by 1)), []) as site_type
"""

# Which stocking seasons the surviving reports cover, by calendar year. Spring
# reports run March to July; fall reports run August into the next February.
# A season is complete when its last report is late enough to include the
# season's end (spring: May 15, fall: November 15), partial when its reports
# stop earlier, and missing when no report survived.
COVERAGE_SQL = """
with reports as (
    select source_file, any_value(as_of) as as_of from stg_pdf_stockings group by source_file
),
seasons as (
    select
        case when month(as_of) <= 2 then year(as_of) - 1 else year(as_of) end as year,
        case when month(as_of) between 3 and 7 then 'spring' else 'fall' end as season,
        max(as_of) as through
    from reports group by 1, 2
),
years as (
    select unnest(range((select min(year) from seasons), year(current_date) + 1)) as year
),
status as (
    select y.year, v.season, s.through,
        case
            when s.through is null then 'missing'
            when v.season = 'spring' and strftime(s.through, '%m-%d') >= '05-15' then 'complete'
            when v.season = 'fall' and (month(s.through) <= 2 or strftime(s.through, '%m-%d') >= '11-15') then 'complete'
            else 'partial'
        end as status
    from years y cross join (values ('spring'), ('fall')) v(season)
    left join seasons s on s.year = y.year and s.season = v.season
)
select year,
    any_value({'status': status, 'through': through}) filter (where season = 'spring') as spring,
    any_value({'status': status, 'through': through}) filter (where season = 'fall') as fall
from status group by year order by year
"""


# When spring starts, as month-day. Chosen by hand from the surviving spring
# reports: 2/11 is the earliest pre-season stocking (2021; 2024 began 2/21,
# 2025 on 2/24). Spring reports also carry winter stockings (the 2022 report
# runs from 12/9, and 2/3-2/5/2025 also appear in the winter report), and
# nothing in a report marks where winter ends, so the date can't be derived.
# Every year's spring runs from this day to June 30.
SPRING_START = "02-11"

# Which season a date ({d}) falls in: spring is SPRING_START to June 30; fall
# is July 1 to the day before SPRING_START, so winter stockings count with the
# fall season that DEEP's fall/winter reports list them in. A fall season is
# named for the year it starts in.
SEASON_SQL = (
    "(case when strftime({d}, '%m-%d') >= '" + SPRING_START + "' and month({d}) <= 6"
    " then 'spring' else 'fall' end)"
)
SEASON_YEAR_SQL = "(case when strftime({d}, '%m-%d') < '" + SPRING_START + "' then year({d}) - 1 else year({d}) end)"


@dataclass
class SiteFilters:
    """The site filters /sites, /history and /recent all take, as query parameters
    (`filters: SiteFilters = Depends()`). Add a filter here and every endpoint
    gets it."""

    type: Literal["stream", "lake"] | None = None
    county: str | None = Query(None, description="Actual county, e.g. Litchfield")
    basin: str | None = None
    management: str | None = Query(None, description='e.g. "Trout Park"')
    active: bool | None = None
    include_report_sites: bool = Query(
        False, description="Include waters found only in DEEP's season reports, not on its map"
    )
    q: str | None = Query(None, max_length=100, description="Site name or town contains this text")

    def where(self, stocked_within_days: int | None = None) -> tuple[str, list[Any]]:
        """WHERE clause over SITES_SQL rows, and its parameters."""
        where, params = [], []
        if not self.include_report_sites:
            where.append("site_source = 'map'")
        if self.type:
            where.append("site_type = ?"); params.append(self.type)
        if self.county:
            where.append("list_contains(counties, ?)"); params.append(self.county)
        if self.basin:
            where.append("basin = ?"); params.append(self.basin)
        if self.management:
            where.append("management = ?"); params.append(self.management)
        if self.active is not None:
            where.append("is_active = ?"); params.append(self.active)
        if stocked_within_days is not None:
            where.append("days_since_stocked <= ?"); params.append(stocked_within_days)
        if self.q and self.q.strip():
            # Site name or any town contains the text, ignoring case.
            where.append(
                "(contains(lower(site_name), ?) or list_bool_or(list_transform(towns, lambda t: contains(lower(t), ?))))"
            )
            params += [self.q.strip().lower()] * 2
        return ("where " + " and ".join(where)) if where else "", params

    def sites_sql(self, stocked_within_days: int | None = None) -> tuple[str, list[Any]]:
        """SITES_SQL filtered to these sites, and its parameters."""
        where, params = self.where(stocked_within_days)
        return f"select * from ({SITES_SQL}) {where}", params


# Event columns returned by /sites/{site_id} and /events.
EVENT_COLUMNS = """
    e.stock_date, e.stocking_id, e.on_map, e.in_report, e.first_seen_date, e.detection_lag_days, e.prior_stock_date,
    e.is_baseline, e.is_possible_correction, e.first_reported_as_of, e.report_file, e.report_page,
    e.report_site_name, e.report_towns, e.covers_multiple_sites, e.is_ice_stocking, e.date_notes,
    e.source_conflict,
    case
        when e.on_map and e.in_report then 'Map and PDF report'
        when e.on_map then 'Map'
        else 'PDF report'
    end as source_label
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

    def spring_window() -> dict[str, Any]:
        """Spring as stats and charts use it: the start day (MM-DD, through
        June 30) and the springs whose reports are complete."""
        coverage = store.query(COVERAGE_SQL)
        return {
            "start": SPRING_START,
            "years": [c["year"] for c in coverage if c["spring"]["status"] == "complete"],
        }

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
                -- is one event per site but one stocking (stocking_id).
                (select count(distinct event_sk) from fct_stocking_event) as event_count,
                (select count(distinct stocking_id) from fct_stocking_event) as stocking_count,
                (select count(distinct event_sk) from fct_stocking_event where on_map and not is_baseline) as detected_event_count,
                (select count(distinct event_sk) from fct_stocking_event where in_report) as report_event_count,
                -- The oldest date from any source (a map "last stocked" date can be
                -- years old), and where the season reports, which list every
                -- stocking, begin.
                (select min(stock_date) from fct_stocking_event) as earliest_stock_date,
                (select min(stock_date) from fct_stocking_event where in_report) as reports_start,
                (select count(distinct source_file) from stg_pdf_stockings) as report_count
            """
        )[0]
        build = store.current
        return {**stats, "data_commit": build.commit, "built_at": build.built_at, **ATTRIBUTION}

    @app.get("/sites")
    def sites(
        response: Response,
        filters: SiteFilters = Depends(),
        stocked_within_days: int | None = Query(None, ge=0),
        sort: Literal["site_name", "site_type", "towns", "management", "last_stock_date"] = "last_stock_date",
        order: Literal["asc", "desc"] = "desc",
    ) -> dict[str, Any]:
        """Sites matching the filters, plus headline stats computed over exactly those sites.

        Sites without a value for the sort column (e.g. never stocked) always come last."""
        require_data()
        cached(response)
        filtered, params = filters.sites_sql(stocked_within_days)
        key = {"towns": "array_to_string(towns, ', ')"}.get(sort, sort)
        rows = store.query(f"{filtered} order by {key} {order} nulls last, site_name, site_id", params)
        spring = spring_window()
        stats = store.query(STATS_SQL.format(sites=filtered), params + [spring["years"], spring["start"]])[0]
        breakdowns = store.query(BREAKDOWNS_SQL.format(sites=filtered), params)[0]
        return {"count": len(rows), "sites": rows, "stats": stats, "breakdowns": breakdowns}

    @app.get("/recent")
    def recent(
        response: Response,
        days: int = Query(14, ge=1, le=365, description="Window: sites last stocked this many days ago or less"),
        fallback: int = Query(6, ge=0, le=50, description="If none are in the window, return this many most recent instead"),
        filters: SiteFilters = Depends(),
    ) -> dict[str, Any]:
        """Sites matching the filters (same as /sites) stocked within `days`, newest first.

        Off-season the window is often empty; then `fallback` is true and `sites`
        holds the most recent stockings instead."""
        require_data()
        cached(response)
        filtered, params = filters.sites_sql()
        newest = "order by last_stock_date desc, site_name, site_id"
        rows = store.query(f"select * from ({filtered}) where days_since_stocked <= ? {newest}", params + [days])
        if rows:
            return {"days": days, "fallback": False, "sites": rows}
        rows = store.query(
            f"select * from ({filtered}) where last_stock_date is not null {newest} limit ?", params + [fallback]
        )
        return {"days": days, "fallback": True, "sites": rows}

    @app.get("/history")
    def history(
        response: Response,
        filters: SiteFilters = Depends(),
        top: int = Query(15, ge=1, le=50, description="Sites in the heatmap"),
    ) -> dict[str, Any]:
        """Chart data for the stocking history of the sites matching the filters (same filters as /sites)."""
        require_data()
        cached(response)
        filtered, params = filters.sites_sql()
        events = f"""
            with sites as ({filtered})
            select e.*, s.site_name from fct_stocking_event e join sites s using (site_id)
        """
        coverage = store.query(COVERAGE_SQL)

        # Heatmap: the most-stocked sites, one column per stocking season with a
        # complete surviving report, plus the season in progress. Seasons that
        # are missing or cut short in the archive are left out, so every cell
        # is a fair comparison.
        today = store.query(
            f"select {SEASON_YEAR_SQL.format(d='current_date')} as year, {SEASON_SQL.format(d='current_date')} as season"
        )[0]
        seasons = []
        for c in coverage:
            for name in ("spring", "fall"):
                current = c["year"] == today["year"] and name == today["season"]
                if c[name]["status"] == "complete" or current:
                    seasons.append({
                        "key": f"{c['year']}-{name}", "year": c["year"], "season": name,
                        "in_progress": current and c[name]["status"] != "complete",
                    })
        keys = [x["key"] for x in seasons]
        heatmap = store.query(
            f"""
            with ev as (
                select *,
                    {SEASON_YEAR_SQL.format(d='stock_date')}::varchar
                    || '-' || {SEASON_SQL.format(d='stock_date')} as season_key
                from ({events})
            ),
            shown as (select * from ev where season_key in (select unnest(?::varchar[]))),
            ranked as (
                select site_id, any_value(site_name) as site_name, count(distinct event_sk) as total
                from shown group by site_id
                order by total desc, site_name limit ?
            )
            select r.site_id, r.site_name, r.total,
                (select list({{'key': k, 'stockings': n}} order by k) from (
                    select season_key as k, count(distinct event_sk) as n from shown
                    where shown.site_id = r.site_id group by 1)) as seasons
            from ranked r order by r.total desc, r.site_name
            """,
            params + [keys, top],
        )

        # Timeline: the five most-stocked sites over the last 365 days, every date.
        timeline = store.query(
            f"""
            with ev as ({events}),
            recent as (select * from ev where stock_date > current_date - 365),
            ranked as (
                select site_id, any_value(site_name) as site_name, count(distinct event_sk) as total
                from recent group by site_id order by total desc, site_name limit 5
            )
            select r.site_id, r.site_name, r.total,
                (select list(stock_date order by stock_date) from recent where recent.site_id = r.site_id) as dates
            from ranked r order by r.total desc, r.site_name
            """,
            params,
        )

        # Season pace: stockings so far through each complete spring (see
        # SPRING_SQL). A report row covering several sites counts once.
        spring = spring_window()
        complete = spring["years"]
        pace = store.query(
            f"""
            with ev as ({events}),
            daily as (
                select year(stock_date) as year, stock_date, count(distinct stocking_id) as n
                from ev
                where year(stock_date) in (select unnest(?::integer[]))
                  and strftime(stock_date, '%m-%d') between ? and '06-30'
                group by 1, 2
            )
            select year, list({{'date': strftime(stock_date, '%m-%d'), 'total': cumulative}} order by stock_date) as points
            from (select *, sum(n) over (partition by year order by stock_date) as cumulative from daily)
            group by year order by year
            """,
            params + [complete, spring["start"]],
        )
        return {
            "coverage": coverage,
            "heatmap": {"seasons": seasons, "sites": heatmap},
            "timeline": {**store.query("select current_date - 365 as start, current_date as end")[0], "sites": timeline},
            "pace": {"start": spring["start"], "end": "06-30", "years": complete, "lines": pace},
        }

    @app.get("/sites/{site_id}")
    def site(
        site_id: str,
        response: Response,
        limit: int | None = Query(None, ge=1, le=1000, description="Most recent stocking dates to return (default: all)"),
        offset: int = Query(0, ge=0, description="Skip this many of the most recent dates"),
    ) -> dict[str, Any]:
        """One site by DEEP stock number (e.g. 27) or report-only site id (e.g. hopeville-pond).

        `events` are newest first; `event_count` is the total, for paging with limit and offset."""
        require_data()
        cached(response)
        found = store.query(f"select * from ({SITES_SQL}) where site_id = ?", [site_id])
        if not found:
            raise HTTPException(404, "No such site.")
        events = store.query(
            f"""select {EVENT_COLUMNS} from fct_stocking_event e where e.site_id = ?
                order by e.stock_date desc limit ? offset ?""",
            [site_id, limit, offset],
        )
        event_count = store.query(
            "select count(distinct event_sk) as n from fct_stocking_event where site_id = ?", [site_id]
        )[0]["n"]
        history = store.query(
            """
            select valid_from, valid_to, site_name, management, is_active, fish_stamp_rule, towns_display
            from dim_site where site_id = ? order by valid_from
            """,
            [site_id],
        )
        return {**found[0], "event_count": event_count, "events": events, "history": history}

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
