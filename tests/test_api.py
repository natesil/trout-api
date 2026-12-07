from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from conftest import RESTOCKED


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_meta(client):
    body = client.get("/meta").json()
    assert body["snapshot_count"] == 3
    assert body["latest_snapshot"] == "2026-12-02"
    assert body["detected_event_count"] == 2
    assert body["report_event_count"] > 3000
    assert body["history_start"] < "2021-01-01"
    # Combined report rows count once per site in event_count, once overall in stocking_count.
    assert body["event_count"] - body["stocking_count"] == 95 - 46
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
