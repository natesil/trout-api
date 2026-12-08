-- Each PDF date's year comes from the report's as_of date. A date ending up
-- far from its report would mean the year rule picked the wrong year. Across
-- the backfill the oldest date in any report is 176 days before its as_of, and
-- the latest is a day after it (fall 2026 lists 10/6 "as of 10/05/2026").

select source_file, as_of, pdf_name, date_text, stock_date
from {{ ref('stg_pdf_stockings') }}
where is_valid_date
  and (stock_date < as_of - interval 240 day or stock_date > as_of + interval 30 day)
