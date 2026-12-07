select site_id, count(*) as n
from {{ ref('dim_site') }}
where is_current
group by site_id
having count(*) <> 1
