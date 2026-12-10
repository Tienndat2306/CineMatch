from __future__ import annotations

import os
from datetime import datetime, timezone

import numpy as np
from scipy.sparse import csr_matrix
from sklearn.preprocessing import normalize


def compute_top_neighbors(
    user_indices: np.ndarray,
    item_indices: np.ndarray,
    values: np.ndarray,
    n_users: int,
    n_items: int,
    top_k: int = 50,
    min_score: float = 1e-4,
) -> list[tuple[int, int, float]]:
    """Compute top-K cosine item-item neighbors from sparse user-item interactions."""
    if len(values) == 0 or n_items == 0:
        return []

    mat = csr_matrix((values, (item_indices, user_indices)), shape=(n_items, n_users), dtype=np.float32)
    mat_norm = normalize(mat, norm="l2", axis=1, copy=False)
    sim = (mat_norm @ mat_norm.T).tocsr()

    edges: list[tuple[int, int, float]] = []
    indptr = sim.indptr
    indices = sim.indices
    data = sim.data

    for i in range(n_items):
        start, end = indptr[i], indptr[i + 1]
        row_idx = indices[start:end]
        row_val = data[start:end]
        mask = (row_idx != i) & (row_val >= min_score)
        row_idx = row_idx[mask]
        row_val = row_val[mask]
        if len(row_idx) == 0:
            continue
        if len(row_idx) > top_k:
            top_pos = np.argpartition(row_val, -top_k)[-top_k:]
            row_idx = row_idx[top_pos]
            row_val = row_val[top_pos]
        order = np.argsort(-row_val)
        for idx, val in zip(row_idx[order], row_val[order]):
            edges.append((i, int(idx), float(val)))

    return edges


def build_item_neighbors(
    run_id: str = "manual",
    min_rating: float = 3.5,
    top_k: int = 50,
    min_item_ratings: int = 3,
) -> dict[str, int]:
    from pipelines import ops

    started_at = datetime.now(timezone.utc)
    with ops.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT r.user_id, l.tmdb_id, r.rating::float
                FROM bronze.movielens_ratings r
                JOIN bronze.movielens_links l USING (movie_id)
                WHERE l.tmdb_id IS NOT NULL
                  AND r.rating >= %s
                """,
                (min_rating,),
            )
            rows = cur.fetchall()

        if not rows:
            return {"items": 0, "edges": 0}

        # Filter to items with enough interactions
        item_counts: dict[int, int] = {}
        for _, tid, _ in rows:
            item_counts[tid] = item_counts.get(tid, 0) + 1

        filtered = [(u, t, r) for (u, t, r) in rows if item_counts[t] >= min_item_ratings]
        unique_users = sorted({u for u, _, _ in filtered})
        unique_items = sorted({t for _, t, _ in filtered})
        u_map = {u: idx for idx, u in enumerate(unique_users)}
        i_map = {t: idx for idx, t in enumerate(unique_items)}

        u_idx = np.fromiter((u_map[u] for u, _, _ in filtered), dtype=np.int32, count=len(filtered))
        i_idx = np.fromiter((i_map[t] for _, t, _ in filtered), dtype=np.int32, count=len(filtered))
        vals = np.fromiter((float(r) for _, _, r in filtered), dtype=np.float32, count=len(filtered))

        raw_edges = compute_top_neighbors(
            user_indices=u_idx,
            item_indices=i_idx,
            values=vals,
            n_users=len(unique_users),
            n_items=len(unique_items),
            top_k=top_k,
        )

        tmdb_edges = [(unique_items[i], unique_items[j], round(s, 6)) for i, j, s in raw_edges]

        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE gold.item_neighbors")
            with cur.copy(
                "COPY gold.item_neighbors (tmdb_id, neighbor_tmdb_id, score) FROM STDIN"
            ) as copy:
                for edge in tmdb_edges:
                    copy.write_row(edge)
        conn.commit()

        ops.log_run(
            conn,
            run_id=run_id,
            task="build_item_neighbors",
            status="success",
            rows_in=len(filtered),
            rows_out=len(tmdb_edges),
            started_at=started_at,
            message=f"items={len(unique_items)}, top_k={top_k}",
        )

    return {"items": len(unique_items), "edges": len(tmdb_edges)}


def main() -> None:
    res = build_item_neighbors(run_id=os.environ.get("AIRFLOW_CTX_DAG_RUN_ID", "manual"))
    print(f"build_item_neighbors complete: {res}")


if __name__ == "__main__":
    main()
