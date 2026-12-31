import { useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { ApiError } from '@/api/client';
import { loginUser, USE_MOCK } from '@/api/endpoints';
import { DEMO_EMAIL, DEMO_PASSWORD } from '@/api/mockData';
import { ThemeToggle } from '@/components/layout/ThemeToggle';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { useAuth } from '@/context/AuthContext';

export function LoginPage() {
  const { loginWithToken } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from || '/overview';

  const [email, setEmail] = useState(USE_MOCK ? DEMO_EMAIL : '');
  const [password, setPassword] = useState(USE_MOCK ? DEMO_PASSWORD : '');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const res = await loginUser({ email, password });
      loginWithToken(res.access_token);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Unable to sign in. Please try again.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="flex h-14 items-center justify-between border-b border-line-subtle px-4 sm:px-6">
        <Link to="/" className="flex items-center gap-2 text-sm font-semibold text-ink-primary">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" className="text-accent" aria-hidden="true">
            <path
              d="M4 12h6l2-7 4 14 2-7h2"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span>HookRelay</span>
        </Link>
        <ThemeToggle />
      </header>

      <main className="flex flex-1 items-center justify-center p-4">
        <Card className="w-full max-w-sm p-6">
          <h1 className="text-base font-semibold text-ink-primary">Sign in to HookRelay</h1>
          <p className="mt-1 text-xs text-ink-muted">
            Your JWT is kept only in <code className="font-mono">sessionStorage</code>.
          </p>

          {USE_MOCK ? (
            <div className="mt-4 rounded-md border border-accent/25 bg-accent-soft px-3 py-2 text-[11px] text-ink-secondary">
              Mock mode active — demo credentials are pre-filled (
              <span className="font-mono">{DEMO_EMAIL}</span>).
            </div>
          ) : null}

          <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4">
            <div>
              <label htmlFor="login-email" className="mb-1 block text-[11px] font-medium text-ink-secondary">
                Email
              </label>
              <input
                id="login-email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="input-field"
                placeholder="you@company.com"
              />
            </div>

            <div>
              <label htmlFor="login-password" className="mb-1 block text-[11px] font-medium text-ink-secondary">
                Password
              </label>
              <input
                id="login-password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="input-field"
                placeholder="••••••••"
              />
            </div>

            {error ? (
              <p className="rounded-md border border-red-500/25 bg-red-500/10 px-3 py-2 text-xs text-red-500" role="alert">
                {error}
              </p>
            ) : null}

            <Button type="submit" className="w-full" disabled={submitting}>
              {submitting ? 'Signing in...' : 'Sign in'}
            </Button>
          </form>

          <p className="mt-5 text-center text-xs text-ink-muted">
            New to HookRelay?{' '}
            <Link to="/register" className="font-medium text-accent hover:underline">
              Create an account
            </Link>
          </p>
        </Card>
      </main>
    </div>
  );
}
