-- Stocked waters that appear in DEEP's season reports but not on its stocking
-- map, shaped like a site version so they can join int_site_versions. One
-- version each: valid from the first report that listed them to the last.
-- Attributes only the map publishes (watershed, management, fish stamp rule,
-- map link, active flag, DEEP's county) are null.

with listed as (
    select x.report_site_id, min(r.as_of) as first_listed, max(r.as_of) as last_listed
    from {{ ref('pdf_report_rows') }} r
    join {{ ref('pdf_site_crosswalk') }} x
        on x.pdf_name = trim(r.name)
        and coalesce(x.pdf_towns, '') = trim(coalesce(r.town, ''))
    where x.site_source = 'report'
    group by x.report_site_id
)

select
    md5('report|' || s.report_site_id) as site_sk,
    s.report_site_id as site_id,
    'report' as site_source,
    cast(null as integer) as stock_no,
    1 as version_no,
    l.first_listed as valid_from,
    l.last_listed as last_seen_date,
    s.site_type,
    s.site_name,
    cast(null as varchar) as waterbody_name,
    s.towns_raw,
    cast(null as varchar) as deep_county,
    cast(null as varchar) as watershed,
    cast(null as varchar) as management,
    cast(null as boolean) as is_active,
    cast(null as varchar) as fish_stamp_rule,
    cast(null as varchar) as map_url,
    cast(null as date) as valid_to
from {{ ref('report_sites') }} s
join listed l using (report_site_id)
