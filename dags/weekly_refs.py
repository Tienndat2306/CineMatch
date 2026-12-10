from datetime import datetime, timedelta, timezone

import pendulum
from airflow.decorators import dag, task
from airflow.operators.bash import BashOperator


@dag(
    schedule="0 3 * * 0",
    start_date=pendulum.datetime(2026, 12, 1, tz="Asia/Ho_Chi_Minh"),
    catchup=False,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=10)},
    tags=["cinematch", "weekly"],
)
def weekly_refs():
    @task
    def fetch_genres(run_id: str | None = None) -> int:
        from pipelines import ops
        from pipelines.tmdb_client import TmdbClient

        started_at = datetime.now(timezone.utc)
        c = TmdbClient()
        payload = c.genres(language="vi-VN")
        with ops.connect() as conn:
            n = ops.save_genres(payload, conn=conn)
            ops.log_run(
                conn,
                run_id=run_id or "manual",
                task="fetch_genres",
                status="success",
                rows_in=n,
                rows_out=n,
                started_at=started_at,
            )
        return n

    @task
    def refresh_imdb_ratings(run_id: str | None = None) -> int:
        from pipelines.load_imdb_ratings import load_imdb_ratings

        return load_imdb_ratings(run_id=run_id or "manual")

    @task
    def refresh_tv_series(run_id: str | None = None) -> dict:
        from pipelines.backfill_tv import backfill_tv

        return backfill_tv(limit=60, pages_per_list=3, run_id=run_id or "weekly_tv")

    dbt_refs = BashOperator(
        task_id="dbt_build_refs",
        bash_command="cd /opt/project/dbt && dbt build --profiles-dir .",
    )

    embed_new = BashOperator(
        task_id="embed_new_titles",
        bash_command="cd /opt/project && python -m pipelines.embed_movies",
    )

    [fetch_genres(), refresh_imdb_ratings(), refresh_tv_series()] >> dbt_refs >> embed_new


weekly_refs()
