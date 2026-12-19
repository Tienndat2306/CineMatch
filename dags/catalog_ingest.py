from datetime import datetime, timedelta, timezone

import pendulum
from airflow.decorators import dag, task
from airflow.operators.bash import BashOperator


@dag(
    dag_id="catalog_ingest",
    schedule=None,
    start_date=pendulum.datetime(2026, 12, 1, tz="Asia/Ho_Chi_Minh"),
    catchup=False,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=2)},
    tags=["cinematch", "manual", "ingest"],
)
def catalog_ingest():
    @task
    def ingest_bronze(dag_run=None) -> dict:
        from pipelines import ops
        from pipelines.backfill_movies import backfill_movies
        from pipelines.backfill_tv import backfill_tv
        from pipelines.ingest_titles import ingest_titles
        from pipelines.refresh_original_posters import refresh_original_posters

        conf = (dag_run.conf if dag_run else None) or {}
        run_id = (dag_run.run_id if dag_run else None) or "manual_ingest"
        mode = str(conf.get("mode") or "backfill_movies").strip().lower()

        if mode == "add_titles":
            items = conf.get("items") or []
            if not isinstance(items, list) or not items:
                raise ValueError("conf.items must be a non-empty list for mode='add_titles'")
            return ingest_titles(items=items, run_id=run_id)

        if mode == "backfill_movies":
            limit = max(1, min(int(conf.get("limit", 100)), 1000))
            pages = max(1, min(int(conf.get("top_rated_pages", 15)), 50))
            return backfill_movies(limit=limit, top_rated_pages=pages, run_id=run_id)

        if mode == "backfill_tv":
            limit = max(1, min(int(conf.get("limit", 50)), 500))
            pages = max(1, min(int(conf.get("pages", 8)), 30))
            return backfill_tv(limit=limit, pages_per_list=pages, run_id=run_id)

        if mode == "refresh_posters":
            started_at = datetime.now(timezone.utc)
            stats = refresh_original_posters()
            with ops.connect() as conn:
                ops.log_run(
                    conn,
                    run_id=run_id,
                    task="refresh_original_posters",
                    status="success",
                    rows_in=stats.get("total_checked", 0),
                    rows_out=stats.get("movies_updated", 0) + stats.get("tv_updated", 0),
                    started_at=started_at,
                    message=f"movies={stats.get('movies_updated', 0)}, tv={stats.get('tv_updated', 0)}",
                )
            return stats

        raise ValueError(f"Unsupported catalog_ingest mode: {mode}")

    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command="cd /opt/project/dbt && dbt build --profiles-dir .",
    )

    embed = BashOperator(
        task_id="embed_movies",
        bash_command="cd /opt/project && python -m pipelines.embed_movies",
    )

    ingest_bronze() >> dbt_build >> embed


catalog_ingest()
