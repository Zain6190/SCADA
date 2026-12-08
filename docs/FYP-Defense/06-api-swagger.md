# 06 — API and Swagger Reference

Base URL: `http://localhost:8100` — Swagger UI at **http://localhost:8100/docs**
(OpenAPI from FastAPI, title `aquavision-service`, version 1.0.0). All AquaVision
endpoints are prefixed `/water` (`main.py:238`).

## 1. Authentication

Every protected endpoint requires a JWT obtained from `POST /auth/login`
(`presentation/http/routers/auth.py:131`, request model `LoginRequest` at `:48`,
response `LoginResponse.access_token` at `:53-54`).

```powershell
$login = Invoke-RestMethod -Uri http://localhost:8100/auth/login -Method Post `
  -ContentType 'application/json' -Body '{"username":"admin","password":"admin123"}'
$H = @{ Authorization = "Bearer $($login.access_token)" }
```

Equivalent curl for PowerShell 5.1 (embedded double quotes must be backslash-escaped —
plain `'{"a":1}'` is mangled by PS argument passing; in bash/Git-Bash the plain form works):

```powershell
curl.exe -s -X POST http://localhost:8100/auth/login `
  -H "Content-Type: application/json" `
  -d '{\"username\":\"admin\",\"password\":\"admin123\"}'
```

Demo account: `admin` / `admin123` (role `admin`; see `08-rbac.md`).

## 2. Representative endpoints (all tested live)

The suite `.\scripts\Test-API.ps1` executes exactly this set (22 requests, all HTTP 200
on the defence machine):

| # | Domain | Request | Proves |
|---|--------|---------|--------|
| 1 | Auth | `POST /auth/login` | credential check, JWT issuance |
| 2 | Auth | `GET /auth/me` | bearer token accepted; roles echoed |
| 3 | Health | `GET /health/live` | container liveness |
| 4 | Overview | `GET /water/overview` | KPI aggregation across sources |
| 5 | Assets | `GET /water/operational/assets` | 11 assets with thresholds/coords |
| 6 | Observations | `GET /water/operational/assets/1/observations?days=7` | time-series read path |
| 7 | ML v1 | `GET /water/ml/predictions/1` | v1 composite forecast |
| 8 | ML v2 | `GET /water/v2/predict/1` | v2 heads (discharge, stress, risk, rainfall, lead-time) |
| 9 | Anomaly | `GET /water/ml/anomalies/summary?days=30` | per-asset IsolationForest summary |
| 10 | Anomaly | `GET /water/ml/anomalies/1/history?days=30` | point-level anomaly scores |
| 11 | Model governance | `GET /water/ml/model-performance` | 99 registered model records |
| 12 | Indicators | `GET /water/indicators?limit=5` | weekly WAI rows |
| 13 | Surface water | `GET /water/surface-water` | weekly extent series, province/district rows, WAI context |
| 14 | WAI trust | `GET /water/wai/today` | published WAI + snapshot provenance |
| 15 | WAI validation | `GET /water/wai/validation` | scored forecasts, calibration, severity |
| 16 | Regions | `GET /water/regions` | 21 regions |
| 17 | Alerts | `GET /water/stress-alerts?limit=5` | computed stress alerts |
| 18 | Alerts | `GET /water/alerts/queue` | workflow queue (assign/escalate state) |
| 19 | Maps | `GET /water/flood-map/territory` | district flood classification |
| 20 | Soft OT | `GET /water/ot/status` | twin mode, interlocks, scenario coverage |
| 21 | Soft OT | `GET /water/ot/process-view` | per-asset mode/interlocks/divergence |
| 22 | Sensors | `GET /water/sensors/status` | telemetry gateway status |

Two read-only support endpoints feed the generated defence deck and are not counted in the 22-request smoke suite:
`GET /water/demo/summary` (counts from the live DB) and `GET /water/wai/thresholds` (published WAI bands).

### Surface-water contract

`GET /water/surface-water` returns `latest_week` (latest complete week), `latest_observed_week`,
`previous_week`, `surface_water_area_km2`, `surface_water_change_pct`, `partial_week`, `coverage`,
`provinces`, `districts`, `series`, and `wai_context`.

- Live coverage: **504 rows**, **24 weeks**, **21 regions** (7 provinces + 14 districts).
- Headline week **2026-11-30** (latest complete): province-only total **33,053.57 km2**, prior week **58,676.06 km2**, **-43.67%**.
- Current week **2026-12-07** is partial (`partial_week.observed_days = 2` of 7): **23,943.04 km2**. It is shown in the series but excluded from the headline and WoW comparison.
- `coverage.last_week` is the latest observed week; `coverage.last_complete_week` and `coverage.is_partial_week` expose the distinction.
- National KPI sums **province rows only**; district rows are 14 comparison rows and are not added again.
- WAI context is latest (**2026-12-01**): mean **61.26**; 3 Severe, 5 Stressed, 7 Moderate, 6 Normal.
- SPI is deferred in v1: only 7 of 21 regions have SPI-1/SPI-3, so it is not used as a headline signal.

## 3. Curl examples (copy-paste)

```powershell
# 0) token (curl form verified on PowerShell 5.1; use Invoke-RestMethod if preferred)
$T = (curl.exe -s -X POST http://localhost:8100/auth/login -H "Content-Type: application/json" `
       -d '{\"username\":\"admin\",\"password\":\"admin123\"}' | ConvertFrom-Json).access_token
$A = "Authorization: Bearer $T"

# 1) overview KPIs
curl.exe -s -H $A http://localhost:8100/water/overview | ConvertFrom-Json | ConvertTo-Json -Depth 3

# 2) asset list
curl.exe -s -H $A http://localhost:8100/water/operational/assets

# 3) last 7 days of observations for asset 1 (Tarbela)
curl.exe -s -H $A "http://localhost:8100/water/operational/assets/1/observations?days=7"

# 4) prediction v1
curl.exe -s -H $A http://localhost:8100/water/ml/predictions/1

# 5) prediction v2 (revised heads)
curl.exe -s -H $A http://localhost:8100/water/v2/predict/1

# 6) anomaly summary (30 days)
curl.exe -s -H $A "http://localhost:8100/water/ml/anomalies/summary?days=30"

# 7) anomaly history for asset 1
curl.exe -s -H $A "http://localhost:8100/water/ml/anomalies/1/history?days=30"

# 8) weekly indicators
curl.exe -s -H $A "http://localhost:8100/water/indicators?limit=5"

# 8b) surface-water extent + WAI drought context
curl.exe -s -H $A http://localhost:8100/water/surface-water

# 9) stress alerts
curl.exe -s -H $A "http://localhost:8100/water/stress-alerts?limit=5"

# 10) alert workflow queue
curl.exe -s -H $A http://localhost:8100/water/alerts/queue

# 11) flood map territories
curl.exe -s -H $A http://localhost:8100/water/flood-map/territory

# 12) Soft OT status
curl.exe -s -H $A http://localhost:8100/water/ot/status

# 13) acknowledge a stress alert (mutation demo)
curl.exe -s -X POST -H $A "http://localhost:8100/water/stress-alerts/<id>/ack"

# 14) OpenAPI document itself (machine-readable)
curl.exe -s http://localhost:8100/openapi.json
```

Latency reference (local run, warm): health ~50 ms, overview ~1.3 s, predictions v1
~4.6 s (model load), v2 ~10 s (first call builds the overview cache), anomaly summary
~1.5 s.

## 4. Using Swagger UI

1. Open **http://localhost:8100/docs**.
2. Click **Authorize** (lock icon), enter `Bearer <token>` (or use the login request
   first and paste the `access_token`).
3. Expand any router (e.g. *ml_api*, *alert_workflow*, *ot*), **Try it out**, fill query
   parameters (`days=30`, `limit=5`), **Execute**.
4. The response shows status, schema-validated body, and latency.

Mutating calls to demonstrate workflow (all reversible):
`POST /water/stress-alerts/{id}/ack`, `POST /water/stress-alerts/{id}/resolve`,
`POST /water/alerts/{id}/assign`, `POST /water/alerts/{id}/instructions`,
`POST /water/ot/hmi/setpoint`, `POST /water/ot/hmi/fault` (scenario injection),
`POST /water/sensors/ingest`.
The four Soft OT command POSTs (`tick`, `anchor`, `hmi/setpoint`, `hmi/fault`) are
permission-guarded server-side (`AQUAVISION_ACKNOWLEDGE_ALERT` — operator tier and
above): `401` without a bearer token, `403` without the permission; GET reads stay open.

## 5. Error and stream conventions

* Errors: FastAPI standard `{"detail": ...}` with proper status codes (401 missing/invalid
  token, 403 forbidden by RBAC, 404 unknown id, 422 validation).
* Real-time: Server-Sent Events at `GET /water/stream` (`routers/stream.py:137`) —
  consume from the browser `EventSource`, not from Swagger.

## 6. One-command verification

```powershell
.\scripts\Test-API.ps1                  # read-only suite (22 requests)
.\scripts\Test-API.ps1 -WithMutations   # + ack / setpoint / ingest
```
