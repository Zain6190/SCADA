# Cloud deployment: Vercel (frontend) + Railway (API, scheduler) + Neon (DB)

```
Browser ──► Vercel (static Next.js export, packages/dashboard)
               │  NEXT_PUBLIC_API_BASE_URL
               ▼
            Railway "api"        (Dockerfile → uvicorn, /health/live)
            Railway "scheduler"  (same image → python -m scheduler.main)
               │  DATABASE_URL
               ▼
            Neon Postgres  (AWS us-east-2)
```

Config lives in the repo:

| File | Used by | Purpose |
|---|---|---|
| `railway.json` | both Railway services | Dockerfile build + backend-only watch paths (build settings only) |
| `packages/dashboard/vercel.json` | Vercel | Next.js build; skips the build when nothing under `packages/dashboard` changed |

## 1. Railway: API

1. New Project → Deploy from GitHub → this repo. Railway reads `railway.json`.
2. Settings → Region: **US East** (next to Neon us-east-2).
3. Variables:
   - `DATABASE_URL`: Neon connection string (same as `.env`)
   - `JWT_SECRET`: a new long random value (never the default)
   - `JWT_ALGORITHM=HS256`, `JWT_EXPIRE_MINUTES=480`, `LOG_FORMAT=json`
4. Settings → Healthcheck path `/health/live`, timeout `300` (first boot runs schema setup).
5. Networking → Generate Domain. Check that `https://<domain>/health/live` returns `alive`.

## 2. Railway: scheduler

1. Same project → New → GitHub repo → this repo again.
2. Settings → Custom start command: `python -m scheduler.main`; restart policy Always; region US East.
   (Railway no longer allows a per-service config file, so per-service settings live on the service.)
3. Variables: same `DATABASE_URL` and `JWT_SECRET`, plus `ML_PIPELINE_ROOT=/ml-pipeline`.
4. No domain is needed.
5. **Stop the local scheduler** (`docker compose stop scheduler`) so two schedulers don't run against one database.

## 3. Vercel: frontend

1. Add New Project → this repo → Root Directory **`packages/dashboard`**.
2. Environment variable: `NEXT_PUBLIC_API_BASE_URL=https://<railway api domain>` (no trailing slash).
   It is baked in at build time, so redeploy after changing it.
3. Deploy. CORS already allows `https://*.vercel.app` (`main.py`).

## Limits and notes

- **Public site:** change the demo passwords (`admin/admin123`, …) in Portal Access.
- **Models:** shipped in the image from git. Railway containers don't share disk and reset
  on redeploy, so retrain locally → commit → push to update them.
- **Earth Engine:** uses a personal credential file and is not available in the cloud.
  Leave `GEE_PROJECT` unset; GEE data already in Neon is still used.
- Every push to `main` redeploys the services whose watch paths changed.
- Memory measured locally: API ~290 MB, scheduler ~75 MB.
