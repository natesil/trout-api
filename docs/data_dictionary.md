# Data dictionary

The tables the API reads (the dbt marts). Generated from `dbt/models/marts/_marts.yml` by `scripts/gen_data_dictionary.py`; edit the yml, not this file.
Column types are enforced by dbt model contracts.

| Table | Grain |
|---|---|
| [`fct_stocking_event`](#fct_stocking_event) | One row per site (site_id) per stocking date. |
| [`dim_site`](#dim_site) | One row per site (site_id) per version (valid_from). |
| [`bridge_site_town`](#bridge_site_town) | One row per site version (site_sk) per town. |
| [`dim_report`](#dim_report) | One row per report PDF (report_file). |
| [`dim_town`](#dim_town) | One row per town. |
| [`dim_date`](#dim_date) | One row per day. |

## How the tables join

```mermaid
erDiagram
    fct_stocking_event {
        varchar site_sk FK
        varchar site_id FK
        date stock_date FK
        date first_seen_date FK
        varchar report_file FK
    }
    dim_site {
        varchar site_sk PK
        varchar site_id
    }
    bridge_site_town {
        varchar site_sk FK
        varchar town_sk FK
    }
    dim_report {
        varchar report_file PK
    }
    dim_town {
        varchar town_sk PK
    }
    dim_date {
        date date_day PK
    }
    dim_site ||--o{ fct_stocking_event : "site_sk"
    dim_site ||..o{ fct_stocking_event : "site_id where is_current"
    dim_date ||--o{ fct_stocking_event : "stock_date"
    dim_date ||--o{ fct_stocking_event : "first_seen_date"
    dim_report ||--o{ fct_stocking_event : "report_file"
    dim_site ||--o{ bridge_site_town : "site_sk"
    dim_town ||--o{ bridge_site_town : "town_sk"
```

Facts point at a site version through `site_sk` (the site as it was) or at the site itself through `site_id` with `is_current` (the site as it is today).

| From | To | Use it for |
|---|---|---|
| `fct_stocking_event.site_sk` | `dim_site.site_sk` | The site as it was when the date was first published (name, management type, towns then). |
| `fct_stocking_event.site_id` | `dim_site.site_id` where `is_current` | The site as it is today. Without the is_current filter you get one row per version. |
| `fct_stocking_event.stock_date` | `dim_date.date_day` | Calendar attributes of the stocking date (year, month, season). |
| `fct_stocking_event.first_seen_date` | `dim_date.date_day` | Calendar attributes of the day the map first showed the date. |
| `fct_stocking_event.report_file` | `dim_report.report_file` | The season report PDF a date was first printed in, and its archived copy on the Wayback Machine. |
| `bridge_site_town.site_sk` | `dim_site.site_sk` | The towns of one site version. From the fact, go through its site_sk for the towns as they were. |
| `bridge_site_town.town_sk` | `dim_town.town_sk` | Town name and county. |

## fct_stocking_event

Stocking events from two sources. The map: DEEP's stocking map shows only each site's latest date, so every distinct date a site has shown in our snapshots is an event. The reports: DEEP's season report PDFs from Oct 2020 to Oct 2026, archived on the Wayback Machine, which list every date of a season. A date found in both is one event. Factless: DEEP publishes no fish counts per event.

**Grain:** One row per site (site_id) per stocking date.

| Column | Type | Description |
|---|---|---|
| `event_sk` | `varchar` | Surrogate key, md5 of site_id and stock_date. One stocking is one site on one date, so count(distinct event_sk) counts stockings, per site or statewide. |
| `site_sk` | `varchar` | The site version (dim_site) in effect when the date was first published (first_seen_date or first_reported_as_of, whichever is earlier). Report dates from before our snapshots began use the site's first version. |
| `site_id` | `varchar` | The site's natural key (dim_site.site_id). |
| `stock_no` | `integer` | DEEP's stocking number. Null for sites only in the reports. |
| `stock_date` | `date` | Date the site was stocked, as DEEP published it. |
| `on_map` | `boolean` | True when a map snapshot showed this date for the site. |
| `in_report` | `boolean` | True when a season report printed this date for the site. |
| `first_seen_date` | `date` | First map snapshot that showed this date. Null when not on_map. |
| `detection_lag_days` | `bigint` | Days from stock_date to first_seen_date: how long the map took to show the date. Only for map events we saw appear; null for baseline events and for report-only events. |
| `prior_stock_date` | `date` | The site's previous stocking date from either source. Null for its earliest event. |
| `is_baseline` | `boolean` | True when the date was already on the map in the first snapshot that showed the site: its starting state, not a change the pipeline saw happen. False for report-only events. |
| `is_possible_correction` | `boolean` | Map events only: true when the date is earlier than the map's previous date for the site, or within 3 days of it, which usually means DEEP fixed a typo rather than stocked again. |
| `first_reported_as_of` | `date` | "As of" date of the earliest report that printed this date. Null when not in_report. |
| `report_file` | `varchar` | That report's file name: the Wayback Machine capture timestamp plus .pdf. Null when not in_report. dim_report has its archived copy. |
| `report_page` | `integer` | Page of that report where the date was printed. |
| `report_site_name` | `varchar` | The site's name as that report printed it, e.g. "Quinebaug River" for a row covering several map sites. |
| `report_towns` | `varchar` | The towns as that report printed them. |
| `n_reports` | `bigint` | Number of report versions that printed this date (reports are cumulative through a season). |
| `covers_multiple_sites` | `boolean` | True when every report row with this date covered several map sites at once (e.g. "Blackberry River - WTMA class 3 (and Open)"), so the report doesn't say which stretch was stocked. The date goes on each site it covers and counts as a stocking on each, the same as the map would show it; report_site_name and report_file trace it back to the one report row. |
| `is_ice_stocking` | `boolean` | True when a report marked the date with an asterisk ("Dates with asterisks denote ice stocking"). |
| `date_notes` | `varchar[]` | Notes printed in parentheses after the date, e.g. "Brook Trout". |
| `source_conflict` | `varchar` | Where DEEP's map and reports disagree about this event. 'not_in_report': the map shows the date, but a surviving report covering it never printed it. 'after_map_last': a report printed the date, but a later map snapshot shows an earlier "last stocked" date. Null when they agree or only one source covers the date. |

## dim_site

Stocking sites as type 2 slowly changing dimension. A new version starts whenever any attribute below changes between snapshots (name, towns, management, active flag, fish stamp rule, map link, ...). A site has one version until DEEP changes one of these, e.g. Macedonia Brook going from Wild Trout Management Area to Trout Park. For one row per site, filter is_current. Also includes waters found only in DEEP's season reports (site_source = 'report'), one version each, with the map-only attributes null.

**Grain:** One row per site (site_id) per version (valid_from).

| Column | Type | Description |
|---|---|---|
| `site_sk` | `varchar` | Surrogate key, md5 of stock_no and valid_from (map sites) or of the report site id. |
| `site_id` | `varchar` | Natural key: the stock_no as text for map sites, a slug like "hopeville-pond" for report-only sites. Stable across versions. |
| `site_source` | `varchar` | 'map' for sites on DEEP's stocking map; 'report' for waters that appear only in DEEP's season reports. |
| `stock_no` | `integer` | DEEP's stocking number. Null for report-only sites. |
| `site_name` | `varchar` | Site name as DEEP publishes it, e.g. "Beaver Brook (Barkhmsted)". |
| `waterbody_name` | `varchar` | Name of the stream or lake the site is on, without the site's qualifier. |
| `site_type` | `varchar` | 'stream' or 'lake'. |
| `towns_display` | `varchar` | Towns as DEEP lists them, e.g. "Easton, Fairfield, Weston". For one row per town, use bridge_site_town. |
| `deep_county` | `varchar` | County as DEEP publishes it. Wrong for some sites; see counties. Null for report-only sites. |
| `counties` | `varchar[]` | Actual counties, derived from the site's towns using Connecticut's eight historical counties (Census 2020), sorted. |
| `county_matches_deep` | `boolean` | True when deep_county is one of the actual counties. Null when deep_county is null. |
| `watershed` | `varchar` | DEEP's watershed path, e.g. "CTR/Farmington". Null when DEEP leaves it blank. |
| `basin` | `varchar` | Major basin from the first level of the watershed path, e.g. "Connecticut River". Null when watershed is null. |
| `management` | `varchar` | DEEP management type, e.g. "No Special Management", "Trout Management Area", "Trout Park", "Wild Trout Management Area 3". |
| `is_active` | `boolean` | DEEP's active-site flag. |
| `fish_stamp_rule` | `varchar` | Trout and Salmon Stamp requirement: 'required_to_keep' (needed to keep trout) or 'required_to_fish' (needed to fish at all). Null if DEEP's link is missing or unrecognized. |
| `map_url` | `varchar` | Link to DEEP's PDF map of the site, upgraded to https. |
| `valid_from` | `date` | First snapshot with this version's attributes. For report-only sites, the first report that listed the site. |
| `valid_to` | `date` | First snapshot of the next version (exclusive). Null for the current version. |
| `is_current` | `boolean` | True for the site's latest version (valid_to is null). |
| `last_seen_date` | `date` | Last snapshot that had this version. For report-only sites, the last report that listed the site. |
| `is_listed` | `boolean` | True when this version is in the latest snapshot. False for sites DEEP has removed from the map and for report-only sites. |

## bridge_site_town

Links site versions to towns. Many sites span several towns, so filter or group by town through this table rather than parsing towns_display. Towns are kept per version because DEEP can change a site's town list: join an event's site_sk here to get the towns as they were when the date appeared, or go through dim_site.is_current for today's towns.

**Grain:** One row per site version (site_sk) per town.

| Column | Type | Description |
|---|---|---|
| `site_sk` | `varchar` | Site version (dim_site). |
| `town_sk` | `varchar` | Town (dim_town). |
| `town_order` | `bigint` | Position of the town in DEEP's town list, starting at 1. |

## dim_report

DEEP's season report PDFs recovered from the Wayback Machine: when each was archived, where to get the archived copy, and whether it had stocking tables to parse (early reports were prose only).

**Grain:** One row per report PDF (report_file).

| Column | Type | Description |
|---|---|---|
| `report_file` | `varchar` | The saved PDF's name, its Wayback capture timestamp plus .pdf. |
| `as_of` | `date` | The report's "as of" date. Null when it had no stocking tables. |
| `has_table_data` | `boolean` | True when the report had stocking tables that were parsed into pdf_report_rows. |
| `parsed_rows` | `bigint` | Table rows parsed from the report (each stocking is printed twice, by waterbody and by town). |
| `captured_at` | `timestamp` | When the Wayback Machine archived it (the earliest capture, if more than one). |
| `wayback_url` | `varchar` | The archived PDF on the Wayback Machine, as originally served. |
| `original_url` | `varchar` | Where DEEP published it when it was archived. |
| `pdf_sha256` | `varchar` | SHA-256 of the PDF, to confirm a downloaded copy is the one that was parsed. |
| `capture_count` | `bigint` | Wayback captures of this same PDF (2 when it was archived under two URL variants). |

## dim_town

Connecticut's 169 towns. DEEP's spelling variants and village names are resolved to these.

**Grain:** One row per town.

| Column | Type | Description |
|---|---|---|
| `town_sk` | `varchar` | Surrogate key, md5 of town_name. |
| `town_name` | `varchar` | Official town name. |
| `county` | `varchar` | Historical county (one of eight, Census 2020). |

## dim_date

Calendar from the earliest stocking date through the end of the year after the latest snapshot, and the one place the stocking seasons are defined. Join stock_date here for a stocking's season.

**Grain:** One row per day.

| Column | Type | Description |
|---|---|---|
| `date_day` | `date` | The day. |
| `year` | `bigint` | Calendar year. |
| `month` | `bigint` | Month number, 1 to 12. |
| `month_name` | `varchar` | Month name, e.g. "April". |
| `iso_week` | `bigint` | ISO week of the year. |
| `day_of_week` | `bigint` | ISO day of week, 1 (Monday) to 7 (Sunday). |
| `day_name` | `varchar` | Day name, e.g. "Saturday". |
| `is_weekend` | `boolean` | True on Saturday and Sunday. |
| `season` | `varchar` | Stocking season: 'spring' from the spring_start var (Feb 11) to June 30, otherwise 'fall'. Fall runs July 1 to Feb 10, so winter stockings count with the fall season DEEP's fall/winter reports list them in. |
| `season_year` | `bigint` | The year the season starts in. Jan 1 to Feb 10 belong to the previous year's fall. |
| `season_key` | `varchar` | season_year and season, e.g. "2025-fall". |
| `season_coverage` | `varchar` | How much of this day's season the surviving reports cover: 'complete' (the last report is from May 15 or later for spring, Nov 15 or later or a Jan/Feb winter report for fall), 'partial' (an earlier report only), or 'missing' (no report survived). |
| `season_reported_through` | `date` | The "as of" date of the season's last surviving report. Null when missing. |
| `covered_by_reports` | `boolean` | True when the reports cover this day: its season is complete, or partial and the day is on or before season_reported_through. |
| `covered_by_map` | `boolean` | True between the first and latest map snapshot, when every new map date was captured. |
| `is_covered` | `boolean` | True when the data for this day is complete (covered_by_reports or covered_by_map), so no stocking on this day means none happened. False means no stocking may only mean none was recorded. |
