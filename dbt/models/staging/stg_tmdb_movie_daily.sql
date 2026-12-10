select distinct on (tmdb_id, fetched_at::date)
    tmdb_id,
    fetched_at::date                              as snapshot_date,
    nullif(payload->>'vote_average', '')::numeric as tmdb_vote_average,
    nullif(payload->>'vote_count', '')::int       as tmdb_vote_count,
    nullif(payload->>'popularity', '')::numeric   as popularity,
    payload->'external_ids'->>'imdb_id'           as imdb_id
from {{ source('bronze', 'tmdb_movie_raw') }}
order by tmdb_id, fetched_at::date, fetched_at desc
