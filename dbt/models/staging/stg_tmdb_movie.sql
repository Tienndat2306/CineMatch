with ranked_movies as (
    select
        tmdb_id,
        fetched_at,
        run_id,
        source_list,
        payload,
        row_number() over (partition by tmdb_id order by fetched_at desc) as rn
    from {{ source('bronze', 'tmdb_movie_raw') }}
),
ranked_tv as (
    select
        tmdb_id,
        fetched_at,
        run_id,
        source_list,
        payload,
        row_number() over (partition by tmdb_id order by fetched_at desc) as rn
    from {{ source('bronze', 'tmdb_tv_raw') }}
),
movies as (
    select
        tmdb_id::bigint                                                                   as tmdb_id,
        tmdb_id::bigint                                                                   as source_tmdb_id,
        'movie'::text                                                                     as media_type,
        payload->>'title'                                                                 as title,
        coalesce(nullif(payload->>'title_en', ''), payload->>'original_title', payload->>'title') as title_en,
        payload->>'original_title'                                                        as original_title,
        coalesce(nullif(payload->>'overview', ''), payload->>'overview_en')               as overview,
        coalesce(nullif(payload->>'overview_en', ''), nullif(payload->>'overview', ''))   as overview_en,
        nullif(payload->>'tagline', '')                                                   as tagline,
        coalesce(nullif(payload->>'tagline_en', ''), nullif(payload->>'tagline', ''))     as tagline_en,
        nullif(payload->>'release_date', '')::date                                        as release_date,
        payload->>'status'                                                                as status,
        nullif(payload->>'runtime', '')::int                                              as runtime_min,
        null::int                                                                         as number_of_seasons,
        null::int                                                                         as number_of_episodes,
        nullif(payload->>'vote_average', '')::numeric                                     as vote_average,
        nullif(payload->>'vote_count', '')::int                                           as vote_count,
        nullif(payload->>'popularity', '')::numeric                                       as popularity,
        payload->'external_ids'->>'imdb_id'                                               as imdb_id,
        payload->>'poster_path'                                                           as poster_path,
        coalesce(payload->'genres', '[]'::jsonb)                                          as genres_json,
        coalesce(payload->'keywords'->'keywords', '[]'::jsonb)                            as keywords_json,
        coalesce(payload->'credits', '{}'::jsonb)                                         as credits_json,
        '[]'::jsonb                                                                       as creators_json,
        coalesce(payload->'videos'->'results', '[]'::jsonb)                               as videos_json,
        fetched_at
    from ranked_movies
    where rn = 1
),
tv as (
    select
        (10000000000::bigint + tmdb_id::bigint)                                           as tmdb_id,
        tmdb_id::bigint                                                                   as source_tmdb_id,
        'tv'::text                                                                        as media_type,
        payload->>'name'                                                                  as title,
        coalesce(nullif(payload->>'name_en', ''), payload->>'original_name', payload->>'name') as title_en,
        payload->>'original_name'                                                         as original_title,
        coalesce(nullif(payload->>'overview', ''), payload->>'overview_en')               as overview,
        coalesce(nullif(payload->>'overview_en', ''), nullif(payload->>'overview', ''))   as overview_en,
        nullif(payload->>'tagline', '')                                                   as tagline,
        coalesce(nullif(payload->>'tagline_en', ''), nullif(payload->>'tagline', ''))     as tagline_en,
        nullif(payload->>'first_air_date', '')::date                                      as release_date,
        payload->>'status'                                                                as status,
        nullif(payload->'episode_run_time'->>0, '')::int                                  as runtime_min,
        nullif(payload->>'number_of_seasons', '')::int                                    as number_of_seasons,
        nullif(payload->>'number_of_episodes', '')::int                                   as number_of_episodes,
        nullif(payload->>'vote_average', '')::numeric                                     as vote_average,
        nullif(payload->>'vote_count', '')::int                                           as vote_count,
        nullif(payload->>'popularity', '')::numeric                                       as popularity,
        payload->'external_ids'->>'imdb_id'                                               as imdb_id,
        payload->>'poster_path'                                                           as poster_path,
        coalesce(payload->'genres', '[]'::jsonb)                                          as genres_json,
        coalesce(payload->'keywords'->'results', '[]'::jsonb)                             as keywords_json,
        coalesce(payload->'credits', '{}'::jsonb)                                         as credits_json,
        coalesce(payload->'created_by', '[]'::jsonb)                                      as creators_json,
        coalesce(payload->'videos'->'results', '[]'::jsonb)                               as videos_json,
        fetched_at
    from ranked_tv
    where rn = 1
)
select * from movies
union all
select * from tv
