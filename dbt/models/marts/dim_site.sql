with counties as (
    select site_sk, list_sort(list_distinct(list(county))) as counties
    from {{ ref('int_site_version_towns') }}
    group by site_sk
),

latest as (
    select max(snapshot_date) as latest_snapshot_date from {{ ref('stg_snapshots') }}
)

select
    v.site_sk,
    v.site_id,
    v.site_source,
    v.stock_no,
    v.site_name,
    v.waterbody_name,
    v.site_type,
    v.towns_raw as towns_display,
    v.deep_county,
    c.counties,
    case when v.deep_county is not null then coalesce(list_contains(c.counties, v.deep_county), false) end as county_matches_deep,
    v.watershed,
    b.basin,
    v.management,
    v.is_active,
    v.fish_stamp_rule,
    v.map_url,
    v.valid_from,
    v.valid_to,
    v.valid_to is null as is_current,
    v.last_seen_date,
    v.last_seen_date = latest.latest_snapshot_date as is_listed
from {{ ref('int_site_versions') }} v
left join counties c on c.site_sk = v.site_sk
left join {{ ref('watershed_basins') }} b on b.code = trim(split_part(v.watershed, '/', 1))
cross join latest
