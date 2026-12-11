from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    import psycopg

CAND_SQL = """
SELECT m.tmdb_id,
       m.source_tmdb_id,
       m.media_type,
       m.title,
       m.title_en,
       m.original_title,
       m.overview,
       m.overview_en,
       m.release_date,
       m.number_of_seasons,
       m.number_of_episodes,
       m.vote_average,
       m.vote_count,
       m.imdb_rating,
       m.imdb_votes,
       m.popularity,
       m.poster_path,
       m.trailer_key,
       m.showing_status,
       m.genre_ids,
       e.embedding::text AS embedding_text,
       1 - (e.embedding <=> %(q)s::vector) AS sim
FROM gold.movie_embedding e
JOIN gold.dim_movie_with_genres m USING (tmdb_id)
WHERE (%(only_showing)s = false OR m.showing_status IN ('now_playing', 'upcoming'))
  AND (%(media_type)s = 'all' OR m.media_type = %(media_type)s)
  AND m.tmdb_id <> ALL(%(exclude)s)
ORDER BY e.embedding <=> %(q)s::vector
LIMIT %(cand_limit)s
"""

FAV_SQL = """
SELECT m.tmdb_id,
       m.title,
       m.title_en,
       m.genre_ids,
       e.embedding::text AS embedding_text
FROM gold.movie_embedding e
JOIN gold.dim_movie_with_genres m USING (tmdb_id)
WHERE m.tmdb_id = ANY(%(fav_ids)s)
"""


def parse_pgvector(val: str | list[float] | np.ndarray) -> np.ndarray:
    if isinstance(val, np.ndarray):
        return val.astype(np.float32)
    if isinstance(val, (list, tuple)):
        return np.asarray(val, dtype=np.float32)
    s = str(val).strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    return np.fromstring(s, sep=",", dtype=np.float32)


def format_pgvector(vec: np.ndarray) -> str:
    return "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"


def profile_vector(
    fav_embeddings: np.ndarray,
    disliked_embeddings: np.ndarray | None = None,
    neg_weight: float = 0.25,
) -> np.ndarray:
    arr = np.asarray(fav_embeddings, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[None, :]
    v = arr.mean(axis=0)
    if disliked_embeddings is not None and len(disliked_embeddings) > 0:
        neg = np.asarray(disliked_embeddings, dtype=np.float32)
        if neg.ndim == 1:
            neg = neg[None, :]
        v = v - float(neg_weight) * neg.mean(axis=0)
    norm = float(np.linalg.norm(v))
    return v / norm if norm > 0 else v


def jaccard(a: set[int], b: set[int]) -> float:
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def rerank(
    cands: list[dict[str, Any]],
    user_genres: set[int],
    w: tuple[float, float, float, float] = (0.65, 0.20, 0.10, 0.05),
) -> list[dict[str, Any]]:
    if not cands:
        return []
    pop = np.array([np.log1p(max(0, c.get("vote_count") or 0)) for c in cands], dtype=np.float64)
    pop_max = float(pop.max())
    if pop_max > 0:
        pop = pop / pop_max

    qual = np.array(
        [
            float(c.get("imdb_rating") or c.get("vote_average") or 0.0) / 10.0
            for c in cands
        ],
        dtype=np.float64,
    )

    scored: list[dict[str, Any]] = []
    for c, p, q in zip(cands, pop, qual):
        item = dict(c)
        g_overlap = jaccard(set(c.get("genre_ids") or []), user_genres)
        sim = float(c.get("sim") or 0.0)
        item["score"] = float(w[0] * sim + w[1] * g_overlap + w[2] * p + w[3] * q)
        scored.append(item)

    return sorted(scored, key=lambda x: x["score"], reverse=True)


def mmr(
    cands: list[dict[str, Any]],
    emb: dict[int, np.ndarray],
    k: int = 10,
    lam: float = 0.7,
) -> list[dict[str, Any]]:
    chosen: list[dict[str, Any]] = []
    pool = list(cands)
    while pool and len(chosen) < k:
        best_idx = 0
        best_val = -1e9
        for i, c in enumerate(pool):
            cid = c["tmdb_id"]
            if chosen and cid in emb:
                red = max(
                    (
                        float(emb[cid] @ emb[s["tmdb_id"]])
                        for s in chosen
                        if s["tmdb_id"] in emb
                    ),
                    default=0.0,
                )
            else:
                red = 0.0
            val = lam * float(c["score"]) - (1.0 - lam) * red
            if val > best_val:
                best_val = val
                best_idx = i
        chosen.append(pool.pop(best_idx))
    return chosen


def explain_movie(
    cand_vec: np.ndarray,
    fav_items: list[tuple[int, str, np.ndarray]],
    lang: str = "vi",
) -> str:
    if not fav_items:
        return "Matches your selected genres" if lang == "en" else "Phù hợp với thể loại bạn chọn"
    best_title = fav_items[0][1]
    best_sim = -1e9
    for _, title, fvec in fav_items:
        sim = float(cand_vec @ fvec)
        if sim > best_sim:
            best_sim = sim
            best_title = title
    return f"Because you liked {best_title}" if lang == "en" else f"Vì bạn thích {best_title}"


def recommend_content(
    conn: psycopg.Connection,
    favorite_ids: list[int],
    genres: list[int] | None = None,
    only_showing: bool = False,
    limit: int = 10,
    cand_limit: int = 200,
    lam: float = 0.7,
    lang: str = "vi",
    media_type: str = "all",
    disliked_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    from psycopg.rows import dict_row

    disliked = [int(x) for x in (disliked_ids or [])]
    exclude_ids = list({int(x) for x in favorite_ids} | set(disliked))

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(FAV_SQL, {"fav_ids": favorite_ids})
        fav_rows = cur.fetchall()

        if not fav_rows:
            return []

        fav_items: list[tuple[int, str, np.ndarray]] = []
        inferred_genres: set[int] = set(genres or [])
        for r in fav_rows:
            vec = parse_pgvector(r["embedding_text"])
            fav_title = str(r.get("title_en") or r["title"]) if lang == "en" else str(r["title"])
            fav_items.append((int(r["tmdb_id"]), fav_title, vec))
            if not genres:
                inferred_genres.update(r.get("genre_ids") or [])

        disliked_vecs = None
        if disliked:
            cur.execute(
                "SELECT embedding::text AS embedding_text FROM gold.movie_embedding WHERE tmdb_id = ANY(%s)",
                (disliked,),
            )
            d_rows = cur.fetchall()
            if d_rows:
                disliked_vecs = np.stack([parse_pgvector(r["embedding_text"]) for r in d_rows])

        q_vec = profile_vector(np.stack([v for _, _, v in fav_items]), disliked_embeddings=disliked_vecs)

        cur.execute(
            CAND_SQL,
            {
                "q": format_pgvector(q_vec),
                "only_showing": only_showing,
                "media_type": media_type,
                "exclude": exclude_ids,
                "cand_limit": cand_limit,
            },
        )
        raw_cands = cur.fetchall()

    if not raw_cands:
        return []

    emb_map: dict[int, np.ndarray] = {}
    clean_cands: list[dict[str, Any]] = []
    for r in raw_cands:
        tid = int(r["tmdb_id"])
        emb_map[tid] = parse_pgvector(r["embedding_text"])
        item = {k: v for k, v in r.items() if k != "embedding_text"}
        clean_cands.append(item)

    ranked = rerank(clean_cands, user_genres=inferred_genres)
    selected = mmr(ranked, emb_map, k=limit, lam=lam)

    results: list[dict[str, Any]] = []
    for pos, item in enumerate(selected, start=1):
        tid = int(item["tmdb_id"])
        item["position"] = pos
        item["reason"] = explain_movie(emb_map[tid], fav_items, lang=lang)
        results.append(item)

    return results
