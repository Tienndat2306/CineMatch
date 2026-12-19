# CineMatch Offline Evaluation (`docs/EVALUATION.md`)

## 1. Evaluation Protocol

- **Dataset**: MovieLens `ml-latest-small` (`100,836` ratings across `9,742` movies).
- **Reproducibility**: Fixed random seed `--seed 42`, executable in one command:
  ```bash
  docker exec -w /opt/project cinematch-airflow-1 python -m recsys.eval.run_eval --seed 42 --max-users 250 --out /opt/project/docs/eval_results.json
  ```
- **User eligibility**: Users with `>= 20` ratings and `>= 8` positive ratings (`>= 4.0`).
- **Temporal split (no future leakage)**: For each eligible user, sort ratings chronologically — oldest **80%** forms history/training, newest **20%** forms test ground truth (items rated `>= 4.0` are relevant).
- **User simulation**: Top-5 highest-rated movies from the user's training history serve as the user's selected favorites; genres are inferred from those favorites.
- **Hyperparameter selection**: Hybrid weight `alpha` was tuned on a separate **50-user validation split** (`best_alpha = 0.25`, validation `NDCG@10 = 0.06727`) and evaluated on the held-out **196-user test split**.
- **Confidence intervals**: 95% percentile bootstrap CI (`1,000` resamples, `seed = 42`).

## 2. Main Comparison Results (`k = 10`, 196 test users)

| Method | Recall@10<br/><sub>(95% CI)</sub> | NDCG@10<br/><sub>(95% CI)</sub> | ILD@10 | Catalog<br/>Coverage | Avg<br/>Popularity |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **B0** Popularity | `0.0535`<br/><sub>(0.0396–0.0693)</sub> | `0.0766`<br/><sub>(0.0591–0.0969)</sub> | `0.858` | `0.67%` | `87.6` |
| **B1** Genre + Popularity | `0.0192`<br/><sub>(0.0109–0.0288)</sub> | `0.0222`<br/><sub>(0.0139–0.0313)</sub> | `0.591` | `4.70%` | `24.2` |
| **M1** Content-Based | `0.0233`<br/><sub>(0.0135–0.0356)</sub> | `0.0278`<br/><sub>(0.0180–0.0380)</sub> | `0.422` | **`12.91%`** | `12.2` |
| **M2** Item-Item CF | **`0.0627`**<br/><sub>(0.0463–0.0806)</sub> | `0.0699`<br/><sub>(0.0528–0.0878)</sub> | **`0.867`** | `8.75%` | `33.4` |
| **M3** Hybrid (α = 0.25) | `0.0625`<br/><sub>(0.0462–0.0797)</sub> | `0.0741`<br/><sub>(0.0566–0.0929)</sub> | `0.841` | `8.82%` | `32.9` |

### Key Takeaways
1. **Recall & personalization vs. popularity bias**: `M2` (`0.0627`) and `M3` (`0.0625`) outperform `B0` (`0.0535`) on `Recall@10` by **+17%**, while expanding catalog coverage by **13×** (`8.82%` vs. `0.67%`) and cutting popularity bias by more than half (`32.9` vs. `87.6`).
2. **Hybrid improves ranking quality over pure CF**: Blending content similarity with Item-CF (`M3`) lifts `NDCG@10` from `0.0699` (`M2`) to `0.0741` (**+5.9%**).
3. **Content-based excels on catalog breadth**: `M1` reaches the highest catalog coverage (`12.91%`, **19×** `B0`) and lowest popularity bias (`12.2`).

## 3. Cold-Item Experiment (20% Held-Out Movies)

To simulate newly released theatrical movies that have zero MovieLens ratings, **20% of catalog movies** were randomly removed from CF training (`156` test users had at least one relevant held-out movie):

| Method | Cold-Item Recall@10 (95% CI) | Notes |
|---|---|---|
| **M1** Content-Based | **`0.0192`** (`0.0053–0.0372`) | Retrieves unseen titles using metadata/text embeddings |
| **M2** Item-Item CF | `0.0000` (`0.0000–0.0000`) | Cannot score items with zero interaction history |
| **M3** Hybrid (`alpha=0.25`) | `0.0000` (`0.0000–0.0000`) | Warm items with CF support outrank cold items when `only_showing=false`; when `only_showing=true` in production, all candidates are cold and content embeddings drive ranking |

## 4. Production Serving & Latency

- **Online A/B routing**: Even `session_id` serves `hybrid_v1`; odd `session_id` serves `content_v1`. All impressions and feedback (`like`, `dislike`, `open_trailer`) are logged in `app.recommendation_log` and `app.feedback_event` linked by `request_id`.
- **Measured API latency** (local Docker Compose, 20 requests to `POST /recommendations`): **`p50 = 52.7 ms`**, **`p95 = 71.4 ms`**.

## 5. Limitations

1. **Historical vs. current catalog gap**: MovieLens `ml-latest-small` ratings are older than current 2026 theatrical releases in Vietnam, so offline MovieLens metrics measure warm-catalog collaborative quality rather than live theatrical cold-start quality.
2. **Offline embedding proxy**: Offline evaluation over 9,742 MovieLens titles uses TF-IDF + 128-dim SVD on MovieLens title + genres, whereas production serving uses 384-dim multilingual `paraphrase-multilingual-MiniLM-L12-v2` embeddings on rich Vietnamese TMDB overviews, taglines, and keywords.
3. **Simulated user input**: Selecting a user's top-5 historical ratings approximates, but does not perfectly match, interactive user selection in the web UI.
4. **Online statistical power**: Live session feedback requires sufficient real-user volume before drawing statistically significant conclusions between `hybrid_v1` and `content_v1`.
