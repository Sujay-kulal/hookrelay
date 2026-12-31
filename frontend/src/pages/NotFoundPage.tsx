import { Link } from 'react-router-dom';
import { Button } from '@/components/ui/Button';

export function NotFoundPage() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center p-6 text-center">
      <div className="font-mono text-xs uppercase tracking-widest text-accent">HTTP 404</div>
      <h1 className="mt-2 text-2xl font-semibold tracking-tight text-ink-primary">
        Page not found
      </h1>
      <p className="mt-2 max-w-sm text-xs text-ink-muted">
        The route you requested does not exist in HookRelay.
      </p>
      <div className="mt-6 flex items-center gap-2.5">
        <Link to="/overview">
          <Button size="sm">Go to Overview</Button>
        </Link>
        <Link to="/">
          <Button variant="secondary" size="sm">
            Landing Page
          </Button>
        </Link>
      </div>
    </div>
  );
}
