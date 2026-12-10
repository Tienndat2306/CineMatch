-- CineMatch database initialization
-- Schemas: bronze (raw), silver (staging), gold (marts & ML features),
--          snapshots (SCD Type 2), app (anonymous user logs), ops (pipeline monitoring)

CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS snapshots;
CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS ops;

-- ============================================================================
-- BRONZE: raw immutable payloads
-- ============================================================================

CREATE TABLE IF NOT EXISTS bronze.tmdb_movie_raw (
    tmdb_id        BIGINT      NOT NULL,
    fetched_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    run_id         TEXT        NOT NULL,
    source_list    TEXT,                    -- now_playing, upcoming, popular, backfill
    payload_hash   TEXT        NOT NULL,
    payload        JSONB       NOT NULL,
    PRIMARY KEY (tmdb_id, payload_hash)
);
CREATE INDEX IF NOT EXISTS idx_tmdb_movie_raw_fetched_at
    ON bronze.tmdb_movie_raw (fetched_at DESC);

CREATE TABLE IF NOT EXISTS bronze.tmdb_list_membership (
    run_id     TEXT        NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    list_name  TEXT        NOT NULL,        -- now_playing, upcoming, popular
    region     TEXT,
    tmdb_id    BIGINT      NOT NULL,
    position   INT
);
CREATE INDEX IF NOT EXISTS idx_tmdb_list_membership_run_id
    ON bronze.tmdb_list_membership (run_id);
CREATE INDEX IF NOT EXISTS idx_tmdb_list_membership_fetched_at
    ON bronze.tmdb_list_membership (fetched_at DESC);

CREATE TABLE IF NOT EXISTS bronze.tmdb_genre_raw (
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload    JSONB       NOT NULL
);

CREATE TABLE IF NOT EXISTS bronze.tmdb_tv_raw (
    tmdb_id        BIGINT      NOT NULL,
    fetched_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    run_id         TEXT        NOT NULL,
    source_list    TEXT,                    -- popular, top_rated, on_the_air, backfill
    payload_hash   TEXT        NOT NULL,
    payload        JSONB       NOT NULL,
    PRIMARY KEY (tmdb_id, payload_hash)
);
CREATE INDEX IF NOT EXISTS idx_tmdb_tv_raw_fetched_at
    ON bronze.tmdb_tv_raw (fetched_at DESC);

CREATE TABLE IF NOT EXISTS bronze.imdb_ratings_raw (
    loaded_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    tconst         TEXT        NOT NULL,
    average_rating NUMERIC,
    num_votes      INT
);
CREATE INDEX IF NOT EXISTS idx_imdb_ratings_raw_tconst
    ON bronze.imdb_ratings_raw (tconst);

CREATE TABLE IF NOT EXISTS bronze.movielens_ratings (
    user_id  INT,
    movie_id INT,
    rating   NUMERIC,
    rated_at BIGINT
);

CREATE TABLE IF NOT EXISTS bronze.movielens_links (
    movie_id INT,
    imdb_id  TEXT,
    tmdb_id  BIGINT
);

-- Quarantine table for malformed raw records
CREATE TABLE IF NOT EXISTS bronze.rejected_records (
    rejected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    run_id      TEXT,
    source      TEXT,
    reason      TEXT,
    payload     JSONB
);

-- ============================================================================
-- GOLD: Python-managed ML tables (not touched by dbt)
-- ============================================================================

-- Multilingual sentence embeddings (384 dims for paraphrase-multilingual-MiniLM-L12-v2)
CREATE TABLE IF NOT EXISTS gold.movie_embedding (
    tmdb_id    BIGINT      PRIMARY KEY,
    text_hash  TEXT        NOT NULL,
    model_name TEXT        NOT NULL,
    embedding  vector(384) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS movie_embedding_hnsw
    ON gold.movie_embedding USING hnsw (embedding vector_cosine_ops);

-- Item-item collaborative filtering neighbors from MovieLens
CREATE TABLE IF NOT EXISTS gold.item_neighbors (
    tmdb_id          BIGINT NOT NULL,
    neighbor_tmdb_id BIGINT NOT NULL,
    score            REAL   NOT NULL,
    PRIMARY KEY (tmdb_id, neighbor_tmdb_id)
);

-- ============================================================================
-- APP: anonymous session recommendation logs & feedback (no PII)
-- ============================================================================

CREATE TABLE IF NOT EXISTS app.recommendation_log (
    request_id   UUID        PRIMARY KEY,
    session_id   UUID        NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    algo_version TEXT        NOT NULL,
    only_showing BOOLEAN,
    genres       INT[],
    favorite_ids BIGINT[]
);

CREATE TABLE IF NOT EXISTS app.feedback_event (
    event_id   BIGSERIAL   PRIMARY KEY,
    request_id UUID        REFERENCES app.recommendation_log(request_id),
    session_id UUID        NOT NULL,
    tmdb_id    BIGINT      NOT NULL,
    event_type TEXT        NOT NULL CHECK (event_type IN ('like', 'dislike', 'open_trailer')),
    position   INT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.user_library (
    session_id UUID        NOT NULL,
    tmdb_id    BIGINT      NOT NULL,
    status     TEXT        NOT NULL CHECK (status IN ('watched', 'watchlist', 'favorite')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, tmdb_id, status)
);
CREATE INDEX IF NOT EXISTS idx_user_library_session
    ON app.user_library (session_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS app.user_preferences (
    session_id      UUID        PRIMARY KEY,
    favorite_genres INT[]       NOT NULL DEFAULT '{}',
    favorite_people BIGINT[]    NOT NULL DEFAULT '{}',
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ============================================================================
-- OPS: pipeline execution telemetry
-- ============================================================================

CREATE TABLE IF NOT EXISTS ops.pipeline_run (
    run_id        TEXT,
    task          TEXT,
    started_at    TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ,
    status        TEXT,
    rows_in       INT,
    rows_out      INT,
    rows_rejected INT,
    message       TEXT
);
