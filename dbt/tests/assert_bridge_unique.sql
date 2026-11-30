select site_sk, town_sk, count(*) as n
from {{ ref('bridge_site_town') }}
group by site_sk, town_sk
having count(*) > 1
