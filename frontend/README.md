# HookRelay Frontend

Developer-first webhook delivery and monitoring dashboard built with **React**, **TypeScript (strict)**, **Vite**, **Tailwind CSS**, **React Router**, **TanStack Query**, **Recharts**, and **lucide-react**.

## Quick Start

```bash
npm install
cp .env.example .env.local
npm run dev
```

- **Mock Mode (default):** `VITE_USE_MOCK=true` runs a stateful in-memory API with realistic webhook data, deduplication, SSRF URL blocking (`422`), rate limits (`429`), and replay (`202` / `409`). Demo login credentials (`dev@hookrelay.local` / `password123`) are pre-filled on `/login`.
- **Live Backend Mode:** Set `VITE_USE_MOCK=false` and `VITE_API_TARGET=http://localhost:8000` in `.env.local`. Vite proxies `/api/*` and `/health` automatically.

## Scripts

```bash
npm run dev        # Start Vite dev server on http://localhost:5173
npm run typecheck  # Strict TypeScript check (tsc --noEmit)
npm run test       # Run Vitest + Testing Library unit & integration tests
npm run build      # Type-check and build production bundle
```

## Architecture Highlights (Interview Guide)

- **Strict API Contract Isolation (`src/api/types.ts`):** All unfinalized list wrappers and optional fields are centralized and explicitly annotated with `ASSUMPTION:` comments.
- **No Invented Endpoints:** Overview counts and the 12-window throughput chart are computed client-side from `GET /api/v1/events` and labeled "Recent"; system health polls `GET /health`.
- **Security Hygiene:** JWT is stored in `sessionStorage` and cleared automatically on any `401` via a custom event (`hookrelay:unauthorized`). Raw API keys and HMAC signing secrets are shown once in transient React state and never persisted. `dangerouslySetInnerHTML` is never used.
- **Accessibility:** Keyboard-navigable modals (`Escape` to close, `role="dialog"`, `aria-modal="true"`), skip-to-content link, icon + text status badges (never color-only), WCAG AA contrast in dark and light themes, and `prefers-reduced-motion` support.
