from datetime import date

import pytest

fastapi = pytest.importorskip("fastapi")
psycopg = pytest.importorskip("psycopg")

from api.main import build_release_schedule, build_watch_links, format_movie_card, localize_genre  # noqa: E402


def test_localize_genre_vi_and_en():
    assert localize_genre(28, "Phim Hành Động", "vi") == "Phim Hành Động"
    assert localize_genre(28, "Phim Hành Động", "en") == "Action"
    assert localize_genre(10765, "Sci-Fi & Fantasy", "en") == "Sci-Fi & Fantasy"


def test_format_movie_card_bilingual():
    row = {
        "tmdb_id": 27205,
        "source_tmdb_id": 27205,
        "media_type": "movie",
        "title": "Kẻ Cắp Giấc Mơ",
        "title_en": "Inception",
        "original_title": "Inception",
        "overview": "Mô tả tiếng Việt",
        "overview_en": "English overview",
        "release_date": date(2010, 7, 15),
        "vote_average": 8.4,
        "imdb_rating": 8.8,
        "poster_path": "/abc.jpg",
        "trailer_key": "YoHD9XEInc0",
        "showing_status": "catalog",
    }
    vi = format_movie_card(row, lang="vi")
    en = format_movie_card(row, lang="en")
    assert vi["title"] == "Kẻ Cắp Giấc Mơ"
    assert vi["overview"] == "Mô tả tiếng Việt"
    assert en["title"] == "Inception"
    assert en["overview"] == "English overview"
    assert en["trailer_url"] == "https://www.youtube.com/watch?v=YoHD9XEInc0"


def test_build_watch_links_for_movie_and_tv():
    movie_links = build_watch_links(27205, "Inception", "Inception", "tt1375666", media_type="movie")
    tv_links = build_watch_links(1396, "Breaking Bad", "Breaking Bad", "tt0903747", media_type="tv")
    assert movie_links[0]["url"] == "https://www.themoviedb.org/movie/27205/watch?locale=VN"
    assert tv_links[0]["url"] == "https://www.themoviedb.org/tv/1396/watch?locale=VN"
    assert any(l["name"] == "IMDb" and "tt0903747" in l["url"] for l in tv_links)


def test_build_release_schedule_us_origin():
    sched = build_release_schedule(date(2026, 12, 25), origin_country="US", lang="vi")
    assert sched is not None
    assert sched["original_date"] == "2026-12-25"
    assert sched["origin_country"] == "US"
    assert sched["origin_timezone"] == "America/New_York"

    zones = {z["timezone"]: z for z in sched["zones"]}
    assert zones["America/New_York"]["is_origin"] is True
    assert zones["America/New_York"]["date"] == "2026-12-25"
    assert zones["America/New_York"]["time"] == "00:00"
    assert zones["Asia/Ho_Chi_Minh"]["date"] == "2026-12-25"
    assert zones["Asia/Ho_Chi_Minh"]["time"] == "12:00"
    assert zones["America/Los_Angeles"]["date"] == "2026-12-24"
    assert zones["America/Los_Angeles"]["time"] == "21:00"
    assert zones["America/Los_Angeles"]["day_diff"] == -1


def test_build_release_schedule_jp_origin_and_lang_fallback():
    jp = build_release_schedule(date(2026, 12, 25), origin_country="JP", lang="en")
    assert jp is not None
    zones = {z["timezone"]: z for z in jp["zones"]}
    assert zones["Asia/Tokyo"]["is_origin"] is True
    assert zones["Asia/Ho_Chi_Minh"]["date"] == "2026-12-24"
    assert zones["Asia/Ho_Chi_Minh"]["time"] == "22:00"
    assert zones["Asia/Ho_Chi_Minh"]["day_diff"] == -1

    kr = build_release_schedule("2026-12-25", origin_country=None, original_language="ko", lang="vi")
    assert kr is not None
    assert kr["origin_country"] == "KR"
    assert kr["origin_timezone"] == "Asia/Seoul"
    assert any(z["timezone"] == "Asia/Seoul" and z["is_origin"] for z in kr["zones"])

    assert build_release_schedule(None) is None


def test_build_release_schedule_with_regional_tmdb_dates():
    tmdb_results = [
        {"iso_3166_1": "US", "release_dates": [{"release_date": "2026-12-14T00:00:00.000Z", "type": 1}, {"release_date": "2026-12-18T00:00:00.000Z", "type": 3}]},
        {"iso_3166_1": "FR", "release_dates": [{"release_date": "2026-12-16T00:00:00.000Z", "type": 3}]},
        {"iso_3166_1": "VN", "release_dates": [{"release_date": "2026-12-18T00:00:00.000Z", "type": 3}]},
        {"iso_3166_1": "SG", "release_dates": [{"release_date": "2026-12-17T00:00:00.000Z", "type": 3}]},
    ]
    sched = build_release_schedule(
        date(2026, 12, 16),
        origin_country="US",
        release_dates_results=tmdb_results,
        lang="vi",
    )
    assert sched is not None
    reg = {r["country"]: r for r in sched["regional_releases"]}
    assert sched["regional_releases"][0]["country"] == "VN"
    assert reg["VN"]["date"] == "2026-12-18"
    assert reg["VN"]["day_diff"] == 2
    assert reg["US"]["date"] == "2026-12-18"
    assert reg["SG"]["date"] == "2026-12-17"
    assert reg["FR"]["date"] == "2026-12-16"


def test_admin_pin_guard_and_dag_validation(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request

    from api.main import _extract_schedule_label, _validate_dag_id, is_admin_authorized, require_admin_pin

    def make_req(pin_header: str | None = None) -> Request:
        headers = []
        if pin_header is not None:
            headers.append((b"x-admin-pin", pin_header.encode("utf-8")))
        return Request({"type": "http", "method": "POST", "path": "/ops/test", "headers": headers})

    # Local mode (empty ADMIN_PIN): always authorized
    monkeypatch.delenv("ADMIN_PIN", raising=False)
    assert is_admin_authorized(make_req()) is True
    require_admin_pin(make_req())

    # Protected mode (ADMIN_PIN set)
    monkeypatch.setenv("ADMIN_PIN", "secret-2026")
    assert is_admin_authorized(make_req()) is False
    assert is_admin_authorized(make_req("wrong")) is False
    assert is_admin_authorized(make_req("secret-2026")) is True
    require_admin_pin(make_req("secret-2026"))
    with pytest.raises(HTTPException) as exc:
        require_admin_pin(make_req("wrong"))
    assert exc.value.status_code == 401

    # DAG whitelist validation
    assert _validate_dag_id("tmdb_daily") == "tmdb_daily"
    assert _validate_dag_id("catalog_ingest") == "catalog_ingest"
    with pytest.raises(HTTPException):
        _validate_dag_id("malicious_dag")

    # Schedule extraction
    assert _extract_schedule_label({"schedule_interval": {"value": "0 2 * * *"}}) == "0 2 * * *"
    assert _extract_schedule_label({"schedule_interval": "@daily"}) == "@daily"
    assert _extract_schedule_label({"timetable_description": "Never"}) == "Never"


def test_ingest_titles_empty_or_invalid():
    from pipelines.ingest_titles import ingest_titles

    res = ingest_titles([{"tmdb_id": -5, "media_type": "movie"}, {"tmdb_id": 10, "media_type": "invalid"}])
    assert res["requested"] == 0
    assert res["movies_ok"] == 0
    assert res["tv_ok"] == 0


def test_filter_new_ingest_items_blocks_existing_and_inflight():
    from api.main import _filter_new_ingest_items

    items = [
        {"tmdb_id": 100, "media_type": "movie"},
        {"tmdb_id": 100, "media_type": "movie"},  # duplicate in request
        {"tmdb_id": 200, "media_type": "tv"},     # already in catalog
        {"tmdb_id": 300, "media_type": "tv"},     # currently pending/running
        {"tmdb_id": 400, "media_type": "movie"},  # genuinely new
    ]
    new_items, skipped_existing, skipped_pending = _filter_new_ingest_items(
        items,
        existing_pairs={("tv", 200)},
        inflight_pairs={("tv", 300)},
    )
    assert new_items == [
        {"tmdb_id": 100, "media_type": "movie"},
        {"tmdb_id": 400, "media_type": "movie"},
    ]
    assert skipped_existing == 1
    assert skipped_pending == 1
