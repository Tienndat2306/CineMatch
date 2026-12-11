from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from recsys.content import (
    CAND_SQL,
    FAV_SQL,
    explain_movie,
    format_pgvector,
    mmr,
    parse_pgvector,
    profile_vector,
    rerank,
)

if TYPE_CHECKING:
    import psycopg

CF_NEIGHBORS_SQL = """
SELECT n.neighbor_tmdb_id AS tmdb_id,
       SUM(n.score)       AS cf_score
FROM gold.item_neighbors n
WHERE n.tmdb_id = ANY(%(fav_ids)s)
  AND n.neighbor_tmdb_id <> ALL(%(exclude)s)
GROUP BY n.neighbor_tmdb_id
"""


def blend_scores(
    cands: list[dict[str, Any]],
    cf_scores: dict[int, float],
    alpha: float = 0.70,
) -> list[dict[str, Any]]:
    """Blend normalized content score and item-CF score; cold items gracefully fall back to content."""
    if not cands:
        return []

    content_vals = np.array([float(c.get("score", 0.0)) for c in cands], dtype=np.float64)
    c_min, c_max = float(content_vals.min()), float(content_vals.max())
    c_span = (c_max - c_min) if (c_max - c_min) > 1e-9 else 1.0

    cf_max = max((cf_scores.get(int(c["tmdb_id"]), 0.0) for c in cands), default=0.0)

    blended: list[dict[str, Any]] = []
    for c in cands:
        item = dict(c)
        tid = int(item["tmdb_id"])
        c_norm = (float(item.get("score", 0.0)) - c_min) / c_span
        raw_cf = cf_scores.get(tid, 0.0)
        if cf_max > 0 and raw_cf > 0:
            cf_norm = raw_cf / cf_max
            item["cf_score"] = round(float(cf_norm), 4)
            item["score"] = float(alpha * c_norm + (1.0 - alpha) * cf_norm)
        else:
            item["cf_score"] = 0.0
            # Slight discount only vs items that have strong CF support; cold items stay competitive
            item["score"] = float(alpha * c_norm)
        blended.append(item)

    return sorted(blended, key=lambda x: x["score"], reverse=True)


def recommend_hybrid(
    conn: psycopg.Connection,
    favorite_ids: list[int],
    genres: list[int] | None = None,
    only_showing: bool = False,
    limit: int = 10,
    cand_limit: int = 200,
    alpha: float = 0.70,
    lam: float = 0.70,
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

        cur.execute(
            CF_NEIGHBORS_SQL,
            {"fav_ids": favorite_ids, "exclude": exclude_ids},
        )
        cf_map = {int(r["tmdb_id"]): float(r["cf_score"]) for r in cur.fetchall()}

    if not raw_cands:
        return []

    emb_map: dict[int, np.ndarray] = {}
    clean_cands: list[dict[str, Any]] = []
    for r in raw_cands:
        tid = int(r["tmdb_id"])
        emb_map[tid] = parse_pgvector(r["embedding_text"])
        clean_cands.append({k: v for k, v in r.items() if k != "embedding_text"})

    content_ranked = rerank(clean_cands, user_genres=inferred_genres)
    hybrid_ranked = blend_scores(content_ranked, cf_map, alpha=alpha)
    selected = mmr(hybrid_ranked, emb_map, k=limit, lam=lam)

    results: list[dict[str, Any]] = []
    for pos, item in enumerate(selected, start=1):
        tid = int(item["tmdb_id"])
        item["position"] = pos
        base_reason = explain_movie(emb_map[tid], fav_items, lang=lang)
        if item.get("cf_score", 0.0) >= 0.4:
            suffix = " · Community match" if lang == "en" else " · Cùng gu cộng đồng"
            item["reason"] = f"{base_reason}{suffix}"
        else:
            item["reason"] = base_reason
        results.append(item)

    return results
