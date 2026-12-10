-- One row per Wayback Machine capture of DEEP's report PDF that was requested
-- (scripts/fetch_wayback_reports.py). Three captures were not PDFs (Wayback had
-- archived an error page) and have no report_file. Two captures can hold the
-- same report: 20250416051322 was archived under two URL variants.

select
    wayback_timestamp,
    strptime(wayback_timestamp, '%Y%m%d%H%M%S') as captured_at,
    original_url,
    -- "id_" returns the original archived bytes, without the Wayback toolbar.
    'https://web.archive.org/web/' || wayback_timestamp || 'id_/' || original_url as wayback_url,
    wayback_digest,
    archived_length,
    nullif(report_file, '') as report_file,
    nullif(pdf_sha256, '') as pdf_sha256,
    report_file is not null and report_file <> '' as is_pdf
from {{ ref('wayback_captures') }}
