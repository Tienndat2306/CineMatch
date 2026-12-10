# CineMatch Operational Runbook (`docs/RUNBOOK.md`)

## 1. TMDB API returns HTTP 429 or 401 (Token expired / Rate limit)
- **Symptom**: `fetch_lists` or `fetch_and_load` fails in Airflow with `429 Too Many Requests` or `401 Unauthorized`.
- **Diagnosis**: Check Airflow task logs and `ops.pipeline_run` for error message; verify token with:
  ```bash
  docker exec cinematch-airflow-1 python -c "import os, requests; print(requests.get('https://api.themoviedb.org/3/configuration', headers={'Authorization': f'Bearer {os.environ[\"TMDB_API_TOKEN\"]}'}).status_code)"
  ```
- **Mitigation**: For 401, rotate `TMDB_API_TOKEN` in `.env` and run `docker compose up -d airflow`. For 429, increase retry backoff in `pipelines/tmdb_client.py` and clear the failed task in Airflow.
- **Prevention**: `TmdbClient` enforces rate limiting and exponential backoff retries.

## 2. DAG succeeds but 0 new movies for multiple days
- **Symptom**: `ops.pipeline_run` shows `rows_out = 0` or `dbt source freshness` warns/errors (`> 60h` stale).
- **Diagnosis**: Query `SELECT * FROM ops.pipeline_run ORDER BY started_at DESC LIMIT 10;` and `SELECT count(*) FROM bronze.rejected_records WHERE rejected_at > now() - interval '3 days';`.
- **Mitigation**: Inspect `bronze.rejected_records` for TMDB payload schema changes; update `pipelines/schemas.py` if a required field changed, then re-trigger `tmdb_daily`.
- **Prevention**: `source_freshness` task runs on every `tmdb_daily` execution.

## 3. Missing embeddings for some movies
- **Symptom**: `GET /health` shows `embeddings < movies`.
- **Diagnosis**: Compare `SELECT count(*) FROM gold.dim_movie` vs `SELECT count(*) FROM gold.movie_embedding`.
- **Mitigation**: Run `docker exec -w /opt/project cinematch-airflow-1 python -m pipelines.embed_movies`. Because hashing is idempotent, only missing/changed movies are encoded.
- **Prevention**: `embed_movies` runs automatically after `dbt_build` in `tmdb_daily`.

## 4. Row count mismatch between Bronze and Gold
- **Symptom**: `gold.dim_movie` count diverges unexpectedly from distinct `tmdb_id` in `bronze.tmdb_movie_raw`.
- **Diagnosis**: Run `docker exec -w /opt/project/dbt cinematch-airflow-1 dbt test --profiles-dir .` and inspect `stg_tmdb_movie` filtering/deduplication.
- **Mitigation**: Fix failing staging filter or bad bronze record and re-run `dbt build --profiles-dir .`.
- **Prevention**: 22 dbt data tests (`unique`, `not_null`, `relationships`, `accepted_values`, plausible release dates) run on every DAG execution.
