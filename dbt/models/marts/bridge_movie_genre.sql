select distinct
    m.tmdb_id,
    (g->>'id')::int as genre_id
from {{ ref('stg_tmdb_movie') }} m
cross join lateral jsonb_array_elements(m.genres_json) as g
where g->>'id' is not null
