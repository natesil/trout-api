-- One row per site per snapshot. Streams drawn as several map segments arrive as
-- several identical rows; select distinct collapses them to one.

{% set layers = [('streams', 'STREAMS'), ('lakes', 'LAKES')] %}

with
{% for file, prefix in layers %}
{{ file }}_features as (
    select filename, unnest(features).attributes as a
    from read_json(
        {{ raw_glob(file) }},
        filename = true,
        union_by_name = true,
        -- DuckDB reserves about 2x this per read; files are ~0.2 MB (3.4 MB with geometry).
        maximum_object_size = 33554432
    )
),

{{ file }}_flat as (
    select
        filename,
        a.STOCKING_TABLE_STOCK_NO as stock_no,
        a.STOCKING_TABLE_WB_TYPE as wb_type,
        a.STOCKING_TABLE_NAME as site_name,
        a.{{ prefix }}_WATERBODY as waterbody_name,
        a.STOCKING_TABLE_TOWN as towns_raw,
        a.STOCKING_TABLE_COUNTY as deep_county,
        a.STOCKING_TABLE_WATERSHED as watershed,
        a.STOCKING_TABLE_MGT as management,
        a.STOCKING_TABLE_ACTIVE_SITE as active_site,
        a.STOCKING_TABLE_STOCKDATE as stockdate_ms,
        a.{{ prefix }}_FishStampStatus as fish_stamp_link,
        a.{{ prefix }}_MAP_LINK as map_link,
        a.STOCKING_TABLE_TODAY as today_ms
    from {{ file }}_features
),
{% endfor %}

unioned as (
    select * from streams_flat
    union all
    select * from lakes_flat
),

cleaned as (
    select
        cast(regexp_extract(filename, '(\d{4}-\d{2}-\d{2})[/\\][a-z]+\.json$', 1) as date) as snapshot_date,
        cast(stock_no as integer) as stock_no,
        case wb_type when 'R' then 'stream' when 'L' then 'lake' end as site_type,
        trim(site_name) as site_name,
        nullif(trim(waterbody_name), '') as waterbody_name,
        trim(towns_raw) as towns_raw,
        trim(deep_county) as deep_county,
        nullif(trim(watershed), '') as watershed,
        trim(management) as management,
        active_site = 'Y' as is_active,
        case
            when stockdate_ms is null then null
            when cast(epoch_ms(cast(stockdate_ms as bigint)) as date) = {{ placeholder_stock_date() }} then null
            else cast(epoch_ms(cast(stockdate_ms as bigint)) as date)
        end as last_stock_date,
        case
            when fish_stamp_link like '%4906ece89bdf45df83c6db2f2da3fdf2%' then 'required_to_keep'
            when fish_stamp_link like '%b57c39c0b7904caa87bc3e9c89bc5037%' then 'required_to_fish'
        end as fish_stamp_rule,
        regexp_replace(nullif(trim(map_link), ''), '^http://', 'https://') as map_url,
        epoch_ms(cast(today_ms as bigint)) as source_refreshed_at
    from unioned
)

select distinct * from cleaned
