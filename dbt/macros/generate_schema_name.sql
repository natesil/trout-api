{#
  Use a model's +schema as written ("staging", not dbt's default
  "main_staging"). Models without one (the marts) stay in the target
  schema, main, so the consumption tables need no prefix.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ (custom_schema_name or target.schema) | trim }}
{%- endmacro %}
