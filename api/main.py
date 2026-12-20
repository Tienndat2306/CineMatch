import base64
import hmac
import json
import os
import re
import time
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote, quote_plus, urlencode
from urllib.request import Request as UrlRequest, urlopen
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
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


# Country code -> (IANA timezone, fallback UTC offset hours, vi label, en label)
COUNTRY_TZ_MAP: dict[str, tuple[str, float, str, str]] = {
    "VN": ("Asia/Ho_Chi_Minh", 7.0, "Việt Nam", "Vietnam"),
    "US": ("America/New_York", -5.0, "Mỹ (Bờ Đông)", "US (Eastern)"),
    "CA": ("America/Toronto", -5.0, "Canada", "Canada"),
    "GB": ("Europe/London", 0.0, "Anh", "United Kingdom"),
    "FR": ("Europe/Paris", 1.0, "Pháp", "France"),
    "DE": ("Europe/Berlin", 1.0, "Đức", "Germany"),
    "ES": ("Europe/Madrid", 1.0, "Tây Ban Nha", "Spain"),
    "IT": ("Europe/Rome", 1.0, "Ý", "Italy"),
    "JP": ("Asia/Tokyo", 9.0, "Nhật Bản", "Japan"),
    "KR": ("Asia/Seoul", 9.0, "Hàn Quốc", "South Korea"),
    "CN": ("Asia/Shanghai", 8.0, "Trung Quốc", "China"),
    "TW": ("Asia/Taipei", 8.0, "Đài Loan", "Taiwan"),
    "HK": ("Asia/Hong_Kong", 8.0, "Hồng Kông", "Hong Kong"),
    "SG": ("Asia/Singapore", 8.0, "Singapore", "Singapore"),
    "TH": ("Asia/Bangkok", 7.0, "Thái Lan", "Thailand"),
    "ID": ("Asia/Jakarta", 7.0, "Indonesia", "Indonesia"),
    "PH": ("Asia/Manila", 8.0, "Philippines", "Philippines"),
    "MY": ("Asia/Kuala_Lumpur", 8.0, "Malaysia", "Malaysia"),
    "IN": ("Asia/Kolkata", 5.5, "Ấn Độ", "India"),
    "AU": ("Australia/Sydney", 10.0, "Úc", "Australia"),
    "NZ": ("Pacific/Auckland", 12.0, "New Zealand", "New Zealand"),
    "BR": ("America/Sao_Paulo", -3.0, "Brazil", "Brazil"),
    "MX": ("America/Mexico_City", -6.0, "Mexico", "Mexico"),
    "RU": ("Europe/Moscow", 3.0, "Nga", "Russia"),
}

LANG_TO_COUNTRY: dict[str, str] = {
    "vi": "VN",
    "en": "US",
    "ja": "JP",
    "ko": "KR",
    "zh": "CN",
    "cn": "HK",
    "th": "TH",
    "fr": "FR",
    "de": "DE",
    "es": "ES",
    "it": "IT",
    "hi": "IN",
    "pt": "BR",
    "ru": "RU",
    "id": "ID",
}

DISPLAY_TIMEZONES: list[tuple[str, float, str, str]] = [
    ("Asia/Ho_Chi_Minh", 7.0, "Việt Nam", "Vietnam"),
    ("America/New_York", -5.0, "Mỹ (Bờ Đông - ET)", "US Eastern (ET)"),
    ("America/Los_Angeles", -8.0, "Mỹ (Bờ Tây - PT)", "US Pacific (PT)"),
    ("Europe/London", 0.0, "Anh (London)", "UK (London)"),
    ("Europe/Paris", 1.0, "Châu Âu (Paris)", "Europe (Paris)"),
    ("Asia/Singapore", 8.0, "Singapore / TQ", "Singapore / China"),
    ("Asia/Tokyo", 9.0, "Nhật Bản / Hàn Quốc", "Japan / Korea"),
    ("Australia/Sydney", 10.0, "Úc (Sydney)", "Australia (Sydney)"),
]


def _resolve_tz(iana_name: str, fallback_offset_hours: float):
    try:
        return ZoneInfo(iana_name)
    except (ZoneInfoNotFoundError, Exception):
        return timezone(timedelta(hours=fallback_offset_hours))


def _format_utc_offset(dt: datetime) -> str:
    offset = dt.utcoffset() or timedelta(0)
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    abs_min = abs(total_minutes)
    hours, mins = divmod(abs_min, 60)
    return f"UTC{sign}{hours}:{mins:02d}" if mins else f"UTC{sign}{hours}"


_RELEASE_DATES_CACHE: dict[int, tuple[float, list[dict]]] = {}
_RELEASE_DATES_TTL_SEC = 6 * 3600

_VIDEOS_CACHE: dict[tuple[str, int], tuple[float, list[dict]]] = {}
_VIDEOS_TTL_SEC = 6 * 3600
_VIDEO_LANGUAGES_PARAM = "vi,en,ja,ko,zh,fr,de,es,it,th,hi,ru,pt,null"

VIDEO_LANG_LABELS: dict[str, tuple[str, str]] = {
    "vi": ("Tiếng Việt", "Vietnamese"),
    "en": ("Tiếng Anh", "English"),
    "ja": ("Tiếng Nhật", "Japanese"),
    "ko": ("Tiếng Hàn", "Korean"),
    "zh": ("Tiếng Trung", "Chinese"),
    "cn": ("Tiếng Quảng Đông", "Cantonese"),
    "fr": ("Tiếng Pháp", "French"),
    "de": ("Tiếng Đức", "German"),
    "es": ("Tiếng Tây Ban Nha", "Spanish"),
    "it": ("Tiếng Ý", "Italian"),
    "th": ("Tiếng Thái", "Thai"),
    "hi": ("Tiếng Hindi", "Hindi"),
    "ru": ("Tiếng Nga", "Russian"),
    "pt": ("Tiếng Bồ Đào Nha", "Portuguese"),
    "id": ("Tiếng Indonesia", "Indonesian"),
}


def _fetch_tmdb_videos(source_tmdb_id: int, media_type: str = "movie") -> list[dict]:
    token = os.environ.get("TMDB_API_TOKEN", "").strip()
    if not token:
        return []
    kind = "tv" if media_type == "tv" else "movie"
    cache_key = (kind, source_tmdb_id)
    now = time.monotonic()
    cached = _VIDEOS_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _VIDEOS_TTL_SEC:
        return cached[1]
    try:
        req = UrlRequest(
            f"https://api.themoviedb.org/3/{kind}/{source_tmdb_id}/videos?include_video_language={_VIDEO_LANGUAGES_PARAM}",
            headers={"Authorization": f"Bearer {token}", "accept": "application/json"},
        )
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = data.get("results") or []
        _VIDEOS_CACHE[cache_key] = (now, results)
        return results
    except Exception:
        return []


def build_trailer_options(
    videos: list[dict] | None,
    fallback_key: str | None = None,
    lang: str = "vi",
    original_language: str | None = None,
) -> list[dict]:
    best_by_lang: dict[str, tuple[tuple[int, int, str], dict]] = {}
    seen_keys: set[str] = set()

    for v in videos or []:
        if not isinstance(v, dict):
            continue
        if v.get("site") != "YouTube":
            continue
        vtype = v.get("type")
        if vtype not in ("Trailer", "Teaser"):
            continue
        key = (v.get("key") or "").strip()
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)

        vlang = (v.get("iso_639_1") or "").strip().lower() or "en"
        score = (
            1 if vtype == "Trailer" else 0,
            1 if v.get("official") else 0,
            str(v.get("published_at") or ""),
        )
        prev = best_by_lang.get(vlang)
        if prev is None or score > prev[0]:
            best_by_lang[vlang] = (score, v)

    if not best_by_lang:
        if not fallback_key:
            return []
        vi_lbl, en_lbl = VIDEO_LANG_LABELS["vi"]
        return [
            {
                "lang": "vi",
                "label": en_lbl if lang == "en" else vi_lbl,
                "key": fallback_key,
                "name": "Trailer",
                "type": "Trailer",
                "official": True,
            }
        ]

    primary = "en" if lang == "en" else "vi"
    secondary = "vi" if lang == "en" else "en"
    orig = (original_language or "").strip().lower()
    priority: list[str] = []
    for code in (primary, secondary, orig):
        if code and code in best_by_lang and code not in priority:
            priority.append(code)
    for code in sorted(best_by_lang.keys()):
        if code not in priority:
            priority.append(code)

    out: list[dict] = []
    for code in priority[:6]:
        v = best_by_lang[code][1]
        vi_lbl, en_lbl = VIDEO_LANG_LABELS.get(code, (code.upper(), code.upper()))
        out.append(
            {
                "lang": code,
                "label": en_lbl if lang == "en" else vi_lbl,
                "key": (v.get("key") or "").strip(),
                "name": v.get("name") or "Trailer",
                "type": v.get("type") or "Trailer",
                "official": bool(v.get("official")),
            }
        )
    return out

# Priority order for displaying regional release dates
REGIONAL_PRIORITY_COUNTRIES: list[str] = [
    "VN", "US", "GB", "FR", "DE", "SG", "TH", "JP", "KR", "AU", "CA", "TW", "HK", "CN", "IN", "ES", "IT", "BR", "MX",
]

# TMDB release type priority: 3=Theatrical, 2=Theatrical (limited), 4=Digital, 5=Physical, 6=TV, 1=Premiere
_RELEASE_TYPE_PRIORITY: dict[int, int] = {3: 0, 2: 1, 4: 2, 5: 3, 6: 4, 1: 5}


def _fetch_tmdb_release_dates(source_tmdb_id: int) -> list[dict]:
    token = os.environ.get("TMDB_API_TOKEN", "").strip()
    if not token:
        return []
    now = time.monotonic()
    cached = _RELEASE_DATES_CACHE.get(source_tmdb_id)
    if cached and (now - cached[0]) < _RELEASE_DATES_TTL_SEC:
        return cached[1]
    try:
        req = UrlRequest(
            f"https://api.themoviedb.org/3/movie/{source_tmdb_id}/release_dates",
            headers={"Authorization": f"Bearer {token}", "accept": "application/json"},
        )
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = data.get("results") or []
        _RELEASE_DATES_CACHE[source_tmdb_id] = (now, results)
        return results
    except Exception:
        return []


def extract_regional_releases(
    release_dates_results: list[dict] | None,
    original_date: date,
    lang: str = "vi",
) -> list[dict]:
    if not release_dates_results:
        return []

    by_country: dict[str, tuple[int, date]] = {}
    for entry in release_dates_results:
        cc = (entry.get("iso_3166_1") or "").strip().upper()
        if cc not in COUNTRY_TZ_MAP:
            continue
        best_choice: tuple[int, date] | None = None
        for item in entry.get("release_dates") or []:
            raw_dt = (item.get("release_date") or "")[:10]
            if len(raw_dt) != 10:
                continue
            try:
                parsed_d = date.fromisoformat(raw_dt)
            except ValueError:
                continue
            rtype = int(item.get("type") or 99)
            prio = _RELEASE_TYPE_PRIORITY.get(rtype, 9)
            cand = (prio, parsed_d)
            if best_choice is None or cand < best_choice:
                best_choice = cand
        if best_choice is not None:
            by_country[cc] = best_choice

    ordered_codes = [c for c in REGIONAL_PRIORITY_COUNTRIES if c in by_country]
    for c in sorted(by_country.keys()):
        if c not in ordered_codes:
            ordered_codes.append(c)

    out: list[dict] = []
    for cc in ordered_codes[:12]:
        _, rel_d = by_country[cc]
        iana, fallback_hrs, label_vi, label_en = COUNTRY_TZ_MAP[cc]
        tz = _resolve_tz(iana, fallback_hrs)
        local_dt = datetime(rel_d.year, rel_d.month, rel_d.day, 0, 0, tzinfo=tz)
        out.append(
            {
                "country": cc,
                "label": label_en if lang == "en" else label_vi,
                "timezone": iana,
                "offset": _format_utc_offset(local_dt),
                "date": rel_d.isoformat(),
                "day_diff": (rel_d - original_date).days,
                "is_vietnam": cc == "VN",
            }
        )
    return out


def build_release_schedule(
    release_date: date | str | None,
    origin_country: str | None = None,
    original_language: str | None = None,
    release_dates_results: list[dict] | None = None,
    lang: str = "vi",
) -> dict | None:
    if not release_date:
        return None
    if isinstance(release_date, str):
        try:
            rel_date = date.fromisoformat(release_date[:10])
        except ValueError:
            return None
    else:
        rel_date = release_date

    cc = (origin_country or "").strip().upper()
    if cc not in COUNTRY_TZ_MAP:
        cc = LANG_TO_COUNTRY.get((original_language or "").strip().lower(), "US")

    origin_iana, origin_fallback, origin_vi, origin_en = COUNTRY_TZ_MAP[cc]
    origin_tz = _resolve_tz(origin_iana, origin_fallback)
    origin_dt = datetime(rel_date.year, rel_date.month, rel_date.day, 0, 0, tzinfo=origin_tz)
    utc_dt = origin_dt.astimezone(timezone.utc)
    origin_offset = _format_utc_offset(origin_dt)
    origin_label = origin_en if lang == "en" else origin_vi

    zones: list[dict] = []
    seen_iana: set[str] = set()

    zone_candidates: list[tuple[str, float, str, str]] = list(DISPLAY_TIMEZONES)
    if all(z[0] != origin_iana for z in zone_candidates):
        zone_candidates.insert(0, (origin_iana, origin_fallback, origin_vi, origin_en))

    for iana, fallback_hrs, label_vi, label_en in zone_candidates:
        if iana in seen_iana:
            continue
        seen_iana.add(iana)
        tz = _resolve_tz(iana, fallback_hrs)
        local_dt = utc_dt.astimezone(tz)
        day_diff = (local_dt.date() - rel_date).days
        zones.append(
            {
                "timezone": iana,
                "label": label_en if lang == "en" else label_vi,
                "offset": _format_utc_offset(local_dt),
                "date": local_dt.date().isoformat(),
                "time": local_dt.strftime("%H:%M"),
                "day_diff": day_diff,
                "is_origin": iana == origin_iana,
            }
        )

    regional_releases = extract_regional_releases(release_dates_results, rel_date, lang=lang)

    return {
        "original_date": rel_date.isoformat(),
        "origin_country": cc,
        "origin_timezone": origin_iana,
        "origin_label": origin_label,
        "origin_offset": origin_offset,
        "release_at_utc": utc_dt.isoformat(),
        "regional_releases": regional_releases,
        "zones": zones,
    }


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


_HTML_INCLUDE_RE = re.compile(r"<!--\s*@include\s+([a-zA-Z0-9_./-]+)\s*-->")


def render_index_html() -> str:
    static_root = STATIC_DIR.resolve()
    html = (static_root / "index.html").read_text(encoding="utf-8")

    def _replace(match: re.Match) -> str:
        target = (static_root / match.group(1)).resolve()
        if not target.is_relative_to(static_root) or not target.is_file():
            raise FileNotFoundError(f"Missing HTML partial: {match.group(1)}")
        return target.read_text(encoding="utf-8")

    return _HTML_INCLUDE_RE.sub(_replace, html)


@app.get("/", include_in_schema=False)
def index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return {"message": "CineMatch API is running. Visit /docs for API documentation."}
    return HTMLResponse(render_index_html())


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


_TITLE_SEARCH_RANK_SQL = """
CASE
    WHEN lower(m.title) = lower(%(q_exact)s)
      OR lower(coalesce(m.title_en, '')) = lower(%(q_exact)s)
      OR lower(coalesce(m.original_title, '')) = lower(%(q_exact)s) THEN 0
    WHEN m.title ILIKE %(q_word_space)s OR m.title ILIKE %(q_word_colon)s
      OR m.title_en ILIKE %(q_word_space)s OR m.title_en ILIKE %(q_word_colon)s
      OR m.original_title ILIKE %(q_word_space)s OR m.original_title ILIKE %(q_word_colon)s THEN 1
    WHEN m.title ILIKE %(q_prefix)s
      OR m.title_en ILIKE %(q_prefix)s
      OR m.original_title ILIKE %(q_prefix)s THEN 2
    WHEN m.title ILIKE %(q_mid_word)s OR m.title ILIKE %(q_end_word)s
      OR m.title_en ILIKE %(q_mid_word)s OR m.title_en ILIKE %(q_end_word)s
      OR m.original_title ILIKE %(q_mid_word)s OR m.original_title ILIKE %(q_end_word)s THEN 3
    ELSE 4
END
"""


def _title_search_params(q_clean: str) -> dict[str, str]:
    escaped = q_clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return {
        "like": f"%{escaped}%",
        "q_exact": q_clean,
        "q_word_space": f"{escaped} %",
        "q_word_colon": f"{escaped}:%",
        "q_prefix": f"{escaped}%",
        "q_mid_word": f"% {escaped} %",
        "q_end_word": f"% {escaped}",
    }


@app.get("/movies/search")
def search_movies(
    q: str = Query(default="", max_length=120),
    limit: int = Query(default=10, ge=1, le=30),
    lang: Literal["vi", "en"] = Query(default="vi"),
    media_type: Literal["all", "movie", "tv"] = Query(default="all"),
):
    q_clean = q.strip()
    mt_clause = "" if media_type == "all" else "AND m.media_type = %(media_type)s"
    params: dict[str, Any] = {"limit": limit}
    if media_type != "all":
        params["media_type"] = media_type

    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if q_clean:
                params.update(_title_search_params(q_clean))
                cur.execute(
                    f"""
                    SELECT m.tmdb_id, m.source_tmdb_id, m.media_type, m.title, m.title_en,
                           m.original_title, m.overview, m.overview_en, m.release_date,
                           m.number_of_seasons, m.number_of_episodes,
                           m.vote_average, m.imdb_rating, m.poster_path, m.trailer_key, m.showing_status
                    FROM gold.dim_movie m
                    JOIN gold.movie_embedding e USING (tmdb_id)
                    WHERE (m.title ILIKE %(like)s OR m.title_en ILIKE %(like)s OR m.original_title ILIKE %(like)s)
                      {mt_clause}
                    ORDER BY {_TITLE_SEARCH_RANK_SQL} ASC, m.popularity DESC NULLS LAST
                    LIMIT %(limit)s
                    """,
                    params,
                )
            else:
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
                    LIMIT %(limit)s
                    """,
                    params,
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
        params.update(_title_search_params(q_clean))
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
    if q_clean:
        order_sql = f"{_TITLE_SEARCH_RANK_SQL} ASC, {order_sql}"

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

            origin_country: str | None = None
            original_language: str | None = None
            release_dates_results: list[dict] | None = None
            videos_results: list[dict] | None = None
            raw_table = "bronze.tmdb_tv_raw" if movie.get("media_type") == "tv" else "bronze.tmdb_movie_raw"
            raw_id = movie.get("source_tmdb_id", movie["tmdb_id"])
            try:
                cur.execute(
                    f"""
                    SELECT coalesce(
                               payload->'origin_country'->>0,
                               payload->'production_countries'->0->>'iso_3166_1'
                           ) AS origin_country,
                           payload->>'original_language' AS original_language,
                           payload->'release_dates'->'results' AS release_dates_results,
                           payload->'videos'->'results' AS videos_results
                    FROM {raw_table}
                    WHERE tmdb_id = %s
                    ORDER BY fetched_at DESC
                    LIMIT 1
                    """,
                    (raw_id,),
                )
                origin_row = cur.fetchone()
                if origin_row:
                    origin_country = origin_row.get("origin_country")
                    original_language = origin_row.get("original_language")
                    release_dates_results = origin_row.get("release_dates_results")
                    videos_results = origin_row.get("videos_results")
            except Exception:
                pass

            rel_d = movie.get("release_date")
            is_upcoming_movie = (
                movie.get("media_type", "movie") == "movie"
                and (
                    movie.get("showing_status") == "upcoming"
                    or (isinstance(rel_d, date) and rel_d >= date.today())
                )
            )
            if is_upcoming_movie and not release_dates_results:
                release_dates_results = _fetch_tmdb_release_dates(int(raw_id))

    title = (movie.get("title_en") or movie.get("original_title") or movie["title"]) if lang == "en" else movie["title"]
    overview = (movie.get("overview_en") or movie.get("overview")) if lang == "en" else movie.get("overview")
    tagline = (movie.get("tagline_en") or movie.get("tagline")) if lang == "en" else movie.get("tagline")
    media_type = movie.get("media_type", "movie")
    source_id = movie.get("source_tmdb_id", movie["tmdb_id"])

    bronze_videos = videos_results if isinstance(videos_results, list) else []
    bronze_yt_langs = {
        (v.get("iso_639_1") or "").strip().lower()
        for v in bronze_videos
        if isinstance(v, dict) and v.get("site") == "YouTube" and v.get("type") in ("Trailer", "Teaser")
    }
    # Old bronze rows were fetched with language=vi-VN only; fetch multilingual list on-demand (cached)
    if len(bronze_yt_langs) < 2:
        all_videos = _fetch_tmdb_videos(int(source_id), media_type=media_type) + bronze_videos
    else:
        all_videos = bronze_videos

    trailers = build_trailer_options(
        all_videos,
        fallback_key=movie.get("trailer_key"),
        lang=lang,
        original_language=original_language,
    )
    primary_trailer_key = trailers[0]["key"] if trailers else movie.get("trailer_key")

    release_schedule = build_release_schedule(
        movie.get("release_date"),
        origin_country=origin_country,
        original_language=original_language,
        release_dates_results=release_dates_results,
        lang=lang,
    )

    return {
        "tmdb_id": movie["tmdb_id"],
        "source_tmdb_id": source_id,
        "media_type": media_type,
        "title": title,
        "original_title": movie.get("original_title"),
        "overview": overview,
        "tagline": tagline,
        "release_date": movie["release_date"].isoformat() if movie.get("release_date") else None,
        "release_schedule": release_schedule,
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
        "trailer_key": primary_trailer_key,
        "trailer_url": (
            f"https://www.youtube.com/watch?v={primary_trailer_key}"
            if primary_trailer_key
            else None
        ),
        "trailers": trailers,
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

            # Latest explicit feedback per title (only affects recommendations, never other lists)
            cur.execute(
                """
                SELECT DISTINCT ON (tmdb_id) tmdb_id, event_type
                FROM app.feedback_event
                WHERE session_id = %s
                  AND event_type IN ('like', 'dislike')
                ORDER BY tmdb_id, created_at DESC, event_id DESC
                """,
                (session_id,),
            )
            fb_rows = cur.fetchall()

        disliked_ids = [int(r["tmdb_id"]) for r in fb_rows if r["event_type"] == "dislike"]
        liked_set = {int(r["tmdb_id"]) for r in fb_rows if r["event_type"] == "like"}
        disliked_set = set(disliked_ids)

        seed_ids: list[int] = []
        seen_set: set[int] = set()
        for r in lib_rows:
            tid = int(r["tmdb_id"])
            if tid not in seen_set and tid not in disliked_set:
                seen_set.add(tid)
                seed_ids.append(tid)
        if not seed_ids and liked_set:
            for tid in liked_set:
                if tid not in disliked_set:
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
                      AND m.tmdb_id <> ALL(%(disliked_ids)s::bigint[])
                      {mt_clause}
                      {show_clause}
                    ORDER BY person_hit DESC, coalesce(m.imdb_rating, m.vote_average, 0) DESC, m.popularity DESC NULLS LAST
                    LIMIT %(limit)s
                    """,
                    {
                        "genres": genre_ids,
                        "person_tids": person_tids,
                        "disliked_ids": disliked_ids,
                        "media_type": media_type,
                        "limit": limit,
                    },
                )
                rows = cur.fetchall()
                cur.execute(
                    """
                    INSERT INTO app.recommendation_log
                        (request_id, session_id, algo_version, only_showing, genres, favorite_ids)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (request_id, session_id, "preference_coldstart", only_showing, genre_ids, []),
                )
            conn.commit()
            formatted = []
            for pos, r in enumerate(rows, start=1):
                card = format_movie_card(r, lang=lang)
                pname = person_matches.get(int(r["tmdb_id"]))
                if pname:
                    reason = f"Features {pname}" if lang == "en" else f"Có {pname}"
                else:
                    reason = "Matches your favorite genres" if lang == "en" else "Phù hợp với thể loại yêu thích của bạn"
                card.update(
                    {
                        "position": pos,
                        "reason": reason,
                        "liked": int(r["tmdb_id"]) in liked_set,
                    }
                )
                formatted.append(card)
            return {
                "has_signals": True,
                "seed_count": 0,
                "request_id": str(request_id),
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
                disliked_ids=disliked_ids,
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
                disliked_ids=disliked_ids,
            )

        # Boost & annotate titles featuring favorite actors/directors or prior likes
        if items and (person_matches or liked_set):
            for it in items:
                tid = int(it["tmdb_id"])
                pname = person_matches.get(tid)
                if pname:
                    it["score"] = float(it.get("score", 0.0)) + 0.25
                    prefix = f"Features {pname}" if lang == "en" else f"Có {pname}"
                    it["reason"] = f"{prefix} · {it['reason']}"
                if tid in liked_set:
                    it["score"] = float(it.get("score", 0.0)) + 0.08
                    it["liked"] = True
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
                "liked": bool(item.get("liked", False)),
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
                "liked": bool(item.get("liked", False)),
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


# ============================================================================
# DATA OPS: Airflow Sync, Live Activity Logs & Movie Ingestion (Admin-guarded)
# ============================================================================

ALLOWED_AIRFLOW_DAGS = ("tmdb_daily", "weekly_refs", "catalog_ingest")

DAG_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "tmdb_daily": {
        "title_vi": "Cập nhật phim chiếu rạp hằng ngày",
        "title_en": "Daily Theatrical Movies Sync",
        "desc_vi": "Tự động cập nhật danh sách phim đang chiếu, sắp khởi chiếu và phim nổi bật mới nhất.",
        "desc_en": "Automatically updates Now Playing, Coming Soon, and trending theatrical movies.",
    },
    "weekly_refs": {
        "title_vi": "Cập nhật điểm IMDb & Phim bộ hằng tuần",
        "title_en": "Weekly Ratings & TV Series Sync",
        "desc_vi": "Làm mới danh mục thể loại, điểm đánh giá IMDb và các bộ phim truyền hình mới.",
        "desc_en": "Refreshes genres, IMDb ratings, and trending TV series.",
    },
    "catalog_ingest": {
        "title_vi": "Nạp thêm phim mới",
        "title_en": "Catalog Expansion",
        "desc_vi": "Thêm phim lẻ, phim bộ mới và cập nhật ngay vào kho tìm kiếm & gợi ý.",
        "desc_en": "Adds new movies or TV series and makes them available for discovery and recommendations.",
    },
}


def get_admin_pin() -> str:
    return os.environ.get("ADMIN_PIN", "").strip()


def is_admin_authorized(request: Request) -> bool:
    pin = get_admin_pin()
    if not pin:
        return True
    provided = (request.headers.get("x-admin-pin") or "").strip()
    return bool(provided) and hmac.compare_digest(provided, pin)


def require_admin_pin(request: Request) -> None:
    if not is_admin_authorized(request):
        raise HTTPException(
            status_code=401,
            detail="Admin PIN required or invalid.",
        )


def _airflow_auth_header() -> str:
    user = os.environ.get("AIRFLOW_ADMIN_USER", "admin")
    pwd = os.environ.get("AIRFLOW_ADMIN_PASSWORD") or os.environ.get("PGPASSWORD", "")
    token = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def _airflow_base_url() -> str:
    return os.environ.get("AIRFLOW_API_URL", "http://airflow:8080/api/v1").rstrip("/")


def _airflow_request(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    raw_text: bool = False,
    timeout: int = 12,
) -> Any:
    url = f"{_airflow_base_url()}{path}"
    headers = {
        "Authorization": _airflow_auth_header(),
        "Accept": "text/plain" if raw_text else "application/json",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = UrlRequest(url, data=data, headers=headers, method=method.upper())
    try:
        with urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            if raw_text:
                return body
            return json.loads(body) if body else {}
    except HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        raise HTTPException(
            status_code=502 if exc.code >= 500 else exc.code,
            detail=f"Airflow API error ({exc.code}): {err_body or exc.reason}",
        )
    except (URLError, TimeoutError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Airflow service unreachable: {exc}",
        )


def _fetch_airflow_health() -> dict[str, Any]:
    health_url = os.environ.get("AIRFLOW_HEALTH_URL", "http://airflow:8080/health")
    try:
        req = UrlRequest(health_url, headers={"Accept": "application/json"})
        with urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        meta = data.get("metadatabase") or {}
        sched = data.get("scheduler") or {}
        trig = data.get("triggerer") or {}
        return {
            "reachable": True,
            "metadatabase": meta.get("status", "unknown"),
            "scheduler": sched.get("status", "unknown"),
            "scheduler_heartbeat": sched.get("latest_scheduler_heartbeat"),
            "triggerer": trig.get("status", "unknown"),
            "error": None,
        }
    except Exception as exc:
        return {
            "reachable": False,
            "metadatabase": "unreachable",
            "scheduler": "unreachable",
            "scheduler_heartbeat": None,
            "triggerer": "unreachable",
            "error": str(exc)[:200],
        }


def _extract_schedule_label(dag_obj: dict[str, Any]) -> str | None:
    si = dag_obj.get("schedule_interval")
    if isinstance(si, dict):
        return si.get("value")
    if isinstance(si, str):
        return si
    return dag_obj.get("timetable_description")


def _tmdb_api_get(path: str, params: dict[str, Any] | None = None, timeout: int = 10) -> dict[str, Any]:
    token = os.environ.get("TMDB_API_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="TMDB_API_TOKEN is not configured on API server.")
    query = f"?{urlencode(params)}" if params else ""
    req = UrlRequest(
        f"https://api.themoviedb.org/3{path}{query}",
        headers={
            "Authorization": f"Bearer {token}",
            "accept": "application/json",
        },
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except HTTPError as exc:
        if exc.code == 404:
            return {}
        raise HTTPException(status_code=502, detail=f"TMDB API error ({exc.code})")
    except (URLError, TimeoutError, OSError) as exc:
        raise HTTPException(status_code=503, detail=f"TMDB API unreachable: {exc}")


class DagPauseRequest(BaseModel):
    is_paused: bool


class DagTriggerRequest(BaseModel):
    conf: dict[str, Any] = Field(default_factory=dict)
    unpause_if_paused: bool = True


class IngestTitleItem(BaseModel):
    tmdb_id: int = Field(..., ge=1)
    media_type: Literal["movie", "tv"] = "movie"


class IngestTitlesRequest(BaseModel):
    items: list[IngestTitleItem] = Field(..., min_length=1, max_length=30)


class IngestBackfillRequest(BaseModel):
    media_type: Literal["movie", "tv"] = "movie"
    limit: int = Field(default=100, ge=1, le=1000)
    pages: int = Field(default=15, ge=1, le=50)


@app.post("/ops/admin/verify-pin")
def verify_admin_pin_endpoint(request: Request):
    require_admin_pin(request)
    return {"ok": True, "admin_pin_required": bool(get_admin_pin())}


_LOG_MORE_SUFFIX_RE = re.compile(r"(\s*\(\+\d+\))$")


def _extract_log_titles(message: str | None) -> list[str]:
    if not message or "|" not in message:
        return []
    titles_part = message.split("|", 1)[1].strip()
    if not titles_part:
        return []
    cleaned = _LOG_MORE_SUFFIX_RE.sub("", titles_part).strip()
    out = [cleaned] if cleaned else []
    for part in cleaned.split(", "):
        p = part.strip()
        if p and p not in out:
            out.append(p)
    return out


def localize_pipeline_log_message(
    message: str | None,
    title_map: dict[str, str],
    lang: str = "vi",
) -> str | None:
    if lang != "en" or not message or "|" not in message or not title_map:
        return message
    prefix, raw_titles = message.split("|", 1)
    titles_part = raw_titles.strip()
    if not titles_part:
        return message
    suffix_match = _LOG_MORE_SUFFIX_RE.search(titles_part)
    suffix = suffix_match.group(1) if suffix_match else ""
    body = titles_part[: suffix_match.start()].strip() if suffix_match else titles_part

    if body in title_map:
        localized = title_map[body]
    else:
        localized = ", ".join(title_map.get(p.strip(), p.strip()) for p in body.split(", "))
    return f"{prefix.rstrip()} | {localized}{suffix}"


@app.get("/ops/status")
def ops_status(request: Request, lang: Literal["vi", "en"] = Query(default="vi")):
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT count(*) AS total_titles,
                       count(*) FILTER (WHERE media_type = 'movie') AS total_movies,
                       count(*) FILTER (WHERE media_type = 'tv') AS total_tv,
                       count(*) FILTER (WHERE showing_status = 'now_playing') AS now_playing,
                       count(*) FILTER (WHERE showing_status = 'upcoming') AS upcoming,
                       max(fetched_at) AS latest_fetched_at
                FROM gold.dim_movie
                """
            )
            catalog_stats = dict(cur.fetchone() or {})

            cur.execute("SELECT count(*) AS embedded_titles FROM gold.movie_embedding")
            emb = cur.fetchone() or {"embedded_titles": 0}
            catalog_stats["embedded_titles"] = emb["embedded_titles"]

            cur.execute("SELECT max(fetched_at) AS latest_list_sync_at FROM bronze.tmdb_list_membership")
            lm = cur.fetchone() or {"latest_list_sync_at": None}
            catalog_stats["latest_list_sync_at"] = lm["latest_list_sync_at"]

            cur.execute(
                """
                SELECT run_id, task, status, rows_in, rows_out, rows_rejected,
                       started_at, finished_at, message,
                       EXTRACT(EPOCH FROM (finished_at - started_at))::float AS duration_sec
                FROM ops.pipeline_run
                WHERE task IN ('fetch_and_load', 'backfill_movies', 'backfill_tv', 'ingest_titles')
                  AND COALESCE(rows_out, 0) > 0
                ORDER BY finished_at DESC NULLS LAST
                LIMIT 1
                """
            )
            latest_movie_added = cur.fetchone()

            cur.execute(
                """
                SELECT tmdb_id, source_tmdb_id, media_type, title, title_en,
                       original_title, release_date, poster_path, showing_status, fetched_at
                FROM gold.dim_movie
                ORDER BY fetched_at DESC NULLS LAST
                LIMIT 8
                """
            )
            newest_rows = cur.fetchall()
            latest_titles = [
                {
                    "tmdb_id": r["tmdb_id"],
                    "source_tmdb_id": r["source_tmdb_id"],
                    "media_type": r["media_type"],
                    "title": (r["title_en"] or r["title"]) if lang == "en" else r["title"],
                    "release_date": str(r["release_date"]) if r["release_date"] else None,
                    "poster_url": f"{TMDB_IMG_BASE}{r['poster_path']}" if r["poster_path"] else None,
                    "showing_status": r["showing_status"],
                    "fetched_at": r["fetched_at"],
                }
                for r in newest_rows
            ]

            cur.execute(
                """
                SELECT run_id, task, status, rows_in, rows_out, rows_rejected,
                       started_at, finished_at, message,
                       EXTRACT(EPOCH FROM (finished_at - started_at))::float AS duration_sec
                FROM ops.pipeline_run
                ORDER BY COALESCE(finished_at, started_at) DESC NULLS LAST
                LIMIT 25
                """
            )
            pipeline_logs = cur.fetchall()

            if lang == "en":
                candidate_titles: list[str] = []
                for row in pipeline_logs:
                    candidate_titles.extend(_extract_log_titles(row.get("message")))
                if latest_movie_added:
                    candidate_titles.extend(_extract_log_titles(latest_movie_added.get("message")))
                unique_titles = list(dict.fromkeys(candidate_titles))
                if unique_titles:
                    cur.execute(
                        """
                        SELECT title, COALESCE(NULLIF(title_en, ''), original_title, title) AS title_en
                        FROM gold.dim_movie
                        WHERE title = ANY(%s)
                        """,
                        (unique_titles,),
                    )
                    title_map = {r["title"]: r["title_en"] for r in cur.fetchall() if r.get("title_en")}
                    for row in pipeline_logs:
                        row["message"] = localize_pipeline_log_message(row.get("message"), title_map, lang=lang)
                    if latest_movie_added:
                        latest_movie_added["message"] = localize_pipeline_log_message(
                            latest_movie_added.get("message"), title_map, lang=lang
                        )

    af_health = _fetch_airflow_health()
    dags_out: list[dict[str, Any]] = []
    airflow_api_error: str | None = None

    if af_health["reachable"]:
        for dag_id in ALLOWED_AIRFLOW_DAGS:
            meta = DAG_DESCRIPTIONS[dag_id]
            dag_entry: dict[str, Any] = {
                "dag_id": dag_id,
                "title": meta["title_en"] if lang == "en" else meta["title_vi"],
                "description": meta["desc_en"] if lang == "en" else meta["desc_vi"],
                "available": False,
                "is_paused": None,
                "is_active": False,
                "schedule": None,
                "next_dagrun_create_after": None,
                "latest_run": None,
                "recent_runs": [],
                "active_tasks": [],
            }
            try:
                dag_info = _airflow_request("GET", f"/dags/{dag_id}", timeout=6)
                dag_entry["available"] = True
                dag_entry["is_paused"] = dag_info.get("is_paused")
                dag_entry["is_active"] = bool(dag_info.get("is_active"))
                dag_entry["schedule"] = _extract_schedule_label(dag_info)
                dag_entry["next_dagrun_create_after"] = dag_info.get("next_dagrun_create_after")

                runs_resp = _airflow_request(
                    "GET",
                    f"/dags/{dag_id}/dagRuns?order_by=-start_date&limit=6",
                    timeout=6,
                )
                runs_raw = runs_resp.get("dag_runs") or []
                recent_runs = [
                    {
                        "dag_run_id": r.get("dag_run_id"),
                        "state": r.get("state"),
                        "run_type": r.get("run_type"),
                        "start_date": r.get("start_date"),
                        "end_date": r.get("end_date"),
                        "logical_date": r.get("logical_date"),
                        "conf": r.get("conf") or {},
                    }
                    for r in runs_raw
                ]
                dag_entry["recent_runs"] = recent_runs
                if recent_runs:
                    dag_entry["latest_run"] = recent_runs[0]
                    if recent_runs[0]["state"] in ("queued", "running"):
                        run_enc = quote(recent_runs[0]["dag_run_id"], safe="")
                        ti_resp = _airflow_request(
                            "GET",
                            f"/dags/{dag_id}/dagRuns/{run_enc}/taskInstances",
                            timeout=6,
                        )
                        dag_entry["active_tasks"] = [
                            {
                                "task_id": ti.get("task_id"),
                                "state": ti.get("state"),
                                "start_date": ti.get("start_date"),
                                "end_date": ti.get("end_date"),
                                "duration": ti.get("duration"),
                                "try_number": ti.get("try_number", 1),
                            }
                            for ti in (ti_resp.get("task_instances") or [])
                        ]
            except HTTPException as exc:
                if exc.status_code != 404:
                    airflow_api_error = str(exc.detail)
            dags_out.append(dag_entry)
    else:
        for dag_id in ALLOWED_AIRFLOW_DAGS:
            meta = DAG_DESCRIPTIONS[dag_id]
            dags_out.append(
                {
                    "dag_id": dag_id,
                    "title": meta["title_en"] if lang == "en" else meta["title_vi"],
                    "description": meta["desc_en"] if lang == "en" else meta["desc_vi"],
                    "available": False,
                    "is_paused": None,
                    "is_active": False,
                    "schedule": None,
                    "next_dagrun_create_after": None,
                    "latest_run": None,
                    "recent_runs": [],
                    "active_tasks": [],
                }
            )

    return {
        "server_time": datetime.now(timezone.utc).isoformat(),
        "admin_pin_required": bool(get_admin_pin()),
        "admin_unlocked": is_admin_authorized(request),
        "catalog": catalog_stats,
        "latest_movie_added": latest_movie_added,
        "latest_titles": latest_titles,
        "airflow": {
            "health": af_health,
            "api_error": airflow_api_error,
            "dags": dags_out,
        },
        "pipeline_logs": pipeline_logs,
    }


def _validate_dag_id(dag_id: str) -> str:
    if dag_id not in ALLOWED_AIRFLOW_DAGS:
        raise HTTPException(status_code=400, detail=f"Unsupported DAG: {dag_id}")
    return dag_id


@app.post("/ops/airflow/dags/{dag_id}/pause")
def ops_toggle_dag_pause(dag_id: str, body: DagPauseRequest, request: Request):
    require_admin_pin(request)
    _validate_dag_id(dag_id)
    updated = _airflow_request("PATCH", f"/dags/{dag_id}", payload={"is_paused": body.is_paused})
    return {
        "dag_id": dag_id,
        "is_paused": updated.get("is_paused"),
    }


@app.post("/ops/airflow/dags/{dag_id}/trigger")
def ops_trigger_dag(dag_id: str, body: DagTriggerRequest, request: Request):
    require_admin_pin(request)
    _validate_dag_id(dag_id)
    auto_unpaused = False
    if body.unpause_if_paused:
        dag_info = _airflow_request("GET", f"/dags/{dag_id}")
        if dag_info.get("is_paused"):
            _airflow_request("PATCH", f"/dags/{dag_id}", payload={"is_paused": False})
            auto_unpaused = True

    triggered = _airflow_request(
        "POST",
        f"/dags/{dag_id}/dagRuns",
        payload={"conf": body.conf or {}},
    )
    return {
        "dag_id": dag_id,
        "dag_run_id": triggered.get("dag_run_id"),
        "state": triggered.get("state"),
        "auto_unpaused": auto_unpaused,
    }


@app.get("/ops/airflow/dags/{dag_id}/runs/{dag_run_id}/tasks")
def ops_dag_run_tasks(dag_id: str, dag_run_id: str):
    _validate_dag_id(dag_id)
    run_enc = quote(dag_run_id, safe="")
    ti_resp = _airflow_request("GET", f"/dags/{dag_id}/dagRuns/{run_enc}/taskInstances")
    tasks = [
        {
            "task_id": ti.get("task_id"),
            "state": ti.get("state"),
            "start_date": ti.get("start_date"),
            "end_date": ti.get("end_date"),
            "duration": ti.get("duration"),
            "try_number": ti.get("try_number", 1),
        }
        for ti in (ti_resp.get("task_instances") or [])
    ]
    return {"dag_id": dag_id, "dag_run_id": dag_run_id, "tasks": tasks}


@app.get("/ops/airflow/dags/{dag_id}/runs/{dag_run_id}/tasks/{task_id}/log")
def ops_task_log(
    dag_id: str,
    dag_run_id: str,
    task_id: str,
    request: Request,
    try_number: int = Query(default=1, ge=1, le=20),
):
    require_admin_pin(request)
    _validate_dag_id(dag_id)
    run_enc = quote(dag_run_id, safe="")
    task_enc = quote(task_id, safe="")
    log_text = _airflow_request(
        "GET",
        f"/dags/{dag_id}/dagRuns/{run_enc}/taskInstances/{task_enc}/logs/{try_number}",
        raw_text=True,
        timeout=15,
    )
    # Keep response compact by returning the tail if very long
    max_chars = 16000
    truncated = len(log_text) > max_chars
    if truncated:
        log_text = "... [truncated older lines] ...\n" + log_text[-max_chars:]
    return {
        "dag_id": dag_id,
        "dag_run_id": dag_run_id,
        "task_id": task_id,
        "try_number": try_number,
        "truncated": truncated,
        "log": log_text,
    }


def _get_inflight_ingest_pairs() -> set[tuple[str, int]]:
    """Return (media_type, tmdb_id) pairs currently queued or running in catalog_ingest."""
    pairs: set[tuple[str, int]] = set()
    try:
        runs_resp = _airflow_request(
            "GET",
            "/dags/catalog_ingest/dagRuns?order_by=-start_date&limit=10",
            timeout=5,
        )
        for r in runs_resp.get("dag_runs") or []:
            if r.get("state") not in ("queued", "running"):
                continue
            conf = r.get("conf") or {}
            if conf.get("mode") != "add_titles":
                continue
            for it in conf.get("items") or []:
                mt = str(it.get("media_type") or "movie").lower()
                try:
                    tid = int(it["tmdb_id"])
                    if mt in ("movie", "tv") and tid > 0:
                        pairs.add((mt, tid))
                except (KeyError, TypeError, ValueError):
                    continue
    except Exception:
        pass
    return pairs


def _lookup_existing_catalog_pairs(
    pairs: list[tuple[str, int]],
) -> tuple[dict[tuple[str, int], int], set[tuple[str, int]]]:
    """Return (gold_catalog_id_map, bronze_only_pairs) for the given (media_type, source_tmdb_id) list."""
    gold_map: dict[tuple[str, int], int] = {}
    bronze_set: set[tuple[str, int]] = set()
    if not pairs:
        return gold_map, bronze_set

    movie_ids = list({tid for mt, tid in pairs if mt == "movie"})
    tv_ids = list({tid for mt, tid in pairs if mt == "tv"})
    with get_conn() as conn:
        with conn.cursor() as cur:
            if movie_ids:
                cur.execute(
                    "SELECT source_tmdb_id, tmdb_id FROM gold.dim_movie WHERE media_type = 'movie' AND source_tmdb_id = ANY(%s)",
                    (movie_ids,),
                )
                for src_id, gid in cur.fetchall():
                    gold_map[("movie", int(src_id))] = int(gid)
                cur.execute(
                    "SELECT DISTINCT tmdb_id FROM bronze.tmdb_movie_raw WHERE tmdb_id = ANY(%s)",
                    (movie_ids,),
                )
                for (src_id,) in cur.fetchall():
                    if ("movie", int(src_id)) not in gold_map:
                        bronze_set.add(("movie", int(src_id)))
            if tv_ids:
                cur.execute(
                    "SELECT source_tmdb_id, tmdb_id FROM gold.dim_movie WHERE media_type = 'tv' AND source_tmdb_id = ANY(%s)",
                    (tv_ids,),
                )
                for src_id, gid in cur.fetchall():
                    gold_map[("tv", int(src_id))] = int(gid)
                cur.execute(
                    "SELECT DISTINCT tmdb_id FROM bronze.tmdb_tv_raw WHERE tmdb_id = ANY(%s)",
                    (tv_ids,),
                )
                for (src_id,) in cur.fetchall():
                    if ("tv", int(src_id)) not in gold_map:
                        bronze_set.add(("tv", int(src_id)))
    return gold_map, bronze_set


def _filter_new_ingest_items(
    items: list[dict[str, Any]],
    existing_pairs: set[tuple[str, int]],
    inflight_pairs: set[tuple[str, int]],
) -> tuple[list[dict[str, Any]], int, int]:
    """Deduplicate items and filter out already-in-catalog and currently-pending titles."""
    new_items: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    skipped_existing = 0
    skipped_pending = 0
    for it in items:
        key = (str(it["media_type"]), int(it["tmdb_id"]))
        if key in seen:
            continue
        seen.add(key)
        if key in existing_pairs:
            skipped_existing += 1
        elif key in inflight_pairs:
            skipped_pending += 1
        else:
            new_items.append({"tmdb_id": key[1], "media_type": key[0]})
    return new_items, skipped_existing, skipped_pending


@app.get("/ops/tmdb/search")
def ops_tmdb_search(
    q: str = Query(..., min_length=1, max_length=120),
    media_type: Literal["multi", "movie", "tv"] = Query(default="multi"),
    lang: Literal["vi", "en"] = Query(default="vi"),
    page: int = Query(default=1, ge=1, le=5),
):
    q_clean = q.strip()
    tmdb_lang = "en-US" if lang == "en" else "vi-VN"
    raw_items: list[dict[str, Any]] = []

    # Direct numeric TMDB ID lookup
    if q_clean.isdigit():
        num_id = int(q_clean)
        if media_type in ("multi", "movie"):
            m = _tmdb_api_get(f"/movie/{num_id}", {"language": tmdb_lang})
            if m and m.get("id"):
                m["_mt"] = "movie"
                raw_items.append(m)
        if media_type in ("multi", "tv"):
            tv = _tmdb_api_get(f"/tv/{num_id}", {"language": tmdb_lang})
            if tv and tv.get("id"):
                tv["_mt"] = "tv"
                raw_items.append(tv)
    else:
        endpoint = {
            "multi": "/search/multi",
            "movie": "/search/movie",
            "tv": "/search/tv",
        }[media_type]
        resp = _tmdb_api_get(
            endpoint,
            {"query": q_clean, "language": tmdb_lang, "page": page, "include_adult": "false"},
        )
        for r in resp.get("results") or []:
            mt = r.get("media_type") if media_type == "multi" else media_type
            if mt not in ("movie", "tv"):
                continue
            r["_mt"] = mt
            raw_items.append(r)

    # Check which TMDB IDs are already in CineMatch (Gold/Bronze) or currently being added
    pairs = [(r["_mt"], int(r["id"])) for r in raw_items if r.get("id")]
    existing_map, bronze_only = _lookup_existing_catalog_pairs(pairs)
    inflight_pairs = _get_inflight_ingest_pairs()

    items = []
    for r in raw_items[:15]:
        mt = r["_mt"]
        tid = int(r["id"])
        title = r.get("title") if mt == "movie" else r.get("name")
        orig_title = r.get("original_title") if mt == "movie" else r.get("original_name")
        rel = r.get("release_date") if mt == "movie" else r.get("first_air_date")
        catalog_id = existing_map.get((mt, tid))
        in_catalog = catalog_id is not None
        is_pending = (not in_catalog) and (((mt, tid) in inflight_pairs) or ((mt, tid) in bronze_only))
        items.append(
            {
                "tmdb_id": tid,
                "media_type": mt,
                "title": title or orig_title or f"#{tid}",
                "original_title": orig_title,
                "release_date": rel or None,
                "vote_average": round(float(r["vote_average"]), 1) if r.get("vote_average") is not None else None,
                "overview": (r.get("overview") or "")[:220],
                "poster_url": f"{TMDB_IMG_BASE}{r['poster_path']}" if r.get("poster_path") else None,
                "in_catalog": in_catalog,
                "is_pending": is_pending,
                "catalog_tmdb_id": catalog_id,
            }
        )

    return {"query": q_clean, "items": items}


@app.post("/ops/ingest/titles")
def ops_ingest_titles(body: IngestTitlesRequest, request: Request):
    require_admin_pin(request)

    raw_items = [{"tmdb_id": it.tmdb_id, "media_type": it.media_type} for it in body.items]
    pairs = [(it["media_type"], it["tmdb_id"]) for it in raw_items]
    gold_map, bronze_only = _lookup_existing_catalog_pairs(pairs)
    existing_pairs = set(gold_map.keys()) | bronze_only
    inflight_pairs = _get_inflight_ingest_pairs()

    new_items, skipped_existing, skipped_pending = _filter_new_ingest_items(
        raw_items, existing_pairs, inflight_pairs
    )
    if not new_items:
        if skipped_pending > 0 and skipped_existing == 0:
            raise HTTPException(
                status_code=409,
                detail="already_pending",
            )
        raise HTTPException(
            status_code=409,
            detail="already_exists",
        )

    # Ensure catalog_ingest is unpaused so the triggered run executes immediately
    dag_info = _airflow_request("GET", "/dags/catalog_ingest")
    if dag_info.get("is_paused"):
        _airflow_request("PATCH", "/dags/catalog_ingest", payload={"is_paused": False})

    triggered = _airflow_request(
        "POST",
        "/dags/catalog_ingest/dagRuns",
        payload={"conf": {"mode": "add_titles", "items": new_items}},
    )
    return {
        "dag_id": "catalog_ingest",
        "dag_run_id": triggered.get("dag_run_id"),
        "state": triggered.get("state"),
        "count": len(new_items),
        "skipped_existing": skipped_existing,
        "skipped_pending": skipped_pending,
    }


@app.post("/ops/ingest/backfill")
def ops_ingest_backfill(body: IngestBackfillRequest, request: Request):
    require_admin_pin(request)
    dag_info = _airflow_request("GET", "/dags/catalog_ingest")
    if dag_info.get("is_paused"):
        _airflow_request("PATCH", "/dags/catalog_ingest", payload={"is_paused": False})

    if body.media_type == "tv":
        conf = {"mode": "backfill_tv", "limit": min(body.limit, 500), "pages": min(body.pages, 30)}
    else:
        conf = {"mode": "backfill_movies", "limit": body.limit, "top_rated_pages": body.pages}

    triggered = _airflow_request(
        "POST",
        "/dags/catalog_ingest/dagRuns",
        payload={"conf": conf},
    )
    return {
        "dag_id": "catalog_ingest",
        "dag_run_id": triggered.get("dag_run_id"),
        "state": triggered.get("state"),
        "conf": conf,
    }
