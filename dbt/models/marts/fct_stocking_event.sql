-- Factless fact: one row per site stocked on one date. DEEP only publishes each
-- site's latest date, so an event is every distinct date a site has shown.

with observed as (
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

sequenced as (
    select
        o.*,
        -- Dates already present the first time we saw a site are its starting state,
        -- not a change we watched happen.
        o.first_seen_date = f.first_snapshot_date as is_baseline,
        lag(o.stock_date) over (partition by o.stock_no order by o.first_seen_date, o.stock_date) as prior_stock_date
    from observed o
    join site_first_seen f using (stock_no)
)

select
    md5(s.stock_no::varchar || '|' || s.stock_date::varchar) as event_sk,
    s.stock_no,
    -- Attributes as of the snapshot that first showed the event (always exists).
    v.site_sk,
    s.stock_date,
    s.first_seen_date,
    case when not s.is_baseline then s.first_seen_date - s.stock_date end as detection_lag_days,
    s.prior_stock_date,
    s.is_baseline,
    coalesce(
        s.stock_date < s.prior_stock_date or s.stock_date - s.prior_stock_date <= 3,
        false
    ) as is_possible_correction
from sequenced s
join {{ ref('int_site_versions') }} v
    on v.stock_no = s.stock_no
    and s.first_seen_date >= v.valid_from
    and (v.valid_to is null or s.first_seen_date < v.valid_to)
