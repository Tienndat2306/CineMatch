# CineMatch — Self-Updating Movie & TV Series Recommendation Platform

[![CI](https://github.com/Tienndat2306/CineMatch/actions/workflows/ci.yml/badge.svg)](https://github.com/Tienndat2306/CineMatch/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![PostgreSQL 16 + pgvector](https://img.shields.io/badge/PostgreSQL_16-pgvector-4169E1?logo=postgresql&logoColor=white)
![Apache Airflow 2.10](https://img.shields.io/badge/Airflow-2.10-017CEE?logo=apacheairflow&logoColor=white)
![dbt](https://img.shields.io/badge/dbt-postgres-FF694B?logo=dbt&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

**CineMatch** is an end-to-end **Data Engineering & Machine Learning** platform that ingests live movie and TV series metadata from TMDB, IMDb, and MovieLens, models a Bronze/Silver/Gold warehouse in **PostgreSQL + `pgvector`**, computes multilingual text embeddings and item-based collaborative filtering neighbors, and serves real-time personalized recommendations through a **FastAPI** backend and a bilingual (**EN / VI**) Netflix-inspired web application.

> **Disclaimer:** CineMatch is a personal, non-commercial recommendation and discovery platform (not a video streaming service). All metadata and imagery are attributed to their respective public sources.

---

## Screenshots

### Home — Featured Showcase, Popular TV Series, Now Playing & Top Rated Classics
![CineMatch Home](docs/screenshots/home.png)

### Explore — Full-Catalog Search & Multi-Faceted Filtering (Title, Genres, Actors/Directors, Media Type, Sort)
![CineMatch Explore](docs/screenshots/explore.png)

### Movie & TV Detail — Ratings, Regional Release Timezones, Clickable Genres/Cast, Official Watch Links & Similar Titles
![CineMatch Detail](docs/screenshots/detail.png)

### For You — Automatic Personalized Recommendations (Genres + Favorite Actors/Directors + Library + Live Feedback)
![CineMatch For You](docs/screenshots/for_you.png)

---

## Key Features

### Data Engineering Platform
- **Medallion Warehouse in PostgreSQL 16 + `pgvector`**: Dedicated `bronze`, `silver`, `gold`, `snapshots`, `app`, and `ops` schemas.
- **Automated Orchestration (Apache Airflow 2.10)**:
  - `tmdb_daily`: Daily ingestion of `now_playing`, `upcoming`, and `popular` movies with payload hashing, Pydantic validation, quarantine (`bronze.rejected_records`), `dbt build`, incremental embedding, and `dbt source freshness`.
  - `weekly_refs`: Weekly refresh of TMDB genres, IMDb ratings (`1.74M` rows), and airing/popular TV series.
  - `catalog_ingest`: On-demand DAG triggered from the web UI to ingest specific TMDB movies/TV series (`pipelines/ingest_titles.py`), run batch catalog expansion, or refresh original posters — automatically running `dbt build` and incremental `embed_movies`.
  - Persistent Airflow metadata & logs (`airflow_home` Docker volume) with Basic Auth REST API integration.
- **Resumable Backfill & Poster Refresh Pipelines**: Checkpointed batch jobs (`pipelines/backfill_movies.py`, `pipelines/backfill_tv.py`, `pipelines/refresh_original_posters.py`) supporting safe restarts, **original-language official posters** (via TMDB `images`), **per-country theatrical release dates** (`release_dates`), and throughput telemetry in `ops.pipeline_run`.
- **Analytics Engineering (dbt)**: 12 models, 1 SCD Type 2 snapshot (`snapshots.snap_movie_status`), 22 automated data tests (`unique`, `not_null`, `relationships`, `accepted_values`, plausible release dates), and source freshness checks.

### Recommender System & Offline Evaluation
- **Multilingual Semantic Embeddings**: `paraphrase-multilingual-MiniLM-L12-v2` (384-dim) indexed with `pgvector` HNSW, computed incrementally via SHA-256 `text_hash`.
- **Hybrid Retrieval + MMR Diversity**: Combines `pgvector` content similarity, MovieLens Item-Item Collaborative Filtering (`gold.item_neighbors`), favorite genre overlap, favorite actor/director boosting, and Maximal Marginal Relevance (MMR) re-ranking.
- **Real-Time Like / Dislike Feedback Loop**: Disliking a recommended title immediately removes it from **For You** (strictly isolated from Home, Explore, Search, Library, and Similar Titles) and shifts the user's `profile_vector` away from disliked embeddings (`neg_weight = 0.25`); liking boosts similar items (`+0.08`) and works in both warm and cold-start sessions.
- **Session-Based A/B Routing & Telemetry**: Deterministic split (`hybrid_v1` vs `content_v1`) with anonymous impression and feedback logging (`like`, `dislike`, `open_trailer`) linked by `request_id`.
- **Reproducible Offline Benchmark**: Temporal 80/20 split on MovieLens (`seed=42`) with bootstrap 95% confidence intervals and a 20% held-out cold-item experiment.

### Web Application
- **Custom Vector Brand Identity**: Custom SVG logo (`api/static/logo.svg`) in the header and icon mark (`api/static/logo-mark.svg`) across the browser favicon, left navigation rail, and poster emblems.
- **Bilingual (EN / VI)**: Instant switch translating both UI labels and movie/TV metadata (`?lang=en|vi`), paired with **original-language official posters** (no localized text overlays).
- **Multi-Region & Multi-Timezone Release Schedule**: Upcoming titles retain their original earliest release date on outer poster badges, while the Detail page displays official per-country theatrical release dates and IANA timezones (with automatic DST, UTC offsets, day-shift badges, and browser timezone detection via `Intl.DateTimeFormat`).
- **Full-Catalog Explore & Search**: Dedicated **Explore** tab to filter all **2,449** titles (**1,793** movies + **656** TV series) by title, media type, genres, actors/directors, and sort order (IMDb rating, newest, most popular), plus clickable genre tags directly from any Movie/TV detail page.
- **Built-in Data Center UI (`#data-ops`)**: Manage Airflow schedules, trigger immediate theatrical/reference syncs, search TMDB to add individual movies/TV series (with live pending lock & 3-layer duplicate protection), run batch catalog expansion, and inspect update history & detailed Airflow task logs directly in the browser — with optional `ADMIN_PIN` protection for Internet deployments.
- **Zero-Account Personalization**: Persistent **Favorites / Watchlist / Watched** library, **Favorite Genres**, **Favorite Actors & Directors**, instant **Dislike** dismissal on recommendations, and a cross-device **Sync Code** — zero PII collected.

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        TMDB[TMDB API: Movies & TV]
        IMDB[IMDb Ratings TSV]
        ML[MovieLens ml-latest-small]
    end

    subgraph Data_Platform
        AF[Apache Airflow 2.10] --> BR[(PostgreSQL: bronze.*)]
        BR --> DBT[dbt: silver + gold + SCD2]
        DBT --> GD[(PostgreSQL: gold.*)]
        GD --> EMB[embed_movies.py: MiniLM 384d]
        EMB --> VEC[(pgvector HNSW)]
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
    API --> UI[Bilingual Netflix-style Web App]
    UI -->|library, preferences, feedback| APP[(PostgreSQL: app.*)]
```

Full architectural rationale and operational runbooks are documented in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/RUNBOOK.md](docs/RUNBOOK.md).

---

## Benchmarks & Verified Metrics

### Warehouse & Serving Performance
| Metric | Measured Value |
|---|---|
| Embedded Catalog Size | **2,449** titles (**1,793** movies · **656** TV series — 100% embedded) |
| Live Theatrical Lists | **25** Now Playing · **9** Upcoming (with per-country release schedules) |
| IMDb Ratings / MovieLens Ratings | **1,741,628** / **100,836** rows |
| Item-CF Neighbor Graph | **3,371** items · **168,550** cosine edges |
| dbt Build & Data Quality | **35/35** passing (`22` data tests + SCD Type 2 + freshness) |
| Recommendation API Latency (`20` reqs, Docker) | **`p50 = 52.7 ms`** · **`p95 = 71.4 ms`** |

### Offline Evaluation (MovieLens Temporal 80/20 Split, `k = 10`, 196 Test Users, `seed = 42`)
Hybrid weight `alpha = 0.25` was tuned on a separate 50-user validation split (never on test). Full methodology and limitations are in [docs/EVALUATION.md](docs/EVALUATION.md).

| Method | Recall@10<br/><sub>(95% CI)</sub> | NDCG@10<br/><sub>(95% CI)</sub> | ILD@10 | Catalog<br/>Coverage | Cold-Item<br/>Recall@10 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **B0** Popularity | `0.0535`<br/><sub>(0.0396–0.0693)</sub> | `0.0766`<br/><sub>(0.0591–0.0969)</sub> | `0.858` | `0.67%` | — |
| **B1** Genre + Popularity | `0.0192`<br/><sub>(0.0109–0.0288)</sub> | `0.0222`<br/><sub>(0.0139–0.0313)</sub> | `0.591` | `4.70%` | — |
| **M1** Content-Based | `0.0233`<br/><sub>(0.0135–0.0356)</sub> | `0.0278`<br/><sub>(0.0180–0.0380)</sub> | `0.422` | **`12.91%`** | **`0.0192`** |
| **M2** Item-Item CF | **`0.0627`**<br/><sub>(0.0463–0.0806)</sub> | `0.0699`<br/><sub>(0.0528–0.0878)</sub> | **`0.867`** | `8.75%` | `0.0000` |
| **M3** Hybrid (α = 0.25) | `0.0625`<br/><sub>(0.0462–0.0797)</sub> | `0.0741`<br/><sub>(0.0566–0.0929)</sub> | `0.841` | `8.82%` | `0.0000`\* |

*\*When warm items with CF support compete against cold items, `M3` ranks warm items higher; for newly released theatrical titles (`only_showing=true`), all candidates are cold and content embeddings drive ranking.*

---

## Repository Structure

```text
cinematch/
├── .github/workflows/ci.yml      # pytest, dbt parse, Docker API build
├── docker-compose.yml            # PostgreSQL (pgvector), Airflow, FastAPI
├── sql/00_init.sql               # Bronze, Gold ML, App & Ops schemas
├── pipelines/                    # TMDB/IMDb/MovieLens ingestion, backfill, embeddings
├── dags/                         # Airflow DAGs (tmdb_daily, weekly_refs, catalog_ingest)
├── dbt/                          # Staging views, Gold marts, SCD2 snapshot, 22 tests
├── recsys/                       # Content, Item-CF, Hybrid, MMR & offline eval suite
├── api/                          # FastAPI service + Netflix-style bilingual web UI & SVG logos
├── docs/                         # Architecture, Evaluation, Licenses, Runbook, Deploy, Screenshots
└── tests/                        # Unit tests for Bronze, RecSys, Metrics & API helpers
```

---

## Quickstart

### Prerequisites
- Docker & Docker Compose
- A free [TMDB API Read Access Token](https://www.themoviedb.org/settings/api)

### 1. Configure Environment
```bash
cp .env.example .env
# Edit .env and set POSTGRES_PASSWORD and TMDB_API_TOKEN
# Optional: set ADMIN_PIN when exposing CineMatch publicly to protect Data Center actions
```

### 2. Launch the Stack
```bash
docker compose up -d --build
```
Services will be available at:
- **Web App**: `http://localhost:8000`
- **Data Center (UI Sync, Add Movies & Logs)**: `http://localhost:8000/#data-ops`
- **FastAPI Docs (Swagger)**: `http://localhost:8000/docs`
- **Airflow UI**: `http://localhost:8080`

### 3. Populate & Sync the Warehouse
Once Airflow finishes booting (~30–60s), you can manage everything directly in the **Data Center** tab (`http://localhost:8000/#data-ops`) — toggle schedules, click **Sync Now**, search & add specific movies/TV series from TMDB, or run batch catalog expansion.

Alternatively, you can trigger jobs via CLI:
```bash
# Unpause & trigger scheduled Airflow DAGs
docker exec cinematch-airflow-1 airflow dags unpause weekly_refs
docker exec cinematch-airflow-1 airflow dags trigger weekly_refs
docker exec cinematch-airflow-1 airflow dags unpause tmdb_daily
docker exec cinematch-airflow-1 airflow dags trigger tmdb_daily

# Optional: load MovieLens Item-CF and expand catalog with classic movies & TV series
docker exec -w /opt/project cinematch-airflow-1 python -m pipelines.load_movielens
docker exec -w /opt/project cinematch-airflow-1 python -m recsys.itemcf
docker exec -w /opt/project cinematch-airflow-1 python -m pipelines.backfill_movies --limit 600
docker exec -w /opt/project cinematch-airflow-1 python -m pipelines.backfill_tv --limit 250
docker exec -w /opt/project/dbt cinematch-airflow-1 dbt build --profiles-dir .
docker exec -w /opt/project cinematch-airflow-1 python -m pipelines.embed_movies
```

---

## Testing & Evaluation

```bash
# Run unit tests
pytest -v tests/

# Reproduce offline evaluation benchmark
docker exec -w /opt/project cinematch-airflow-1 python -m recsys.eval.run_eval --seed 42 --out /opt/project/docs/eval_results.json
```

---

## Deployment & Documentation

- [docs/DEPLOY.md](docs/DEPLOY.md) — Publish CineMatch to the Internet via Cloudflare Tunnel or Render/Railway/VPS + HTTPS
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Warehouse layers and design decisions
- [docs/EVALUATION.md](docs/EVALUATION.md) — Offline evaluation protocol, results, and limitations
- [docs/RUNBOOK.md](docs/RUNBOOK.md) — Incident diagnosis and recovery procedures
- [docs/DATA_SOURCES_AND_LICENSES.md](docs/DATA_SOURCES_AND_LICENSES.md) — Attribution and terms of use

---

## Attribution & License

This product uses the TMDB API but is not endorsed or certified by TMDB. IMDb non-commercial datasets and GroupLens MovieLens datasets are used strictly for personal educational/research purposes and are not redistributed in this repository.
