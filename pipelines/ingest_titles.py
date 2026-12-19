"""On-demand ingestion of specific TMDB movies and TV series into Bronze."""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from typing import Any

from pipelines import ops
from pipelines.backfill_tv import load_tv_batch
from pipelines.load_bronze import load_movies
from pipelines.tmdb_client import TmdbClient


def ingest_titles(
    items: list[dict[str, Any]],
    run_id: str = "manual_ingest",
    skip_existing: bool = True,
) -> dict[str, Any]:
    """Fetch and insert specific TMDB movies or TV series into Bronze tables."""
    started_at = datetime.now(timezone.utc)
    t0 = time.perf_counter()

    # Deduplicate while preserving order
    normalized: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for raw in items:
        mt = str(raw.get("media_type") or "movie").strip().lower()
        if mt not in ("movie", "tv"):
            continue
        try:
            tid = int(raw["tmdb_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if tid <= 0 or (mt, tid) in seen:
            continue
        seen.add((mt, tid))
        normalized.append((mt, tid))

    if not normalized:
        return {
            "requested": 0,
            "movies_ok": 0,
            "tv_ok": 0,
            "skipped_existing": 0,
            "rejected": 0,
            "http_errors": 0,
            "titles": [],
            "elapsed_sec": 0.0,
        }

    # Skip titles that already exist in Bronze so repeated runs never duplicate work or log false additions
    skipped_existing = 0
    to_fetch = normalized
    if skip_existing:
        movie_req = [tid for mt, tid in normalized if mt == "movie"]
        tv_req = [tid for mt, tid in normalized if mt == "tv"]
        existing: set[tuple[str, int]] = set()
        with ops.connect() as conn:
            with conn.cursor() as cur:
                if movie_req:
                    cur.execute(
                        "SELECT DISTINCT tmdb_id FROM bronze.tmdb_movie_raw WHERE tmdb_id = ANY(%s)",
                        (movie_req,),
                    )
                    for (tid,) in cur.fetchall():
                        existing.add(("movie", int(tid)))
                if tv_req:
                    cur.execute(
                        "SELECT DISTINCT tmdb_id FROM bronze.tmdb_tv_raw WHERE tmdb_id = ANY(%s)",
                        (tv_req,),
                    )
                    for (tid,) in cur.fetchall():
                        existing.add(("tv", int(tid)))
        to_fetch = [(mt, tid) for mt, tid in normalized if (mt, tid) not in existing]
        skipped_existing = len(normalized) - len(to_fetch)

        if not to_fetch:
            with ops.connect() as conn:
                ops.log_run(
                    conn,
                    run_id=run_id,
                    task="ingest_titles",
                    status="success",
                    rows_in=len(normalized),
                    rows_out=0,
                    rows_rejected=0,
                    started_at=started_at,
                    message=f"skipped_existing={skipped_existing}",
                )
            return {
                "requested": len(normalized),
                "movies_ok": 0,
                "tv_ok": 0,
                "skipped_existing": skipped_existing,
                "rejected": 0,
                "http_errors": 0,
                "titles": [],
                "elapsed_sec": round(time.perf_counter() - t0, 1),
            }

    client = TmdbClient(min_interval=0.05)
    movie_payloads: list[tuple[str, dict]] = []
    tv_payloads: list[tuple[str, dict]] = []
    titles: list[str] = []
    http_errors = 0

    for mt, tid in to_fetch:
        try:
            if mt == "tv":
                detail = client.tv_detail(tid, language="vi-VN")
                tv_payloads.append(("manual_ui", detail))
                label = detail.get("name") or detail.get("name_en") or f"TV #{tid}"
                titles.append(str(label))
            else:
                detail = client.movie_detail(tid, language="vi-VN")
                movie_payloads.append(("manual_ui", detail))
                label = detail.get("title") or detail.get("title_en") or f"Movie #{tid}"
                titles.append(str(label))
        except Exception as exc:
            http_errors += 1
            print(f"Failed fetching {mt} {tid}: {exc}", flush=True)

    movies_ok = 0
    movies_bad = 0
    tv_ok = 0
    tv_bad = 0

    with ops.connect() as conn:
        if movie_payloads:
            movies_ok, movies_bad = load_movies(conn, run_id, movie_payloads)
        if tv_payloads:
            tv_ok, tv_bad = load_tv_batch(conn, run_id, tv_payloads)

        total_ok = movies_ok + tv_ok
        total_bad = movies_bad + tv_bad
        preview = ", ".join(titles[:5])
        if len(titles) > 5:
            preview += f" (+{len(titles) - 5})"
        msg = f"movies={movies_ok}, tv={tv_ok}, errors={http_errors}"
        if skipped_existing:
            msg += f", skipped_existing={skipped_existing}"
        if preview:
            msg += f" | {preview}"

        ops.log_run(
            conn,
            run_id=run_id,
            task="ingest_titles",
            status="success" if total_ok > 0 or http_errors == 0 else "failed",
            rows_in=len(normalized),
            rows_out=total_ok,
            rows_rejected=total_bad,
            started_at=started_at,
            message=msg[:500],
        )

    elapsed = round(time.perf_counter() - t0, 1)
    return {
        "requested": len(normalized),
        "movies_ok": movies_ok,
        "tv_ok": tv_ok,
        "skipped_existing": skipped_existing,
        "rejected": total_bad,
        "http_errors": http_errors,
        "titles": titles,
        "elapsed_sec": elapsed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest specific TMDB movies/TV into Bronze")
    parser.add_argument("--items-json", required=True, help='JSON list e.g. \'[{"tmdb_id": 27205, "media_type": "movie"}]\'')
    parser.add_argument("--run-id", default="manual_ingest")
    args = parser.parse_args()
    items = json.loads(args.items_json)
    print(f"ingest_titles complete: {ingest_titles(items, run_id=args.run_id)}")


if __name__ == "__main__":
    main()
