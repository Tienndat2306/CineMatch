import hashlib
import json
from pydantic import ValidationError

from .schemas import MovieRaw


def payload_hash(p: dict) -> str:
    canonical = json.dumps(p, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_movies(conn, run_id: str, items: list[tuple[str, dict]]) -> tuple[int, int]:
    ok = []
    bad = []
    for src, p in items:
        try:
            MovieRaw.model_validate(p)
            ok.append(
                (
                    p["id"],
                    run_id,
                    src,
                    payload_hash(p),
                    json.dumps(p, ensure_ascii=False),
                )
            )
        except ValidationError as e:
            bad.append(
                (
                    run_id,
                    "tmdb",
                    str(e)[:500],
                    json.dumps(p, ensure_ascii=False),
                )
            )

    with conn.cursor() as cur:
        if ok:
            cur.executemany(
                """
                INSERT INTO bronze.tmdb_movie_raw
                    (tmdb_id, run_id, source_list, payload_hash, payload)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (tmdb_id, payload_hash) DO NOTHING
                """,
                ok,
            )
        if bad:
            cur.executemany(
                """
                INSERT INTO bronze.rejected_records
                    (run_id, source, reason, payload)
                VALUES (%s, %s, %s, %s::jsonb)
                """,
                bad,
            )
    conn.commit()
    return len(ok), len(bad)
