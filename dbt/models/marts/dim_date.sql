-- Every day from the earliest stocking date through the end of the year after
-- the latest snapshot, so today's date is always in it. Also the stocking
-- calendar: spring runs from var('spring_start') to June 30; fall runs from
-- July 1 to the day before spring_start, so winter stockings count with the fall
-- season DEEP's fall/winter reports list them in. A fall season is named for the
-- year it starts in.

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
    season_year::varchar || '-' || season as season_key
from (
    select
        *,
        case
            when strftime(date_day, '%m-%d') >= '{{ var("spring_start") }}' and month(date_day) <= 6 then 'spring'
            else 'fall'
        end as season,
        case
            when strftime(date_day, '%m-%d') < '{{ var("spring_start") }}' then year(date_day) - 1
            else year(date_day)
        end as season_year
    from days
)
