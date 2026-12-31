# HookRelay

**HookRelay** is a reliable webhook delivery and monitoring platform. Instead of sending webhooks directly inside your app's HTTP request handler (where slow or downed receivers block users and drop events), your backend sends events to HookRelay's ingest API. HookRelay saves each event to PostgreSQL, enforces per-API-key rate limits and idempotency, queues delivery through Redis Streams, signs outbound payloads with HMAC-SHA256, blocks SSRF attacks, retries failures with exponential backoff and jitter, and gives you a web dashboard to inspect attempts, replay dead-letter events, and analyze failures with Gemini AI and `pgvector`.

## Live Demo

- **Dashboard:** [https://hookrelay-web.onrender.com](https://hookrelay-web.onrender.com)
- **Health check (via frontend proxy):** `https://hookrelay-web.onrender.com/health`
- **API liveness probe:** `https://hookrelay-api-c5wb.onrender.com/livez`

> **Note on free-tier sleep:** Both services run on Render's free tier (API in Singapore, static frontend CDN). After 15 minutes of inactivity, the API sleeps and the first request can take ~30–60 seconds to wake it up (measured ~33.9s after ~20 minutes idle).

## Screenshots

All screenshots below were captured locally against the frontend's built-in **mock mode** using dummy data only — no real accounts, API keys, signing secrets, or tokens.

### Landing Page (Mock Data)
![HookRelay landing page — mock data](docs/screenshots/landing.png)

### Overview Dashboard (Mock Data)
![HookRelay overview dashboard showing metrics, delivery throughput chart, and recent deliveries — mock data](docs/screenshots/overview.png)

### Deliveries Log (Mock Data)
![HookRelay deliveries table showing status badges and separate Retry and Total attempt columns — mock data](docs/screenshots/deliveries.png)

### Event Detail, Attempt Timeline & AI Error Insights (Mock Data)
![HookRelay event detail page with 8-attempt timeline, delivery metadata, plain-text Gemini failure summary, and similar failed events — mock data](docs/screenshots/event-detail.png)

## Architecture

```mermaid
flowchart LR
    Producer["Producer App"] -->|"POST /api/v1/events (X-API-Key, Idempotency-Key)"| API["FastAPI Web Service"]
    User["Developer Browser"] -->|"HTTPS"| UI["React + Vite Dashboard (Render Static Site)"]
    UI -->|"/api/* & /health proxy (JWT Auth)"| API

    API -->|"Rate limit (INCR/EXPIRE) & XADD"| Stream["Upstash Redis Stream (hookrelay:deliveries)"]
    API -->|"Persist events, logs, soft-delete checks"| Neon["Neon PostgreSQL + pgvector (Source of Truth)"]

    ZSet["Upstash Redis Sorted Set (hookrelay:retries)"] -->|"Due retries mover (ZRANGEBYSCORE + Lua ZREM/XADD)"| Stream
    Worker["Delivery Worker (embedded or standalone)"] -->|"XREADGROUP BLOCK 30000 / XAUTOCLAIM 60s / XACK"| Stream
    Worker -->|"Schedule backoff (ZADD)"| ZSet
    Worker -->|"Atomic claim/reclaim (60s), attempts & recovery sweep"| Neon
    Worker -->|"SSRF-safe HTTPS POST + HMAC-SHA256"| Receiver["Target Webhook Receiver"]

    API -.->|"Optional: sanitized error text only"| Gemini["Gemini API (google-genai)"]
```

### Event Delivery Lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending: Ingest (POST /api/v1/events) or Replay
    pending --> delivering: Worker atomic claim
    retrying --> delivering: Due retry moved from ZSET to Stream
    delivering --> delivering: Reclaimed if updated_at > 60s
    delivering --> delivered: HTTP 2xx
    delivering --> retrying: Error / non-2xx (retry_count < 8)
    delivering --> dead_letter: Error / non-2xx (retry_count >= 8)
    delivered --> pending: Manual replay (resets retry_count only)
    dead_letter --> pending: Manual replay (resets retry_count only)
```

## Features

- **Authentication & API keys**
  - User registration and login with Argon2id password hashing (`pwdlib[argon2]`) and HS256 JWT bearer tokens (30-minute default expiry).
  - Self-service API keys (`hr_live_...`, shown once at creation, stored only as SHA-256 hashes) with per-key rate limits and soft revocation (`revoked_at`).
- **Webhook endpoints**
  - Create, list, pause/resume, and update endpoints with SSRF URL validation and Fernet-encrypted HMAC signing secrets (`whsec_...`).
  - Soft delete (`deleted_at`, `is_active = false`) backed by `ON DELETE RESTRICT` so historical events and delivery logs stay intact while blocking new ingest and replays.
- **Event ingestion**
  - `POST /api/v1/events` authenticated by `X-API-Key`.
  - Optional `Idempotency-Key` deduplication enforced by a partial unique index `(user_id, idempotency_key)` (returns `202 Accepted` for new events, `200 OK` with `deduplicated: true` for repeats).
  - Atomic Redis fixed-window rate limiting (`INCR` + `EXPIRE NX` pipeline), returning `429 Too Many Requests` with `Retry-After`.
- **Reliable delivery worker**
  - Runs embedded inside FastAPI (`RUN_EMBEDDED_WORKER`) or standalone (`python -m app.worker.main`).
  - Consumes Upstash Redis Streams with `XREADGROUP` (30s blocking reads) and atomic PostgreSQL claim/reclaim (60s window).
  - Sends signed `POST` requests with `X-HookRelay-Event-Id`, `X-HookRelay-Event-Type`, `X-HookRelay-Delivery-Attempt`, and `X-HookRelay-Signature` (`t=<timestamp>,v1=<hex_hmac_sha256>`), plus a 10s per-request timeout.
  - **SSRF protection:** HTTPS-only in production, rejects non-global IPs (loopback, RFC1918, link-local/metadata, IPv6 ULA/mapped), pins the validated IP at the TCP layer (`PinnedNetworkBackend` / `PinnedAsyncTransport`) to stop DNS rebinding while preserving `Host` and TLS SNI, and validates manual redirects up to 3 hops.
- **Retries, dead-letter & crash recovery**
  - Exponential backoff with full jitter (`60s` base, `3600s` cap, `max_attempts = 8` per budget) before moving exhausted events to `dead_letter`.
  - Redis Sorted Set (`hookrelay:retries`) checked every 15s via a 1-command `ZRANGEBYSCORE`; due IDs move to the stream via an atomic Lua `ZREM` + `XADD` script.
  - Crash recovery via `XAUTOCLAIM` every 60s (matching the 60s DB claim timeout) and a PostgreSQL-to-Redis recovery sweep on worker startup and every 15 minutes (`900s`).
  - Manual replay (`POST /api/v1/events/{event_id}/replay`) resets `retry_count` to `0` while keeping `total_attempts` monotonic so `delivery_attempts.attempt_number` never collides.
- **AI error insights (optional, Phase 7)**
  - `POST /api/v1/events/{event_id}/summarize`: generates a plain-text failure summary via `gemini-3.5-flash-lite` (no Markdown, numbered steps on separate lines, matched to the latest delivery attempt's HTTP status, cached in `events.ai_summary`, replaceable with `?refresh=true`).
  - `GET /api/v1/events/{event_id}/similar`: finds top-K similar failed events owned by the same user using `gemini-embedding-001` (768 dimensions, L2-normalized) and a `pgvector` HNSW cosine-distance index (`idx_events_error_embedding`).
  - Sends **only sanitized error details** (never event payloads, secrets, API keys, or headers), with regex redaction for bearer tokens, JWTs, API keys, signing secrets, and credential-bearing URLs.
  - AI failures or missing configuration return `429`/`502`/`503` and never affect webhook delivery.
- **Developer dashboard**
  - Overview metrics & 5-minute throughput chart, filterable Deliveries table (separate **Retry** `retry_count/max_attempts` and **Total** `total_attempts` columns), Event Detail attempt timeline with one-click Replay and AI Error Insights, Send Test Event, Endpoints, and API Keys pages, plus dark/light theme toggle.

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend** | Python 3.11, FastAPI, Uvicorn, SQLAlchemy 2.0 (async) + `asyncpg`, Alembic, Pydantic v2 & `pydantic-settings`, `httpx` / `httpcore`, `pwdlib[argon2]`, PyJWT, `cryptography` (Fernet), `redis` (async) |
| **Database** | Neon PostgreSQL with `pgvector` (`VECTOR(768)` + HNSW cosine index) |
| **Queue & Retries** | Upstash Redis Streams (`hookrelay:deliveries`) + Sorted Set (`hookrelay:retries`) + Lua scripts |
| **AI** | `google-genai` (`gemini-3.5-flash-lite`, `gemini-embedding-001`) |
| **Frontend** | React 18, TypeScript 5.7, Vite 6, Tailwind CSS 3.4, TanStack Query v5, React Router v6, Recharts, Lucide React |
| **Testing & CI** | Pytest, `pytest-asyncio`, Ruff, Vitest, Testing Library, k6, GitHub Actions, SonarCloud |
| **Deployment** | Render (`render.yaml` Blueprint): Python web service (free, Singapore, embedded worker) + static site CDN with `/api/*` and `/health` rewrites |

## Repository Structure

```text
hookrelay/
├── .github/workflows/ci.yml   # Backend (Ruff + unit pytest) & Frontend (typecheck + build + Vitest)
├── backend/
│   ├── alembic/               # Async migrations (advisory lock safe on concurrent startup)
│   ├── app/
│   │   ├── api/v1/            # auth, api_keys, endpoints, events, ai routers
│   │   ├── core/              # config, security, ssrf, rate_limit
│   │   ├── db/                # async SQLAlchemy engine & session
│   │   ├── models/            # users, api_keys, endpoints, events, delivery_attempts
│   │   ├── schemas/           # Pydantic request/response schemas
│   │   ├── services/          # gemini_ai (sanitization, plain-text normalization, embeddings)
│   │   ├── worker/            # main, consumer, delivery (IP pinning), retry_scheduler
│   │   └── main.py            # FastAPI app, /livez, /health, optional embedded worker lifespan
│   ├── tests/                 # unit/ and integration/ suites
│   ├── pyproject.toml
│   ├── requirements.txt       # hash-locked runtime dependencies
│   └── requirements-dev.txt   # hash-locked dev dependencies
├── frontend/
│   ├── src/
│   │   ├── api/               # typed fetch client, mockData & mockHandlers
│   │   ├── components/        # layout & UI primitives
│   │   ├── pages/             # Landing, Login, Register, Overview, Deliveries, EventDetail, etc.
│   │   └── test/              # Vitest component & flow tests
│   ├── package.json
│   └── vite.config.ts         # proxies /api and /health to VITE_API_TARGET
├── loadtests/ingest.js        # free-tier-safe k6 smoke test script
├── docs/
│   ├── plan.md                # architecture & phased implementation plan
│   └── screenshots/           # dummy-data mock-mode UI screenshots
└── render.yaml                # Render Blueprint (no secrets committed)
```

## API Overview

Base path: `/api/v1` (except health probes).

- `GET /livez` — lightweight liveness probe (no DB or Redis calls)
- `GET /health` — checks PostgreSQL and Redis connectivity (`200` or `503`)
- `POST /api/v1/auth/register`, `POST /api/v1/auth/login` — account signup and JWT login
- `POST /api/v1/api-keys`, `GET /api/v1/api-keys`, `DELETE /api/v1/api-keys/{key_id}` — JWT-protected API key management
- `POST /api/v1/endpoints`, `GET /api/v1/endpoints`, `PATCH /api/v1/endpoints/{endpoint_id}`, `DELETE /api/v1/endpoints/{endpoint_id}` — JWT-protected endpoint CRUD and soft delete
- `POST /api/v1/events` — API-key-protected (`X-API-Key`) ingest with optional `Idempotency-Key`
- `GET /api/v1/events`, `GET /api/v1/events/{event_id}`, `POST /api/v1/events/{event_id}/replay` — JWT-protected delivery logs and manual replay
- `POST /api/v1/events/{event_id}/summarize`, `GET /api/v1/events/{event_id}/similar` — JWT-protected optional Gemini summary & `pgvector` similar-error search

## Local Setup

Prerequisites: Python 3.11+, Node.js 22 (or 20+), a Neon PostgreSQL database (with `pgvector` available), and an Upstash Redis database. No local Docker or WSL is required.

### 1. Clone and configure environment variables

Create a root `.env` file from `.env.example` (never commit `.env`) and populate the variables listed in [Environment Variables](#environment-variables) below.

### 2. Backend (API + Worker)

PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --only-binary :all: --require-hashes --no-deps -r backend\requirements.txt -r backend\requirements-dev.txt
cd backend
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

Run the delivery worker either:
- **Standalone** (second terminal in `backend/`): `python -m app.worker.main`
- **Embedded** inside FastAPI by enabling `RUN_EMBEDDED_WORKER` in your environment.

### 3. Frontend

```powershell
cd frontend
npm ci --ignore-scripts
npm run dev
```

Open `http://localhost:5173`. By default, Vite proxies `/api` and `/health` to the backend URL configured via `VITE_API_TARGET`. To preview the UI with dummy data and no backend, enable `VITE_USE_MOCK` in your frontend environment before running `npm run dev`.

## Environment Variables

Variable **names only** (never commit values or secrets).

### Backend (`.env` / Render Web Service)

| Name | Required | Purpose |
| :--- | :--- | :--- |
| `DATABASE_URL` | Yes | Neon PostgreSQL connection string |
| `REDIS_URL` | Yes | Upstash Redis TLS connection string |
| `JWT_SECRET_KEY` | Yes | Signing key for JWT access tokens |
| `JWT_ALGORITHM` | No | JWT signing algorithm |
| `JWT_EXPIRE_MINUTES` | No | JWT access token lifetime in minutes |
| `FERNET_KEY` | Yes | Symmetric key encrypting webhook signing secrets at rest |
| `ALLOW_HTTP_WEBHOOKS` | No | Permit non-HTTPS target URLs outside production only |
| `ENVIRONMENT` | No | Runtime environment selector |
| `RUN_EMBEDDED_WORKER` | No | Start the delivery worker inside FastAPI's lifespan |
| `REDIS_STREAM_KEY` | No | Redis Stream key for queued deliveries |
| `REDIS_CONSUMER_GROUP` | No | Redis Streams consumer group name |
| `REDIS_RETRY_ZSET_KEY` | No | Redis Sorted Set key for scheduled retries |
| `REDIS_STREAM_MAXLEN` | No | Approximate max length for stream trimming |
| `DELIVERY_TIMEOUT_SECONDS` | No | Per-request outbound webhook HTTP timeout |
| `DELIVERY_MAX_REDIRECTS` | No | Max validated redirect hops per delivery |
| `WORKER_MAX_CONCURRENCY` | No | Max concurrent outbound deliveries per worker |
| `WORKER_BLOCK_MS` | No | Redis `XREADGROUP` block duration |
| `WORKER_CLAIM_TIMEOUT_SECONDS` | No | Stale `delivering` reclaim window in PostgreSQL |
| `RETRY_BASE_SECONDS` | No | Exponential backoff base delay |
| `RETRY_CAP_SECONDS` | No | Exponential backoff maximum delay cap |
| `RETRY_CHECK_INTERVAL_SECONDS` | No | Interval between retry ZSET checks |
| `RETRY_BATCH_SIZE` | No | Max due retries moved per check |
| `XAUTOCLAIM_INTERVAL_SECONDS` | No | Interval between Redis `XAUTOCLAIM` sweeps |
| `XAUTOCLAIM_IDLE_MS` | No | Min idle time before `XAUTOCLAIM` reclaims a PEL entry |
| `RECOVERY_SWEEP_INTERVAL_SECONDS` | No | Interval between DB-to-Redis reconciliation sweeps |
| `GEMINI_API_KEY` | No | Optional Gemini API key for failure summaries and embeddings |
| `GEMINI_SUMMARY_MODEL` | No | Gemini model for failure summaries |
| `GEMINI_EMBEDDING_MODEL` | No | Gemini model for error embeddings |
| `GEMINI_EMBEDDING_DIMENSIONS` | No | Vector embedding dimensionality |
| `GEMINI_TIMEOUT_SECONDS` | No | Timeout for Gemini API calls |

### Frontend (`frontend/.env` / Render Static Site)

| Name | Required | Purpose |
| :--- | :--- | :--- |
| `VITE_USE_MOCK` | No | Toggle in-memory mock handlers instead of calling the live API |
| `VITE_API_TARGET` | No | Backend origin used by the Vite dev proxy for `/api` and `/health` |

### Load Test (`loadtests/ingest.js`)

| Name | Required | Purpose |
| :--- | :--- | :--- |
| `BASE_URL` | No | Target API or frontend-proxied base URL |
| `API_KEY` | Yes | Ingest API key (`X-API-Key`) for a dummy test account |
| `ENDPOINT_ID` | Yes | Target webhook endpoint UUID for dummy events |
| `VUS` | No | Virtual user count |
| `ITERATIONS` | No | Iterations per virtual user |

## How to Test

### Backend

```powershell
cd backend
ruff check .
python -m pytest tests/unit -v     # CI check (no external DB/Redis needed)
python -m pytest -v                # Full unit + live integration suite (requires Neon + Upstash)
```

Latest verified local full-suite run (commit `b936d2d`, merged in PR #19):
- `ruff check app tests` — `All checks passed!`
- `pytest -v` — **`103 passed in 176.19s (0:02:56)`**

### Frontend

```powershell
cd frontend
npm ci --ignore-scripts
npm run typecheck
npm run build
npm test
```

Latest verified local run (commit `b936d2d`, merged in PR #19):
- `npm run typecheck` and `npm run build` — passed
- `npm test` — **`Test Files 5 passed (5)`**, **`Tests 12 passed (12)`**

### CI & Code Quality

Every PR to `main` runs GitHub Actions (`.github/workflows/ci.yml`) for both **Backend Lint & Unit Tests** and **Frontend Typecheck, Build & Tests**, plus **SonarCloud Code Analysis**.

## k6 Smoke Test Results

Small, free-tier-safe ingest smoke test (`loadtests/ingest.js`: 2 VUs, 20 shared iterations against the live Render deployment via dummy data; `21` total HTTP requests including `/livez`):

```powershell
k6 run -e BASE_URL=https://hookrelay-web.onrender.com -e API_KEY=<dummy-key> -e ENDPOINT_ID=<dummy-endpoint-id> loadtests/ingest.js
```

### Verified Output (2026-12-31)

| Metric | Result |
| :--- | :--- |
| Checks (`livez 200`, `ingest 202`, `status == pending`) | **41 / 41 passed (100.00%)** |
| `http_req_failed` | **0.00% (0 / 21)** *(threshold: `< 5%`)* |
| `http_reqs` | 21 (`2.17/s`) |
| `http_req_duration` | `avg=666.97ms`, `min=145.77ms`, `med=653.34ms`, `p(90)=900.62ms`, `p(95)=1.12s`, `max=1.49s` *(threshold: `p(95) < 2000ms`)* |
| `iteration_duration` | `avg=908.14ms`, `min=525.1ms`, `med=932.95ms`, `p(90)=1.12s`, `p(95)=1.34s`, `max=1.7s` |
| Network | `18 kB` received, `10 kB` sent |
| Total duration | `9.7s` |

### Cold-Start Wake-Up Measurement (after ~20 min idle)

```text
START_UTC: 2026-12-31T06:36:22.9111133Z
COLD_FRONTEND_HEALTH_ERR: elapsed_s=1.23 msg=The request was aborted: The connection was closed unexpectedly.
WARM_BACKEND_LIVEZ: status=200 elapsed_s=32.68 body={"status":"ok"}
WARM_FRONTEND_HEALTH: status=200 elapsed_s=1.49 body={"status":"ok","postgres":"ok","redis":"ok"}
```

Total wake-up time was **~33.9s** (`1.23s` initial reset + `32.68s` `/livez` wake-up), and warm `/health` through the frontend proxy responded `200` in **`1.49s`**.

## Key Design Decisions

| Decision | Why |
| :--- | :--- |
| **Neon PostgreSQL + `pgvector`** | Permanent free tier with concurrent writes and vector search in one database (no separate vector DB; avoids Render Free Postgres expiration). |
| **Upstash Redis Streams + Sorted Set** | `XREADGROUP BLOCK 30000` and 1-command `ZRANGEBYSCORE` retry checks (calling Lua `ZREM` + `XADD` only when due) avoid tight PostgreSQL polling so Neon can scale to zero. |
| **PostgreSQL as source of truth** | A recovery sweep runs at worker startup and every 15 minutes (`900s`) to reconcile stuck `pending`/`delivering` rows and rebuild missing ZSET retry entries after Redis restarts or crashes. |
| **Soft-deleted endpoints** | `deleted_at` + `ON DELETE RESTRICT` keeps historical `events`, `delivery_attempts`, and `pgvector` embeddings intact while blocking new ingest and replays. |
| **Separate `retry_count` & `total_attempts`** | Manual replay resets only `retry_count` (fresh 8-attempt budget) while `total_attempts` stays monotonic, preventing collisions on `UNIQUE (event_id, attempt_number)`. |
| **IP pinning & manual redirects** | Custom `httpcore` backend pins the validated public IP per hop (`follow_redirects=False`, max 3 hops) to mitigate DNS rebinding and redirect-based SSRF. |
| **Advisory-locked Alembic startup** | `backend/alembic/env.py` uses `pg_advisory_xact_lock` so migrations run safely from Render's free-tier `startCommand` (no paid pre-deploy hook needed). |
| **Sanitized plain-text AI summaries** | Only redacted error details go to Gemini (`store=False`); Markdown is stripped and numbered steps are normalized onto lines rendered safely with `whitespace-pre-line` (no `dangerouslySetInnerHTML`). |
| **Embedded worker on free tier** | Render offers no free background workers, so `RUN_EMBEDDED_WORKER` runs the worker inside FastAPI's lifespan for the demo while keeping `app/worker/main.py` standalone for production scaling. |

## Limitations

- **Free-tier sleep:** Render Free sleeps after 15 minutes of inactivity, which pauses the embedded delivery worker until the next HTTP request wakes it (~34s measured cold start; the very first proxied request while asleep can drop before retry). Neon scales to zero after 5 minutes idle.
- **At-least-once delivery:** If a worker crashes after a receiver accepts a webhook but before PostgreSQL commits the outcome, `XAUTOCLAIM` or the recovery sweep will re-deliver the event. Receivers should deduplicate using `X-HookRelay-Event-Id` and `X-HookRelay-Delivery-Attempt`.
- **Upstash free-tier command budget:** A 24/7 continuous worker consumes an estimated ~302K (30-day) to ~312K (31-day) idle commands/month against Upstash's 500K/month cap (`XREADGROUP BLOCK 30000` + `ZRANGEBYSCORE` every 15s + `XAUTOCLAIM` every 60s), leaving ~188K–198K commands/month for active traffic (much less when Render sleeps while idle).
- **No teams or shared accounts:** Multiple users can register independently with isolated API keys, endpoints, and events, but there are no teams, organizations, shared accounts, RBAC, billing, custom domains, or custom per-endpoint retry schedules.
- **Small smoke test only:** The k6 results above reflect a 20-event free-tier-safe smoke test, not sustained high-throughput benchmarking.
- **Optional AI dependency:** Gemini free-tier rate limits or outages surface as `429`/`502`/`503` on AI endpoints (never blocking webhook delivery).
- **No local Docker/WSL:** Development targets Windows 11 directly with managed cloud Neon and Upstash instances.

## Author

**Sujay M** — [LinkedIn](https://www.linkedin.com/in/sujay-m-cs/)
