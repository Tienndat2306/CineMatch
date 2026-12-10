with genre_ids as (
    select
        tmdb_id,
        array_agg(genre_id order by genre_id) as genre_ids
    from {{ ref('bridge_movie_genre') }}
    group by tmdb_id
)
select
    m.*,
    coalesce(g.genre_ids, array[]::int[]) as genre_ids
from {{ ref('dim_movie') }} m
left join genre_ids g using (tmdb_id)
