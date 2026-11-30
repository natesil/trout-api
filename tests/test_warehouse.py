from datetime import date

from conftest import CORRECTED, RECLASSIFIED, RESTOCKED


def test_sites_deduplicated(store):
    # 343 raw rows; multi-segment streams collapse to 335 sites.
    assert store.query("select count(*) n from dim_site where is_current")[0]["n"] == 335


def test_restock_detected_with_lag(store):
    rows = store.query(
        "select stock_date, is_baseline, detection_lag_days, prior_stock_date "
        "from fct_stocking_event where stock_no = ? order by stock_date",
        [RESTOCKED],
    )
    assert rows == [
        {"stock_date": date(2026, 3, 11), "is_baseline": True, "detection_lag_days": None, "prior_stock_date": None},
        {"stock_date": date(2026, 11, 28), "is_baseline": False, "detection_lag_days": 2, "prior_stock_date": date(2026, 3, 11)},
    ]


def test_backwards_date_flagged_as_correction(store):
    rows = store.query(
        "select stock_date, is_possible_correction from fct_stocking_event where stock_no = ? order by first_seen_date",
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
