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


def test_render_index_html_composes_all_tabs_and_assets():
    import re

    from api.main import STATIC_DIR, render_index_html

    html = render_index_html()
    assert "@include" not in html
    for view_id in (
        "view-home",
        "view-explore",
        "view-for-you",
        "view-library",
        "view-settings",
        "view-data-ops",
        "view-detail",
    ):
        assert f'id="{view_id}"' in html

    for asset in re.findall(r'(?:href|src)="/static/([^"]+)"', html):
        assert (STATIC_DIR / asset).is_file(), f"Missing static asset: {asset}"


def test_build_trailer_options_language_priority_and_fallback():
    from api.main import build_trailer_options

    videos = [
        {"site": "Vimeo", "type": "Trailer", "key": "ignored", "iso_639_1": "vi", "official": True},
        {"site": "YouTube", "type": "Clip", "key": "clip1", "iso_639_1": "en", "official": True},
        {"site": "YouTube", "type": "Teaser", "key": "en_teaser", "iso_639_1": "en", "official": True},
        {"site": "YouTube", "type": "Trailer", "key": "en_unofficial", "iso_639_1": "en", "official": False},
        {"site": "YouTube", "type": "Trailer", "key": "en_official", "iso_639_1": "en", "official": True},
        {"site": "YouTube", "type": "Trailer", "key": "vi_official", "iso_639_1": "vi", "official": True},
        {"site": "YouTube", "type": "Trailer", "key": "ja_official", "iso_639_1": "ja", "official": True},
        {"site": "YouTube", "type": "Trailer", "key": "fr_official", "iso_639_1": "fr", "official": True},
    ]

    vi_opts = build_trailer_options(videos, lang="vi", original_language="ja")
    assert [o["lang"] for o in vi_opts] == ["vi", "en", "ja", "fr"]
    assert vi_opts[0]["key"] == "vi_official"
    assert vi_opts[0]["label"] == "Tiếng Việt"
    assert vi_opts[1]["key"] == "en_official"
    assert vi_opts[1]["label"] == "Tiếng Anh"

    en_opts = build_trailer_options(videos, lang="en", original_language="ja")
    assert [o["lang"] for o in en_opts] == ["en", "vi", "ja", "fr"]
    assert en_opts[0]["key"] == "en_official"
    assert en_opts[0]["label"] == "English"
    assert en_opts[2]["label"] == "Japanese"

    # Missing vi -> falls back cleanly to en
    no_vi = [v for v in videos if v["iso_639_1"] != "vi"]
    fb_en = build_trailer_options(no_vi, lang="vi", original_language="ja")
    assert fb_en[0]["lang"] == "en"
    assert fb_en[0]["key"] == "en_official"

    # Empty TMDB list -> falls back to DB trailer_key
    fb_db = build_trailer_options([], fallback_key="dbKey123", lang="vi")
    assert len(fb_db) == 1
    assert fb_db[0]["key"] == "dbKey123"

    # Nothing available -> empty list
    assert build_trailer_options([], fallback_key=None, lang="vi") == []


def test_localize_pipeline_log_message():
    from api.main import localize_pipeline_log_message

    tmap = {
        "Gã Hề Ma Quái": "It",
        "Gã Hề Ma Quái 2": "It Chapter Two",
        "Kẻ Cắp Giấc Mơ": "Inception",
        "Thiện, Ác, Tà": "The Good, the Bad and the Ugly",
    }
    msg1 = "movies=1, tv=0, errors=0 | Gã Hề Ma Quái"
    assert localize_pipeline_log_message(msg1, tmap, lang="vi") == msg1
    assert localize_pipeline_log_message(msg1, tmap, lang="en") == "movies=1, tv=0, errors=0 | It"

    msg_multi = "movies=2, tv=0, errors=0 | Gã Hề Ma Quái 2, Kẻ Cắp Giấc Mơ (+3)"
    assert (
        localize_pipeline_log_message(msg_multi, tmap, lang="en")
        == "movies=2, tv=0, errors=0 | It Chapter Two, Inception (+3)"
    )

    msg_comma = "movies=1, tv=0, errors=0 | Thiện, Ác, Tà"
    assert (
        localize_pipeline_log_message(msg_comma, tmap, lang="en")
        == "movies=1, tv=0, errors=0 | The Good, the Bad and the Ugly"
    )

    # Non-title log messages remain untouched
    assert localize_pipeline_log_message("http_errors=0", tmap, lang="en") == "http_errors=0"


def test_title_search_params_escapes_wildcards():
    from api.main import _title_search_params

    p = _title_search_params("IT")
    assert p["q_exact"] == "IT"
    assert p["like"] == "%IT%"
    assert p["q_word_space"] == "IT %"
    assert p["q_word_colon"] == "IT:%"
    assert p["q_prefix"] == "IT%"

    p_esc = _title_search_params("100%_raw")
    assert p_esc["like"] == r"%100\%\_raw%"
    assert p_esc["q_exact"] == "100%_raw"
