{# Glob for one kind of raw file across every snapshot folder, e.g. raw_glob('streams'). #}
{% macro raw_glob(name) -%}
'{{ env_var("TROUT_RAW_PATH") | replace("'", "''") }}/*/{{ name }}.json'
{%- endmacro %}

{# Sites stocked "never / not recently" carry this date instead of NULL. #}
{% macro placeholder_stock_date() -%}
date '2010-01-01'
{%- endmacro %}
