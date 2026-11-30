select
    md5(town_name) as town_sk,
    town_name,
    county
from {{ ref('ct_towns') }}
