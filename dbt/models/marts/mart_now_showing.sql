select *
from {{ ref('dim_movie_with_genres') }}
where showing_status = 'now_playing'
order by popularity desc nulls last, release_date desc nulls last
