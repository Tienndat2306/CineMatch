# CineMatch Architecture (`docs/ARCHITECTURE.md`)

## System Overview

CineMatch is a self-updating movie recommendation platform built on a single PostgreSQL 16 + `pgvector` warehouse, orchestrated by Apache Airflow, transformed with dbt, and served via FastAPI.

```mermaid
flowchart LR
    subgraph Sources
        TMDB[TMDB REST API]
        IMDB[IMDb Ratings TSV]
        ML[MovieLens ml-latest-small]
    end

    subgraph Orchestration_and_Warehouse
        AF[Apache Airflow 2.10] --> BR[(PostgreSQL: bronze.*)]
        BR --> DBT[dbt-postgres: silver + gold + snapshots]
        DBT --> GD[(PostgreSQL: gold.*)]
        GD --> EMB[embed_movies.py: MiniLM 384d]
        EMB --> VEC[(pgvector HNSW: gold.movie_embedding)]
        BR --> CF[recsys/itemcf.py]
        CF --> NB[(gold.item_neighbors)]
        AF --> OPS[(ops.pipeline_run)]
    end

    TMDB --> AF
    IMDB --> AF
    ML --> AF

    GD --> API[FastAPI + recsys]
    VEC --> API
    NB --> API
    API --> UI[Netflix-style Web UI]
    UI -->|like / dislike / open_trailer| APP[(app.recommendation_log & feedback_event)]
```

## Key Design Decisions

1. **Single PostgreSQL 16 + `pgvector` warehouse**: Separate logical layers (`bronze`, `silver`, `gold`, `snapshots`, `app`, `ops`) avoid unnecessary distributed-compute overhead (Spark/lakehouse) for a ~10K-title catalog while keeping full medallion discipline.
2. **Immutable Bronze with content hashing**: `bronze.tmdb_movie_raw` stores raw JSONB keyed by `(tmdb_id, payload_hash)` so repeated runs are idempotent and schema drift can be reprocessed without re-fetching. Invalid payloads are quarantined into `bronze.rejected_records`.
3. **dbt Silver/Gold + SCD Type 2**: `snapshots.snap_movie_status` tracks theatrical release-status transitions (`upcoming` -> `now_playing` -> `catalog`), separate from daily popularity snapshots in `gold.fact_movie_daily_snapshot`.
4. **Incremental embeddings**: `pipelines/embed_movies.py` hashes concatenated text from `gold.dim_movie_text` and only re-encodes new or modified movies.
5. **Hybrid retrieval + MMR + A/B logging**: `api/main.py` retrieves candidates via `pgvector` cosine distance, blends content and Item-CF scores (`hybrid_v1`), applies Maximal Marginal Relevance (MMR) for diversity, and logs every impression and feedback event anonymously by `session_id` and `request_id`.
