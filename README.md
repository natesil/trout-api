# trout-api

An open, read-only API with the stocking history of Connecticut's trout streams and lakes.

CT DEEP's stocking map shows only each site's **most recent** stocking date. [trout-data](https://github.com/natesil/trout-data)
saves a copy of DEEP's data every day. This service rebuilds a small warehouse from those copies and treats every
new date a site shows as a stocking event.

History before the daily copies began comes from DEEP's season stocking reports (PDFs from October 2020 on, recovered
from the Internet Archive), which list every date of a season. `scripts/` holds the one-off extraction; its output is
committed as dbt seeds, so the service never needs the PDFs.

## How it works

1. On startup, and whenever `trout-data` gets a new commit (checked hourly), the service downloads the raw snapshots
   as a tarball. The repo is public, so no token is needed.
2. `dbt build` runs over them in DuckDB: staging → intermediate → a Kimball star, followed by data tests. A full
   rebuild takes a few seconds.
3. The new database replaces the old one. If a build fails, the previous data keeps serving.

The service keeps no state of its own: GitHub is the source of truth, and any container can rebuild everything.

## Model

| Table | Grain |
|---|---|
| `fct_stocking_event` | one site stocked on one date, from the map, the reports, or both (factless: DEEP publishes no fish counts) |
| `dim_site` | one row per site version (type 2), including `deep_county` vs. actual `counties`, plus 7 waters found only in the reports |
| `bridge_site_town` | site version × town, for sites that span several towns |
| `dim_town` | 169 CT towns with county |
| `dim_date` | one row per day, with stocking `season` |

Every column, with its type and meaning, is in the [data dictionary](docs/data_dictionary.md).

A site's `counties` come from its towns, using Connecticut's eight historical counties (Census 2020, the last
vintage before planning regions replaced them). DEEP's own value is kept as `deep_county`, and `county_matches_deep`
flags the sites where the two differ.

`is_baseline` marks dates that were already present the first time a site was seen. Those are its starting state,
not a change the pipeline saw happen. `is_possible_correction` flags dates that moved backwards or changed within 3 days.

Each event says where it came from (`on_map`, `in_report`) and, for report dates, which report and page printed it.
The reports and the map don't divide rivers the same way: when one report row covers several map sites (e.g.
"Blackberry River - WTMA class 3 (and Open)"), the date is attached to each of them with `covers_multiple_sites`.
`source_conflict` marks the few dates where DEEP's map and reports disagree. The site mapping is a hand-reviewed
seed, `dbt/seeds/pdf_site_crosswalk.csv`.

## Endpoints

| | |
|---|---|
| `GET /sites` | current sites with their last stocking from either source, plus `stats` (headline numbers) and `breakdowns` (site counts by basin, county, management, type) over exactly those sites. Site filters\*, `stocked_within_days`, `sort` (`site_name`, `site_type`, `towns`, `management`, `last_stock_date`) and `order` |
| `GET /sites/{site_id}` | one site (DEEP stock number, or a report-only id like `hopeville-pond`), with its events (newest first; page with `limit` / `offset`, total in `event_count`) and attribute history |
| `GET /recent` | sites stocked in the last `days` (default 14), newest first; if none, the `fallback` most recent instead. Site filters\* |
| `GET /history` | chart data: report `coverage` by season, a `heatmap` of the most-stocked sites by complete season, a 12-month `timeline` of the busiest sites, and spring `pace` (stockings so far, Feb 11 to Jun 30). Site filters\* |
| `GET /events` | stocking events. Filters: `since`, `until`, `type`, `county`, `basin`, `include_baseline`, `source` (`map` or `report`) |
| `GET /meta` | snapshot coverage, counts, data commit, attribution |
| `GET /warehouse.duckdb` | the whole warehouse as one DuckDB file (marts in `main`; `staging`, `intermediate` and `seeds` in their own schemas), in DuckDB's v1.0 storage format. Attach it from any DuckDB 1.0+: `ATTACH 'https://trout-api.nathansilverman.com/warehouse.duckdb' AS trout (READ_ONLY);`. Supports range requests, so DuckDB reads only what a query needs; has its own rate limit |
| `GET /health` | 200 once data is loaded, 503 before |
| `GET /docs` | OpenAPI docs |

\* Site filters, shared by `/sites`, `/recent` and `/history`: `type`, `county`, `basin`, `management`, `active`, `include_report_sites`, `q` (site name or town contains).

Rate limits: 30 requests/min per IP and 100/min in total. Responses can be cached for an hour.

## Development

```sh
uv venv --python 3.12 && uv pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                       # builds from tests/fixtures + synthetic days
WORK_DIR=/tmp/trout .venv/bin/uvicorn app.main:app  # pulls live data from GitHub
```

Configuration (all optional): `DATA_REPO`, `DATA_BRANCH`, `LOCAL_RAW_PATH`, `REFRESH_SECONDS`,
`RATE_LIMIT_PER_IP`, `RATE_LIMIT_GLOBAL`, `WAREHOUSE_RATE_LIMIT_PER_IP`, `WAREHOUSE_RATE_LIMIT_GLOBAL`, `CACHE_MAX_AGE`, `CORS_ORIGINS`, `WORK_DIR`.

## Deploy

Pushing to `main` runs the tests, publishes `ghcr.io/natesil/trout-api`, and calls the Render deploy hook in the
`RENDER_DEPLOY_HOOK` secret if one is set.

Source: [Connecticut DEEP Inland Fisheries](https://experience.arcgis.com/experience/6c0723c5e1174e0c85197d0caee20bc7).
Unofficial, not affiliated with CT DEEP.
