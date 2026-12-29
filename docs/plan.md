# HookRelay — Architecture & Implementation Plan (Phase 0)

> **Status:** Phase 0 (Planning)  
> **Target Stack:** Python, FastAPI, SQLAlchemy 2.0 (async), Alembic, Neon PostgreSQL (`pgvector`), Upstash Redis Streams + Sorted Set, React, TypeScript, Vite, Tailwind CSS, Pytest, Playwright, k6, GitHub Actions, Render.

---

## 1. Problem and Scope

### Problem
When an application sends webhooks directly inside an HTTP request handler, slow or failing receiver servers block the sender, drop events on network blips, or overwhelm receivers during traffic spikes. Receivers also need a way to verify that a webhook actually came from the sender and was not tampered with.

**HookRelay** is a reliable webhook delivery and monitoring platform. Producers send events to HookRelay's ingest API; HookRelay persists the event, enforces per-API-key rate limits and idempotency, queues delivery asynchronously via Redis Streams, signs payloads with HMAC-SHA256, protects against SSRF attacks, retries failures via a Redis Sorted Set with exponential backoff and jitter (keeping PostgreSQL as the source of truth), moves exhausted events to a dead-letter state, and provides a dashboard for inspecting delivery logs, soft-deleting endpoints without losing history, replaying events, and (in Phase 7) summarizing failures and searching similar errors with Gemini and `pgvector`.

### Scope (In-Scope for MVP)
- User registration and login (JWT) + self-service hashed API key management
- CRUD management of webhook target endpoints with soft delete (`deleted_at`) so historical delivery logs remain intact
- Event ingestion API (`POST /api/v1/events`) with `Idempotency-Key` deduplication and per-key Redis rate limiting
- Asynchronous worker consuming Upstash Redis Streams (`XREADGROUP BLOCK 30000`) with atomic DB claim/reclaim (60s), HMAC-SHA256 signatures, timeouts, and SSRF-safe HTTP delivery (including redirect validation)
- Exponential backoff with jitter (60s base, 1h cap, 8 attempts) scheduled in a Redis Sorted Set with PostgreSQL source of truth, dead-letter status, and crash recovery (`XAUTOCLAIM` 60s + startup/15-minute DB recovery sweep)
- Delivery attempt logs (with monotonic `attempt_number` across replays), manual replay (resets retry budget only), and a React + Tailwind dashboard
- Automated tests (Pytest, Playwright, k6), GitHub Actions CI, and Render deployment
- Phase 7 AI: Gemini failure summaries and `pgvector` similar-error search

### Out of Scope (Explicitly Excluded to Keep It Simple)
- Multi-tenant organizations, teams, or RBAC (each user owns their own API keys, endpoints, and events)
- Custom per-endpoint retry schedules or payload transformations
- Inbound webhook proxying, billing, or custom domains
- Local Docker or WSL (development targets Windows 11 with managed cloud Neon + Upstash)

---

## 2. Architecture Diagram

```mermaid
flowchart LR
    Producer["Producer App"] -->|"POST /api/v1/events (X-API-Key, Idempotency-Key)"| API["FastAPI Web Service"]
    User["Developer Browser"] -->|"HTTPS"| UI["React + Vite + Tailwind Dashboard"]
    UI -->|"JWT Auth REST API"| API

    API -->|"Rate Limit (INCR/EXPIRE) & XADD"| Stream["Upstash Redis Stream (hookrelay:deliveries)"]
    API -->|"Persist Event, Soft-Delete Check, Logs"| Neon["Neon PostgreSQL + pgvector (Source of Truth)"]

    ZSet["Upstash Redis Sorted Set (hookrelay:retries)"] -->|"Due Retries Mover (ZRANGEBYSCORE + Lua ZREM/XADD)"| Stream
    Worker["Delivery Worker (XREADGROUP BLOCK 30000 / XAUTOCLAIM 60s)"] -->|"Consume & XACK"| Stream
    Worker -->|"Schedule Backoff (ZADD)"| ZSet
    Worker -->|"Atomic Claim/Reclaim (60s), Attempts, Status"| Neon
    Worker -->|"Startup & 15-min Recovery Sweep"| Neon
    Worker -->|"SSRF-Safe HTTPS POST + HMAC-SHA256"| Receiver["Target Webhook Receiver"]

    API -->|"Phase 7: Summarize & Embed Errors"| Gemini["Gemini API (google-genai)"]
```

---

## 3. Database Schema (Neon PostgreSQL)

Extension required (enabled in migration):
```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

### 3.1 `users`
| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `email` | `TEXT` | `NOT NULL UNIQUE` | Lowercased on write |
| `password_hash` | `TEXT` | `NOT NULL` | Argon2id hash |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

### 3.2 `api_keys`
| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `user_id` | `UUID` | `NOT NULL REFERENCES users(id) ON DELETE CASCADE` | Owner |
| `name` | `TEXT` | `NOT NULL` | Human label |
| `key_prefix` | `TEXT` | `NOT NULL` | First 12 chars (e.g. `hr_live_a1b2`) for UI display |
| `key_hash` | `TEXT` | `NOT NULL UNIQUE` | SHA-256 hex digest of full key |
| `rate_limit_per_min` | `INT` | `NOT NULL DEFAULT 60` | Requests/min cap |
| `revoked_at` | `TIMESTAMPTZ` | `NULL` | Non-null means revoked |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

- **Indexes:** `idx_api_keys_user_id (user_id)`, `uq_api_keys_key_hash UNIQUE (key_hash)`.

### 3.3 `endpoints`
| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `user_id` | `UUID` | `NOT NULL REFERENCES users(id) ON DELETE CASCADE` | Owner |
| `url` | `TEXT` | `NOT NULL` | Validated HTTPS URL (HTTP allowed in local dev) |
| `description` | `TEXT` | `NULL` | Optional label |
| `signing_secret_enc` | `TEXT` | `NOT NULL` | Fernet-encrypted HMAC secret |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT true` | Inactive endpoints reject new events |
| `deleted_at` | `TIMESTAMPTZ` | `NULL` | Non-null means soft-deleted; preserves event history |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

- **Indexes:** `idx_endpoints_user_active (user_id, is_active) WHERE deleted_at IS NULL`.

### 3.4 `events`
| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `user_id` | `UUID` | `NOT NULL REFERENCES users(id) ON DELETE CASCADE` | Denormalized for fast tenant queries |
| `endpoint_id` | `UUID` | `NOT NULL REFERENCES endpoints(id) ON DELETE RESTRICT` | Prevents accidental cascade deletion of history |
| `event_type` | `TEXT` | `NOT NULL` | e.g. `invoice.paid` |
| `idempotency_key` | `TEXT` | `NULL` | Client-supplied dedup key |
| `payload` | `JSONB` | `NOT NULL` | Event JSON body |
| `status` | `TEXT` | `NOT NULL DEFAULT 'pending'` | `pending`, `delivering`, `delivered`, `retrying`, `dead_letter` |
| `retry_count` | `INT` | `NOT NULL DEFAULT 0` | Attempts used in current retry budget; reset to `0` on replay |
| `total_attempts` | `INT` | `NOT NULL DEFAULT 0` | Lifetime attempts across replays; never reset |
| `max_attempts` | `INT` | `NOT NULL DEFAULT 8` | Max attempts per budget before `dead_letter` |
| `next_retry_at` | `TIMESTAMPTZ` | `NULL` | Source-of-truth scheduled time for next retry |
| `last_error` | `TEXT` | `NULL` | Latest failure summary/status |
| `ai_summary` | `TEXT` | `NULL` | Phase 7: Gemini failure explanation |
| `error_embedding` | `VECTOR(768)` | `NULL` | Phase 7: `gemini-embedding-001` (`output_dimensionality=768`) |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Updated on atomic claim (`delivering` reclaim threshold: 60s) |

- **Unique Constraints:**
  - `uq_events_user_idempotency`: `CREATE UNIQUE INDEX uq_events_user_idempotency ON events (user_id, idempotency_key) WHERE idempotency_key IS NOT NULL;`
- **Indexes:**
  - `idx_events_user_status_created (user_id, status, created_at DESC)` — dashboard filtering & pagination
  - `idx_events_retry_due (status, next_retry_at) WHERE status = 'retrying'` — 15-min/startup DB recovery sweep for overdue retries
  - `idx_events_pending_stuck (status, updated_at) WHERE status IN ('pending', 'delivering')` — 15-min/startup DB recovery sweep & stale claim checks
  - `idx_events_error_embedding` (Phase 7): `CREATE INDEX idx_events_error_embedding ON events USING hnsw (error_embedding vector_cosine_ops);`

### 3.5 `delivery_attempts`
| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `event_id` | `UUID` | `NOT NULL REFERENCES events(id) ON DELETE CASCADE` | Parent event |
| `attempt_number` | `INT` | `NOT NULL` | Monotonically increasing lifetime counter (`total_attempts + 1`); keeps increasing across replays |
| `request_headers` | `JSONB` | `NOT NULL` | Sent headers (excluding raw secret) |
| `response_status` | `INT` | `NULL` | HTTP status code if received |
| `response_body_snippet` | `TEXT` | `NULL` | Truncated to 2,048 chars |
| `error_message` | `TEXT` | `NULL` | Timeout, DNS, SSRF, or connection error |
| `duration_ms` | `INT` | `NULL` | Round-trip latency |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

- **Unique Constraints:** `uq_attempts_event_num UNIQUE (event_id, attempt_number)`.
- **Indexes:** `idx_attempts_event_id (event_id, attempt_number)`.

---

## 4. API Endpoints

Base path: `/api/v1` (except `/health`).

### 4.1 Auth & API Keys (JWT-protected except register/login)
- `POST /api/v1/auth/register`
  - Request: `{"email": "dev@example.com", "password": "strong-password-123"}`
  - Response `201`: `{"id": "uuid", "email": "dev@example.com", "created_at": "..."}`
  - Error `409`: `{"detail": "Email already registered"}`
- `POST /api/v1/auth/login`
  - Request: `{"email": "dev@example.com", "password": "strong-password-123"}`
  - Response `200`: `{"access_token": "eyJ...", "token_type": "bearer"}`
  - Error `401`: `{"detail": "Invalid email or password"}`
- `POST /api/v1/api-keys` (JWT)
  - Request: `{"name": "prod-backend", "rate_limit_per_min": 60}`
  - Response `201`: `{"id": "uuid", "name": "prod-backend", "key_prefix": "hr_live_a1b2", "api_key": "hr_live_a1b2...", "rate_limit_per_min": 60}` *(raw key shown once)*
- `GET /api/v1/api-keys` (JWT) -> `200`: list of keys without `api_key` or `key_hash`.
- `DELETE /api/v1/api-keys/{key_id}` (JWT) -> `204 No Content` (sets `revoked_at`).

### 4.2 Webhook Endpoints (JWT-protected)
- `POST /api/v1/endpoints`
  - Request: `{"url": "https://receiver.example.com/webhooks", "description": "Billing hook"}`
  - Response `201`: `{"id": "uuid", "url": "...", "description": "...", "is_active": true, "signing_secret": "whsec_..."}` *(secret shown on create/rotate)*
  - Error `422`: `{"detail": "Endpoint URL blocked by SSRF policy"}`
- `GET /api/v1/endpoints` -> `200`: list of active/paused non-deleted endpoints (`deleted_at IS NULL`, secret masked).
- `PATCH /api/v1/endpoints/{endpoint_id}` -> `200`: update `url`, `description`, or `is_active` (`404` if soft-deleted).
- `DELETE /api/v1/endpoints/{endpoint_id}` -> `204 No Content`: **soft-deletes** endpoint (`deleted_at = now()`, `is_active = false`) so existing `events` and `delivery_attempts` remain queryable in delivery logs.

### 4.3 Event Ingest (API-Key protected: `X-API-Key: hr_live_...`)
- `POST /api/v1/events`
  - Headers: `X-API-Key: hr_live_...`, optional `Idempotency-Key: evt_12345`
  - Request:
    ```json
    {
      "endpoint_id": "550e8400-e29b-41d4-a716-446655440000",
      "event_type": "invoice.paid",
      "payload": {"invoice_id": "inv_99", "amount_cents": 2500}
    }
    ```
  - Response `202 Accepted` (new event) or `200 OK` (idempotent replay):
    ```json
    {
      "id": "7b8f...",
      "status": "pending",
      "idempotency_key": "evt_12345",
      "deduplicated": false
    }
    ```
  - Error `401`: `{"detail": "Invalid or revoked API key"}`
  - Error `404`: `{"detail": "Endpoint not found, inactive, or deleted"}`
  - Error `429` (with `Retry-After` header): `{"detail": "Rate limit exceeded"}`

### 4.4 Delivery Logs, Replay & AI (JWT-protected)
- `GET /api/v1/events?status=dead_letter&endpoint_id=...&limit=20&offset=0` -> `200`: paginated event summaries (includes events for soft-deleted endpoints, with `endpoint_deleted` flag).
- `GET /api/v1/events/{event_id}` -> `200`: event details (`retry_count`, `total_attempts`, `max_attempts`) + ordered `delivery_attempts`.
- `POST /api/v1/events/{event_id}/replay`
  - Resets `retry_count = 0`, sets `status = 'pending'`, `next_retry_at = NULL`, preserves `total_attempts` so `attempt_number` continues incrementing, and enqueues to `hookrelay:deliveries`.
  - Response `202`: `{"id": "7b8f...", "status": "pending", "retry_count": 0, "total_attempts": 8}`
  - Error `409`: `{"detail": "Event is currently delivering"}` or `{"detail": "Cannot replay event for a deleted endpoint"}`
- `POST /api/v1/events/{event_id}/summarize` (Phase 7) -> `200`: `{"event_id": "...", "ai_summary": "..."}`
- `GET /api/v1/events/{event_id}/similar` (Phase 7) -> `200`: top-5 similar failed events by cosine similarity.
- `GET /health` -> `200`: `{"status": "ok", "postgres": "ok", "redis": "ok"}` (or `503` if degraded).

---

## 5. Delivery Flow & Status Transitions

```mermaid
stateDiagram-v2
    [*] --> pending: POST /api/v1/events or Replay
    pending --> delivering: Worker atomic claim
    retrying --> delivering: Due retry moved to stream and claimed
    delivering --> delivering: Reclaimed atomically if updated_at older than 60s
    delivering --> delivered: HTTP 2xx
    delivering --> retrying: Error or non-2xx (retry_count < 8)
    delivering --> dead_letter: Error or non-2xx (retry_count >= 8)
    retrying --> pending: 15-min DB sweep if missing from ZSET
    delivered --> pending: Manual replay (resets retry_count to 0)
    dead_letter --> pending: Manual replay (resets retry_count to 0)
```

### Delivery Sequence
1. API validates `X-API-Key` (SHA-256 lookup, not revoked) and checks Redis fixed-window rate limit.
2. API verifies the target endpoint exists with `is_active = true AND deleted_at IS NULL`, then checks `(user_id, idempotency_key)`. If found, returns `200 OK` with `deduplicated: true`.
3. API inserts `events` row (`status = 'pending'`, `retry_count = 0`, `total_attempts = 0`, `max_attempts = 8`) and calls `XADD hookrelay:deliveries * event_id <uuid>`.
4. Worker reads from consumer group using 30-second blocking reads:
   `XREADGROUP GROUP workers <consumer_id> COUNT 10 BLOCK 30000 STREAMS hookrelay:deliveries >`.
5. Worker executes an **atomic claim** in PostgreSQL:
   ```sql
   UPDATE events
   SET status = 'delivering', updated_at = now()
   WHERE id = :id
     AND (
       status IN ('pending', 'retrying')
       OR (status = 'delivering' AND updated_at < now() - interval '60 seconds')
     )
   RETURNING id, endpoint_id, event_type, payload, retry_count, total_attempts, max_attempts, updated_at;
   ```
   If 0 rows are returned, the worker checks `SELECT status FROM events WHERE id = :id`:
   - **Missing or finished (`None`, `'delivered'`, `'dead_letter'`):** call `XACK` and skip so obsolete entries do not linger in the PEL.
   - **Still `'delivering'` (fresh `updated_at` within 60s):** **do not `XACK`**; skip processing and leave the entry in the PEL for the next `XAUTOCLAIM` in case the active worker crashes before finishing.
6. Worker decrypts endpoint secret, runs SSRF validation on URL (and any redirect hops), builds HMAC-SHA256 signature (`X-HookRelay-Delivery-Attempt: <total_attempts + 1>`), and sends HTTP `POST` with a `10s` per-request timeout (worst-case redirect chain <= 40s, well under the 60s reclaim window).
7. Worker commits the outcome using optimistic check `AND status = 'delivering' AND updated_at = :claim_ts` (preventing a stale slow worker from overwriting a reclaimed delivery):
   - Inserts `delivery_attempts` with `attempt_number = total_attempts + 1`.
   - Increments both `total_attempts` and `retry_count` by `1`.
   - `2xx`: `status = 'delivered'`, `next_retry_at = NULL`, `XACK`.
   - Failure (`4xx`/`5xx`/timeout/network/SSRF) & new `retry_count < max_attempts`: computes `next_retry_at = now() + backoff`, commits `status = 'retrying'`, schedules `ZADD hookrelay:retries <next_retry_epoch> <event_id>`, then calls `XACK`.
   - Failure & new `retry_count >= max_attempts`: commits `status = 'dead_letter'`, `next_retry_at = NULL`, then calls `XACK`.

---

## 6. Retry Schedule & Crash Recovery

### Retry Schedule (Exponential Backoff with Full Jitter)
Formula:
`delay_seconds = random.uniform(0, min(CAP_SECONDS, BASE_SECONDS * (2 ** (retry_count - 1))))`
With `BASE_SECONDS = 60`, `CAP_SECONDS = 3600` (1 hour), `max_attempts = 8`:
- Attempt 1 fails (`retry_count = 1 < 8`) -> retry in `0..60s` (up to 1 min)
- Attempt 2 fails (`retry_count = 2 < 8`) -> retry in `0..120s` (up to 2 min)
- Attempt 3 fails (`retry_count = 3 < 8`) -> retry in `0..240s` (up to 4 min)
- Attempt 4 fails (`retry_count = 4 < 8`) -> retry in `0..480s` (up to 8 min)
- Attempt 5 fails (`retry_count = 5 < 8`) -> retry in `0..960s` (up to 16 min)
- Attempt 6 fails (`retry_count = 6 < 8`) -> retry in `0..1920s` (up to 32 min)
- Attempt 7 fails (`retry_count = 7 < 8`) -> retry in `0..3600s` (capped at 1 hour; raw `60 * 64 = 3840s`)
- Attempt 8 fails (`retry_count = 8 >= 8`) -> `dead_letter` (budget exhausted)

Full jitter prevents thundering-herd spikes when a downed receiver recovers. On manual **Replay**, `retry_count` resets to `0` (fresh 8-attempt budget), while `total_attempts` is preserved so `delivery_attempts.attempt_number` keeps increasing (`9, 10, ...`).

### Moving Due Retries from Redis Sorted Set to Stream
PostgreSQL (`events.status = 'retrying'`, `events.next_retry_at`) is the **source of truth**; Redis Sorted Set `hookrelay:retries` (score = Unix epoch seconds of `next_retry_at`, member = `event_id`) is the **low-latency scheduling index**.

Every **15 seconds**, the retry mover loop runs:
1. Executes a 1-command check: `ZRANGEBYSCORE hookrelay:retries -inf <now_epoch> LIMIT 0 50`.
2. If empty, sleeps 15s (costing only **1 Redis command**).
3. If due `event_id`s are returned, runs an **atomic Redis Lua script (`EVALSHA`)** with those candidate IDs:
   - For each `event_id`, checks `if redis.call('ZREM', KEYS[1], id) == 1`
   - Only if `ZREM` succeeded (preventing duplicate enqueues if two workers race), runs `redis.call('XADD', KEYS[2], '*', 'event_id', id)`.
4. Workers pick up the re-queued `event_id` via `XREADGROUP`, claim the `retrying` row atomically in Postgres, and execute the next attempt.

### Lost & Stuck Job Recovery
1. **Worker crash mid-delivery (`XAUTOCLAIM` 60s + Atomic Reclaim 60s):**
   Because the worker only calls `XACK` *after* committing the attempt and next status to Postgres—or when a 0-row claim finds a missing or finished (`delivered`/`dead_letter`) event, whereas a fresh `delivering` event is left unacknowledged in the PEL for the next `XAUTOCLAIM`—a crashed worker leaves the message in the Redis Pending Entries List (PEL). Every **60 seconds**, a recovery loop runs `XAUTOCLAIM hookrelay:deliveries workers <consumer_id> 60000 0-0 COUNT 10`, matching the **60-second** `updated_at` stale-`delivering` reclaim window in PostgreSQL.
2. **Startup & 15-Minute DB Recovery Sweep (Postgres Source-of-Truth Reconciliation):**
   Instead of polling Neon every 30–60s (which breaks scale-to-zero), a DB recovery sweep runs **once at worker startup** and **every 15 minutes (`900s`)** to catch any gaps caused by an API crash before `XADD`, a worker crash between Postgres commit and `ZADD`, or Redis data loss:
   - `status = 'pending' AND updated_at < now() - interval '60 seconds'` -> re-push via `XADD`.
   - `status = 'delivering' AND updated_at < now() - interval '60 seconds'` -> re-push via `XADD` (next worker reclaims atomically).
   - `status = 'retrying' AND next_retry_at <= now()` -> re-push via `XADD` (if missing from `hookrelay:retries` or overdue).
   - `status = 'retrying' AND next_retry_at > now()` -> ensure present in `hookrelay:retries` via `ZADD` (self-heals ZSET after Redis restart).
3. **At-least-once receiver deduplication:** Every delivery includes `X-HookRelay-Event-Id` and `X-HookRelay-Delivery-Attempt` headers so receivers can deduplicate rare duplicate deliveries after a crash.

---

## 7. Security Design

- **Password Storage:** `argon2id` via `pwdlib[argon2]`.
- **Dashboard Auth:** Short-lived JWT (`HS256`, 30-minute expiry) signed with `JWT_SECRET_KEY`.
- **API Keys:** Generated as `hr_live_<32_hex_chars>` (`secrets.token_hex(16)`). Only the SHA-256 hash (`key_hash`) is stored; raw key is returned once at creation.
- **Endpoint Secrets:** Generated as `whsec_<32_hex_chars>`, encrypted at rest using `Fernet` (`FERNET_KEY`), decrypted only in worker memory.
- **Webhook Payload Signing:**
  - Header: `X-HookRelay-Signature: t=<unix_timestamp>,v1=<hex_hmac_sha256>`
  - Signed string: `f"{timestamp}.{raw_json_body}"` using endpoint's secret. Prevents tampering and replay attacks (receivers can reject timestamps older than e.g. 5 minutes).
- **SSRF Protection (including Redirects & DNS Rebinding):**
  1. Scheme allowlist: `https` only in production (`http` optionally allowed in local dev via config flag).
  2. DNS resolution before connect: resolve hostname with `socket.getaddrinfo`; reject if any resolved IP is non-global (`not ip.is_global`, covering loopback `127.0.0.0/8`, RFC1918 private, link-local/cloud metadata `169.254.0.0/16`, multicast, reserved, IPv6 `::1`, `fc00::/7`, `fe80::/10`).
  3. **DNS Rebinding Defense:** Pin the validated IP when opening the TCP/TLS connection (custom `httpx` transport or `socket` override with original `Host` header + TLS SNI) so a TTL=0 DNS record cannot swap to `127.0.0.1` between validation and connect.
  4. **Redirect Defense:** Set `follow_redirects=False` on `httpx.AsyncClient`. Handle `301/302/303/307/308` manually up to 3 hops, re-running full URL + DNS + IP validation on every `Location` header before following.
- **Rate Limiting:** Atomic Redis `INCR` + `EXPIRE 60` per `api_key_id` per minute window, returning `429 Too Many Requests` + `Retry-After`.

---

## 8. Folder Structure

```text
hookrelay/
├── .github/
│   └── workflows/
│       └── ci.yml
├── docs/
│   └── plan.md
├── backend/
│   ├── alembic/
│   │   ├── env.py
│   │   └── versions/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py              # FastAPI app + optional embedded worker lifespan
│   │   ├── core/
│   │   │   ├── config.py        # Pydantic Settings
│   │   │   ├── security.py      # Argon2, JWT, SHA-256 API keys, Fernet, HMAC
│   │   │   ├── ssrf.py          # URL, DNS, IP pinning, redirect validator
│   │   │   └── rate_limit.py    # Upstash Redis rate limiter
│   │   ├── db/
│   │   │   ├── session.py       # Async SQLAlchemy engine & session
│   │   │   └── base.py
│   │   ├── models/              # SQLAlchemy ORM models
│   │   ├── schemas/             # Pydantic request/response schemas
│   │   ├── api/
│   │   │   ├── deps.py          # JWT & API-key dependencies
│   │   │   └── v1/
│   │   │       ├── auth.py
│   │   │       ├── api_keys.py
│   │   │       ├── endpoints.py
│   │   │       ├── events.py
│   │   │       └── ai.py        # Phase 7
│   │   ├── services/            # Business logic (ingest, replay, gemini_ai)
│   │   └── worker/
│   │       ├── main.py          # Standalone worker entrypoint (python -m app.worker.main)
│   │       ├── consumer.py      # Redis Streams XREADGROUP BLOCK 30000 + XAUTOCLAIM 60s
│   │       └── retry_scheduler.py # Redis ZSET -> Stream Lua mover + startup/15-min DB sweep
│   ├── tests/
│   │   ├── unit/
│   │   └── integration/
│   ├── alembic.ini
│   ├── pyproject.toml
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/                 # Typed fetch client
│   │   ├── components/
│   │   ├── pages/
│   │   ├── App.tsx
│   │   └── main.tsx
│   ├── tests/                   # Playwright E2E specs
│   ├── package.json
│   └── vite.config.ts
├── loadtests/
│   └── ingest.js                # k6 load test script
├── render.yaml
└── README.md
```

---

## 9. Tradeoffs: Choices Made & Alternatives Rejected

| Decision | Chosen | Rejected | Why |
|---|---|---|---|
| **Database** | Neon PostgreSQL + `pgvector` | SQLite; Render Free Postgres | SQLite lacks concurrent writes and `pgvector`. Render Free Postgres expires after 30 days. Neon has a permanent free tier with `pgvector` built in. |
| **Queue** | Upstash Redis Streams | Postgres-only `SKIP LOCKED` polling; Celery + RabbitMQ | Polling Postgres every few seconds prevents Neon from scaling to zero and burns its 100 CU-hour/mo limit. RabbitMQ has no free managed tier and requires Docker locally. |
| **Retry Scheduling** | Redis Sorted Set (`hookrelay:retries`) + Postgres source of truth + startup/15-min DB sweep | Frequent Postgres polling (every 30–60s); Redis-only retry state without DB | Redis ZSET gives 15s retry resolution using 1 command/check (`ZRANGEBYSCORE`), while Postgres keeps retries durable if Redis restarts, and a 15-min sweep lets Neon scale to zero between checks. |
| **Endpoint Deletion** | Soft delete (`deleted_at`, `ON DELETE RESTRICT` on `events`) | Hard `DELETE ... CASCADE` | Preserves delivery logs, `delivery_attempts` audit trail, and Phase 7 `pgvector` error corpus after an endpoint is retired. |
| **Replay Counters** | Separate `retry_count` (reset to `0`) and `total_attempts` (monotonic) | Single `attempt_count` column | Resetting a single counter would collide with `UNIQUE (event_id, attempt_number)` or hide true lifetime delivery attempts in logs. |
| **HTTP Client** | `httpx.AsyncClient` with `follow_redirects=False` | `requests` (sync) or `aiohttp` with auto-redirects | `httpx` is async, works cleanly with FastAPI/Pytest (`ASGITransport`), and lets us intercept redirects and pin validated IPs per hop. |
| **AI & Vector Search** | `google-genai` (`gemini-embedding-001`, 768d) + `pgvector` | Separate vector DB (Pinecone/Qdrant) | Keeps relational metadata and vector embeddings in one Neon database with zero extra infrastructure. |
| **Render Hosting** | Single Free Web Service (`RUN_EMBEDDED_WORKER=true` for demo) + Static Site | Separate Render Background Worker | Render has no free tier for Background Workers; keeping the worker decoupled in `app/worker/` lets it run embedded on free tier or standalone in production. |

---

## 10. Risks & Free-Tier Limits (Verified Against Current Docs)

### Verified Free-Tier Limits & Mitigations
| Service | Current Free-Tier Limits | Key Risk for HookRelay | Mitigation |
|---|---|---|---|
| **Neon PostgreSQL** | **1 GB** storage/project, **100 CU-hours**/mo, **5 GB** egress/mo, **scale-to-zero after 5 min** idle, `pgvector` included | Frequent DB polling (every 30–60s) prevents scale-to-zero (~720h × 0.25 CU = 180 CU-hrs/mo > 100 limit) | DB recovery sweep runs only on startup and **every 15 min** (max ~5m awake per 15m window = ~240h × 0.25 CU ≈ **60 CU-hrs/mo** worst-case 24/7, and 0 when Render spins down); truncate `response_body_snippet` to 2 KB. |
| **Upstash Redis** | **250 MB** data, **500K commands/month**, **10 GB** bandwidth/mo, **1** DB, idle DB deleted after ~30 days | Tight polling loops or multi-call Lua scripts burn 500K commands/month *(Upstash bills `EVALSHA` as `1 + N` internal `redis.call`s)* | Use `XREADGROUP BLOCK 30000`, 1-command `ZRANGEBYSCORE` retry pre-checks every 15s (calling Lua `ZREM`+`XADD` only when non-empty), `XAUTOCLAIM` every 60s, and `XTRIM MAXLEN ~ 10000`. |
| **Render** | Web Service: **0.1 CPU, 512 MB RAM**, **750 free hours/mo**, **spins down after 15 min idle** (~1 min cold start), **5 GB** egress/mo, **no free Background Workers or Cron Jobs** | Background worker stops when Web Service spins down; 512 MB RAM limit | Run embedded asyncio worker in Web Service for portfolio demos (`RUN_EMBEDDED_WORKER=true`), keep `app/worker/main.py` standalone for production, and cap worker concurrency (`Semaphore(5)`). |
| **Windows 11 / 8 GB RAM** | No local Docker/WSL; 8 GB system RAM | Heavy local tooling or multiple browsers cause OOM | Use cloud Neon + Upstash directly from `.env`, run lightweight Vite + Uvicorn, and run Playwright headless only during Phase 6. |

### Monthly Upstash Redis Command Estimate (Continuous 24/7 Worker)
Assuming worst-case **24/7 continuous worker uptime** over a **30-day month (2,592,000s)** and **31-day month (2,678,400s)**:

| Operation | Interval / Trigger | Commands / Call | 30-Day Estimate | 31-Day Estimate |
|---|---|---|---|---|
| `XREADGROUP BLOCK 30000` | Every 30s when idle | 1 | 86,400 | 89,280 |
| `ZRANGEBYSCORE hookrelay:retries` | Every 15s check | 1 | 172,800 | 178,560 |
| `XAUTOCLAIM` (idle 60,000 ms) | Every 60s sweep | 1 | 43,200 | 44,640 |
| **Idle Baseline Total** | — | — | **302,400** | **312,480** |
| Active traffic headroom (under 500K cap) | ~4–5 cmds/event (`INCR`, `EXPIRE`, `XADD`, `XACK`; +~4 cmds per retry) | ~4–9 | **~197,600** (~35k–45k events/mo) | **~187,520** (~33k–42k events/mo) |
| **Projected Total** | — | — | **<= 500,000** | **<= 500,000** |

*Note:* If Render Free spins down during idle hours or local dev workers run part-time, idle baseline commands drop proportionally (e.g., 8 hrs/day active = ~100K idle commands/mo). Upstash also does not bill `PING`, `AUTH`, `HELLO`, `INFO`, or `SELECT`.

---

## 11. Done Criteria by Phase

- **Phase 0 (Plan):** `docs/plan.md` complete with all 12 sections; reviewed and approved by user.
- **Phase 1 (Auth & API Keys):** User register/login (Argon2id + JWT), create/list/revoke API keys (SHA-256), Alembic initial migration applied to Neon, unit + integration tests passing.
- **Phase 2 (Endpoints & Ingest):** Endpoint CRUD with SSRF URL validation, encrypted secrets, and soft delete (`deleted_at`); `POST /api/v1/events` with API-key auth, Redis rate limiting, and `Idempotency-Key` deduplication.
- **Phase 3 (Queue & Worker):** `XADD` on ingest; standalone & embedded worker consuming via `XREADGROUP BLOCK 30000`, atomic 60s claim/reclaim in Postgres, signing payloads with HMAC-SHA256, enforcing SSRF IP-pinning + redirect checks, recording `delivery_attempts` with monotonic `attempt_number`.
- **Phase 4 (Retries & Recovery):** Exponential backoff with full jitter (60s base, 1h cap, 8 attempts), Redis ZSET scheduling (`hookrelay:retries`) + Lua mover, `dead_letter` transition at `retry_count = 8`, replay resetting `retry_count` only, `XAUTOCLAIM` (60s), and startup/15-min DB recovery sweep verified by failure-injection tests.
- **Phase 5 (Dashboard):** React + Vite + Tailwind UI for login, API keys, endpoints (including soft delete), event logs, attempt inspection, and one-click replay.
- **Phase 6 (Tests, CI & Deploy):** Pytest suite, Playwright E2E flow, k6 ingest load test script, GitHub Actions CI green, deployed to Render + Neon + Upstash.
- **Phase 7 (AI):** `POST /api/v1/events/{id}/summarize` using Gemini (`google-genai`) and `GET /api/v1/events/{id}/similar` using `gemini-embedding-001` (768d) + `pgvector` cosine search.
- **Phase 8 (README):** Root `README.md` with setup, architecture summary, live demo links, and verification commands.

---

## 12. Interview Questions & Short Answers

1. **How does HookRelay recover lost or stuck jobs without double-delivering during normal processing?**  
   Workers claim events atomically in PostgreSQL only if `status IN ('pending', 'retrying')` or `status = 'delivering' AND updated_at < now() - interval '60 seconds'`. If a 0-row claim sees a fresh `delivering` row, it does not `XACK`, leaving the entry in the PEL for the next 60-second `XAUTOCLAIM` (`60000` ms) in case the active worker crashes—only finished (`delivered`/`dead_letter`) or missing events are `XACK`ed. HTTP timeouts (`10s`, max 3 redirects) finish well under 60s, result commits check `updated_at = :claim_ts`, and a DB recovery sweep runs at startup and every 15 minutes to catch any rare Redis/DB gaps.

2. **How do manual replay and retry budgets interact with delivery attempt numbering?**  
   `events` stores `retry_count` (current budget, `0..8`) separately from `total_attempts` (lifetime count). Manual replay resets `retry_count = 0` so the event gets a fresh 8-attempt budget, while `total_attempts` is never reset—so `delivery_attempts.attempt_number` keeps increasing monotonically (`1..8`, then `9, 10...`) without violating `(event_id, attempt_number)` uniqueness.

3. **Why use a Redis Sorted Set for retries plus PostgreSQL as source of truth, and how do you stay within Neon and Upstash free limits?**  
   Checking `ZRANGEBYSCORE` every 15s (1 Redis command when empty, plus an atomic Lua `ZREM`+`XADD` mover only when due items exist) gives timely retries without hitting Postgres. Because `XREADGROUP BLOCK 30000` (~89K/mo), `ZRANGEBYSCORE` every 15s (~179K/mo), and `XAUTOCLAIM` every 60s (~45K/mo) total ~312K idle commands/31-day month, we stay comfortably under Upstash's 500K/mo limit, while running the DB reconciliation sweep only at startup and every 15 minutes lets Neon hit its 5-minute scale-to-zero window (~60 CU-hrs/mo vs 100 CU-hr limit).

4. **How do you prevent SSRF, including DNS rebinding and open redirects?**  
   We validate the URL scheme, resolve DNS before connecting, and reject any non-global IP (loopback, RFC1918, `169.254.0.0/16` metadata, IPv6 ULA). To stop DNS rebinding, we pin the validated IP on the outbound connection while preserving the `Host` header and TLS SNI. To stop redirect-based SSRF, we disable automatic redirects (`follow_redirects=False`) and re-validate every `Location` hop up to a 3-hop limit.

5. **Why soft-delete endpoints instead of hard-deleting them?**  
   Hard-deleting an endpoint with `ON DELETE CASCADE` would wipe out `events` and `delivery_attempts`, destroying audit logs, breaking links from dashboards/alerts, and removing the failed-event embeddings needed for Phase 7 `pgvector` similarity search. Setting `deleted_at` and `is_active = false` with `ON DELETE RESTRICT` preserves history while blocking new ingest and replays.
