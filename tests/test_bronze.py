from pipelines.load_bronze import payload_hash
from pipelines.schemas import MovieRaw
import pytest
from pydantic import ValidationError


def test_payload_hash_is_deterministic_regardless_of_key_order():
    a = {"id": 1, "title": "Inception", "genres": [{"id": 28, "name": "Action"}]}
    b = {"genres": [{"name": "Action", "id": 28}], "title": "Inception", "id": 1}
    assert payload_hash(a) == payload_hash(b)


def test_movie_raw_accepts_valid_payload_with_extra_fields():
    m = MovieRaw.model_validate(
        {
            "id": 27205,
            "title": "Inception",
            "overview": "A thief who steals corporate secrets...",
            "vote_average": 8.4,
            "extra_tmdb_field": True,
        }
    )
    assert m.id == 27205
    assert m.title == "Inception"


def test_movie_raw_rejects_missing_title():
    with pytest.raises(ValidationError):
        MovieRaw.model_validate({"id": 123})
