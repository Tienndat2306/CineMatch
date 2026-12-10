import os
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from recsys.content import recommend_content
from recsys.hybrid import recommend_hybrid

TMDB_IMG_BASE = "https://image.tmdb.org/t/p/w500"
TMDB_IMG_LARGE = "https://image.tmdb.org/t/p/w780"
STATIC_DIR = Path(__file__).resolve().parent / "static"
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "180"))

GENRE_NAMES_EN: dict[int, str] = {
    28: "Action",
    12: "Adventure",
    16: "Animation",
    35: "Comedy",
    80: "Crime",
    99: "Documentary",
    18: "Drama",
    10751: "Family",
    14: "Fantasy",
    36: "History",
    27: "Horror",
    10402: "Music",
    9648: "Mystery",
    10749: "Romance",
    878: "Science Fiction",
    10770: "TV Movie",
    53: "Thriller",
    10752: "War",
    37: "Western",
    10759: "Action & Adventure",
    10762: "Kids",
    10763: "News",
    10764: "Reality",
    10765: "Sci-Fi & Fantasy",
    10766: "Soap",
    10767: "Talk",
    10768: "War & Politics",
}

app = FastAPI(title="CineMatch API", version="0.3.0")

# Production-ready CORS & lightweight rate limiting
allow_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


@app.middleware("http")
async def security_and_rate_limit(request: Request, call_next):
    client_ip = (
        request.headers.get("cf-connecting-ip")
        or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    now = time.monotonic()
    bucket = _rate_buckets[client_ip]
    while bucket and now - bucket[0] > 60.0:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_PER_MIN:
        return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded. Please slow down."})
    bucket.append(now)

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def get_conn() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ.get("PGHOST", "postgres"),
        port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "cine"),
        password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "cinematch"),
        connect_timeout=5,
    )


def localize_genre(genre_id: int, genre_name_vi: str, lang: str = "vi") -> str:
    if lang == "en":
        return GENRE_NAMES_EN.get(int(genre_id), genre_name_vi)
    return genre_name_vi


def format_movie_card(r: dict, lang: str = "vi") -> dict:
    title = (r.get("title_en") or r.get("original_title") or r["title"]) if lang == "en" else r["title"]
    overview = (r.get("overview_en") or r.get("overview")) if lang == "en" else r.get("overview")
    return {
        "tmdb_id": r["tmdb_id"],
        "source_tmdb_id": r.get("source_tmdb_id", r["tmdb_id"]),
        "media_type": r.get("media_type", "movie"),
        "title": title,
        "original_title": r.get("original_title"),
        "overview": overview,
        "release_date": r["release_date"].isoformat() if r.get("release_date") else None,
        "number_of_seasons": r.get("number_of_seasons"),
        "number_of_episodes": r.get("number_of_episodes"),
        "vote_average": float(r["vote_average"]) if r.get("vote_average") is not None else None,
        "imdb_rating": float(r["imdb_rating"]) if r.get("imdb_rating") is not None else None,
        "showing_status": r.get("showing_status"),
        "poster_url": f"{TMDB_IMG_BASE}{r['poster_path']}" if r.get("poster_path") else None,
        "trailer_key": r.get("trailer_key"),
        "trailer_url": (
            f"https://www.youtube.com/watch?v={r['trailer_key']}"
            if r.get("trailer_key")
            else None
        ),
    }


def build_watch_links(
    source_tmdb_id: int,
    title: str,
    original_title: str | None,
    imdb_id: str | None,
    media_type: str = "movie",
) -> list[dict]:
    query_title = original_title or title
    q = quote_plus(query_title)
    tmdb_kind = "tv" if media_type == "tv" else "movie"
    links = [
        {
            "name": "TMDB Watch Providers",
            "tag": "Official",
            "url": f"https://www.themoviedb.org/{tmdb_kind}/{source_tmdb_id}/watch?locale=VN",
        },
        {
            "name": "Netflix",
            "tag": "Streaming",
            "url": f"https://www.netflix.com/search?q={q}",
        },
        {
            "name": "Apple TV",
            "tag": "Rent / Buy",
            "url": f"https://tv.apple.com/search?term={q}",
        },
        {
            "name": "Google Play",
            "tag": "Rent / Buy",
            "url": f"https://play.google.com/store/search?q={q}&c=movies",
        },
        {
            "name": "JustWatch (VN)",
            "tag": "Compare",
            "url": f"https://www.justwatch.com/vn/search?q={q}",
        },
    ]
    if imdb_id:
        links.append(
            {
                "name": "IMDb",
                "tag": "Ratings",
                "url": f"https://www.imdb.com/title/{imdb_id}/",
            }
        )
    return links


class RecRequest(BaseModel):
    session_id: UUID
    genres: list[int] = Field(default_factory=list)
    favorite_ids: list[int] = Field(min_length=1, max_length=10)
    only_showing: bool = False
    limit: int = Field(default=10, ge=1, le=30)
    lang: Literal["vi", "en"] = "vi"


class FeedbackRequest(BaseModel):
    session_id: UUID
    request_id: UUID
    tmdb_id: int
    event_type: Literal["like", "dislike", "open_trailer"]
    position: int | None = None


class LibraryToggleRequest(BaseModel):
    session_id: UUID
    tmdb_id: int
    status: Literal["watched", "watchlist", "favorite"]
    active: bool


class PreferencesRequest(BaseModel):
    session_id: UUID
    favorite_genres: list[int] | None = None
    favorite_people: list[int] | None = None


@app.get("/", include_in_schema=False)
def index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return {"message": "CineMatch API is running. Visit /docs for API documentation."}
    return FileResponse(str(index_file))


@app.get("/health")
def health():
    db_ok = False
    movies = 0
    embeddings = 0
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                db_ok = True
                cur.execute("SELECT count(*) FROM gold.dim_movie")
                movies = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM gold.movie_embedding")
                embeddings = cur.fetchone()[0]
    except Exception:
        pass
    return {
        "status": "ok" if db_ok else "degraded",
        "db": db_ok,
        "movies": movies,
        "embeddings": embeddings,
    }


@app.get("/genres")
def genres(lang: Literal["vi", "en"] = Query(default="vi")):
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT genre_id, genre_name FROM gold.dim_genre")
            items = [
                {
                    "genre_id": r["genre_id"],
                    "genre_name": localize_genre(r["genre_id"], r["genre_name"], lang),
                }
                for r in cur.fetchall()
            ]
            items.sort(key=lambda x: x["genre_name"])
            return {"items": items}


@app.get("/movies/search")
def search_movies(
    q: str = Query(default="", max_length=120),
    limit: int = Query(default=10, ge=1, le=30),
    lang: Literal["vi", "en"] = Query(default="vi"),
    media_type: Literal["all", "movie", "tv"] = Query(default="all"),
):
    q_clean = q.strip()
    mt_clause = "" if media_type == "all" else "AND m.media_type = %s"
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if q_clean:
                like = f"%{q_clean}%"
                params: list = [like, like, like]
                if media_type != "all":
                    params.append(media_type)
                params.append(limit)
                cur.execute(
                    f"""
                    SELECT m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                           m.original_title, m.overview, m.overview_en, m.release_date,
                           m.number_of_seasons, m.number_of_episodes,
                           m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status
                    FROM gold.dim_movie m
                    JOIN gold.movie_embedding e USING (tmdb_id)
                    WHERE (m.title ILIKE %s OR m.title_en ILIKE %s OR m.original_title ILIKE %s)
                      {mt_clause}
                    ORDER BY m.popularity DESC NULLS LAST
                    LIMIT %s
                    """,
                    tuple(params),
                )
            else:
                params = [media_type, limit] if media_type != "all" else [limit]
                cur.execute(
                    f"""
                    SELECT m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                           m.original_title, m.overview, m.overview_en, m.release_date,
                           m.number_of_seasons, m.number_of_episodes,
                           m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status
                    FROM gold.dim_movie m
                    JOIN gold.movie_embedding e USING (tmdb_id)
                    WHERE 1=1 {mt_clause}
                    ORDER BY m.popularity DESC NULLS LAST
                    LIMIT %s
                    """,
                    tuple(params),
                )
            rows = cur.fetchall()
    return {"items": [format_movie_card(r, lang=lang) for r in rows]}


@app.get("/movies/explore")
def explore_movies(
    q: str = Query(default="", max_length=120),
    media_type: Literal["all", "movie", "tv"] = Query(default="all"),
    genres: str = Query(default=""),
    person_id: int | None = Query(default=None),
    sort: Literal["rating", "newest", "popular"] = Query(default="rating"),
    lang: Literal["vi", "en"] = Query(default="vi"),
    limit: int = Query(default=25, ge=1, le=60),
):
    q_clean = q.strip()
    genre_ids = [int(g) for g in genres.split(",") if g.strip().isdigit()]

    where_parts = ["m.poster_path IS NOT NULL"]
    params: dict = {"limit": limit}

    if q_clean:
        where_parts.append(
            "(m.title ILIKE %(like)s OR m.title_en ILIKE %(like)s OR m.original_title ILIKE %(like)s)"
        )
        params["like"] = f"%{q_clean}%"
    if media_type != "all":
        where_parts.append("m.media_type = %(media_type)s")
        params["media_type"] = media_type
    if genre_ids:
        where_parts.append("m.genre_ids @> %(genres)s::int[]")
        params["genres"] = genre_ids
    if person_id is not None:
        where_parts.append(
            "EXISTS (SELECT 1 FROM gold.bridge_movie_person p WHERE p.tmdb_id = m.tmdb_id AND p.person_id = %(person_id)s)"
        )
        params["person_id"] = person_id

    where_sql = " AND ".join(where_parts)
    if sort == "newest":
        order_sql = "m.release_date DESC NULLS LAST, COALESCE(m.imdb_rating, m.vote_average, 0) DESC"
    elif sort == "popular":
        order_sql = "m.popularity DESC NULLS LAST, COALESCE(m.imdb_rating, m.vote_average, 0) DESC"
    else:
        order_sql = "COALESCE(m.imdb_rating, m.vote_average, 0) DESC, COALESCE(m.imdb_votes, m.vote_count, 0) DESC"

    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"SELECT count(*) AS total FROM gold.dim_movie_with_genres m WHERE {where_sql}",
                params,
            )
            total = int(cur.fetchone()["total"])
            cur.execute(
                f"""
                SELECT m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                       m.original_title, m.overview, m.overview_en, m.release_date,
                       m.number_of_seasons, m.number_of_episodes,
                       m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status
                FROM gold.dim_movie_with_genres m
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT %(limit)s
                """,
                params,
            )
            rows = cur.fetchall()

    return {"total": total, "items": [format_movie_card(r, lang=lang) for r in rows]}


@app.get("/movies/catalog")
def movies_catalog(
    limit: int = Query(default=15, ge=5, le=30),
    lang: Literal["vi", "en"] = Query(default="vi"),
    media_type: Literal["all", "movie", "tv"] = Query(default="all"),
):
    def fetch_row(cur, where_sql: str, order_sql: str):
        cur.execute(
            f"""
            SELECT m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                   m.original_title, m.overview, m.overview_en, m.release_date,
                   m.number_of_seasons, m.number_of_episodes,
                   m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status
            FROM gold.dim_movie m
            JOIN gold.movie_embedding e USING (tmdb_id)
            WHERE m.poster_path IS NOT NULL {where_sql}
            ORDER BY {order_sql}
            LIMIT %s
            """,
            (limit,),
        )
        return [format_movie_card(r, lang=lang) for r in cur.fetchall()]

    mt_filter = "" if media_type == "all" else f"AND m.media_type = '{media_type}'"
    featured_order = """
        (
            0.55 * (COALESCE(m.imdb_rating, m.vote_average, 0)::float / 10.0)
          + 0.45 * EXP(-GREATEST(0, (CURRENT_DATE - COALESCE(m.release_date, DATE '1990-01-01')))::float / 1095.0)
        ) DESC
    """
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            featured = fetch_row(
                cur,
                f"{mt_filter} AND m.release_date IS NOT NULL AND m.release_date <= CURRENT_DATE + INTERVAL '30 days' AND (COALESCE(m.vote_count, 0) >= 50 OR COALESCE(m.imdb_votes, 0) >= 500)",
                featured_order,
            )[:5]
            now_playing = fetch_row(
                cur, "AND m.media_type = 'movie' AND m.showing_status = 'now_playing'", "m.popularity DESC NULLS LAST"
            )
            upcoming = fetch_row(
                cur,
                "AND m.media_type = 'movie' AND m.showing_status = 'upcoming'",
                "m.release_date ASC NULLS LAST, m.popularity DESC NULLS LAST",
            )
            tv_series = fetch_row(
                cur, "AND m.media_type = 'tv'", "m.popularity DESC NULLS LAST"
            )

            shown_ids = list(
                {m["tmdb_id"] for m in (featured + now_playing + upcoming + tv_series)}
            )
            cur.execute(
                f"""
                SELECT m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                       m.original_title, m.overview, m.overview_en, m.release_date,
                       m.number_of_seasons, m.number_of_episodes,
                       m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status
                FROM gold.dim_movie m
                JOIN gold.movie_embedding e USING (tmdb_id)
                WHERE m.poster_path IS NOT NULL
                  {mt_filter}
                  AND m.imdb_rating IS NOT NULL
                  AND COALESCE(m.imdb_votes, 0) >= 50000
                  AND m.tmdb_id <> ALL(%s)
                ORDER BY m.imdb_rating DESC, m.imdb_votes DESC NULLS LAST
                LIMIT %s
                """,
                (shown_ids, limit),
            )
            top_rated = [format_movie_card(r, lang=lang) for r in cur.fetchall()]

            return {
                "featured": featured,
                "now_playing": now_playing,
                "upcoming": upcoming,
                "tv_series": tv_series,
                "top_rated": top_rated,
                "popular": top_rated,
            }


@app.get("/movies/{tmdb_id}")
def movie_detail(tmdb_id: int, lang: Literal["vi", "en"] = Query(default="vi")):
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT m.tmdb_id, m.source_tmdb_id, m.media_type,
                       m.title, m.title_en, m.original_title,
                       m.overview, m.overview_en, m.tagline, m.tagline_en,
                       m.release_date, m.status, m.runtime_min,
                       m.number_of_seasons, m.number_of_episodes,
                       m.vote_average, m.vote_count, m.popularity,
                       m.imdb_id, m.imdb_rating, m.imdb_votes,
                       m.poster_path, m.trailer_key, m.showing_status
                FROM gold.dim_movie m
                WHERE m.tmdb_id = %s
                """,
                (tmdb_id,),
            )
            movie = cur.fetchone()
            if not movie:
                raise HTTPException(status_code=404, detail="Movie not found")

            cur.execute(
                """
                SELECT g.genre_id, g.genre_name
                FROM gold.bridge_movie_genre b
                JOIN gold.dim_genre g USING (genre_id)
                WHERE b.tmdb_id = %s
                ORDER BY g.genre_name
                """,
                (tmdb_id,),
            )
            movie_genres = [
                {
                    "genre_id": r["genre_id"],
                    "genre_name": localize_genre(r["genre_id"], r["genre_name"], lang),
                }
                for r in cur.fetchall()
            ]

            cur.execute(
                """
                SELECT person_id, person_name, role
                FROM gold.bridge_movie_person
                WHERE tmdb_id = %s
                ORDER BY billing_order ASC
                """,
                (tmdb_id,),
            )
            people = cur.fetchall()
            directors = [p["person_name"] for p in people if p["role"] == "Director"]
            cast = [p["person_name"] for p in people if p["role"] == "Cast"]
            director_items = [{"person_id": int(p["person_id"]), "person_name": p["person_name"]} for p in people if p["role"] == "Director"]
            cast_items = [{"person_id": int(p["person_id"]), "person_name": p["person_name"]} for p in people if p["role"] == "Cast"]

            # Similar titles via pgvector
            cur.execute(
                """
                SELECT m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                       m.original_title, m.overview, m.overview_en, m.release_date,
                       m.number_of_seasons, m.number_of_episodes,
                       m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status
                FROM gold.movie_embedding target
                JOIN gold.movie_embedding e ON e.tmdb_id <> target.tmdb_id
                JOIN gold.dim_movie m ON m.tmdb_id = e.tmdb_id
                WHERE target.tmdb_id = %s
                ORDER BY e.embedding <=> target.embedding
                LIMIT 10
                """,
                (tmdb_id,),
            )
            similar = [format_movie_card(r, lang=lang) for r in cur.fetchall()]

    title = (movie.get("title_en") or movie.get("original_title") or movie["title"]) if lang == "en" else movie["title"]
    overview = (movie.get("overview_en") or movie.get("overview")) if lang == "en" else movie.get("overview")
    tagline = (movie.get("tagline_en") or movie.get("tagline")) if lang == "en" else movie.get("tagline")
    media_type = movie.get("media_type", "movie")
    source_id = movie.get("source_tmdb_id", movie["tmdb_id"])

    return {
        "tmdb_id": movie["tmdb_id"],
        "source_tmdb_id": source_id,
        "media_type": media_type,
        "title": title,
        "original_title": movie.get("original_title"),
        "overview": overview,
        "tagline": tagline,
        "release_date": movie["release_date"].isoformat() if movie.get("release_date") else None,
        "runtime_min": movie.get("runtime_min"),
        "number_of_seasons": movie.get("number_of_seasons"),
        "number_of_episodes": movie.get("number_of_episodes"),
        "vote_average": float(movie["vote_average"]) if movie.get("vote_average") is not None else None,
        "vote_count": movie.get("vote_count"),
        "imdb_id": movie.get("imdb_id"),
        "imdb_rating": float(movie["imdb_rating"]) if movie.get("imdb_rating") is not None else None,
        "imdb_votes": movie.get("imdb_votes"),
        "showing_status": movie.get("showing_status"),
        "poster_url": f"{TMDB_IMG_LARGE}{movie['poster_path']}" if movie.get("poster_path") else None,
        "trailer_key": movie.get("trailer_key"),
        "trailer_url": (
            f"https://www.youtube.com/watch?v={movie['trailer_key']}"
            if movie.get("trailer_key")
            else None
        ),
        "genres": movie_genres,
        "directors": directors,
        "cast": cast,
        "director_items": director_items,
        "cast_items": cast_items,
        "watch_links": build_watch_links(
            source_id, title, movie.get("original_title"), movie.get("imdb_id"), media_type=media_type
        ),
        "similar_movies": similar,
    }


@app.get("/library/{session_id}")
def get_library(session_id: UUID, lang: Literal["vi", "en"] = Query(default="vi")):
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT l.status, l.updated_at,
                       m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                       m.original_title, m.overview, m.overview_en, m.release_date,
                       m.number_of_seasons, m.number_of_episodes,
                       m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status
                FROM app.user_library l
                JOIN gold.dim_movie m USING (tmdb_id)
                WHERE l.session_id = %s
                ORDER BY l.updated_at DESC
                """,
                (session_id,),
            )
            rows = cur.fetchall()

    grouped: dict[str, list[dict]] = {"favorite": [], "watchlist": [], "watched": []}
    for r in rows:
        grouped[r["status"]].append(format_movie_card(r, lang=lang))

    return {
        "session_id": str(session_id),
        "favorite": grouped["favorite"],
        "watchlist": grouped["watchlist"],
        "watched": grouped["watched"],
        "ids": {k: [m["tmdb_id"] for m in v] for k, v in grouped.items()},
    }


@app.get("/people/search")
def search_people(
    q: str = Query(default="", max_length=120),
    limit: int = Query(default=12, ge=1, le=30),
):
    q_clean = q.strip()
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if q_clean:
                like = f"%{q_clean}%"
                cur.execute(
                    """
                    SELECT person_id,
                           min(person_name) AS person_name,
                           min(role) AS role,
                           count(DISTINCT tmdb_id) AS title_count
                    FROM gold.bridge_movie_person
                    WHERE person_name ILIKE %s
                    GROUP BY person_id
                    ORDER BY title_count DESC, person_name ASC
                    LIMIT %s
                    """,
                    (like, limit),
                )
            else:
                cur.execute(
                    """
                    SELECT person_id,
                           min(person_name) AS person_name,
                           min(role) AS role,
                           count(DISTINCT tmdb_id) AS title_count
                    FROM gold.bridge_movie_person
                    GROUP BY person_id
                    ORDER BY title_count DESC, person_name ASC
                    LIMIT %s
                    """,
                    (limit,),
                )
            rows = cur.fetchall()
    return {"items": rows}


@app.get("/preferences/{session_id}")
def get_preferences(session_id: UUID):
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT favorite_genres, favorite_people FROM app.user_preferences WHERE session_id = %s",
                (session_id,),
            )
            row = cur.fetchone()
            fav_genres = list(row["favorite_genres"]) if row and row["favorite_genres"] else []
            fav_people_ids = [int(x) for x in (row["favorite_people"] if row and row["favorite_people"] else [])]

            fav_people_items = []
            if fav_people_ids:
                cur.execute(
                    """
                    SELECT person_id, min(person_name) AS person_name, min(role) AS role
                    FROM gold.bridge_movie_person
                    WHERE person_id = ANY(%s)
                    GROUP BY person_id
                    ORDER BY person_name ASC
                    """,
                    (fav_people_ids,),
                )
                fav_people_items = cur.fetchall()

    return {
        "session_id": str(session_id),
        "favorite_genres": fav_genres,
        "favorite_people": fav_people_ids,
        "favorite_people_items": fav_people_items,
    }


@app.post("/preferences")
def save_preferences(req: PreferencesRequest):
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT favorite_genres, favorite_people FROM app.user_preferences WHERE session_id = %s",
                (req.session_id,),
            )
            existing = cur.fetchone()
            cur_genres = list(existing["favorite_genres"]) if existing and existing["favorite_genres"] else []
            cur_people = [int(x) for x in (existing["favorite_people"] if existing and existing["favorite_people"] else [])]

            new_genres = sorted({int(g) for g in req.favorite_genres}) if req.favorite_genres is not None else cur_genres
            new_people = sorted({int(p) for p in req.favorite_people}) if req.favorite_people is not None else cur_people

            cur.execute(
                """
                INSERT INTO app.user_preferences (session_id, favorite_genres, favorite_people, updated_at)
                VALUES (%s, %s, %s, now())
                ON CONFLICT (session_id) DO UPDATE
                SET favorite_genres = EXCLUDED.favorite_genres,
                    favorite_people = EXCLUDED.favorite_people,
                    updated_at = now()
                """,
                (req.session_id, new_genres, new_people),
            )
        conn.commit()
    return {"status": "ok", "favorite_genres": new_genres, "favorite_people": new_people}


@app.post("/library")
def toggle_library(req: LibraryToggleRequest):
    with get_conn() as conn:
        with conn.cursor() as cur:
            if req.active:
                cur.execute(
                    """
                    INSERT INTO app.user_library (session_id, tmdb_id, status, updated_at)
                    VALUES (%s, %s, %s, now())
                    ON CONFLICT (session_id, tmdb_id, status) DO UPDATE
                    SET updated_at = now()
                    """,
                    (req.session_id, req.tmdb_id, req.status),
                )
            else:
                cur.execute(
                    """
                    DELETE FROM app.user_library
                    WHERE session_id = %s AND tmdb_id = %s AND status = %s
                    """,
                    (req.session_id, req.tmdb_id, req.status),
                )
        conn.commit()
    return {"status": "ok", "tmdb_id": req.tmdb_id, "library_status": req.status, "active": req.active}


@app.get("/for-you/{session_id}")
def for_you(
    session_id: UUID,
    only_showing: bool = Query(default=False),
    genres: str = Query(default=""),
    media_type: Literal["all", "movie", "tv"] = Query(default="all"),
    limit: int = Query(default=15, ge=1, le=30),
    lang: Literal["vi", "en"] = Query(default="vi"),
):
    t0 = time.perf_counter()
    query_genres = [int(g) for g in genres.split(",") if g.strip().isdigit()]
    request_id = uuid4()
    algo_version = "hybrid_v1" if session_id.int % 2 == 0 else "content_v1"

    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT favorite_genres, favorite_people FROM app.user_preferences WHERE session_id = %s",
                (session_id,),
            )
            pref_row = cur.fetchone()
            saved_genres = list(pref_row["favorite_genres"]) if pref_row and pref_row["favorite_genres"] else []
            saved_people = [int(p) for p in (pref_row["favorite_people"] if pref_row and pref_row["favorite_people"] else [])]
            genre_ids = sorted(set(query_genres or saved_genres))

            # Map tmdb_id -> matched favorite person_name for boosting & explanations
            person_matches: dict[int, str] = {}
            if saved_people:
                cur.execute(
                    """
                    SELECT DISTINCT ON (tmdb_id) tmdb_id, person_name
                    FROM gold.bridge_movie_person
                    WHERE person_id = ANY(%s)
                    ORDER BY tmdb_id, billing_order ASC
                    """,
                    (saved_people,),
                )
                person_matches = {int(r["tmdb_id"]): str(r["person_name"]) for r in cur.fetchall()}

            # Prioritize favorite > watched > watchlist as taste seeds
            cur.execute(
                """
                SELECT tmdb_id, status
                FROM app.user_library
                WHERE session_id = %s
                ORDER BY
                    CASE status
                        WHEN 'favorite' THEN 1
                        WHEN 'watched' THEN 2
                        ELSE 3
                    END,
                    updated_at DESC
                """,
                (session_id,),
            )
            lib_rows = cur.fetchall()

        seed_ids: list[int] = []
        seen_set: set[int] = set()
        for r in lib_rows:
            tid = int(r["tmdb_id"])
            if tid not in seen_set:
                seen_set.add(tid)
                seed_ids.append(tid)
        seed_ids = seed_ids[:10]

        if not seed_ids and not genre_ids and not saved_people:
            return {
                "has_signals": False,
                "seed_count": 0,
                "request_id": None,
                "algo_version": algo_version,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "items": [],
            }

        # Cold-start by saved favorite people and/or favorite genres when user hasn't marked any movies yet
        if not seed_ids and (genre_ids or saved_people):
            mt_clause = "" if media_type == "all" else "AND m.media_type = %(media_type)s"
            show_clause = "AND m.showing_status IN ('now_playing', 'upcoming')" if only_showing else ""
            person_tids = list(person_matches.keys())
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"""
                    SELECT m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                           m.original_title, m.overview, m.overview_en, m.release_date,
                           m.number_of_seasons, m.number_of_episodes,
                           m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status,
                           (m.tmdb_id = ANY(%(person_tids)s::bigint[])) AS person_hit
                    FROM gold.dim_movie_with_genres m
                    WHERE (
                        (cardinality(%(person_tids)s::bigint[]) > 0 AND m.tmdb_id = ANY(%(person_tids)s::bigint[]))
                        OR (cardinality(%(genres)s::int[]) > 0 AND m.genre_ids && %(genres)s::int[])
                    )
                      {mt_clause}
                      {show_clause}
                    ORDER BY person_hit DESC, coalesce(m.imdb_rating, m.vote_average, 0) DESC, m.popularity DESC NULLS LAST
                    LIMIT %(limit)s
                    """,
                    {"genres": genre_ids, "person_tids": person_tids, "media_type": media_type, "limit": limit},
                )
                rows = cur.fetchall()
            formatted = []
            for pos, r in enumerate(rows, start=1):
                card = format_movie_card(r, lang=lang)
                pname = person_matches.get(int(r["tmdb_id"]))
                if pname:
                    reason = f"Features {pname}" if lang == "en" else f"Có {pname}"
                else:
                    reason = "Matches your favorite genres" if lang == "en" else "Phù hợp với thể loại yêu thích của bạn"
                card.update({"position": pos, "reason": reason})
                formatted.append(card)
            return {
                "has_signals": True,
                "seed_count": 0,
                "request_id": None,
                "algo_version": "preference_coldstart",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "items": formatted,
            }

        if algo_version == "hybrid_v1":
            items = recommend_hybrid(
                conn=conn,
                favorite_ids=seed_ids,
                genres=genre_ids,
                only_showing=only_showing,
                limit=limit,
                lang=lang,
                media_type=media_type,
            )
        else:
            items = recommend_content(
                conn=conn,
                favorite_ids=seed_ids,
                genres=genre_ids,
                only_showing=only_showing,
                limit=limit,
                lang=lang,
                media_type=media_type,
            )

        # Boost & annotate titles featuring favorite actors/directors
        if person_matches and items:
            for it in items:
                pname = person_matches.get(int(it["tmdb_id"]))
                if pname:
                    it["score"] = float(it.get("score", 0.0)) + 0.25
                    prefix = f"Features {pname}" if lang == "en" else f"Có {pname}"
                    it["reason"] = f"{prefix} · {it['reason']}"
            items.sort(key=lambda x: float(x.get("score", 0.0)), reverse=True)
            for idx, it in enumerate(items, start=1):
                it["position"] = idx

        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.recommendation_log
                    (request_id, session_id, algo_version, only_showing, genres, favorite_ids)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (request_id, session_id, algo_version, only_showing, genre_ids, seed_ids),
            )
        conn.commit()

    formatted = []
    for item in items:
        card = format_movie_card(item, lang=lang)
        card.update(
            {
                "score": round(float(item["score"]), 4),
                "sim": round(float(item["sim"]), 4),
                "position": item["position"],
                "reason": item["reason"],
            }
        )
        formatted.append(card)

    return {
        "has_signals": True,
        "seed_count": len(seed_ids),
        "request_id": str(request_id),
        "algo_version": algo_version,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "items": formatted,
    }


@app.post("/recommendations")
def recommendations(req: RecRequest):
    t0 = time.perf_counter()
    request_id = uuid4()
    algo_version = "hybrid_v1" if req.session_id.int % 2 == 0 else "content_v1"

    with get_conn() as conn:
        if algo_version == "hybrid_v1":
            items = recommend_hybrid(
                conn=conn,
                favorite_ids=req.favorite_ids,
                genres=req.genres,
                only_showing=req.only_showing,
                limit=req.limit,
                lang=req.lang,
            )
        else:
            items = recommend_content(
                conn=conn,
                favorite_ids=req.favorite_ids,
                genres=req.genres,
                only_showing=req.only_showing,
                limit=req.limit,
                lang=req.lang,
            )
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.recommendation_log
                    (request_id, session_id, algo_version, only_showing, genres, favorite_ids)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    request_id,
                    req.session_id,
                    algo_version,
                    req.only_showing,
                    req.genres,
                    req.favorite_ids,
                ),
            )
        conn.commit()

    formatted = []
    for item in items:
        card = format_movie_card(item, lang=req.lang)
        card.update(
            {
                "score": round(float(item["score"]), 4),
                "sim": round(float(item["sim"]), 4),
                "position": item["position"],
                "reason": item["reason"],
            }
        )
        formatted.append(card)

    return {
        "request_id": str(request_id),
        "algo_version": algo_version,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "items": formatted,
    }


@app.post("/feedback")
def feedback(fb: FeedbackRequest):
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO app.feedback_event
                        (request_id, session_id, tmdb_id, event_type, position)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING event_id
                    """,
                    (fb.request_id, fb.session_id, fb.tmdb_id, fb.event_type, fb.position),
                )
                event_id = cur.fetchone()[0]
            conn.commit()
        return {"status": "recorded", "event_id": event_id}
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(status_code=400, detail="Unknown request_id")


@app.get("/ops/freshness")
def ops_freshness():
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT count(*) AS total_movies,
                       max(fetched_at) AS latest_fetched_at,
                       count(*) FILTER (WHERE showing_status = 'now_playing') AS now_playing,
                       count(*) FILTER (WHERE showing_status = 'upcoming') AS upcoming
                FROM gold.dim_movie
                """
            )
            stats = cur.fetchone()
            cur.execute("SELECT count(*) AS embedded_movies FROM gold.movie_embedding")
            emb = cur.fetchone()
            cur.execute(
                """
                SELECT run_id, task, status, rows_in, rows_out, rows_rejected, finished_at
                FROM ops.pipeline_run
                ORDER BY finished_at DESC NULLS LAST
                LIMIT 10
                """
            )
            runs = cur.fetchall()
    return {
        "movies": stats,
        "embedded_movies": emb["embedded_movies"],
        "recent_runs": runs,
    }
