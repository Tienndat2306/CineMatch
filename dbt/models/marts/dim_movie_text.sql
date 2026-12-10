with movie_genres as (
    select
        b.tmdb_id,
        array_agg(g.genre_name order by g.genre_id) as genres
    from {{ ref('bridge_movie_genre') }} b
    join {{ ref('dim_genre') }} g using (genre_id)
    group by b.tmdb_id
),
movie_keywords as (
    select
        m.tmdb_id,
        array_agg(distinct kw->>'name') as keywords
    from {{ ref('stg_tmdb_movie') }} m
    cross join lateral jsonb_array_elements(m.keywords_json) as kw
    where kw->>'name' is not null
    group by m.tmdb_id
)
select
    m.tmdb_id,
    m.title,
    m.original_title,
    m.overview,
    m.tagline,
    coalesce(mg.genres, array[]::text[])   as genres,
    coalesce(mk.keywords, array[]::text[]) as keywords
from {{ ref('stg_tmdb_movie') }} m
left join movie_genres mg using (tmdb_id)
left join movie_keywords mk using (tmdb_id)
