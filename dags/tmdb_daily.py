from datetime import datetime, timedelta, timezone

import pendulum
from airflow.decorators import dag, task
from airflow.operators.bash import BashOperator


@dag(
    schedule="0 2 * * *",
    start_date=pendulum.datetime(2026, 12, 1, tz="Asia/Ho_Chi_Minh"),
    catchup=False,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=5)},
    tags=["cinematch", "daily"],
)
def tmdb_daily():
    @task
    def fetch_lists(run_id: str | None = None) -> dict[str, str]:
        from pipelines import ops
        from pipelines.tmdb_client import TmdbClient

        started_at = datetime.now(timezone.utc)
        c = TmdbClient()
        lists = {
            "now_playing": c.list_movies("/movie/now_playing", pages=5, region="VN", language="vi-VN"),
            "upcoming": c.list_movies("/movie/upcoming", pages=5, region="VN", language="vi-VN"),
            "popular": c.list_movies("/movie/popular", pages=10, language="vi-VN"),
        }
        with ops.connect() as conn:
            total_rows = ops.save_membership(run_id or "manual", lists, region="VN", conn=conn)
            ops.log_run(
                conn,
                run_id=run_id or "manual",
                task="fetch_lists",
                status="success",
                rows_in=total_rows,
                rows_out=total_rows,
                started_at=started_at,
            )

        # Preserve priority: now_playing > upcoming > popular
        ids: dict[str, str] = {}
        for name in ("now_playing", "upcoming", "popular"):
            for m in lists[name]:
                if m.get("id") is not None:
                    ids.setdefault(str(m["id"]), name)
        return ids

    @task
    def fetch_and_load(ids: dict[str, str], run_id: str | None = None) -> dict[str, int]:
        from pipelines import ops
        from pipelines.load_bronze import load_movies
        from pipelines.tmdb_client import TmdbClient

        started_at = datetime.now(timezone.utc)
        c = TmdbClient()
        items = [(src, c.movie_detail(int(tmdb_id))) for tmdb_id, src in ids.items()]

        with ops.connect() as conn:
            ok, bad = load_movies(conn, run_id or "manual", items)
            ops.log_run(
                conn,
                run_id=run_id or "manual",
                task="fetch_and_load",
                status="success",
                rows_in=len(items),
                rows_out=ok,
                rows_rejected=bad,
                started_at=started_at,
            )
        return {"ok": ok, "rejected": bad}

    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command="cd /opt/project/dbt && dbt build --profiles-dir .",
    )

    embed = BashOperator(
        task_id="embed_movies",
        bash_command="cd /opt/project && python -m pipelines.embed_movies",
    )

    freshness = BashOperator(
        task_id="source_freshness",
        bash_command="cd /opt/project/dbt && dbt source freshness --profiles-dir .",
    )

    stats = fetch_and_load(fetch_lists())
    stats >> dbt_build >> embed >> freshness


tmdb_daily()
