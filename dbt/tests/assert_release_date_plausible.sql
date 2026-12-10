-- Fail if any movie has an implausible release date
select
    tmdb_id,
    title,
    release_date
from {{ ref('dim_movie') }}
where release_date > current_date + interval '5 years'
   or release_date < date '1888-01-01'
