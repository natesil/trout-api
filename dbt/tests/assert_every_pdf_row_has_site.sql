-- Every (name, towns) spelling in the PDF rows has a crosswalk entry, so no
-- stocking date is dropped by the join in int_pdf_stocking_events.

select distinct s.pdf_name, s.pdf_towns
from {{ ref('stg_pdf_stockings') }} s
left join {{ ref('pdf_site_crosswalk') }} x
    on x.pdf_name = s.pdf_name
    and coalesce(x.pdf_towns, '') = s.pdf_towns
where x.pdf_name is null
