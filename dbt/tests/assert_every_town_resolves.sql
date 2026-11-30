-- Every town parsed from DEEP's text must match a CT town (directly or via town_aliases).
select site_sk, town_name
from {{ ref('int_site_version_towns') }}
where county is null
