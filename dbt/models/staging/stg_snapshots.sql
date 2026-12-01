-- One row per snapshot (one per day DEEP edited the data), from each snapshot's manifest.json.
select
    cast(regexp_extract(filename, '(\d{4}-\d{2}-\d{2})[/\\]manifest\.json$', 1) as date) as snapshot_date,
    cast(fetched_at as timestamptz) as fetched_at,
    coalesce(cast(geometry as boolean), false) as included_geometry,
    cast(layers.streams.features as integer) as streams_rows,
    cast(layers.lakes.features as integer) as lakes_rows
from read_json({{ raw_glob('manifest') }}, filename = true, union_by_name = true)
