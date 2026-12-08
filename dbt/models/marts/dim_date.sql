-- Every day from the earliest stocking date to the latest snapshot.

with bounds as (
    select
        least(
            (select min(last_stock_date) from {{ ref('stg_site_snapshots') }}),
            (select min(stock_date) from {{ ref('int_pdf_stocking_events') }}),
            (select min(snapshot_date) from {{ ref('stg_snapshots') }})
        ) as lo,
        (select max(snapshot_date) from {{ ref('stg_snapshots') }}) as hi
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
    case
        when month(date_day) between 3 and 6 then 'spring'
        when month(date_day) between 9 and 11 then 'fall'
        else 'off'
    end as season
from days
