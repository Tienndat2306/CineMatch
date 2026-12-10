{% snapshot snap_movie_status %}
{{
    config(
        target_schema='snapshots',
        unique_key='tmdb_id',
        strategy='check',
        check_cols=['status', 'release_date', 'title']
    )
}}
select
    tmdb_id,
    status,
    release_date,
    title
from {{ ref('stg_tmdb_movie') }}
{% endsnapshot %}
