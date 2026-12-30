# HookRelay

HookRelay is a reliable webhook delivery and monitoring platform. Producers send events to HookRelay's ingest API; HookRelay persists events, enforces per-API-key rate limits and idempotency, queues delivery asynchronously via Redis Streams, signs payloads with HMAC-SHA256, protects against SSRF attacks, retries failures via a Redis Sorted Set with exponential backoff and jitter (with PostgreSQL as the source of truth), moves exhausted events to a dead-letter state, and provides a dashboard for inspecting delivery logs, soft-deleting endpoints without losing history, replaying events, and (planned for Phase 7) summarizing failures and searching similar errors with Gemini and pgvector.

## Status / Scope

**Phase 0 (Planning)** — The default branch (`main`) currently contains only the architecture and implementation specification (`docs/plan.md`) and `.gitignore`. No application implementation code has been merged to `main` yet.

> Note: Additional branches exist in the repository (`phase-0-plan` and `phase-1-auth`).

### Out of Scope (Explicitly Excluded in `docs/plan.md`)

- Multi-tenant organizations, teams, or RBAC (each user owns their own API keys, endpoints, and events)
- Custom per-endpoint retry schedules or payload transformations
- Inbound webhook proxying, billing, or custom domains
- Local Docker or WSL (development targets Windows 11 with managed cloud Neon + Upstash)

## Planned / Documented Architecture & Features

All details below are grounded in [`docs/plan.md`](docs/plan.md).

### Target Stack

- **Backend:** Python, FastAPI, SQLAlchemy 2.0 (async), Alembic
- **Database:** Neon PostgreSQL (`pgvector`)
- **Queue & Scheduling:** Upstash Redis Streams + Sorted Set
- **Frontend:** React, TypeScript, Vite, Tailwind CSS
- **Testing & CI/CD:** Pytest, Playwright, k6, GitHub Actions
- **Deployment:** Render

### Core Features (In-Scope for MVP)

- **Authentication & API Keys:** User registration and login (Argon2id password hashing + short-lived HS256 JWT) and self-service SHA-256 hashed API key management (`hr_live_...`, with per-key rate limits and revocation).
- **Webhook Endpoints:** CRUD management with SSRF validation, Fernet-encrypted HMAC signing secrets (`whsec_...`), and soft delete (`deleted_at`) using `ON DELETE RESTRICT` on events so historical delivery logs remain intact.
- **Event Ingestion API:** `POST /api/v1/events` with `X-API-Key` authentication, `Idempotency-Key` deduplication, and per-key Redis fixed-window rate limiting (`429 Too Many Requests` with `Retry-After`).
- **Asynchronous Delivery Worker:** Consumes Upstash Redis Streams (`XREADGROUP BLOCK 30000`) with atomic PostgreSQL claim/reclaim (60s), HMAC-SHA256 payload signatures (`X-HookRelay-Signature`), 10s per-request timeouts, and SSRF protection (global IP allowlist, IP pinning against DNS rebinding, and manual redirect validation up to 3 hops).
- **Retries, Dead-Letter & Crash Recovery:** Exponential backoff with full jitter (60s base, 1h cap, 8 attempts per budget) scheduled in a Redis Sorted Set (`hookrelay:retries`) with PostgreSQL as the source of truth, atomic Lua `ZREM` + `XADD` mover every 15s, `dead_letter` status at exhaustion, `XAUTOCLAIM` (60s) recovery loop, and startup / 15-minute DB recovery sweep.
- **Delivery Logs & Replay:** Attempt logs with monotonically increasing `attempt_number` across replays, manual replay (`POST /api/v1/events/{event_id}/replay`) resetting `retry_count` only, and a React + Tailwind dashboard.
- **Phase 7 AI Features:** Failure summaries via Gemini (`POST /api/v1/events/{event_id}/summarize`) and similar-error search using `gemini-embedding-001` (768d) and `pgvector` cosine similarity (`GET /api/v1/events/{event_id}/similar`).

### Database Tables

- `users`
- `api_keys`
- `endpoints`
- `events`
- `delivery_attempts`

## Repository Structure

Current files on `main`:

```text
hookrelay/
├── docs/
│   └── plan.md    # Phase 0 architecture & implementation plan
├── .gitignore
└── README.md
```

## Author

**Sujay M** — [LinkedIn](https://www.linkedin.com/in/sujay-m-cs/)# HookRelay
