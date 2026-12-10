"""Offline evaluation for CineMatch recommender methods on MovieLens (temporal split).

Compares:
  B0: Popularity baseline
  B1: Genre-filtered popularity baseline
  M1: Content-based (TF-IDF + SVD normalized embeddings + genre overlap)
  M2: Item-item collaborative filtering (cosine on training interactions)
  M3: Hybrid (M1 + M2 with alpha tuned on a validation split, not test)

Also runs a Cold-Item experiment holding out 20% of items from collaborative filtering.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import zipfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import requests
from scipy.sparse import csr_matrix
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from recsys.eval.metrics import (
    bootstrap_ci,
    catalog_coverage,
    intra_list_diversity,
    ndcg_at_k,
    recall_at_k,
)

MOVIELENS_URL = "https://files.grouplens.org/datasets/movielens/ml-latest-small.zip"


def load_movielens_zip(url: str = MOVIELENS_URL):
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()
    ratings = []
    movies: dict[int, dict] = {}
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        r_name = next(n for n in zf.namelist() if n.endswith("ratings.csv"))
        m_name = next(n for n in zf.namelist() if n.endswith("movies.csv"))
        with zf.open(m_name) as f:
            for row in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")):
                mid = int(row["movieId"])
                g_str = row["genres"]
                genres = set() if g_str == "(no genres listed)" else set(g_str.split("|"))
                movies[mid] = {"title": row["title"], "genres": genres, "text": f"{row['title']} {' '.join(genres)}"}
        with zf.open(r_name) as f:
            for row in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")):
                ratings.append(
                    (int(row["userId"]), int(row["movieId"]), float(row["rating"]), int(row["timestamp"]))
                )
    return ratings, movies


def build_content_embeddings(movies: dict[int, dict], seed: int = 42) -> dict[int, np.ndarray]:
    mids = sorted(movies.keys())
    corpus = [movies[m]["text"] for m in mids]
    tfidf = TfidfVectorizer(max_features=8000, ngram_range=(1, 2), sublinear_tf=True)
    X = tfidf.fit_transform(corpus)
    svd = TruncatedSVD(n_components=128, random_state=seed)
    emb = normalize(svd.fit_transform(X).astype(np.float32), norm="l2", axis=1)
    return {m: emb[i] for i, m in enumerate(mids)}


def build_item_sim(train_interactions: list[tuple[int, int, float]], top_k: int = 60):
    users = sorted({u for u, _, _ in train_interactions})
    items = sorted({m for _, m, _ in train_interactions})
    u_map = {u: i for i, u in enumerate(users)}
    i_map = {m: i for i, m in enumerate(items)}

    u_idx = np.fromiter((u_map[u] for u, _, _ in train_interactions), dtype=np.int32)
    i_idx = np.fromiter((i_map[m] for _, m, _ in train_interactions), dtype=np.int32)
    vals = np.fromiter((r for _, _, r in train_interactions), dtype=np.float32)

    mat = csr_matrix((vals, (i_idx, u_idx)), shape=(len(items), len(users)), dtype=np.float32)
    mat_norm = normalize(mat, norm="l2", axis=1, copy=False)
    sim = (mat_norm @ mat_norm.T).tocsr()

    neighbors: dict[int, list[tuple[int, float]]] = {}
    for i, mid in enumerate(items):
        s, e = sim.indptr[i], sim.indptr[i + 1]
        r_idx = sim.indices[s:e]
        r_val = sim.data[s:e]
        mask = (r_idx != i) & (r_val > 1e-4)
        r_idx, r_val = r_idx[mask], r_val[mask]
        if len(r_idx) > top_k:
            tp = np.argpartition(r_val, -top_k)[-top_k:]
            r_idx, r_val = r_idx[tp], r_val[tp]
        order = np.argsort(-r_val)
        neighbors[mid] = [(items[int(idx)], float(val)) for idx, val in zip(r_idx[order], r_val[order])]
    return neighbors


def run_evaluation(seed: int = 42, k: int = 10, max_users: int = 300) -> dict:
    rng = np.random.default_rng(seed)
    ratings, movies = load_movielens_zip()

    by_user: dict[int, list[tuple[int, float, int]]] = defaultdict(list)
    for u, m, r, ts in ratings:
        by_user[u].append((m, r, ts))

    # Eligible users: >= 20 ratings and >= 8 positive (>= 4.0)
    eligible = []
    for u, hist in by_user.items():
        if len(hist) >= 20 and sum(1 for _, r, _ in hist if r >= 4.0) >= 8:
            hist.sort(key=lambda x: x[2])
            eligible.append(u)
    eligible.sort()
    if len(eligible) > max_users:
        eligible = sorted(rng.choice(eligible, size=max_users, replace=False).tolist())

    # Temporal 80/20 split per user; first 20% of users used as validation to tune hybrid alpha
    val_cut = max(20, int(0.2 * len(eligible)))
    val_users = set(eligible[:val_cut])
    test_users = [u for u in eligible if u not in val_users]

    train_pos: list[tuple[int, int, float]] = []
    pop_count: dict[int, int] = defaultdict(int)
    user_splits: dict[int, dict] = {}

    for u in eligible:
        hist = by_user[u]
        split = int(0.8 * len(hist))
        tr = hist[:split]
        te = hist[split:]
        seen = {m for m, _, _ in tr}
        rel = {m for m, r, _ in te if r >= 4.0}
        if not rel:
            continue
        # Simulate real user: top-5 highest-rated movies from history
        favs = [m for m, r, _ in sorted(tr, key=lambda x: (-x[1], -x[2]))[:5]]
        fav_genres: set[str] = set()
        for f in favs:
            fav_genres.update(movies.get(f, {}).get("genres", set()))
        user_splits[u] = {"seen": seen, "rel": rel, "favs": favs, "genres": fav_genres}
        for m, r, _ in tr:
            pop_count[m] += 1
            if r >= 4.0:
                train_pos.append((u, m, r))

    # Global structures
    all_items = sorted(movies.keys())
    emb_map = build_content_embeddings(movies, seed=seed)
    emb_mat = np.stack([emb_map[m] for m in all_items])
    item_pos_map = {m: i for i, m in enumerate(all_items)}
    pop_ranked = sorted(all_items, key=lambda m: -pop_count.get(m, 0))
    pop_norm = {m: np.log1p(pop_count.get(m, 0)) for m in all_items}
    max_pop_norm = max(pop_norm.values()) or 1.0
    pop_norm = {m: v / max_pop_norm for m, v in pop_norm.items()}

    cf_neighbors = build_item_sim(train_pos, top_k=60)

    def recommend_for_user(u: int, method: str, alpha: float = 0.35, cf_override=None):
        sp = user_splits[u]
        seen = sp["seen"]
        favs = sp["favs"]
        u_genres = sp["genres"]
        nb_map = cf_neighbors if cf_override is None else cf_override

        if method == "B0":
            return [m for m in pop_ranked if m not in seen][:k]

        if method == "B1":
            scored = [
                (
                    len(movies[m]["genres"] & u_genres) / (len(movies[m]["genres"] | u_genres) or 1)
                    + 0.3 * pop_norm[m],
                    m,
                )
                for m in all_items
                if m not in seen
            ]
            scored.sort(reverse=True)
            return [m for _, m in scored[:k]]

        # Content scores (M1)
        q = np.mean([emb_map[f] for f in favs if f in emb_map], axis=0)
        qn = np.linalg.norm(q)
        if qn > 0:
            q = q / qn
        sims = emb_mat @ q

        if method == "M1":
            top_idx = np.argpartition(-sims, min(300, len(all_items) - 1))[:300]
            scored = []
            for idx in top_idx:
                m = all_items[int(idx)]
                if m in seen:
                    continue
                g = movies[m]["genres"]
                jacc = len(g & u_genres) / (len(g | u_genres) or 1)
                scored.append((0.75 * float(sims[idx]) + 0.15 * jacc + 0.10 * pop_norm[m], m))
            scored.sort(reverse=True)
            return [m for _, m in scored[:k]]

        # Item-CF scores (M2)
        cf_scores: dict[int, float] = defaultdict(float)
        for f in favs:
            for nb, sc in nb_map.get(f, []):
                if nb not in seen:
                    cf_scores[nb] += sc

        if method == "M2":
            if not cf_scores:
                return [m for m in pop_ranked if m not in seen][:k]
            ranked = sorted(cf_scores.items(), key=lambda x: -x[1])
            return [m for m, _ in ranked[:k]]

        # Hybrid (M3): normalized M1 + M2
        cf_max = max(cf_scores.values(), default=0.0)
        cand_ids = set(cf_scores.keys())
        top_idx = np.argpartition(-sims, min(200, len(all_items) - 1))[:200]
        for idx in top_idx:
            cand_ids.add(all_items[int(idx)])
        cand_ids -= seen

        scored = []
        for m in cand_ids:
            c_sc = max(0.0, float(sims[item_pos_map[m]]))
            cf_sc = (cf_scores.get(m, 0.0) / cf_max) if cf_max > 0 else 0.0
            scored.append((alpha * c_sc + (1.0 - alpha) * cf_sc, m))
        scored.sort(reverse=True)
        return [m for _, m in scored[:k]]

    # Tune alpha on validation users (not test!)
    val_eval_users = [u for u in val_users if u in user_splits]
    best_alpha, best_val_ndcg = 0.30, -1.0
    for cand_alpha in (0.15, 0.25, 0.35, 0.50, 0.65):
        ndcgs = [
            ndcg_at_k(recommend_for_user(u, "M3", alpha=cand_alpha), user_splits[u]["rel"], k=k)
            for u in val_eval_users
        ]
        mean_ndcg = float(np.mean(ndcgs)) if ndcgs else 0.0
        if mean_ndcg > best_val_ndcg:
            best_val_ndcg = mean_ndcg
            best_alpha = cand_alpha

    # Evaluate all 5 methods on test users
    test_eval_users = [u for u in test_users if u in user_splits]
    results = {}
    for method in ("B0", "B1", "M1", "M2", "M3"):
        recalls, ndcgs, ilds, pops, all_recs = [], [], [], [], []
        for u in test_eval_users:
            recs = recommend_for_user(u, method, alpha=best_alpha)
            rel = user_splits[u]["rel"]
            recalls.append(recall_at_k(recs, rel, k=k))
            ndcgs.append(ndcg_at_k(recs, rel, k=k))
            ilds.append(intra_list_diversity(recs, emb_map, k=k))
            pops.append(float(np.mean([pop_count.get(m, 0) for m in recs])) if recs else 0.0)
            all_recs.append(recs)
        results[method] = {
            "recall_at_10": bootstrap_ci(recalls, seed=seed),
            "ndcg_at_10": bootstrap_ci(ndcgs, seed=seed),
            "ild_at_10": float(np.mean(ilds)),
            "coverage": catalog_coverage(all_recs, len(all_items), k=k),
            "avg_popularity": float(np.mean(pops)),
        }

    # Cold-item experiment: hide 20% of items from CF training
    cold_items = set(rng.choice(all_items, size=int(0.2 * len(all_items)), replace=False).tolist())
    cold_train_pos = [(u, m, r) for (u, m, r) in train_pos if m not in cold_items]
    cold_cf_neighbors = build_item_sim(cold_train_pos, top_k=60)

    cold_results = {}
    for method in ("M1", "M2", "M3"):
        cold_hits = []
        for u in test_eval_users:
            rel_cold = user_splits[u]["rel"] & cold_items
            if not rel_cold:
                continue
            recs = recommend_for_user(u, method, alpha=best_alpha, cf_override=cold_cf_neighbors)
            cold_hits.append(recall_at_k(recs, rel_cold, k=k))
        cold_results[method] = {
            "cold_recall_at_10": bootstrap_ci(cold_hits, seed=seed),
            "users_with_cold_rel": len(cold_hits),
        }

    return {
        "seed": seed,
        "k": k,
        "n_val_users": len(val_eval_users),
        "n_test_users": len(test_eval_users),
        "catalog_size": len(all_items),
        "best_alpha": best_alpha,
        "best_val_ndcg": round(best_val_ndcg, 5),
        "methods": results,
        "cold_item": cold_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--max-users", type=int, default=300)
    parser.add_argument("--out", type=str, default="")
    args = parser.parse_args()

    report = run_evaluation(seed=args.seed, k=args.k, max_users=args.max_users)
    text = json.dumps(report, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
