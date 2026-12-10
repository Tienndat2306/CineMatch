"""Resumable TMDB movie backfill job.

Fetches top popular MovieLens titles (so Hybrid Item-CF has rich overlap)
plus TMDB /movie/top_rated titles not yet in bronze.tmdb_movie_raw.
Commits in batches so it can be safely re-run or resumed if interrupted.
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone

from pipelines import ops
from pipelines.load_bronze import load_movies
from pipelines.tmdb_client import TmdbClient


def backfill_movies(
    limit: int = 600,
    top_rated_pages: int = 15,
    batch_size: int = 25,
    run_id: str = "backfill",
) -> dict[str, int | float]:
    started_at = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    client = TmdbClient(min_interval=0.05)

    with ops.connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT tmdb_id FROM bronze.tmdb_movie_raw")
            existing = {int(r[0]) for r in cur.fetchall()}

            # 1. Top MovieLens movies by interaction count
            cur.execute(
                """
                SELECT l.tmdb_id, count(*) AS cnt
                FROM bronze.movielens_ratings r
                JOIN bronze.movielens_links l USING (movie_id)
                WHERE l.tmdb_id IS NOT NULL
                GROUP BY l.tmdb_id
                ORDER BY cnt DESC
                LIMIT %s
                """,
                (limit * 2,),
            )
            ml_ids = [int(r[0]) for r in cur.fetchall() if int(r[0]) not in existing]

    # 2. TMDB top_rated movies
    tr_movies = client.list_movies("/movie/top_rated", pages=top_rated_pages, language="vi-VN")
    tr_ids = [int(m["id"]) for m in tr_movies if m.get("id") and int(m["id"]) not in existing]

    # Interleave: prioritize TMDB top_rated + most-rated MovieLens classics
    todo: list[int] = []
    seen: set[int] = set()
    for tid in tr_ids + ml_ids:
        if tid not in seen:
            seen.add(tid)
            todo.append(tid)
        if len(todo) >= limit:
            break

    total_ok = 0
    total_bad = 0
    total_err = 0

    with ops.connect() as conn:
        for i in range(0, len(todo), batch_size):
            batch_ids = todo[i : i + batch_size]
            items: list[tuple[str, dict]] = []
            for tid in batch_ids:
                try:
                    detail = client.movie_detail(tid, language="vi-VN")
                    items.append(("backfill", detail))
                except Exception:
                    total_err += 1
            if items:
                ok, bad = load_movies(conn, run_id, items)
                total_ok += ok
                total_bad += bad
            if (i // batch_size + 1) % 4 == 0 or i + batch_size >= len(todo):
                elapsed = time.perf_counter() - t0
                rate = (total_ok + total_err) / elapsed if elapsed > 0 else 0
                print(
                    f"Backfill progress: {min(i + batch_size, len(todo))}/{len(todo)} "
                    f"(ok={total_ok}, err={total_err}, {rate:.1f} movies/s)",
                    flush=True,
                )

        ops.log_run(
            conn,
            run_id=run_id,
            task="backfill_movies",
            status="success",
            rows_in=len(todo),
            rows_out=total_ok,
            rows_rejected=total_bad,
            started_at=started_at,
            message=f"http_errors={total_err}",
        )

    elapsed = round(time.perf_counter() - t0, 1)
    return {
        "requested": len(todo),
        "ok": total_ok,
        "rejected": total_bad,
        "http_errors": total_err,
        "elapsed_sec": elapsed,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=600)
    parser.add_argument("--top-rated-pages", type=int, default=15)
    parser.add_argument("--batch-size", type=int, default=25)
    args = parser.parse_args()
    res = backfill_movies(
        limit=args.limit,
        top_rated_pages=args.top_rated_pages,
        batch_size=args.batch_size,
    )
    print(f"backfill_movies complete: {res}")


if __name__ == "__main__":
    main()
