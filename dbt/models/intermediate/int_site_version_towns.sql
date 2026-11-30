-- Split each site version's town text ("Easton, Fairfield, Weston" or
-- "Waterbury - Beacon Falls") into one row per town, resolving aliases and villages.
-- A town listed twice once aliased (Windham, Willimantic) is kept once.

with parts as (
    select
        site_sk,
        trim(unnest(string_split_regex(towns_raw, '\s*(?:,| - )\s*'))) as raw_town,
        generate_subscripts(string_split_regex(towns_raw, '\s*(?:,| - )\s*'), 1) as position
    from {{ ref('int_site_versions') }}
),

resolved as (
    select
        p.site_sk,
        p.raw_town,
        p.position,
        coalesce(a.town_name, p.raw_town) as town_name
    from parts p
    left join {{ ref('town_aliases') }} a on a.raw_spelling = p.raw_town
    where p.raw_town <> ''
),

deduped as (
    select site_sk, town_name, min(position) as first_position
    from resolved
    group by site_sk, town_name
)

select
    d.site_sk,
    row_number() over (partition by d.site_sk order by d.first_position) as town_order,
    d.town_name,
    t.county
from deduped d
left join {{ ref('ct_towns') }} t on t.town_name = d.town_name
