# Data Sources & Licenses (`docs/DATA_SOURCES_AND_LICENSES.md`)

Last reviewed: **2026-12-10**. CineMatch is a **personal, non-commercial educational/portfolio project**. Raw source datasets are never committed to Git or redistributed.

| Source | Purpose | Retrieval Method | Attribution & Terms |
|---|---|---|---|
| **TMDB API** | Vietnamese & original movie metadata, genres, `now_playing` / `upcoming` (VN), credits, keywords, trailers, posters | REST API v3 with Bearer token (`TMDB_API_TOKEN`) | Non-commercial use; required notice displayed in web footer: *"This product uses the TMDB API but is not endorsed or certified by TMDB."* |
| **IMDb Non-Commercial Datasets** | `title.ratings.tsv.gz` (`averageRating`, `numVotes` keyed by `tconst`) | Periodic download via `weekly_refs` DAG | Personal and non-commercial use only; no redistribution of raw dataset files. |
| **MovieLens (`ml-latest-small`)** | User-movie ratings (`ratings.csv`) and TMDB/IMDb ID mapping (`links.csv`) for Item-CF & offline evaluation | On-demand download via `pipelines/load_movielens.py` | GroupLens research/educational license; citation to F. Maxwell Harper and Joseph A. Konstan (2015), *The MovieLens Datasets: History and Context*, ACM TiiS. |

## Privacy & Non-PII Guarantee

- No user accounts, passwords, emails, IP addresses, or personally identifiable information are stored.
- Browser sessions use a random client-side `UUID` (`localStorage`) strictly for anonymous recommendation logging and feedback evaluation.
