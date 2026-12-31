import { useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  ExternalLink,
  Globe,
  Key,
  List,
  LogOut,
  Menu,
  Terminal,
  X,
  type LucideIcon,
} from 'lucide-react';
import { getSystemHealth, USE_MOCK } from '@/api/endpoints';
import { useAuth } from '@/context/AuthContext';
import { ThemeToggle } from './ThemeToggle';

interface NavGroup {
  label: string;
  items: { to: string; label: string; Icon: LucideIcon }[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    label: 'Observability',
    items: [
      { to: '/overview', label: 'Overview', Icon: Activity },
      { to: '/deliveries', label: 'Deliveries', Icon: List },
    ],
  },
  {
    label: 'Developers',
    items: [
      { to: '/send-event', label: 'Send Test Event', Icon: Terminal },
      { to: '/endpoints', label: 'Endpoints', Icon: Globe },
      { to: '/api-keys', label: 'API Keys', Icon: Key },
    ],
  },
  {
    label: 'Public',
    items: [{ to: '/', label: 'Landing Page', Icon: ExternalLink }],
  },
];

function formatBreadcrumb(pathname: string): string {
  if (pathname.startsWith('/deliveries/')) {
    return `Deliveries / ${pathname.replace('/deliveries/', '')}`;
  }
  const map: Record<string, string> = {
    '/overview': 'Overview',
    '/deliveries': 'Deliveries',
    '/send-event': 'Send Test Event',
    '/endpoints': 'Endpoints',
    '/api-keys': 'API Keys',
  };
  return map[pathname] ?? 'Console';
}

export function AppShell() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const { logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const healthQuery = useQuery({
    queryKey: ['health'],
    queryFn: getSystemHealth,
    refetchInterval: 30_000,
    retry: 1,
  });

  function handleLogout() {
    logout();
    navigate('/login', { replace: true });
  }

  const renderNav = () => (
    <nav className="flex-1 overflow-y-auto" aria-label="Primary navigation">
      {NAV_GROUPS.map((group) => (
        <div key={group.label} className="mb-4">
          <div className="mb-1.5 px-2.5 font-mono text-[10px] uppercase tracking-wider text-ink-muted">
            {group.label}
          </div>
          <div className="space-y-0.5">
            {group.items.map(({ to, label, Icon }) => (
              <NavLink
                key={to}
                to={to}
                end={to === '/'}
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) =>
                  `relative flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                    isActive
                      ? 'border-line-subtle bg-elevated text-ink-primary'
                      : 'border-transparent text-ink-secondary hover:bg-hover hover:text-ink-primary'
                  }`
                }
              >
                {({ isActive }) => (
                  <>
                    {isActive ? (
                      <span
                        className="absolute bottom-1.5 left-0 top-1.5 w-[2px] rounded-full bg-accent"
                        aria-hidden="true"
                      />
                    ) : null}
                    <Icon
                      className={`h-3.5 w-3.5 shrink-0 ${isActive ? 'text-accent' : 'text-ink-muted'}`}
                      aria-hidden="true"
                    />
                    <span>{label}</span>
                  </>
                )}
              </NavLink>
            ))}
          </div>
        </div>
      ))}
    </nav>
  );

  const renderHealthFooter = () => {
    const pg = healthQuery.data?.postgres ?? (healthQuery.isError ? 'unreachable' : 'checking');
    const rd = healthQuery.data?.redis ?? (healthQuery.isError ? 'unreachable' : 'checking');
    const pgOk = pg === 'healthy' || pg === 'ok';
    const rdOk = rd === 'healthy' || rd === 'ok';

    return (
      <div className="space-y-2 border-t border-line-subtle px-1.5 pt-3">
        <div className="font-mono text-[10px] uppercase tracking-wider text-ink-muted">
          System Health
        </div>
        <div className="flex items-center justify-between font-mono text-[11px]">
          <span className="text-ink-secondary">postgres</span>
          <span className={`inline-flex items-center gap-1.5 ${pgOk ? 'text-emerald-500' : 'text-amber-500'}`}>
            <span className={`h-1.5 w-1.5 rounded-full ${pgOk ? 'bg-emerald-500' : 'bg-amber-500'}`} />
            {pg}
          </span>
        </div>
        <div className="flex items-center justify-between font-mono text-[11px]">
          <span className="text-ink-secondary">redis</span>
          <span className={`inline-flex items-center gap-1.5 ${rdOk ? 'text-emerald-500' : 'text-amber-500'}`}>
            <span className={`h-1.5 w-1.5 rounded-full ${rdOk ? 'bg-emerald-500' : 'bg-amber-500'}`} />
            {rd}
          </span>
        </div>
        <button
          type="button"
          onClick={handleLogout}
          className="mt-2 flex w-full items-center gap-2 rounded-md border border-line-subtle bg-elevated px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:text-ink-primary transition-colors"
        >
          <LogOut className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
          <span>Sign out</span>
        </button>
      </div>
    );
  };

  return (
    <div className="flex min-h-screen">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-accent focus:px-3 focus:py-1.5 focus:text-xs focus:font-medium focus:text-white"
      >
        Skip to main content
      </a>

      {/* Sticky desktop sidebar */}
      <aside className="hidden h-screen shrink-0 border-r border-line-subtle bg-sidebar px-3 py-3 md:sticky md:top-0 md:flex md:w-56 md:flex-col">
        <Link
          to="/overview"
          className="mb-4 flex items-center justify-between border-b border-line-subtle px-2 pb-3"
        >
          <span className="flex items-center gap-2">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" className="text-accent" aria-hidden="true">
              <path
                d="M4 12h6l2-7 4 14 2-7h2"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            <span className="text-sm font-semibold tracking-tight text-ink-primary">HookRelay</span>
          </span>
          <span className="rounded border border-line-subtle bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
            v1
          </span>
        </Link>
        {renderNav()}
        {renderHealthFooter()}
      </aside>

      {/* Mobile drawer */}
      {mobileOpen ? (
        <div className="fixed inset-0 z-40 flex md:hidden">
          <button
            type="button"
            aria-label="Close navigation menu"
            className="fixed inset-0 bg-black/60"
            onClick={() => setMobileOpen(false)}
          />
          <div className="relative z-10 flex w-60 flex-col border-r border-line-subtle bg-sidebar p-3">
            <div className="mb-3 flex items-center justify-between border-b border-line-subtle pb-3">
              <span className="text-sm font-semibold text-ink-primary">HookRelay</span>
              <button
                type="button"
                onClick={() => setMobileOpen(false)}
                className="rounded p-1 text-ink-muted hover:text-ink-primary"
                aria-label="Close navigation menu"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            {renderNav()}
            {renderHealthFooter()}
          </div>
        </div>
      ) : null}

      {/* Main area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-12 items-center justify-between border-b border-line-subtle bg-canvas/90 px-4 backdrop-blur-sm sm:px-6">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="rounded border border-line-subtle bg-elevated p-1 text-ink-secondary md:hidden"
              aria-label="Open navigation menu"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>
            <div className="flex items-center gap-1.5 truncate text-xs">
              <span className="hidden text-ink-muted sm:inline">HookRelay</span>
              <span className="hidden text-ink-muted sm:inline">/</span>
              <span className="truncate font-mono text-[11px] font-medium text-ink-primary sm:text-xs">
                {formatBreadcrumb(location.pathname)}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {USE_MOCK ? (
              <span className="hidden rounded border border-line-subtle bg-elevated px-2 py-0.5 font-mono text-[10px] text-ink-muted sm:inline-flex">
                mock mode
              </span>
            ) : null}
            <ThemeToggle />
          </div>
        </header>

        <main id="main-content" className="mx-auto w-full max-w-5xl flex-1 p-4 sm:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
