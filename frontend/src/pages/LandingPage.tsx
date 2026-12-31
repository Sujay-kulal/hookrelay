import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  Bell,
  CreditCard,
  Database,
  FileCheck,
  GitBranch,
  Layers,
  Package,
  Radio,
  Repeat,
  RotateCcw,
  Server,
  ShieldCheck,
  ShoppingBag,
  Terminal,
  UserCheck,
  UserPlus,
  type LucideIcon,
} from 'lucide-react';
import { ThemeToggle } from '@/components/layout/ThemeToggle';
import { useAuth } from '@/context/AuthContext';

interface MarqueeItem {
  name: string;
  Icon: LucideIcon;
  mono?: boolean;
}

const ROW_1_SERVICES: MarqueeItem[] = [
  { name: 'Billing API', Icon: CreditCard },
  { name: 'CI Pipeline', Icon: GitBranch },
  { name: 'Order Service', Icon: ShoppingBag },
  { name: 'Issue Tracker', Icon: Layers },
  { name: 'Ops Alerts', Icon: Bell },
  { name: 'Notify Worker', Icon: Radio },
  { name: 'Edge Gateway', Icon: Server },
  { name: 'Audit Store', Icon: Database },
];

const ROW_2_EVENTS: MarqueeItem[] = [
  { name: 'invoice.paid', Icon: FileCheck, mono: true },
  { name: 'order.created', Icon: Package, mono: true },
  { name: 'deploy.failed', Icon: AlertTriangle, mono: true },
  { name: 'user.invited', Icon: UserPlus, mono: true },
  { name: 'charge.refunded', Icon: RotateCcw, mono: true },
  { name: 'subscription.renewed', Icon: Repeat, mono: true },
  { name: 'customer.updated', Icon: UserCheck, mono: true },
  { name: 'alert.resolved', Icon: ShieldCheck, mono: true },
];

const PIPELINE_STAGES = [
  {
    step: '01',
    title: 'Ingest',
    desc: 'X-API-Key authentication, per-key rate limits, and Idempotency-Key deduplication.',
  },
  {
    step: '02',
    title: 'Queue',
    desc: 'Durable Postgres persistence paired with Redis worker scheduling.',
  },
  {
    step: '03',
    title: 'Deliver',
    desc: 'HMAC-signed HTTP POST deliveries with exponential backoff retries.',
  },
  {
    step: '04',
    title: 'Replay',
    desc: 'Per-attempt status/latency timeline and one-click dead-letter replay.',
  },
];

export function LandingPage() {
  const { isAuthenticated } = useAuth();
  const [email, setEmail] = useState('');
  const [subscribed, setSubscribed] = useState<string | null>(null);

  function handleSubscribe(e: FormEvent) {
    e.preventDefault();
    if (!email.trim()) return;
    setSubscribed(email.trim());
    setEmail('');
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-30 border-b border-line-subtle bg-canvas/85 backdrop-blur-md">
        <div className="mx-auto flex h-14 max-w-5xl items-center justify-between px-4 sm:px-6">
          <Link to="/" className="flex items-center gap-2">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" className="text-accent" aria-hidden="true">
              <path
                d="M4 12h6l2-7 4 14 2-7h2"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            <span className="text-sm font-semibold tracking-tight text-ink-primary">HookRelay</span>
            <span className="rounded border border-line-subtle bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
              v1
            </span>
          </Link>

          <div className="flex items-center gap-2">
            <ThemeToggle />
            {isAuthenticated ? (
              <Link
                to="/overview"
                className="btn-primary-surface rounded-md px-3.5 py-1.5 text-xs font-medium"
              >
                Open Console
              </Link>
            ) : (
              <>
                <Link
                  to="/login"
                  className="rounded-md border border-line-strong bg-elevated px-3 py-1.5 text-xs font-medium text-ink-primary hover:bg-hover transition-colors"
                >
                  Log in
                </Link>
                <Link
                  to="/register"
                  className="btn-primary-surface rounded-md px-3.5 py-1.5 text-xs font-medium"
                >
                  Sign up
                </Link>
              </>
            )}
          </div>
        </div>
      </header>

      <main className="flex-1">
        {/* Hero */}
        <section className="mx-auto max-w-4xl px-4 pb-8 pt-14 text-center sm:px-6">
          <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-line-subtle bg-elevated/80 px-3 py-1 font-mono text-[11px] text-ink-secondary">
            <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden="true" />
            Webhook Delivery &amp; Observability Engine
          </div>
          <h1 className="text-3xl font-semibold leading-[1.1] tracking-tight text-ink-primary sm:text-5xl">
            Never drop a webhook event again.
          </h1>
          <p className="mx-auto mt-4 max-w-2xl text-sm leading-relaxed text-ink-secondary sm:text-base">
            Ingest events with idempotency keys, sign outbound payloads with per-endpoint HMAC
            secrets, retry transient failures with backoff, and replay dead letters from one
            developer console.
          </p>
          <div className="mt-7 flex flex-wrap items-center justify-center gap-2.5">
            <Link
              to={isAuthenticated ? '/overview' : '/register'}
              className="btn-primary-surface inline-flex items-center gap-1.5 rounded-md px-4 py-2 text-xs font-medium"
            >
              <span>{isAuthenticated ? 'Open Live Console' : 'Create Free Account'}</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
            <Link
              to={isAuthenticated ? '/send-event' : '/login'}
              className="inline-flex items-center gap-1.5 rounded-md border border-line-strong bg-elevated px-4 py-2 text-xs font-medium text-ink-primary hover:bg-hover transition-colors"
            >
              <Terminal className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
              <span>{isAuthenticated ? 'Send Test Event' : 'Sign in to Demo'}</span>
            </Link>
          </div>
        </section>

        {/* Converging SVG Bezier Funnel + Counter-Scrolling Marquee */}
        <section className="relative overflow-hidden border-y border-line-subtle bg-sidebar/40 py-12">
          <svg
            viewBox="0 0 1200 320"
            preserveAspectRatio="none"
            className="pointer-events-none absolute inset-0 h-full w-full"
            aria-hidden="true"
          >
            <path className="funnel-base" d="M 40,0 C 160,120 560,145 600,320" />
            <path className="funnel-base" d="M 190,0 C 280,125 568,155 600,320" />
            <path className="funnel-base" d="M 350,0 C 415,130 578,165 600,320" />
            <path className="funnel-base" d="M 495,0 C 525,130 588,175 600,320" />
            <path className="funnel-base" d="M 1160,0 C 1040,120 640,145 600,320" />
            <path className="funnel-base" d="M 1010,0 C 920,125 632,155 600,320" />
            <path className="funnel-base" d="M 850,0 C 785,130 622,165 600,320" />
            <path className="funnel-base" d="M 705,0 C 675,130 612,175 600,320" />
            <path className="funnel-base" d="M 600,0 L 600,320" />

            <path className="funnel-pulse" style={{ animationDelay: '0s' }} d="M 40,0 C 160,120 560,145 600,320" />
            <path className="funnel-pulse" style={{ animationDelay: '1.1s' }} d="M 1010,0 C 920,125 632,155 600,320" />
            <path className="funnel-pulse" style={{ animationDelay: '2.2s' }} d="M 350,0 C 415,130 578,165 600,320" />
            <path className="funnel-pulse" style={{ animationDelay: '3.0s' }} d="M 1160,0 C 1040,120 640,145 600,320" />
            <path className="funnel-pulse" style={{ animationDelay: '1.7s' }} d="M 705,0 C 675,130 612,175 600,320" />
          </svg>

          <div className="relative z-10 mx-auto max-w-5xl px-4">
            <p className="mb-7 text-center font-mono text-[11px] uppercase tracking-[0.18em] text-ink-muted">
              {'{ BUILT FOR RELIABLE EVENT DELIVERY }'}
            </p>

            <div className="marquee-mask space-y-3.5 overflow-hidden py-2">
              <div className="animate-marquee-left items-center">
                {[...ROW_1_SERVICES, ...ROW_1_SERVICES].map(({ name, Icon }, idx) => (
                  <div
                    key={`${name}-${idx}`}
                    className="inline-flex shrink-0 select-none items-center gap-2 px-5 py-1.5 text-ink-secondary/85"
                  >
                    <Icon className="h-4 w-4 text-ink-muted" aria-hidden="true" />
                    <span className="text-sm font-semibold tracking-tight">{name}</span>
                  </div>
                ))}
              </div>
              <div className="animate-marquee-right items-center">
                {[...ROW_2_EVENTS, ...ROW_2_EVENTS].map(({ name, Icon }, idx) => (
                  <div
                    key={`${name}-${idx}`}
                    className="inline-flex shrink-0 select-none items-center gap-2 px-5 py-1.5 text-ink-secondary/85"
                  >
                    <Icon className="h-4 w-4 text-ink-muted" aria-hidden="true" />
                    <span className="font-mono text-xs tracking-tight">{name}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="mt-10 flex flex-col items-center">
              <div className="inline-flex items-center gap-2 rounded-lg border border-accent/40 bg-elevated px-3.5 py-2 shadow-lg">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" className="text-accent" aria-hidden="true">
                  <path
                    d="M4 12h6l2-7 4 14 2-7h2"
                    stroke="currentColor"
                    strokeWidth="2.2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
                <span className="font-mono text-xs font-semibold text-ink-primary">HookRelay Core</span>
                <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-500">
                  202 Accepted
                </span>
              </div>
            </div>
          </div>
        </section>

        {/* 4-Stage Pipeline Flow */}
        <section className="mx-auto max-w-5xl px-4 py-12 sm:px-6" aria-label="Delivery pipeline">
          <div className="grid grid-cols-1 divide-y divide-line-subtle rounded-lg border border-line-subtle bg-panel sm:grid-cols-2 lg:grid-cols-4 lg:divide-x lg:divide-y-0">
            {PIPELINE_STAGES.map((stage) => (
              <div key={stage.step} className="p-4">
                <div className="mb-2 font-mono text-[11px] text-accent">{stage.step}</div>
                <h2 className="text-sm font-medium text-ink-primary">{stage.title}</h2>
                <p className="mt-1 text-xs leading-relaxed text-ink-secondary">{stage.desc}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Original Cobalt CTA Band with Flush Oversized Wordmark */}
        <section className="relative overflow-hidden bg-gradient-to-br from-[#3b82f6] via-[#2563eb] to-[#1d4ed8] text-[#09090b]">
          <div
            className="pointer-events-none absolute inset-0 opacity-[0.14]"
            style={{
              backgroundImage: 'radial-gradient(#09090b 1px, transparent 1px)',
              backgroundSize: '20px 20px',
            }}
            aria-hidden="true"
          />
          <div className="relative z-10 mx-auto max-w-6xl px-6 pt-14 sm:px-10">
            <div className="max-w-lg">
              <div className="mb-4 flex items-center gap-2.5">
                <span className="inline-flex h-5 w-5 items-center justify-center rounded bg-[#09090b] text-white">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                    <path
                      d="M4 12h6l2-7 4 14 2-7h2"
                      stroke="currentColor"
                      strokeWidth="2.6"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </span>
                <span className="font-mono text-[11px] font-semibold uppercase tracking-[0.14em] text-white/95">
                  Stay In The Loop
                </span>
              </div>

              <form
                onSubmit={handleSubscribe}
                className="flex flex-col items-stretch gap-2.5 sm:flex-row sm:items-center"
              >
                <label htmlFor="landing-email" className="sr-only">
                  Email address
                </label>
                <input
                  id="landing-email"
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="hello@mail.com"
                  className="flex-1 rounded-xl border border-transparent bg-white/95 px-4 py-3 font-mono text-sm text-[#14161a] shadow-sm placeholder:text-[#6b7280] focus:border-[#14161a]/30 focus:outline-none"
                />
                <button
                  type="submit"
                  className="shrink-0 rounded-xl bg-[#dce7ff] px-5 py-3 text-sm font-semibold text-[#14161a] shadow-sm transition-colors hover:bg-white"
                >
                  Subscribe
                </button>
              </form>
              {subscribed ? (
                <p className="mt-2 font-mono text-xs text-white" role="status">
                  Subscribed {subscribed} for HookRelay updates.
                </p>
              ) : null}
            </div>

            <div className="mt-14 flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
              <div className="-mb-[0.06em] select-none font-sans text-[clamp(3.2rem,11.5vw,8.4rem)] font-extrabold leading-[0.76] tracking-[-0.055em] text-[#14161a]">
                HOOKRELAY
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-2.5 pb-6 lg:pb-8">
                <Link
                  to={isAuthenticated ? '/overview' : '/register'}
                  className="rounded-xl bg-white px-5 py-3 text-xs font-semibold text-[#14161a] shadow-sm transition-colors hover:bg-[#f4f7ff] sm:text-sm"
                >
                  Get started for free
                </Link>
                <Link
                  to={isAuthenticated ? '/send-event' : '/login'}
                  className="rounded-xl bg-[#dce7ff] px-5 py-3 text-xs font-semibold text-[#14161a] shadow-sm transition-colors hover:bg-white sm:text-sm"
                >
                  Try test console
                </Link>
              </div>
            </div>
          </div>
        </section>

        <footer className="border-t border-white/5 bg-[#111214] text-zinc-400">
          <div className="mx-auto max-w-6xl px-6 py-10 sm:px-10">
            <div className="grid grid-cols-2 gap-8 text-xs sm:grid-cols-4">
              <div>
                <div className="mb-3 font-semibold text-zinc-100">Product</div>
                <ul className="space-y-2">
                  <li><Link to="/overview" className="hover:text-white transition-colors">Overview</Link></li>
                  <li><Link to="/deliveries" className="hover:text-white transition-colors">Delivery Logs</Link></li>
                  <li><Link to="/endpoints" className="hover:text-white transition-colors">Endpoints</Link></li>
                </ul>
              </div>
              <div>
                <div className="mb-3 font-semibold text-zinc-100">Developers</div>
                <ul className="space-y-2">
                  <li><Link to="/send-event" className="hover:text-white transition-colors">Send Test Event</Link></li>
                  <li><Link to="/api-keys" className="hover:text-white transition-colors">API Keys</Link></li>
                  <li><Link to="/login" className="hover:text-white transition-colors">Sign In</Link></li>
                </ul>
              </div>
              <div>
                <div className="mb-3 font-semibold text-zinc-100">Capabilities</div>
                <ul className="space-y-2 text-zinc-500">
                  <li>HMAC Signing</li>
                  <li>Idempotency Keys</li>
                  <li>Dead-Letter Queue</li>
                </ul>
              </div>
              <div>
                <div className="mb-3 font-semibold text-zinc-100">Stack</div>
                <ul className="space-y-2 font-mono text-[11px] text-zinc-500">
                  <li>React + TypeScript</li>
                  <li>Postgres + Redis</li>
                  <li>REST /api/v1</li>
                </ul>
              </div>
            </div>
          </div>
        </footer>
      </main>
    </div>
  );
}
