from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np


def recall_at_k(ranked: Sequence[int], relevant: set[int], k: int = 10) -> float:
    if not relevant:
        return 0.0
    hits = len(set(ranked[:k]) & relevant)
    return hits / len(relevant)


def ndcg_at_k(ranked: Sequence[int], relevant: set[int], k: int = 10) -> float:
    if not relevant:
        return 0.0
    dcg = sum(1.0 / np.log2(i + 2) for i, item in enumerate(ranked[:k]) if item in relevant)
    idcg = sum(1.0 / np.log2(i + 2) for i in range(min(len(relevant), k)))
    return float(dcg / idcg) if idcg > 0 else 0.0


def intra_list_diversity(ranked: Sequence[int], emb: dict[int, np.ndarray], k: int = 10) -> float:
    vecs = [emb[x] for x in ranked[:k] if x in emb]
    n = len(vecs)
    if n < 2:
        return 0.0
    mat = np.stack(vecs).astype(np.float64)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    mat = mat / norms
    sims = mat @ mat.T
    avg_sim = (float(sims.sum()) - n) / (n * (n - 1))
    return float(max(0.0, min(1.0, 1.0 - avg_sim)))


def catalog_coverage(all_recs: Iterable[Sequence[int]], catalog_size: int, k: int = 10) -> float:
    if catalog_size <= 0:
        return 0.0
    unique_recommended: set[int] = set()
    for ranked in all_recs:
        unique_recommended.update(ranked[:k])
    return len(unique_recommended) / catalog_size


def bootstrap_ci(
    values: Sequence[float],
    n_resamples: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Return (mean, ci_low, ci_high) via percentile bootstrap."""
    arr = np.asarray(values, dtype=np.float64)
    if len(arr) == 0:
        return 0.0, 0.0, 0.0
    mean = float(arr.mean())
    if len(arr) == 1:
        return mean, mean, mean
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_resamples, len(arr)))
    means = arr[idx].mean(axis=1)
    low = float(np.percentile(means, 100 * alpha / 2))
    high = float(np.percentile(means, 100 * (1 - alpha / 2)))
    return mean, low, high
