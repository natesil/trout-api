-- Type 2 history for each site: a new version starts whenever any tracked attribute
-- differs from the previous snapshot. Rebuilt from the full raw history every run,
-- so no state has to survive between builds.

with snapshots as (
    select
        *,
        md5(json_object(
            'site_type', site_type,
            'site_name', site_name,
            'waterbody_name', waterbody_name,
            'towns_raw', towns_raw,
            'deep_county', deep_county,
            'watershed', watershed,
            'management', management,
            'is_active', is_active,
            'fish_stamp_rule', fish_stamp_rule,
            'map_url', map_url
        )::varchar) as attr_hash
    from {{ ref('stg_site_snapshots') }}
),

flagged as (
    select
        *,
        attr_hash is distinct from lag(attr_hash) over (partition by stock_no order by snapshot_date) as starts_version
    from snapshots
),

numbered as (
    select
        *,
        sum(starts_version::integer) over (
            partition by stock_no order by snapshot_date rows unbounded preceding
        ) as version_no
    from flagged
),

versions as (
    -- Attributes are identical within a version (same hash), so any_value is exact.
    select
        stock_no,
        version_no,
        min(snapshot_date) as valid_from,
        max(snapshot_date) as last_seen_date,
        any_value(site_type) as site_type,
        any_value(site_name) as site_name,
        any_value(waterbody_name) as waterbody_name,
        any_value(towns_raw) as towns_raw,
        any_value(deep_county) as deep_county,
        any_value(watershed) as watershed,
        any_value(management) as management,
        any_value(is_active) as is_active,
        any_value(fish_stamp_rule) as fish_stamp_rule,
        any_value(map_url) as map_url
    from numbered
    group by stock_no, version_no
),

map_versions as (
    select
        md5(stock_no::varchar || '|' || valid_from::varchar) as site_sk,
        stock_no::varchar as site_id,
        'map' as site_source,
        *,
        lead(valid_from) over (partition by stock_no order by valid_from) as valid_to
    from versions
)

-- Waters only in DEEP's season reports join here as one version each.
select * from map_versions
union all by name
select * from {{ ref('int_report_sites') }}
