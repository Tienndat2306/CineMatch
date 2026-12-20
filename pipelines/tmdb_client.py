import os
import time
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE = "https://api.themoviedb.org/3"


class TmdbClient:
    def __init__(self, min_interval: float = 0.05):
        token = os.environ.get("TMDB_API_TOKEN")
        if not token:
            raise ValueError("TMDB_API_TOKEN environment variable is required")

        self.s = requests.Session()
        retry = Retry(
            total=5,
            backoff_factor=1.0,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET"],
            respect_retry_after_header=True,
        )
        self.s.mount("https://", HTTPAdapter(max_retries=retry))
        self.s.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "accept": "application/json",
            }
        )
        self.min_interval = min_interval
        self._last = 0.0

    def get(self, path: str, **params) -> dict:
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        r = self.s.get(f"{BASE}{path}", params=params, timeout=20)
        self._last = time.monotonic()
        r.raise_for_status()
        return r.json()

    def list_movies(self, endpoint: str, pages: int = 5, **params) -> list[dict]:
        out: list[dict] = []
        for p in range(1, pages + 1):
            data = self.get(endpoint, page=p, **params)
            out.extend(data.get("results", []))
            if p >= data.get("total_pages", 1):
                break
        return out

    @staticmethod
    def _pick_original_poster(d: dict) -> str | None:
        posters = (d.get("images") or {}).get("posters") or []
        if not posters:
            return d.get("poster_path")

        orig_lang = (d.get("original_language") or "en").strip().lower()

        def best_for(lang_code: str | None) -> str | None:
            matches = [
                p for p in posters
                if p.get("file_path") and (
                    (lang_code is None and p.get("iso_639_1") is None)
                    or (lang_code is not None and (p.get("iso_639_1") or "").lower() == lang_code)
                )
            ]
            if not matches:
                return None
            best = max(matches, key=lambda p: (p.get("vote_count") or 0, p.get("vote_average") or 0.0))
            return best["file_path"]

        return best_for(orig_lang) or best_for("en") or best_for(None) or d.get("poster_path")

    def movie_detail(self, tmdb_id: int, language: str = "vi-VN") -> dict:
        d = self.get(
            f"/movie/{tmdb_id}",
            language=language,
            append_to_response="credits,keywords,external_ids,videos,translations,release_dates,images",
            include_image_language="en,ja,ko,zh,fr,de,es,it,th,hi,ru,pt,vi,null",
            include_video_language="vi,en,ja,ko,zh,fr,de,es,it,th,hi,ru,pt,null",
        )
        d["poster_path_vi"] = d.get("poster_path")
        orig_poster = self._pick_original_poster(d)
        if orig_poster:
            d["poster_path"] = orig_poster
        # Extract English translation if available for bilingual support & fallback
        en_trans = None
        for tr in (d.get("translations") or {}).get("translations") or []:
            if tr.get("iso_639_1") == "en":
                en_trans = tr.get("data") or {}
                if tr.get("iso_3166_1") == "US":
                    break
        if en_trans:
            if en_trans.get("title"):
                d["title_en"] = en_trans["title"]
            if en_trans.get("overview"):
                d["overview_en"] = en_trans["overview"]
            if en_trans.get("tagline"):
                d["tagline_en"] = en_trans["tagline"]
        elif not d.get("overview"):
            en = self.get(f"/movie/{tmdb_id}", language="en-US")
            d["title_en"] = en.get("title")
            d["overview_en"] = en.get("overview")
            d["tagline_en"] = en.get("tagline")
        return d

    def genres(self, language: str = "vi-VN") -> dict:
        return self.get("/genre/movie/list", language=language)

    def tv_detail(self, tv_id: int, language: str = "vi-VN") -> dict:
        d = self.get(
            f"/tv/{tv_id}",
            language=language,
            append_to_response="credits,keywords,external_ids,videos,translations,images",
            include_image_language="en,ja,ko,zh,fr,de,es,it,th,hi,ru,pt,vi,null",
            include_video_language="vi,en,ja,ko,zh,fr,de,es,it,th,hi,ru,pt,null",
        )
        d["poster_path_vi"] = d.get("poster_path")
        orig_poster = self._pick_original_poster(d)
        if orig_poster:
            d["poster_path"] = orig_poster
        en_trans = None
        for tr in (d.get("translations") or {}).get("translations") or []:
            if tr.get("iso_639_1") == "en":
                en_trans = tr.get("data") or {}
                if tr.get("iso_3166_1") == "US":
                    break
        if en_trans:
            if en_trans.get("name"):
                d["name_en"] = en_trans["name"]
            if en_trans.get("overview"):
                d["overview_en"] = en_trans["overview"]
            if en_trans.get("tagline"):
                d["tagline_en"] = en_trans["tagline"]
        elif not d.get("overview"):
            en = self.get(f"/tv/{tv_id}", language="en-US")
            d["name_en"] = en.get("name")
            d["overview_en"] = en.get("overview")
            d["tagline_en"] = en.get("tagline")
        return d
