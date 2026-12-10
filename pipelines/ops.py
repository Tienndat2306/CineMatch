import json
import os
from datetime import datetime, timezone
from typing import Optional

import psycopg


def connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ.get("PGHOST", "localhost"),
        port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "cine"),
        password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "cinematch"),
    )


def save_membership(
    run_id: str,
    lists: dict[str, list[dict]],
    region: Optional[str] = "VN",
    conn: Optional[psycopg.Connection] = None,
) -> int:
    rows = []
    for list_name, movies in lists.items():
        list_region = region if list_name in ("now_playing", "upcoming") else None
        for pos, movie in enumerate(movies, start=1):
            tmdb_id = movie.get("id")
            if tmdb_id is not None:
                rows.append((run_id, list_name, list_region, int(tmdb_id), pos))

    if not rows:
        return 0

    own_conn = conn is None
    conn = conn or connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM bronze.tmdb_list_membership WHERE run_id = %s",
                (run_id,),
            )
            cur.executemany(
                """
                INSERT INTO bronze.tmdb_list_membership
                    (run_id, list_name, region, tmdb_id, position)
                VALUES (%s, %s, %s, %s, %s)
                """,
                rows,
            )
        conn.commit()
        return len(rows)
    finally:
        if own_conn:
            conn.close()


def save_genres(genres_payload: dict, conn: Optional[psycopg.Connection] = None) -> int:
    own_conn = conn is None
    conn = conn or connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO bronze.tmdb_genre_raw (payload) VALUES (%s::jsonb)",
                (json.dumps(genres_payload, ensure_ascii=False),),
            )
        conn.commit()
        return len(genres_payload.get("genres", []))
    finally:
        if own_conn:
            conn.close()


def log_run(
    conn: psycopg.Connection,
    run_id: str,
    task: str,
    status: str = "success",
    rows_in: int = 0,
    rows_out: int = 0,
    rows_rejected: int = 0,
    started_at: Optional[datetime] = None,
    message: Optional[str] = None,
) -> None:
    now = datetime.now(timezone.utc)
    started = started_at or now
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ops.pipeline_run
                (run_id, task, started_at, finished_at, status, rows_in, rows_out, rows_rejected, message)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (run_id, task, started, now, status, rows_in, rows_out, rows_rejected, message),
        )
    conn.commit()
