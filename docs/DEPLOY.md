# Deploying CineMatch to the Internet (`docs/DEPLOY.md`)

CineMatch's API (`api/main.py`) already includes CORS headers, per-IP rate limiting (`RATE_LIMIT_PER_MIN`, default `180/min`), security headers, and serves the full single-page web app directly on port `8000`.

## Option 1: Instant Public HTTPS Link (Fastest — Free via Cloudflare Tunnel)

Best for sharing a live demo with friends or recruiters in 30 seconds without paying for a server:

1. Ensure CineMatch is running locally:
   ```powershell
   docker compose up -d
   ```
2. Run a temporary Cloudflare Tunnel pointing to `http://localhost:8000`:
   ```powershell
   docker run --rm cloudflare/cloudflared:latest tunnel --url http://host.docker.internal:8000
   ```
3. Copy the generated `https://*.trycloudflare.com` URL and share it! *(Traffic is encrypted over HTTPS automatically; stop with `Ctrl + C` when done.)*

---

## Option 2: 24/7 Cloud Hosting (Free / Low-Cost Production)

### Database (PostgreSQL 16 + `pgvector`)
- Create a managed Postgres database with `pgvector` enabled (e.g., **Supabase** or **Neon** free tier).
- Run `sql/00_init.sql` once against your cloud database, then load initial data by pointing `PGHOST`, `PGUSER`, `PGPASSWORD`, `PGDATABASE` at the cloud DB.

### Web App & API (`api/Dockerfile`)
- Deploy the repo to **Render**, **Railway**, or **Fly.io** using:
  - **Dockerfile path**: `api/Dockerfile`
  - **Build context**: `.` (repo root, so both `api/` and `recsys/` are included)
  - **Port**: `8000`
  - **Environment variables**:
    - `PGHOST`, `PGPORT=5432`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`
    - `CORS_ORIGINS=https://your-domain.com`
    - `RATE_LIMIT_PER_MIN=120`
    - `ADMIN_PIN=<strong-pin>` *(protects Data Ops UI actions: Airflow sync, movie ingestion & task logs)*

### Scheduled Daily Pipeline (GitHub Actions / Cloud Cron)
- On a small VPS (e.g., 2 vCPU / 4 GB RAM), run `docker compose up -d` behind **Caddy** for automatic Let's Encrypt HTTPS:
  ```caddyfile
  cinematch.yourdomain.com {
      reverse_proxy localhost:8000
  }
  ```
- Keep Airflow UI (`8080`) bound to `127.0.0.1:8080` so only the public web app (`8000`) is exposed to the Internet.
