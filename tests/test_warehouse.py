from datetime import date

from conftest import CORRECTED, RECLASSIFIED, RESTOCKED


def test_sites_deduplicated(store):
    # 343 raw rows; multi-segment streams collapse to 335 sites.
    assert store.query("select count(*) n from dim_site where is_current and site_source = 'map'")[0]["n"] == 335


def test_restock_detected_with_lag(store):
    rows = store.query(
        "select stock_date, is_baseline, detection_lag_days "
        "from fct_stocking_event where stock_no = ? and on_map order by stock_date",
        [RESTOCKED],
    )
    assert rows == [
        {"stock_date": date(2026, 3, 11), "is_baseline": True, "detection_lag_days": None},
        {"stock_date": date(2026, 11, 28), "is_baseline": False, "detection_lag_days": 2},
    ]


def test_prior_stock_date_spans_both_sources(store):
    rows = store.query(
        "select stock_date, prior_stock_date from fct_stocking_event where stock_no = ? order by stock_date",
        [RESTOCKED],
    )
    assert rows[0]["prior_stock_date"] is None
    assert all(r["prior_stock_date"] == prev["stock_date"] for prev, r in zip(rows, rows[1:]))


def test_backwards_date_flagged_as_correction(store):
    rows = store.query(
        "select stock_date, is_possible_correction from fct_stocking_event "
        "where stock_no = ? and on_map order by first_seen_date",
        [CORRECTED],
    )
    assert [r["is_possible_correction"] for r in rows] == [False, True]
    assert rows[-1]["stock_date"] == date(2026, 10, 6)


def test_attribute_change_creates_new_version(store):
    rows = store.query(
        "select management, valid_from, valid_to, is_current from dim_site where stock_no = ? order by valid_from",
        [RECLASSIFIED],
    )
    assert [(r["management"], r["is_current"]) for r in rows] == [
        ("No Special Management", False),
        ("Trout Management Area", True),
    ]
    assert rows[0]["valid_to"] == rows[1]["valid_from"] == date(2026, 12, 2)


def test_towns_and_counties(store):
    rows = {
        r["site_name"]: r
        for r in store.query(
            "select site_name, counties, county_matches_deep from dim_site "
            "where is_current and site_name in ('Candlewood Lake', 'Hockanum River TMA')"
        )
    }
    assert rows["Candlewood Lake"]["counties"] == ["Fairfield", "Litchfield"]
    assert rows["Hockanum River TMA"]["county_matches_deep"] is False  # DEEP says Tolland; Manchester is Hartford


def test_alias_duplicate_town_kept_once(store):
    towns = store.query(
        "select t.town_name from bridge_site_town b join dim_town t using (town_sk) "
        "join dim_site s using (site_sk) where s.is_current and s.site_name = 'Willimantic River (below TMA)' "
        "order by b.town_order"
    )
    assert [t["town_name"] for t in towns] == ["Mansfield", "Coventry", "Columbia", "Windham"]


def test_report_history_loaded(store):
    # DEEP's season reports from Oct 2020 on; a date in both sources is one event.
    row = store.query(
        "select min(stock_date) lo, count(*) filter (where in_report) n, "
        "count(*) filter (where in_report and on_map) both_sources from fct_stocking_event"
    )[0]
    assert row["lo"] < date(2021, 1, 1)
    assert row["n"] > 3000
    assert row["both_sources"] > 200


def test_combined_report_row_attaches_to_each_site(store):
    # Spring reports print "Blackberry River - WTMA class 3 (and Open)", which
    # covers map sites 149 and 9012; fall reports list the WTMA stretch alone.
    rows = store.query(
        "select stock_no, list(stock_date order by stock_date) dates from fct_stocking_event "
        "where report_site_name = 'Blackberry River - WTMA class 3 (and Open)' and covers_multiple_sites "
        "group by stock_no order by stock_no"
    )
    assert [r["stock_no"] for r in rows] == [149, 9012]
    assert rows[0]["dates"] == rows[1]["dates"]
    fall_only = store.query(
        "select stock_no from fct_stocking_event where stock_date = '2025-10-16' and stock_no in (149, 9012)"
    )
    assert fall_only == [{"stock_no": 149}]


def test_report_only_sites(store):
    rows = store.query(
        "select site_id, stock_no, counties, county_matches_deep, is_listed from dim_site "
        "where site_source = 'report' order by site_id"
    )
    assert len(rows) == 7
    hopeville = next(r for r in rows if r["site_id"] == "hopeville-pond")
    assert hopeville["stock_no"] is None and hopeville["counties"] == ["New London"]
    assert hopeville["county_matches_deep"] is None and hopeville["is_listed"] is False


def test_source_conflicts(store):
    rows = store.query(
        "select stock_no, stock_date, source_conflict from fct_stocking_event "
        "where source_conflict is not null order by stock_no, stock_date"
    )
    found = {(r["stock_no"], r["stock_date"]): r["source_conflict"] for r in rows}
    # Reports print 4/22/2026; the map still shows 4/11 as the last stocking.
    assert found[(916, date(2026, 4, 22))] == "after_map_last"  # Kent Falls Brook
    # Map shows 3/10/2025; the spring 2025 reports print 3/24 and never 3/10.
    assert found[(1136, date(2025, 3, 10))] == "not_in_report"  # Morgan Brook
    assert found[(1136, date(2025, 3, 24))] == "after_map_last"
