select
    vt.site_sk,
    t.town_sk,
    vt.town_order
from {{ ref('int_site_version_towns') }} vt
join {{ ref('dim_town') }} t on t.town_name = vt.town_name
