-- One row per site per stocking date found in DEEP's season report PDFs.
-- The same stocking is printed in both tables and in every later report of
-- the season; this keeps the earliest report that listed it as provenance.
--
-- Sites come from pdf_site_crosswalk: a map stock_no where the PDF name was
-- matched to exactly one map site, otherwise a PDF-only site keyed by its
-- normalized name, towns and management type (never forced onto a map site).

with dates as (
    select s.*, x.site_source, x.stock_no, x.pdf_site_key
    from {{ ref('stg_pdf_stockings') }} s
    join {{ ref('pdf_site_crosswalk') }} x
        on x.pdf_name = s.pdf_name
        and coalesce(x.pdf_towns, '') = s.pdf_towns
    where s.is_valid_date
),

ranked as (
    select
        *,
        row_number() over (
            partition by site_source, stock_no, pdf_site_key, stock_date
            order by as_of, source_file, table_no, page, y
        ) as report_rank
    from dates
)

select
    md5(site_source || '|' || coalesce(stock_no::varchar, pdf_site_key) || '|' || stock_date::varchar) as pdf_event_sk,
    site_source,
    stock_no,
    pdf_site_key,
    stock_date,
    -- Provenance: the earliest report (by its as_of date) that printed this date.
    min(as_of) as first_reported_as_of,
    any_value(source_file) filter (where report_rank = 1) as first_source_file,
    any_value(page) filter (where report_rank = 1) as first_page,
    any_value(pdf_name) filter (where report_rank = 1) as first_pdf_name,
    count(distinct source_file) as n_reports,
    bool_or(is_ice_stocking) as is_ice_stocking,
    list_sort(list_distinct(list(date_note) filter (where date_note is not null))) as date_notes
from ranked
group by site_source, stock_no, pdf_site_key, stock_date
