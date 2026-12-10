select *
from {{ ref('dim_movie_with_genres') }}
where showing_status = 'upcoming'
order by release_date asc nulls last, popularity desc nulls last
