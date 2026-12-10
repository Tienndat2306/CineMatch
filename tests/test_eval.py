import numpy as np

from recsys.eval.metrics import (
    bootstrap_ci,
    catalog_coverage,
    intra_list_diversity,
    ndcg_at_k,
    recall_at_k,
)
from recsys.hybrid import blend_scores
from recsys.itemcf import compute_top_neighbors


def test_recall_and_ndcg_hand_computed():
    ranked = [10, 20, 30, 40]
    relevant = {20, 40}
    assert recall_at_k(ranked, relevant, k=4) == 1.0
    assert recall_at_k(ranked, relevant, k=2) == 0.5
    # Hit at pos 2 (index 1 -> 1/log2(3)) and pos 4 (index 3 -> 1/log2(5))
    expected_dcg = 1.0 / np.log2(3) + 1.0 / np.log2(5)
    expected_idcg = 1.0 / np.log2(2) + 1.0 / np.log2(3)
    assert np.isclose(ndcg_at_k(ranked, relevant, k=4), expected_dcg / expected_idcg, atol=1e-6)


def test_intra_list_diversity_orthogonal_vs_identical():
    emb = {
        1: np.array([1.0, 0.0], dtype=np.float32),
        2: np.array([0.0, 1.0], dtype=np.float32),
        3: np.array([1.0, 0.0], dtype=np.float32),
    }
    assert np.isclose(intra_list_diversity([1, 2], emb, k=2), 1.0, atol=1e-6)
    assert np.isclose(intra_list_diversity([1, 3], emb, k=2), 0.0, atol=1e-6)


def test_catalog_coverage_and_bootstrap_ci():
    cov = catalog_coverage([[1, 2], [2, 3]], catalog_size=10, k=2)
    assert np.isclose(cov, 0.3)
    mean, lo, hi = bootstrap_ci([0.2, 0.4, 0.6, 0.8], n_resamples=200, seed=42)
    assert lo <= mean <= hi


def test_compute_top_neighbors_cosine():
    # Users 0,1 like items 0,1 identically; user 2 likes item 2 only
    u = np.array([0, 1, 0, 1, 2], dtype=np.int32)
    i = np.array([0, 0, 1, 1, 2], dtype=np.int32)
    v = np.array([5.0, 5.0, 5.0, 5.0, 5.0], dtype=np.float32)
    edges = compute_top_neighbors(u, i, v, n_users=3, n_items=3, top_k=5)
    assert (0, 1, 1.0) in [(a, b, round(s, 4)) for a, b, s in edges]
    assert all(a != b for a, b, _ in edges)


def test_blend_scores_cold_item_still_ranked():
    cands = [
        {"tmdb_id": 1, "score": 0.90},
        {"tmdb_id": 2, "score": 0.60},
    ]
    blended = blend_scores(cands, cf_scores={2: 1.0}, alpha=0.7)
    assert len(blended) == 2
    assert blended[0]["tmdb_id"] == 1
