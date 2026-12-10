-- One row per season report PDF recovered from the Wayback Machine, with where
-- to get the archived copy and whether it had stocking tables to parse.

with captures as (
    select
        report_file,
        -- One URL per report: the shortest, when a report was archived twice.
        arg_min(wayback_url, length(original_url)) as wayback_url,
        arg_min(original_url, length(original_url)) as original_url,
        min(captured_at) as captured_at,
        any_value(pdf_sha256) as pdf_sha256,
        count(*) as capture_count
    from {{ ref('stg_wayback_captures') }}
    where is_pdf
    group by report_file
),

parsed as (
    select source_file as report_file, any_value(as_of) as as_of, count(*) as parsed_rows
    from {{ ref('pdf_report_rows') }}
    group by source_file
)

select
    c.report_file,
    p.as_of,
    p.report_file is not null as has_table_data,
    coalesce(p.parsed_rows, 0) as parsed_rows,
    c.captured_at,
    c.wayback_url,
    c.original_url,
    c.pdf_sha256,
    c.capture_count
from captures c
left join parsed p using (report_file)
