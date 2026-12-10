import csv
import io
import os
import zipfile
from datetime import datetime, timezone

import requests

from pipelines import ops

MOVIELENS_URL = os.environ.get(
    "MOVIELENS_URL",
    "https://files.grouplens.org/datasets/movielens/ml-latest-small.zip",
)


def load_movielens(run_id: str = "manual", url: str = MOVIELENS_URL) -> dict[str, int]:
    started_at = datetime.now(timezone.utc)
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()

    ratings_rows: list[tuple[int, int, float, int]] = []
    links_rows: list[tuple[int, str | None, int | None]] = []

    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        names = zf.namelist()
        ratings_name = next(n for n in names if n.endswith("ratings.csv"))
        links_name = next(n for n in names if n.endswith("links.csv"))

        with zf.open(ratings_name) as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8"))
            for row in reader:
                ratings_rows.append(
                    (
                        int(row["userId"]),
                        int(row["movieId"]),
                        float(row["rating"]),
                        int(row["timestamp"]),
                    )
                )

        with zf.open(links_name) as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8"))
            for row in reader:
                imdb_raw = (row.get("imdbId") or "").strip()
                imdb_id = f"tt{imdb_raw.zfill(7)}" if imdb_raw else None
                tmdb_raw = (row.get("tmdbId") or "").strip()
                tmdb_id = int(tmdb_raw) if tmdb_raw.isdigit() else None
                links_rows.append((int(row["movieId"]), imdb_id, tmdb_id))

    with ops.connect() as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE bronze.movielens_ratings")
            with cur.copy(
                "COPY bronze.movielens_ratings (user_id, movie_id, rating, rated_at) FROM STDIN"
            ) as copy:
                for r in ratings_rows:
                    copy.write_row(r)

            cur.execute("TRUNCATE TABLE bronze.movielens_links")
            with cur.copy(
                "COPY bronze.movielens_links (movie_id, imdb_id, tmdb_id) FROM STDIN"
            ) as copy:
                for l in links_rows:
                    copy.write_row(l)
        conn.commit()

        ops.log_run(
            conn,
            run_id=run_id,
            task="load_movielens",
            status="success",
            rows_in=len(ratings_rows) + len(links_rows),
            rows_out=len(ratings_rows) + len(links_rows),
            started_at=started_at,
            message=f"ratings={len(ratings_rows)}, links={len(links_rows)}",
        )

    return {"ratings": len(ratings_rows), "links": len(links_rows)}


def main() -> None:
    res = load_movielens(run_id=os.environ.get("AIRFLOW_CTX_DAG_RUN_ID", "manual"))
    print(f"load_movielens complete: {res}")


if __name__ == "__main__":
    main()
