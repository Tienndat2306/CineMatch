with directors as (
    select
        m.tmdb_id,
        (c->>'id')::bigint as person_id,
        c->>'name'         as person_name,
        'Director'         as role,
        0                  as billing_order
    from {{ ref('stg_tmdb_movie') }} m
    cross join lateral jsonb_array_elements(coalesce(m.credits_json->'crew', '[]'::jsonb)) as c
    where c->>'job' = 'Director'
      and c->>'id' is not null
),
creators as (
    select
        m.tmdb_id,
        (c->>'id')::bigint as person_id,
        c->>'name'         as person_name,
        'Director'         as role,
        0                  as billing_order
    from {{ ref('stg_tmdb_movie') }} m
    cross join lateral jsonb_array_elements(coalesce(m.creators_json, '[]'::jsonb)) as c
    where c->>'id' is not null
),
top_cast as (
    select
        m.tmdb_id,
        (c->>'id')::bigint                       as person_id,
        c->>'name'                               as person_name,
        'Cast'                                   as role,
        coalesce((c->>'order')::int, 999) + 1    as billing_order
    from {{ ref('stg_tmdb_movie') }} m
    cross join lateral jsonb_array_elements(coalesce(m.credits_json->'cast', '[]'::jsonb)) as c
    where c->>'id' is not null
      and coalesce((c->>'order')::int, 999) < 5
)
select distinct on (tmdb_id, person_id, role)
    tmdb_id,
    person_id,
    person_name,
    role,
    billing_order
from (
    select * from directors
    union all
    select * from creators
    union all
    select * from top_cast
) p
order by tmdb_id, person_id, role, billing_order asc
