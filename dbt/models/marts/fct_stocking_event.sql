-- Factless fact: one row per site stocked on one date, from two sources.
--   map:    DEEP's stocking map only publishes each site's latest date, so a map
--           event is every distinct date a site has shown in our snapshots.
--   report: DEEP's season report PDFs (Oct 2020 to Oct 2026, archived on the
--           Wayback Machine), which list every date of the season.
-- A date in both is one event with on_map and in_report both true.

with map_observed as (
    select
        stock_no,
        last_stock_date as stock_date,
        min(snapshot_date) as first_seen_date
    from {{ ref('stg_site_snapshots') }}
    where last_stock_date is not null
    group by stock_no, last_stock_date
),

site_first_seen as (
    select stock_no, min(snapshot_date) as first_snapshot_date
    from {{ ref('stg_site_snapshots') }}
    group by stock_no
),

map_events as (
    select
        o.stock_no::varchar as site_id,
        o.stock_no,
        o.stock_date,
        o.first_seen_date,
        -- Dates already present the first time we saw a site are its starting
        -- state, not a change we watched happen.
        o.first_seen_date = f.first_snapshot_date as is_baseline,
        -- In the order the map showed them: a date that moved backwards or
        -- changed within 3 days is more likely a fix than a new stocking.
        coalesce(
            o.stock_date < lag(o.stock_date) over w
            or o.stock_date - lag(o.stock_date) over w <= 3,
            false
        ) as is_possible_correction
    from map_observed o
    join site_first_seen f using (stock_no)
    window w as (partition by o.stock_no order by o.first_seen_date, o.stock_date)
),

report_events as (
    select * from {{ ref('int_pdf_stocking_events') }}
),

combined as (
    select
        coalesce(m.site_id, r.site_id) as site_id,
        coalesce(m.stock_no, r.stock_no) as stock_no,
        coalesce(m.stock_date, r.stock_date) as stock_date,
        m.site_id is not null as on_map,
        r.site_id is not null as in_report,
        m.first_seen_date,
        coalesce(m.is_baseline, false) as is_baseline,
        coalesce(m.is_possible_correction, false) as is_possible_correction,
        r.first_reported_as_of,
        r.first_source_file as report_file,
        r.first_page as report_page,
        r.first_pdf_name as report_site_name,
        r.first_pdf_towns as report_towns,
        r.n_reports,
        coalesce(r.covers_multiple_sites, false) as covers_multiple_sites,
        coalesce(r.is_ice_stocking, false) as is_ice_stocking,
        r.date_notes
    from map_events m
    full join report_events r
        on r.site_id = m.site_id
        and r.stock_date = m.stock_date
),

-- Dates each surviving report covers: from its earliest printed date to its
-- "as of" date (exclusive, since a same-day stocking may not be printed yet).
report_periods as (
    select source_file, min(stock_date) as period_start, any_value(as_of) as as_of
    from {{ ref('stg_pdf_stockings') }}
    where is_valid_date
    group by source_file
),

flagged as (
    select
        c.*,
        case
            -- The map shows a date that a report covering it never printed.
            when c.on_map and not c.in_report and exists (
                select 1 from report_periods p
                where c.stock_date >= p.period_start and c.stock_date < p.as_of
            ) then 'not_in_report'
            -- A report printed a date, but a later map snapshot shows an
            -- earlier "last stocked" date for the site.
            when c.in_report and not c.on_map and c.stock_no is not null and exists (
                select 1 from {{ ref('stg_site_snapshots') }} s
                where s.stock_no = c.stock_no
                    and s.snapshot_date >= c.first_reported_as_of
                    and s.last_stock_date < c.stock_date
            ) then 'after_map_last'
        end as source_conflict,
        -- The date the event was first published anywhere, for picking the
        -- site version in effect.
        least(c.first_seen_date, c.first_reported_as_of) as first_known_date
    from combined c
),

versioned as (
    -- Site attributes as of first_known_date: the latest version starting on or
    -- before it, or the site's first version for dates from before our
    -- snapshots began (all report history).
    select
        f.*,
        v.site_sk,
        row_number() over (
            partition by f.site_id, f.stock_date
            order by case when v.valid_from <= f.first_known_date then v.valid_from end desc nulls last, v.valid_from
        ) as version_rank
    from flagged f
    join {{ ref('int_site_versions') }} v on v.site_id = f.site_id
)

select
    md5(site_id || '|' || stock_date::varchar) as event_sk,
    -- The real-world stocking. Same as event_sk, except that a report row
    -- covering several map sites gives all of its site events one shared id,
    -- so count(distinct stocking_id) counts that stocking once.
    case
        when covers_multiple_sites
            then md5('report|' || report_site_name || '|' || report_towns || '|' || stock_date::varchar)
        else md5(site_id || '|' || stock_date::varchar)
    end as stocking_id,
    site_sk,
    site_id,
    stock_no,
    stock_date,
    on_map,
    in_report,
    first_seen_date,
    case when on_map and not is_baseline then first_seen_date - stock_date end as detection_lag_days,
    lag(stock_date) over (partition by site_id order by stock_date) as prior_stock_date,
    is_baseline,
    is_possible_correction,
    first_reported_as_of,
    report_file,
    report_page,
    report_site_name,
    report_towns,
    n_reports,
    covers_multiple_sites,
    is_ice_stocking,
    date_notes,
    source_conflict
from versioned
where version_rank = 1
