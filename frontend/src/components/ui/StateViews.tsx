import type { ReactNode } from 'react';
import { AlertCircle, Inbox } from 'lucide-react';
import { Button } from './Button';

export function LoadingBlock({ rows = 4 }: { rows?: number }) {
  return (
    <div className="panel-surface space-y-3 p-4" role="status" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <div
          key={i}
          className="h-8 animate-pulse rounded-md bg-line-subtle"
        />
      ))}
      <span className="sr-only">Loading content...</span>
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="panel-surface flex flex-col items-center justify-center px-6 py-12 text-center">
      <Inbox className="mb-3 h-6 w-6 text-ink-muted" aria-hidden="true" />
      <h3 className="text-sm font-medium text-ink-primary">{title}</h3>
      <p className="mt-1 max-w-sm text-xs text-ink-muted">{description}</p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      className="panel-surface flex flex-col items-center justify-center border-red-500/25 px-6 py-10 text-center"
      role="alert"
    >
      <AlertCircle className="mb-2.5 h-5 w-5 text-red-500" aria-hidden="true" />
      <h3 className="text-sm font-medium text-ink-primary">Something went wrong</h3>
      <p className="mt-1 max-w-md font-mono text-xs text-red-500">{message}</p>
      {onRetry ? (
        <Button variant="secondary" size="sm" className="mt-4" onClick={onRetry}>
          Try again
        </Button>
      ) : null}
    </div>
  );
}
