"""Backfill original-language posters (instead of vi-VN localized posters) for existing titles."""

from concurrent.futures import ThreadPoolExecutor, as_completed

from pipelines import ops
from pipelines.tmdb_client import TmdbClient


def _fetch_original_poster(media_type: str, source_tmdb_id: int, orig_lang: str | None) -> tuple[str, int, str | None]:
    client = TmdbClient(min_interval=0.05)
    endpoint = f"/{'tv' if media_type == 'tv' else 'movie'}/{source_tmdb_id}/images"
    try:
        imgs = client.get(
            endpoint,
            include_image_language="en,ja,ko,zh,fr,de,es,it,th,hi,ru,pt,vi,null",
        )
    except Exception:
        return (media_type, source_tmdb_id, None)

    best = TmdbClient._pick_original_poster(
        {
            "original_language": orig_lang or "en",
            "images": imgs,
        }
    )
    return (media_type, source_tmdb_id, best)


def refresh_original_posters(max_workers: int = 6) -> dict[str, int]:
    with ops.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH latest_m AS (
                    SELECT DISTINCT ON (tmdb_id)
                           tmdb_id,
                           payload->>'original_language' AS orig_lang,
                           payload->>'poster_path' AS poster_path
                    FROM bronze.tmdb_movie_raw
                    ORDER BY tmdb_id, fetched_at DESC
                )
                SELECT 'movie' AS media_type, tmdb_id, orig_lang, poster_path
                FROM latest_m
                UNION ALL
                SELECT 'tv' AS media_type, tmdb_id, orig_lang, poster_path
                FROM (
                    SELECT DISTINCT ON (tmdb_id)
                           tmdb_id,
                           payload->>'original_language' AS orig_lang,
                           payload->>'poster_path' AS poster_path
                    FROM bronze.tmdb_tv_raw
                    ORDER BY tmdb_id, fetched_at DESC
                ) latest_t
                """
            )
            rows = cur.fetchall()

    current_map: dict[tuple[str, int], str | None] = {
        (mt, int(tid)): cur_poster for mt, tid, _ol, cur_poster in rows
    }

    updates_movie: list[tuple[str, int]] = []
    updates_tv: list[tuple[str, int]] = []

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [
            pool.submit(_fetch_original_poster, mt, int(tid), ol)
            for mt, tid, ol, _cp in rows
        ]
        for f in as_completed(futs):
            mt, tid, new_poster = f.result()
            if not new_poster:
                continue
            if new_poster != current_map.get((mt, tid)):
                if mt == "tv":
                    updates_tv.append((new_poster, tid))
                else:
                    updates_movie.append((new_poster, tid))

    with ops.connect() as conn:
        with conn.cursor() as cur:
            if updates_movie:
                cur.executemany(
                    """
                    UPDATE bronze.tmdb_movie_raw
                    SET payload = jsonb_set(payload, '{poster_path}', to_jsonb(%s::text), true)
                    WHERE tmdb_id = %s
                    """,
                    updates_movie,
                )
                cur.executemany(
                    "UPDATE gold.dim_movie SET poster_path = %s WHERE media_type = 'movie' AND source_tmdb_id = %s",
                    updates_movie,
                )
                cur.executemany(
                    "UPDATE gold.dim_movie_with_genres SET poster_path = %s WHERE media_type = 'movie' AND source_tmdb_id = %s",
                    updates_movie,
                )
            if updates_tv:
                cur.executemany(
                    """
                    UPDATE bronze.tmdb_tv_raw
                    SET payload = jsonb_set(payload, '{poster_path}', to_jsonb(%s::text), true)
                    WHERE tmdb_id = %s
                    """,
                    updates_tv,
                )
                cur.executemany(
                    "UPDATE gold.dim_movie SET poster_path = %s WHERE media_type = 'tv' AND source_tmdb_id = %s",
                    updates_tv,
                )
                cur.executemany(
                    "UPDATE gold.dim_movie_with_genres SET poster_path = %s WHERE media_type = 'tv' AND source_tmdb_id = %s",
                    updates_tv,
                )
        conn.commit()

    return {
        "total_checked": len(rows),
        "movies_updated": len(updates_movie),
        "tv_updated": len(updates_tv),
    }


if __name__ == "__main__":
    stats = refresh_original_posters()
    print(f"Done refreshing original posters: {stats}")
