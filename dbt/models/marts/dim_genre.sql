with from_ref as (
    select
        (g->>'id')::int as genre_id,
        g->>'name'      as genre_name,
        1               as priority
    from (
        select payload
        from {{ source('bronze', 'tmdb_genre_raw') }}
        order by fetched_at desc
        limit 1
    ) latest
    cross join lateral jsonb_array_elements(coalesce(latest.payload->'genres', '[]'::jsonb)) as g
),
from_movies as (
    select distinct
        (g->>'id')::int as genre_id,
        g->>'name'      as genre_name,
        2               as priority
    from {{ ref('stg_tmdb_movie') }} m
    cross join lateral jsonb_array_elements(m.genres_json) as g
),
combined as (
    select * from from_ref
    union all
    select * from from_movies
)
select distinct on (genre_id)
    genre_id,
    genre_name
from combined
where genre_id is not null
order by genre_id, priority asc
