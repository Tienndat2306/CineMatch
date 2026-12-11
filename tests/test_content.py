import numpy as np

from recsys.content import explain_movie, jaccard, mmr, parse_pgvector, profile_vector, rerank


def test_profile_vector_is_unit_norm():
    vecs = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    p = profile_vector(vecs)
    assert np.isclose(np.linalg.norm(p), 1.0, atol=1e-6)
    assert np.allclose(p, [np.sqrt(0.5), np.sqrt(0.5), 0.0], atol=1e-6)


def test_profile_vector_moves_away_from_disliked():
    fav = np.array([[1.0, 0.0, 0.0]], dtype=np.float32)
    disliked = np.array([[0.0, 1.0, 0.0]], dtype=np.float32)
    p = profile_vector(fav, disliked_embeddings=disliked, neg_weight=0.25)
    assert np.isclose(np.linalg.norm(p), 1.0, atol=1e-6)
    assert float(p @ disliked[0]) < 0.0
    assert float(p @ fav[0]) > 0.9


def test_parse_pgvector():
    v = parse_pgvector("[0.1, -0.2, 0.3]")
    assert v.shape == (3,)
    assert np.allclose(v, [0.1, -0.2, 0.3], atol=1e-6)


def test_jaccard():
    assert jaccard({1, 2}, {2, 3}) == 1 / 3
    assert jaccard(set(), set()) == 0.0


def test_rerank_orders_by_combined_score():
    cands = [
        {"tmdb_id": 1, "sim": 0.9, "genre_ids": [28, 12], "vote_count": 500, "vote_average": 8.0},
        {"tmdb_id": 2, "sim": 0.4, "genre_ids": [35], "vote_count": 10, "vote_average": 5.0},
    ]
    ranked = rerank(cands, user_genres={28, 12})
    assert ranked[0]["tmdb_id"] == 1
    assert ranked[0]["score"] > ranked[1]["score"]


def test_mmr_promotes_diversity():
    # Item 1 and Item 2 are identical vectors; Item 3 is orthogonal with slightly lower score
    cands = [
        {"tmdb_id": 1, "score": 0.90},
        {"tmdb_id": 2, "score": 0.88},
        {"tmdb_id": 3, "score": 0.85},
    ]
    emb = {
        1: np.array([1.0, 0.0], dtype=np.float32),
        2: np.array([1.0, 0.0], dtype=np.float32),
        3: np.array([0.0, 1.0], dtype=np.float32),
    }
    chosen = mmr(cands, emb, k=2, lam=0.7)
    assert [c["tmdb_id"] for c in chosen] == [1, 3]


def test_explain_movie_picks_closest_favorite():
    favs = [
        (10, "Interstellar", np.array([1.0, 0.0], dtype=np.float32)),
        (20, "Toy Story", np.array([0.0, 1.0], dtype=np.float32)),
    ]
    reason = explain_movie(np.array([0.9, 0.1], dtype=np.float32), favs)
    assert reason == "Vì bạn thích Interstellar"
