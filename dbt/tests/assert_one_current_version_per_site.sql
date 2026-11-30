select stock_no, count(*) as n
from {{ ref('dim_site') }}
where is_current
group by stock_no
having count(*) <> 1
