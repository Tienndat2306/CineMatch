"""Resumable TMDB TV Series backfill job.

Fetches popular, top-rated, and on-the-air TV series into bronze.tmdb_tv_raw.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone

from pipelines import ops
from pipelines.load_bronze import payload_hash
from pipelines.tmdb_client import TmdbClient


def load_tv_batch(conn, run_id: str, items: list[tuple[str, dict]]) -> tuple[int, int]:
    ok = 0
    bad = 0
    with conn.cursor() as cur:
        for src, raw in items:
            tid = raw.get("id")
            name = raw.get("name")
            if not tid or not name:
                bad += 1
                continue
            h = payload_hash(raw)
            cur.execute(
                """
                INSERT INTO bronze.tmdb_tv_raw
                    (tmdb_id, run_id, source_list, payload_hash, payload)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (tmdb_id, payload_hash) DO NOTHING
                """,
                (int(tid), run_id, src, h, json.dumps(raw, ensure_ascii=False)),
            )
            ok += 1
    conn.commit()
    return ok, bad


def backfill_tv(
    limit: int = 250,
    pages_per_list: int = 8,
    batch_size: int = 25,
    run_id: str = "backfill_tv",
) -> dict[str, int | float]:
    started_at = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    client = TmdbClient(min_interval=0.05)

    with ops.connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT tmdb_id FROM bronze.tmdb_tv_raw")
            existing = {int(r[0]) for r in cur.fetchall()}

    sources = [
        ("top_rated", client.list_movies("/tv/top_rated", pages=pages_per_list, language="vi-VN")),
        ("popular", client.list_movies("/tv/popular", pages=pages_per_list, language="vi-VN")),
        ("on_the_air", client.list_movies("/tv/on_the_air", pages=4, language="vi-VN")),
    ]

    todo: list[tuple[str, int]] = []
    seen: set[int] = set(existing)
    for src_name, rows in sources:
        for m in rows:
            tid = m.get("id")
            if tid and int(tid) not in seen:
                seen.add(int(tid))
                todo.append((src_name, int(tid)))
            if len(todo) >= limit:
                break
        if len(todo) >= limit:
            break

    total_ok = 0
    total_bad = 0
    total_err = 0

    with ops.connect() as conn:
        for i in range(0, len(todo), batch_size):
            batch = todo[i : i + batch_size]
            items: list[tuple[str, dict]] = []
            for src_name, tid in batch:
                try:
                    detail = client.tv_detail(tid, language="vi-VN")
                    items.append((src_name, detail))
                except Exception:
                    total_err += 1
            if items:
                ok, bad = load_tv_batch(conn, run_id, items)
                total_ok += ok
                total_bad += bad
            if (i // batch_size + 1) % 2 == 0 or i + batch_size >= len(todo):
                elapsed = time.perf_counter() - t0
                rate = (total_ok + total_err) / elapsed if elapsed > 0 else 0
                print(
                    f"TV backfill progress: {min(i + batch_size, len(todo))}/{len(todo)} "
                    f"(ok={total_ok}, err={total_err}, {rate:.1f} series/s)",
                    flush=True,
                )

        ops.log_run(
            conn,
            run_id=run_id,
            task="backfill_tv",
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
    parser.add_argument("--limit", type=int, default=250)
    parser.add_argument("--pages", type=int, default=8)
    args = parser.parse_args()
    res = backfill_tv(limit=args.limit, pages_per_list=args.pages)
    print(f"backfill_tv complete: {res}")


if __name__ == "__main__":
    main()
