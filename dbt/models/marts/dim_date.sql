-- Every day from the earliest stocking date through the end of the year after
-- the latest snapshot, so today's date is always in it. Also the stocking
-- calendar: spring runs from var('spring_start') to June 30; fall runs from
-- July 1 to the day before spring_start, so winter stockings count with the fall
-- season DEEP's fall/winter reports list them in. A fall season is named for the
-- year it starts in.
--
-- Coverage: whether the data for a day is complete, so a day with no stocking
-- means none happened rather than none recorded. A day is covered when its
-- season's surviving reports are complete (DEEP's last report came late enough
-- in the season), when its season is partial but the day is on or before the
-- last surviving report, or when it falls between the first and latest map
-- snapshot.

with bounds as (
    select
        least(
            (select min(last_stock_date) from {{ ref('stg_site_snapshots') }}),
            (select min(stock_date) from {{ ref('int_pdf_stocking_events') }}),
            (select min(snapshot_date) from {{ ref('stg_snapshots') }})
        ) as lo,
        make_date(year((select max(snapshot_date) from {{ ref('stg_snapshots') }})) + 1, 12, 31) as hi
),

days as (
    select cast(unnest(generate_series(lo, hi, interval 1 day)) as date) as date_day
    from bounds
),

-- Each season report, by its "as of" date. A Jan/Feb report is the winter
-- report of the previous year's fall; March to July is spring.
reports as (
    select source_file, any_value(as_of) as as_of
    from {{ ref('stg_pdf_stockings') }}
    group by source_file
),

report_seasons as (
    select
        case when month(as_of) <= 2 then year(as_of) - 1 else year(as_of) end as season_year,
        case when month(as_of) between 3 and 7 then 'spring' else 'fall' end as season,
        max(as_of) as reported_through
    from reports
    group by 1, 2
),

snapshots as (
    select min(snapshot_date) as first_snapshot, max(snapshot_date) as latest_snapshot
    from {{ ref('stg_snapshots') }}
),

calendar as (
    select
        date_day,
        case
            when strftime(date_day, '%m-%d') >= '{{ var("spring_start") }}' and month(date_day) <= 6 then 'spring'
            else 'fall'
        end as season,
        case
            when strftime(date_day, '%m-%d') < '{{ var("spring_start") }}' then year(date_day) - 1
            else year(date_day)
        end as season_year
    from days
),

with_coverage as (
    select
        c.*,
        r.reported_through,
        case
            when r.reported_through is null then 'missing'
            when c.season = 'spring' and strftime(r.reported_through, '%m-%d') >= '{{ var("spring_complete_by") }}' then 'complete'
            when c.season = 'fall'
                and (month(r.reported_through) <= 2 or strftime(r.reported_through, '%m-%d') >= '{{ var("fall_complete_by") }}')
                then 'complete'
            else 'partial'
        end as season_coverage,
        c.date_day between s.first_snapshot and s.latest_snapshot as covered_by_map
    from calendar c
    cross join snapshots s
    left join report_seasons r on r.season_year = c.season_year and r.season = c.season
)

select
    date_day,
    year(date_day) as year,
    month(date_day) as month,
    monthname(date_day) as month_name,
    weekofyear(date_day) as iso_week,
    isodow(date_day) as day_of_week,
    dayname(date_day) as day_name,
    isodow(date_day) in (6, 7) as is_weekend,
    season,
    season_year,
    season_year::varchar || '-' || season as season_key,
    season_coverage,
    reported_through as season_reported_through,
    season_coverage = 'complete'
        or (season_coverage = 'partial' and date_day <= reported_through) as covered_by_reports,
    covered_by_map,
    season_coverage = 'complete'
        or (season_coverage = 'partial' and date_day <= reported_through)
        or covered_by_map as is_covered
from with_coverage
