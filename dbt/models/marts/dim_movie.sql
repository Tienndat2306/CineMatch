with last_run as (
    select run_id
    from {{ source('bronze', 'tmdb_list_membership') }}
    order by fetched_at desc
    limit 1
),
lm as (
    select
        tmdb_id,
        bool_or(list_name = 'now_playing') as is_now,
        bool_or(list_name = 'upcoming')    as is_up
    from {{ source('bronze', 'tmdb_list_membership') }}
    where run_id = (select run_id from last_run)
    group by tmdb_id
),
trailers as (
    select distinct on (m.tmdb_id)
        m.tmdb_id,
        v->>'key' as trailer_key
    from {{ ref('stg_tmdb_movie') }} m
    cross join lateral jsonb_array_elements(m.videos_json) as v
    where v->>'site' = 'YouTube'
      and v->>'type' in ('Trailer', 'Teaser')
    order by
        m.tmdb_id,
        (v->>'type' = 'Trailer') desc,
        coalesce((v->>'official')::boolean, false) desc
)
select
    m.tmdb_id,
    m.source_tmdb_id,
    m.media_type,
    m.title,
    m.title_en,
    m.original_title,
    m.overview,
    m.overview_en,
    m.tagline,
    m.tagline_en,
    m.release_date,
    m.status,
    m.runtime_min,
    m.number_of_seasons,
    m.number_of_episodes,
    m.vote_average,
    m.vote_count,
    m.popularity,
    m.imdb_id,
    r.imdb_rating,
    r.imdb_votes,
    m.poster_path,
    t.trailer_key,
    case
        when lm.is_now then 'now_playing'
        when lm.is_up  then 'upcoming'
        else 'catalog'
    end as showing_status,
    m.fetched_at
from {{ ref('stg_tmdb_movie') }} m
left join lm using (tmdb_id)
left join {{ ref('stg_imdb_ratings') }} r on m.imdb_id = r.tconst
left join trailers t using (tmdb_id)
