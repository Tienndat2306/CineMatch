from datetime import date

import pytest

fastapi = pytest.importorskip("fastapi")
psycopg = pytest.importorskip("psycopg")

from api.main import build_watch_links, format_movie_card, localize_genre  # noqa: E402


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
