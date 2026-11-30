-- Map segments of one site must collapse to a single row per snapshot.
select snapshot_date, stock_no, count(*) as n
from {{ ref('stg_site_snapshots') }}
group by snapshot_date, stock_no
having count(*) > 1
