select stock_no, watershed
from {{ ref('dim_site') }}
where watershed is not null and basin is null
