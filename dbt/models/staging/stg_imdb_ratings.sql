select distinct on (tconst)
    tconst,
    average_rating as imdb_rating,
    num_votes      as imdb_votes,
    loaded_at
from {{ source('bronze', 'imdb_ratings_raw') }}
where tconst is not null
order by tconst, loaded_at desc
