import duckdb
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import STATS_SQL, create_app
from conftest import RESTOCKED


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_meta(client):
    body = client.get("/meta").json()
    assert body["snapshot_count"] == 3
    assert body["latest_snapshot"] == "2026-12-02"
    assert body["detected_event_count"] == 2
    assert body["report_event_count"] > 3000
    assert body["reports_start"] < "2021-01-01"
    assert body["earliest_stock_date"] <= body["reports_start"]
    # One stocking is one site on one date: no second, coarser count.
    assert "stocking_count" not in body
    assert body["source"] == "Connecticut DEEP Inland Fisheries"


def test_sites_filters_and_caching(client):
    resp = client.get("/sites", params={"county": "Fairfield", "type": "lake"})
    assert resp.status_code == 200
    assert resp.headers["cache-control"].startswith("public, max-age=")
    sites = resp.json()["sites"]
    assert "Candlewood Lake" in {s["site_name"] for s in sites}
    assert all("Fairfield" in s["counties"] and s["site_type"] == "lake" for s in sites)


def test_site_detail(client):
    body = client.get(f"/sites/{RESTOCKED}").json()
    assert body["site_name"] == "Aspetuck River"
    assert body["towns"] == ["Easton", "Fairfield", "Weston"]
    assert body["last_stock_date"] == "2026-11-28"
    map_events = [e for e in body["events"] if e["on_map"]]
    assert [e["stock_date"] for e in map_events] == ["2026-11-28", "2026-03-11"]
    assert any(e["in_report"] and e["report_file"] for e in body["events"])


def test_site_not_found(client):
    assert client.get("/sites/999999").status_code == 404


def test_events_exclude_baseline(client):
    events = client.get("/events", params={"include_baseline": "false"}).json()["events"]
    assert all(not e["is_baseline"] for e in events)
    detected = [e for e in events if e["on_map"]]
    assert {e["stock_no"] for e in detected} == {RESTOCKED, 5001}


def test_events_source_filter(client):
    events = client.get("/events", params={"source": "map", "include_baseline": "false"}).json()["events"]
    assert {e["stock_no"] for e in events} == {RESTOCKED, 5001}
    report = client.get("/events", params={"source": "report", "since": "2026-04-01", "until": "2026-04-30"}).json()
    assert report["count"] > 0 and all(e["in_report"] for e in report["events"])


def test_report_only_sites_are_opt_in(client):
    default = {s["site_id"] for s in client.get("/sites").json()["sites"]}
    assert "hopeville-pond" not in default
    sites = client.get("/sites", params={"include_report_sites": "true"}).json()["sites"]
    hopeville = next(s for s in sites if s["site_id"] == "hopeville-pond")
    assert hopeville["site_source"] == "report" and hopeville["stock_no"] is None
    body = client.get("/sites/hopeville-pond").json()
    assert body["site_name"] == "Hopeville Pond" and body["events"]
    assert all(e["in_report"] and not e["on_map"] for e in body["events"])


def test_loading_returns_503(tmp_path):
    client = TestClient(create_app(Settings(local_raw_path=tmp_path, work_dir=tmp_path)))
    assert client.get("/health").status_code == 503
    assert client.get("/sites").status_code == 503


def test_rate_limit_returns_429_with_cors(tmp_path):
    app = create_app(Settings(local_raw_path=tmp_path, work_dir=tmp_path, rate_limit_per_ip=2, rate_limit_global=100))
    client = TestClient(app)
    headers = {"Origin": "https://example.com"}
    codes = [client.get("/sites", headers=headers).status_code for _ in range(3)]
    assert codes == [503, 503, 429]
    limited = client.get("/sites", headers=headers)
    assert int(limited.headers["retry-after"]) >= 1
    assert limited.headers["access-control-allow-origin"] == "*"
    assert client.get("/health").status_code == 503  # health is exempt, never 429


def test_warehouse_has_its_own_rate_limit(tmp_path):
    # Range reads of the warehouse file neither use up nor are blocked by the
    # shared limit the dashboard's requests count against.
    app = create_app(Settings(
        local_raw_path=tmp_path, work_dir=tmp_path, rate_limit_per_ip=2, rate_limit_global=100,
        warehouse_rate_limit_per_ip=3, warehouse_rate_limit_global=100,
    ))
    client = TestClient(app)
    assert [client.get("/warehouse.duckdb").status_code for _ in range(4)] == [503, 503, 503, 429]
    assert [client.get("/sites").status_code for _ in range(3)] == [503, 503, 429]


def test_sites_search_matches_name_or_town(client):
    by_town = client.get("/sites", params={"q": "MANSFIELD"}).json()["sites"]
    assert by_town and all(
        "mansfield" in s["site_name"].lower() or any("mansfield" in t.lower() for t in s["towns"]) for s in by_town
    )
    assert "Fenton River" in {s["site_name"] for s in by_town}  # matched by town, not name


def test_stats_describe_exactly_the_listed_sites(client):
    body = client.get("/sites", params={"county": "Litchfield", "q": "river"}).json()
    stats, sites = body["stats"], body["sites"]
    assert stats["sites"] == body["count"] == len(sites)
    listed = {s["site_id"] for s in sites}
    assert stats["most_stocked"]["site_id"] in listed
    assert stats["most_recent"]["site_id"] in listed
    assert stats["stocked_last_30_days"] == sum(
        1 for s in sites if s["days_since_stocked"] is not None and s["days_since_stocked"] <= 30
    )


def test_stats_count_combined_report_rows_per_site(client):
    # A combined report row (Blackberry WTMA 149 and Open 9012) counts once per
    # stretch, the same as two map dates would.
    both = client.get("/sites", params={"q": "blackberry"}).json()["stats"]["stockings_all_time"]
    events = sum(
        client.get(f"/sites/{n}").json()["event_count"] for n in (149, 9012)
    )
    assert both == events


def test_stats_spring_start(client):
    spring = client.get("/sites").json()["stats"]["spring_start"]
    assert spring["early"] <= spring["typical"] <= spring["late"]
    assert 2023 not in spring["years"]  # no surviving spring 2023 report
    assert spring["site_years"] > 1000


def test_spring_start_month_day_is_leap_safe():
    # The spring_start quantile expression from STATS_SQL, run on single dates.
    # Through day-of-year, 2024-03-20 (day 80 in a leap year) came out 03-21.
    expr = "strftime(quantile_disc(make_date(2000, month(first_date), day(first_date)), 0.5), '%m-%d')"
    assert expr in STATS_SQL
    con = duckdb.connect()
    for day, expected in [
        ("2024-02-29", "02-29"),
        ("2024-03-20", "03-20"),
        ("2023-03-20", "03-20"),
        ("2024-01-15", "01-15"),
    ]:
        got = con.execute(f"select {expr} from (select date '{day}' as first_date)").fetchone()[0]
        assert got == expected, day
    # Across years, the median is taken on the month-day, not the day count.
    got = con.execute(
        f"select {expr} from (values (date '2023-03-19'), (date '2024-03-20'), (date '2025-03-21')) t(first_date)"
    ).fetchone()[0]
    assert got == "03-20"


def test_stats_empty_filter(client):
    body = client.get("/sites", params={"q": "no such water"}).json()
    assert body["count"] == 0
    assert body["stats"]["stockings_all_time"] == 0 and body["stats"]["most_stocked"] is None


def test_breakdowns_match_listed_sites(client):
    body = client.get("/sites", params={"county": "Tolland"}).json()
    b = body["breakdowns"]
    assert sum(d["value"] for d in b["site_type"]) == body["count"]
    assert sum(d["value"] for d in b["basin"]) == body["count"]
    assert {d["label"] for d in b["site_type"]} <= {"stream", "lake"}
    assert b["county"][0] == {"label": "Tolland", "value": body["count"]}


def test_history_coverage(client):
    coverage = {c["year"]: c for c in client.get("/history").json()["coverage"]}
    assert coverage[2023]["spring"]["status"] == "missing"  # no spring 2023 report survived
    assert coverage[2021]["fall"]["status"] == "missing"
    assert coverage[2021]["spring"]["status"] == "partial"  # only "as of 3/9"
    assert coverage[2025]["spring"]["status"] == coverage[2025]["fall"]["status"] == "complete"
    assert coverage[2026]["spring"]["status"] == "complete"  # "Spring stocking is completed for 2026" (as of May 18)
    assert coverage[2022]["spring"]["status"] == "complete"  # "SPRING STOCKING IS NOW COMPLETED" (as of May 24)


def test_history_charts_follow_filters(client):
    body = client.get("/history", params={"county": "Litchfield"}).json()
    listed = {s["site_id"] for s in client.get("/sites", params={"county": "Litchfield"}).json()["sites"]}
    heat = body["heatmap"]["sites"]
    assert 0 < len(heat) <= 15 and {s["site_id"] for s in heat} <= listed
    assert all(sum(x["stockings"] for x in s["seasons"]) == s["total"] for s in heat)
    assert len(body["timeline"]["sites"]) <= 5
    assert all(body["timeline"]["start"] < d for s in body["timeline"]["sites"] for d in s["dates"])
    pace = body["pace"]
    assert 2023 not in pace["years"] and 2021 not in pace["years"]
    for line in pace["lines"]:
        totals = [p["total"] for p in line["points"]]
        assert totals == sorted(totals)  # cumulative


def test_sites_sort_puts_missing_values_last(client):
    for order in ("asc", "desc"):
        rows = client.get("/sites", params={"sort": "last_stock_date", "order": order}).json()["sites"]
        dates = [r["last_stock_date"] for r in rows]
        dated = [d for d in dates if d]
        assert dated == sorted(dated, reverse=order == "desc")
        assert all(d is None for d in dates[len(dated):])
    names = [r["site_name"] for r in client.get("/sites", params={"sort": "site_name", "order": "asc"}).json()["sites"]]
    assert names == sorted(names)
    assert client.get("/sites", params={"sort": "bogus"}).status_code == 422


def test_site_events_page_and_label_their_source(client):
    site_id = client.get("/sites").json()["sites"][0]["site_id"]
    full = client.get(f"/sites/{site_id}").json()
    assert full["event_count"] == len(full["events"])
    page = client.get(f"/sites/{site_id}", params={"limit": 2, "offset": 1}).json()
    assert page["event_count"] == full["event_count"]
    assert page["events"] == full["events"][1:3]
    for e in full["events"]:
        expected = {(True, True): "Map and PDF report", (True, False): "Map", (False, True): "PDF report"}
        assert e["source_label"] == expected[(e["on_map"], e["in_report"])]


def test_spring_starts_at_earliest_february_report_date(client):
    pace = client.get("/history").json()["pace"]
    assert pace["start"] == "02-11"  # pre-season stocking in the spring 2021 report
    assert all(p["date"] >= "02-11" for line in pace["lines"] for p in line["points"])
    feb_2024 = [p for line in pace["lines"] if line["year"] == 2024 for p in line["points"] if p["date"] < "03-01"]
    assert feb_2024  # spring 2024 began 2/21
    years = client.get("/sites").json()["stats"]["spring_start"]["years"]
    assert 2021 not in years and 2023 not in years  # complete springs only


def test_heatmap_columns_are_complete_seasons(client):
    seasons = client.get("/history").json()["heatmap"]["seasons"]
    keys = [x["key"] for x in seasons]
    assert "2023-spring" not in keys and "2021-spring" not in keys and "2021-fall" not in keys
    assert {"2022-spring", "2024-spring", "2025-fall"} <= set(keys)
    assert keys == sorted(keys, key=lambda k: (k[:4], k[5:] == "fall"))  # chronological
    # Only the season in progress may be incomplete.
    assert sum(x["in_progress"] for x in seasons) <= 1


def test_recent_window_newest_first_or_fallback(client):
    body = client.get("/recent", params={"days": 365}).json()
    assert body["fallback"] is False and body["sites"]
    dates = [s["last_stock_date"] for s in body["sites"]]
    assert dates == sorted(dates, reverse=True)
    assert all(s["days_since_stocked"] <= 365 for s in body["sites"])
    # A window nothing falls in returns the most recent stockings instead.
    newest = min(s["days_since_stocked"] for s in body["sites"])
    if newest > 1:
        empty = client.get("/recent", params={"days": 1, "fallback": 3}).json()
        assert empty["fallback"] is True and len(empty["sites"]) == 3
        assert empty["sites"][0]["last_stock_date"] == dates[0]
    # Same filters as /sites.
    lakes = client.get("/recent", params={"days": 365, "type": "lake"}).json()["sites"]
    assert lakes and all(s["site_type"] == "lake" for s in lakes)


def test_warehouse_download(client, tmp_path):
    resp = client.get("/warehouse.duckdb")
    assert resp.status_code == 200
    # Header: "DUCK" then the storage version; 64 is DuckDB 1.0's format, which
    # every DuckDB from 1.0 on (and DuckDB-Wasm) can read.
    assert resp.content[8:12] == b"DUCK"
    assert int.from_bytes(resp.content[12:20], "little") == 64
    path = tmp_path / "warehouse.duckdb"
    path.write_bytes(resp.content)
    con = duckdb.connect(str(path), read_only=True)
    schemas = {r[0] for r in con.execute("select distinct schema_name from duckdb_tables()").fetchall()}
    assert schemas == {"main", "staging", "intermediate", "seeds"}
    # The marts are in main, so they need no prefix.
    events = con.execute("select count(distinct event_sk) from fct_stocking_event").fetchone()[0]
    assert events == client.get("/meta").json()["event_count"]
    assert con.execute("select count(*) from seeds.pdf_site_crosswalk").fetchone()[0] > 400


def test_warehouse_supports_head_and_ranges(client):
    # DuckDB's httpfs reads a remote file with a HEAD, then range requests.
    assert client.head("/warehouse.duckdb").status_code == 200
    part = client.get("/warehouse.duckdb", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100


def test_warehouse_ranges_work_cross_origin(client):
    # A browser on the site sends a CORS preflight for the Range header, then
    # needs to read Content-Range from the response.
    pre = client.options(
        "/warehouse.duckdb",
        headers={"Origin": "https://nathansilverman.com", "Access-Control-Request-Method": "GET",
                 "Access-Control-Request-Headers": "range"},
    )
    assert pre.status_code == 200 and "range" in pre.headers["access-control-allow-headers"].lower()
    part = client.get("/warehouse.duckdb", headers={"Origin": "https://nathansilverman.com", "Range": "bytes=0-99"})
    assert "content-range" in part.headers["access-control-expose-headers"].lower()
