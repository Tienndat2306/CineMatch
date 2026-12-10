import csv
import gzip
import io
from datetime import datetime, timezone

import requests

from . import ops

IMDB_RATINGS_URL = "https://datasets.imdbws.com/title.ratings.tsv.gz"


def load_imdb_ratings(run_id: str = "manual", url: str = IMDB_RATINGS_URL) -> int:
    started_at = datetime.now(timezone.utc)
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()

    rows_loaded = 0
    with ops.connect() as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE bronze.imdb_ratings_raw")
            with gzip.GzipFile(fileobj=io.BytesIO(resp.content)) as gz:
                reader = csv.DictReader(io.TextIOWrapper(gz, encoding="utf-8"), delimiter="\t")
                with cur.copy(
                    "COPY bronze.imdb_ratings_raw (tconst, average_rating, num_votes) FROM STDIN"
                ) as copy:
                    for row in reader:
                        tconst = row.get("tconst")
                        avg = row.get("averageRating")
                        votes = row.get("numVotes")
                        if not tconst or avg == r"\N" or votes == r"\N":
                            continue
                        copy.write_row((tconst, avg, int(votes)))
                        rows_loaded += 1
        ops.log_run(
            conn,
            run_id=run_id,
            task="load_imdb_ratings",
            status="success",
            rows_in=rows_loaded,
            rows_out=rows_loaded,
            started_at=started_at,
        )
    return rows_loaded


if __name__ == "__main__":
    count = load_imdb_ratings()
    print(f"Loaded {count} IMDb ratings.")
