-- One row per site per stocking date found in DEEP's season report PDFs.
-- The same stocking is printed in both tables and in every later report of
-- the season; this keeps the earliest report that listed it as provenance.
--
-- Sites come from the hand-maintained pdf_site_crosswalk seed: a map stock_no,
-- or a report-only site (report_sites seed) for waters not on DEEP's map. A
-- report row that covers several map sites (e.g. "Blackberry River - WTMA
-- class 3 (and Open)") has one crosswalk row per site, so its dates attach to
-- every site it covers, flagged covers_multiple_sites.

with crosswalk as (
    select
        *,
        coalesce(stock_no::varchar, report_site_id) as site_id,
        count(*) over (partition by pdf_name, pdf_towns) > 1 as covers_multiple_sites
    from {{ ref('pdf_site_crosswalk') }}
),

dates as (
    select
        s.*,
        x.site_id,
        x.site_source,
        x.stock_no,
        x.report_site_id,
        x.covers_multiple_sites
    from {{ ref('stg_pdf_stockings') }} s
    join crosswalk x
        on x.pdf_name = s.pdf_name
        and coalesce(x.pdf_towns, '') = s.pdf_towns
    where s.is_valid_date
),

ranked as (
    select
        *,
        row_number() over (
            partition by site_id, stock_date
            order by as_of, source_file, table_no, page, y
        ) as report_rank
    from dates
)

select
    md5(site_id || '|' || stock_date::varchar) as pdf_event_sk,
    site_id,
    site_source,
    stock_no,
    report_site_id,
    stock_date,
    -- Provenance: the earliest report (by its as_of date) that printed this date.
    min(as_of) as first_reported_as_of,
    any_value(source_file) filter (where report_rank = 1) as first_source_file,
    any_value(page) filter (where report_rank = 1) as first_page,
    any_value(pdf_name) filter (where report_rank = 1) as first_pdf_name,
    any_value(pdf_towns) filter (where report_rank = 1) as first_pdf_towns,
    count(distinct source_file) as n_reports,
    -- True only when every report row with this date covered several sites;
    -- a row naming this site alone means the report placed it here.
    bool_and(covers_multiple_sites) as covers_multiple_sites,
    bool_or(is_ice_stocking) as is_ice_stocking,
    list_sort(list_distinct(list(date_note) filter (where date_note is not null))) as date_notes
from ranked
group by site_id, site_source, stock_no, report_site_id, stock_date
