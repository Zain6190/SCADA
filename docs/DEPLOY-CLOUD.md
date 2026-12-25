# Cloud deployment: Vercel (frontend) + Railway (API only) + Neon (DB) + local scheduler

```
Browser ──► Vercel (static Next.js export, packages/dashboard)
               │  NEXT_PUBLIC_API_BASE_URL
               ▼
            Railway "api"        (Dockerfile → uvicorn, /health/live)
               │  DATABASE_URL
               ▼
            Neon Postgres  (AWS us-east-2)
               ▲
               │  DATABASE_URL (direct endpoint, for advisory locks)
            Local scheduler      (docker compose service "scheduler",
                                  python -m scheduler.main) — SINGLE
                                  ingestion owner, local only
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
   - `API_BACKGROUND_INGESTION=false` — the cloud API must never ingest;
     the local scheduler is the single ingestion owner.
   - `ENVIRONMENT=railway` (shown by `/health/live` together with the
     deployed commit SHA from `RAILWAY_GIT_COMMIT_SHA`)
4. Settings → Healthcheck path `/health/live`, timeout `300` (first boot runs schema setup).
5. Networking → Generate Domain. Check that `https://<domain>/health/live` returns `alive`.

## 2. Scheduler: local only (decision 2026-12-25)

There is **no Railway scheduler**. Ingestion runs only on the local
machine (`docker compose up -d scheduler`, same image →
`python -m scheduler.main`), writing to Neon; the Railway API only reads.
Consequences:

- Cloud data is exactly as fresh as the last local scheduler run — the UI
  freshness/STALE labelling must say so honestly.
- The local scheduler needs the Neon **direct** (non-pooler) endpoint in
  `DATABASE_URL` so its advisory locks behave; GEE credentials stay local.
- Before a demo, run one full local ingestion cycle and check timestamps.
- Never run a second scheduler (cloud or another laptop) against the same
  Neon database, and keep `API_BACKGROUND_INGESTION=false` on the API.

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

## Live deployment (set up 2026-12-09)

| Part | Where |
|---|---|
| Frontend | https://ibcp-scada-dun.vercel.app (Vercel project `ibcp-scada`) |
| API | https://api-production-6a534702.up.railway.app (Railway project `ibcp-scada`, service `api`, US East) |
| Scheduler | Local only (`docker compose` service `scheduler`); no Railway scheduler |
| Database | Neon (AWS us-east-2) |

The local scheduler is the single ingestion owner. If a Railway
`scheduler` service still exists from the old setup, stop/delete it so
two schedulers never run against one database.

**Redeploying**
- Frontend: **automatic**. The Vercel project is linked to GitHub with Root Directory
  `packages/dashboard`; a push that changes `packages/dashboard` builds and goes live, and
  other pushes are skipped. Manual deploy: run `vercel deploy --prod` from the **repo root**
  (the root `.vercelignore` uploads only the dashboard). Running it inside
  `packages/dashboard` fails with "Root Directory does not exist".
- Backend: Railway does not auto-deploy on push until its GitHub app has access to the repo
  (service → Settings → Source). Until then:
  `railway service redeploy` only restarts the *same* commit. To build the latest commit, use
  Railway dashboard → Deploy latest commit (or the `serviceInstanceDeployV2` GraphQL mutation).
- Check: `.\scripts\Test-API.ps1 -Base https://api-production-6a534702.up.railway.app`
  and `.\scripts\Test-UI.ps1 -Url https://ibcp-scada-dun.vercel.app`.
