-- Every date token in the PDF reports parses to a real date, except DEEP's
-- own typos listed here. A new failure means a new typo (add it with a note)
-- or a parsing problem.
--   3/38  Blackledge River (lower section), spring 2022 (both May reports)

select source_file, pdf_name, date_text
from {{ ref('stg_pdf_stockings') }}
where not is_valid_date
  and not (date_text = '3/38' and pdf_name like 'Blackledge River%')
