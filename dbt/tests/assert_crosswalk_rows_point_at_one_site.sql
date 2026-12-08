-- Each crosswalk row names exactly one site: a stock_no for map rows, a
-- report_site_id for report rows.
select *
from {{ ref('pdf_site_crosswalk') }}
where (site_source = 'map') <> (stock_no is not null and report_site_id is null)
   or (site_source = 'report') <> (report_site_id is not null and stock_no is null)
