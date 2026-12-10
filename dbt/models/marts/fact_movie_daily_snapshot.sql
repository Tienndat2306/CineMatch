select
    d.tmdb_id,
    d.snapshot_date,
    d.tmdb_vote_average,
    d.tmdb_vote_count,
    d.popularity,
    r.imdb_rating,
    r.imdb_votes
from {{ ref('stg_tmdb_movie_daily') }} d
left join {{ ref('stg_imdb_ratings') }} r on d.imdb_id = r.tconst
