import hashlib
import os
from datetime import datetime, timezone
from typing import Any

import psycopg
from psycopg.rows import dict_row

from pipelines import ops

MODEL_NAME = os.environ.get(
    "EMBED_MODEL_NAME",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)
BATCH_SIZE = int(os.environ.get("EMBED_BATCH_SIZE", "64"))


def movie_text(row: dict[str, Any]) -> str:
    genres = ", ".join(row.get("genres") or [])
    keywords = ", ".join((row.get("keywords") or [])[:10])
    parts = [
        row.get("title"),
        row.get("original_title"),
        genres,
        row.get("tagline"),
        row.get("overview"),
        keywords,
    ]
    return " | ".join(str(p).strip() for p in parts if p and str(p).strip())


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def format_pgvector(vec) -> str:
    return "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"


def embed_movies(
    run_id: str = "manual",
    model_name: str = MODEL_NAME,
    batch_size: int = BATCH_SIZE,
) -> dict[str, int]:
    from sentence_transformers import SentenceTransformer

    started_at = datetime.now(timezone.utc)
    with ops.connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT m.tmdb_id, m.title, m.original_title, m.overview,
                       m.genres, m.tagline, m.keywords,
                       e.text_hash, e.model_name
                FROM gold.dim_movie_text m
                LEFT JOIN gold.movie_embedding e USING (tmdb_id)
                ORDER BY m.tmdb_id
                """
            )
            rows = cur.fetchall()

        todo: list[tuple[int, str, str]] = []
        for r in rows:
            t = movie_text(r)
            h = text_hash(t)
            if r["text_hash"] != h or r["model_name"] != model_name:
                todo.append((int(r["tmdb_id"]), t, h))

        updated = 0
        if todo:
            model = SentenceTransformer(model_name)
            with conn.cursor() as cur:
                for i in range(0, len(todo), batch_size):
                    batch = todo[i : i + batch_size]
                    vecs = model.encode(
                        [b[1] for b in batch],
                        normalize_embeddings=True,
                        show_progress_bar=False,
                    )
                    for (tid, _, h), v in zip(batch, vecs):
                        cur.execute(
                            """
                            INSERT INTO gold.movie_embedding
                                (tmdb_id, text_hash, model_name, embedding, updated_at)
                            VALUES (%s, %s, %s, %s::vector, now())
                            ON CONFLICT (tmdb_id) DO UPDATE
                            SET text_hash  = EXCLUDED.text_hash,
                                model_name = EXCLUDED.model_name,
                                embedding  = EXCLUDED.embedding,
                                updated_at = now()
                            """,
                            (tid, h, model_name, format_pgvector(v)),
                        )
                        updated += 1
            conn.commit()

        ops.log_run(
            conn,
            run_id=run_id,
            task="embed_movies",
            status="success",
            rows_in=len(rows),
            rows_out=updated,
            started_at=started_at,
            message=f"model={model_name}, skipped={len(rows) - updated}",
        )

    return {"total": len(rows), "updated": updated, "skipped": len(rows) - updated}


def main() -> None:
    run_id = os.environ.get("AIRFLOW_CTX_DAG_RUN_ID", "manual")
    res = embed_movies(run_id=run_id)
    print(f"embed_movies complete: {res}")


if __name__ == "__main__":
    main()
