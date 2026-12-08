-- One row per date printed in DEEP's season report PDFs: every date in every
-- table row of every report (Oct 2020 on). Reports are cumulative and print
-- each table twice (by waterbody, by town), so the same stocking appears many
-- times here; int_pdf_stocking_events collapses them.
--
-- Dates are printed as month/day. The year comes from the report's "as of"
-- date: a stocking can't be after the report, so each date gets the as_of
-- year, or the year before when it would land more than 30 days after as_of.
-- The 30 days allow for late edits (fall 2026 lists 10/6 in a report "as of
-- 10/05/2026"). This covers fall reports running into February and spring
-- reports reaching back to December.

with rows as (
    select
        source_file,
        as_of,
        page,
        y,
        "table" as table_no,
        trim(name) as pdf_name,
        trim(coalesce(town, '')) as pdf_towns,
        dates as dates_raw,
        -- A date token: optional ice-stocking asterisk on either side, m/d,
        -- and a note in parentheses right after it, e.g. "3/4 (Brook Trout)".
        regexp_extract_all(
            coalesce(dates, ''),
            '\*?\d{1,2}/\d{1,2}\*?(?:\s*\([^)]*\))?'
        ) as tokens
    from {{ ref('pdf_report_rows') }}
),

tokens as (
    select
        * exclude (tokens),
        unnest(tokens) as date_text,
        generate_subscripts(tokens, 1) as token_no
    from rows
),

parsed as (
    select
        *,
        cast(regexp_extract(date_text, '(\d{1,2})/(\d{1,2})', 1) as integer) as month_no,
        cast(regexp_extract(date_text, '(\d{1,2})/(\d{1,2})', 2) as integer) as day_no,
        nullif(trim(regexp_extract(date_text, '\(([^)]*)\)', 1)), '') as date_note,
        -- "Dates with asterisks denote ice stocking." (Fall/Winter 2025-26 report)
        date_text like '%*%' as is_ice_stocking
    from tokens
),

dated as (
    select
        *,
        -- NULL for dates that don't exist (DEEP typo "3/38", spring 2022).
        try_strptime(year(as_of) || '-' || month_no || '-' || day_no, '%Y-%m-%d')::date as same_year_date
    from parsed
)

select
    source_file,
    as_of,
    page,
    y,
    table_no,
    pdf_name,
    pdf_towns,
    dates_raw,
    token_no,
    date_text,
    case
        when same_year_date > as_of + interval 30 day then (same_year_date - interval 1 year)::date
        else same_year_date
    end as stock_date,
    date_note,
    is_ice_stocking,
    same_year_date is not null as is_valid_date
from dated
