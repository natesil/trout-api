# Data dictionary

The tables the API reads (the dbt marts). Generated from `dbt/models/marts/_marts.yml` by `scripts/gen_data_dictionary.py`; edit the yml, not this file.
Column types are enforced by dbt model contracts.

| Table | Grain |
|---|---|
| [`fct_stocking_event`](#fct_stocking_event) | One row per site (stock_no) per stocking date. |
| [`dim_site`](#dim_site) | One row per site (stock_no) per version (valid_from). |
| [`bridge_site_town`](#bridge_site_town) | One row per site version (site_sk) per town. |
| [`dim_town`](#dim_town) | One row per town. |
| [`dim_date`](#dim_date) | One row per day. |

## fct_stocking_event

Stocking events. DEEP's map shows only each site's most recent stocking date, so an event is every distinct date a site has shown across the snapshots. Factless: DEEP publishes no fish counts or species per event.

**Grain:** One row per site (stock_no) per stocking date.

| Column | Type | Description |
|---|---|---|
| `event_sk` | `varchar` | Surrogate key, md5 of stock_no and stock_date. |
| `stock_no` | `integer` | DEEP's stocking number for the site (natural key of dim_site). |
| `site_sk` | `varchar` | The site version (dim_site) in effect on first_seen_date, so the event carries the site's name, management and towns as they were when the date appeared. |
| `stock_date` | `date` | Date the site was stocked, as DEEP published it. |
| `first_seen_date` | `date` | First snapshot that showed this date for the site. |
| `detection_lag_days` | `bigint` | Days from stock_date to first_seen_date, i.e. how long DEEP took to publish the date. Null for baseline events, where the date was already there when the site was first seen. |
| `prior_stock_date` | `date` | The site's previous stocking date, in the order the dates appeared. Null for the site's first event. |
| `is_baseline` | `boolean` | True when the date was already present in the first snapshot that showed the site. Its starting state, not a change the pipeline saw happen. |
| `is_possible_correction` | `boolean` | True when the date is earlier than prior_stock_date or within 3 days of it, which usually means DEEP fixed a typo rather than stocked again. |

## dim_site

Stocking sites as type 2 slowly changing dimension. A new version starts whenever any attribute below changes between snapshots (name, towns, management, active flag, fish stamp rule, map link, ...). A site has one version until DEEP changes one of these, e.g. Macedonia Brook going from Wild Trout Management Area to Trout Park. For one row per site, filter is_current.

**Grain:** One row per site (stock_no) per version (valid_from).

| Column | Type | Description |
|---|---|---|
| `site_sk` | `varchar` | Surrogate key, md5 of stock_no and valid_from. |
| `stock_no` | `integer` | DEEP's stocking number, the natural key. Stable across versions. |
| `site_name` | `varchar` | Site name as DEEP publishes it, e.g. "Beaver Brook (Barkhmsted)". |
| `waterbody_name` | `varchar` | Name of the stream or lake the site is on, without the site's qualifier. |
| `site_type` | `varchar` | 'stream' or 'lake'. |
| `towns_display` | `varchar` | Towns as DEEP lists them, e.g. "Easton, Fairfield, Weston". For one row per town, use bridge_site_town. |
| `deep_county` | `varchar` | County as DEEP publishes it. Wrong for some sites; see counties. |
| `counties` | `varchar[]` | Actual counties, derived from the site's towns using Connecticut's eight historical counties (Census 2020), sorted. |
| `county_matches_deep` | `boolean` | True when deep_county is one of the actual counties. |
| `watershed` | `varchar` | DEEP's watershed path, e.g. "CTR/Farmington". Null when DEEP leaves it blank. |
| `basin` | `varchar` | Major basin from the first level of the watershed path, e.g. "Connecticut River". Null when watershed is null. |
| `management` | `varchar` | DEEP management type, e.g. "No Special Management", "Trout Management Area", "Trout Park", "Wild Trout Management Area 3". |
| `is_active` | `boolean` | DEEP's active-site flag. |
| `fish_stamp_rule` | `varchar` | Trout and Salmon Stamp requirement: 'required_to_keep' (needed to keep trout) or 'required_to_fish' (needed to fish at all). Null if DEEP's link is missing or unrecognized. |
| `map_url` | `varchar` | Link to DEEP's PDF map of the site, upgraded to https. |
| `valid_from` | `date` | First snapshot with this version's attributes. |
| `valid_to` | `date` | First snapshot of the next version (exclusive). Null for the current version. |
| `is_current` | `boolean` | True for the site's latest version (valid_to is null). |
| `last_seen_date` | `date` | Last snapshot that had this version. |
| `is_listed` | `boolean` | True when this version is in the latest snapshot. False for sites DEEP has removed from the map. |

## bridge_site_town

Links site versions to towns. Many sites span several towns, so filter or group by town through this table rather than parsing towns_display. Towns are kept per version because DEEP can change a site's town list: join an event's site_sk here to get the towns as they were when the date appeared, or go through dim_site.is_current for today's towns.

**Grain:** One row per site version (site_sk) per town.

| Column | Type | Description |
|---|---|---|
| `site_sk` | `varchar` | Site version (dim_site). |
| `town_sk` | `varchar` | Town (dim_town). |
| `town_order` | `bigint` | Position of the town in DEEP's town list, starting at 1. |

## dim_town

Connecticut's 169 towns. DEEP's spelling variants and village names are resolved to these.

**Grain:** One row per town.

| Column | Type | Description |
|---|---|---|
| `town_sk` | `varchar` | Surrogate key, md5 of town_name. |
| `town_name` | `varchar` | Official town name. |
| `county` | `varchar` | Historical county (one of eight, Census 2020). |

## dim_date

Calendar from the earliest stocking date to the latest snapshot.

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
| `season` | `varchar` | Stocking season: 'spring' (March to June), 'fall' (September to November), otherwise 'off'. |
