import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { listEndpoints, listEvents } from '@/api/endpoints';
import type { EventStatus } from '@/api/types';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { EmptyState, ErrorState, LoadingBlock } from '@/components/ui/StateViews';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { formatRelativeTime, formatUrlParts } from '@/lib/format';

const PAGE_SIZE = 20;

const STATUS_OPTIONS: { value: EventStatus | ''; label: string }[] = [
  { value: '', label: 'Status: All' },
  { value: 'pending', label: 'Pending' },
  { value: 'delivering', label: 'Delivering' },
  { value: 'delivered', label: 'Delivered' },
  { value: 'retrying', label: 'Retrying' },
  { value: 'dead_letter', label: 'Dead Letter' },
];

export function DeliveriesPage() {
  const navigate = useNavigate();
  const [status, setStatus] = useState<EventStatus | ''>('');
  const [endpointId, setEndpointId] = useState('');
  const [offset, setOffset] = useState(0);
  const [autoRefresh, setAutoRefresh] = useState(false);

  const endpointsQuery = useQuery({
    queryKey: ['endpoints'],
    queryFn: listEndpoints,
  });

  const eventsQuery = useQuery({
    queryKey: ['events', { status, endpointId, limit: PAGE_SIZE, offset }],
    queryFn: () =>
      listEvents({
        status,
        endpoint_id: endpointId || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
    refetchInterval: autoRefresh ? 5000 : false,
  });

  const items = eventsQuery.data?.items ?? [];
  const total = eventsQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight text-ink-primary">Deliveries</h1>
          <p className="mt-0.5 text-xs text-ink-muted">
            Filter webhook events by status or endpoint. Click any row to inspect attempts.
          </p>
        </div>

        <label className="inline-flex cursor-pointer select-none items-center gap-2 rounded-md border border-line-strong bg-elevated px-2.5 py-1.5 text-xs text-ink-secondary">
          <input
            type="checkbox"
            checked={autoRefresh}
            onChange={(e) => setAutoRefresh(e.target.checked)}
            className="accent-blue-500"
          />
          <span>Auto-refresh (5s)</span>
        </label>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2.5">
        <label htmlFor="filter-status" className="sr-only">
          Filter by status
        </label>
        <select
          id="filter-status"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value as EventStatus | '');
            setOffset(0);
          }}
          className="input-field sm:w-44"
        >
          {STATUS_OPTIONS.map((opt) => (
            <option key={opt.label} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>

        <label htmlFor="filter-endpoint" className="sr-only">
          Filter by endpoint
        </label>
        <select
          id="filter-endpoint"
          value={endpointId}
          onChange={(e) => {
            setEndpointId(e.target.value);
            setOffset(0);
          }}
          className="input-field font-mono sm:w-64"
        >
          <option value="">Endpoint: All</option>
          {endpointsQuery.data?.map((ep) => (
            <option key={ep.id} value={ep.id}>
              {ep.id} — {formatUrlParts(ep.url).host}
            </option>
          ))}
        </select>

        <span className="tabular ml-auto font-mono text-[11px] text-ink-muted">
          {total} event(s)
        </span>
      </div>

      {eventsQuery.isLoading ? (
        <LoadingBlock rows={6} />
      ) : eventsQuery.isError ? (
        <ErrorState
          message={
            eventsQuery.error instanceof Error
              ? eventsQuery.error.message
              : 'Failed to load deliveries.'
          }
          onRetry={() => void eventsQuery.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          title="No matching deliveries"
          description="Try clearing your filters or dispatch a new test webhook event."
          action={
            status || endpointId ? (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setStatus('');
                  setEndpointId('');
                  setOffset(0);
                }}
              >
                Reset Filters
              </Button>
            ) : undefined
          }
        />
      ) : (
        <>
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full table-fixed text-left text-xs">
                <thead>
                  <tr className="border-b border-line-subtle text-[11px] uppercase tracking-wider text-ink-muted">
                    <th className="w-[118px] px-3 py-2.5 font-medium">Status</th>
                    <th className="w-[100px] px-3 py-2.5 font-medium">Event ID</th>
                    <th className="px-3 py-2.5 font-medium">Type</th>
                    <th className="hidden px-3 py-2.5 font-medium lg:table-cell">Endpoint</th>
                    <th className="w-[62px] px-3 py-2.5 font-medium">Retry</th>
                    <th className="w-[54px] px-3 py-2.5 font-medium">Total</th>
                    <th className="w-[70px] px-3 py-2.5 text-right font-medium">Created</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line-subtle">
                  {items.map((ev) => {
                    const parts = formatUrlParts(ev.endpoint_url ?? ev.endpoint_id);
                    const shortId = ev.id.length > 14 ? `${ev.id.slice(0, 8)}…` : ev.id;
                    return (
                      <tr
                        key={ev.id}
                        onClick={() => navigate(`/deliveries/${ev.id}`)}
                        className="cursor-pointer transition-colors hover:bg-hover"
                      >
                        <td className="px-3 py-2.5">
                          <StatusBadge status={ev.status} />
                        </td>
                        <td className="truncate px-3 py-2.5 font-mono text-[11px] text-accent" title={ev.id}>
                          {shortId}
                        </td>
                        <td className="truncate px-3 py-2.5 font-medium text-ink-primary">
                          {ev.event_type}
                        </td>
                        <td className="hidden truncate px-3 py-2.5 font-mono text-[11px] lg:table-cell" title={ev.endpoint_url ?? ev.endpoint_id}>
                          <span className="text-ink-secondary">{parts.host}</span>
                          {ev.endpoint_deleted ? (
                            <span className="ml-1.5 rounded bg-red-500/10 px-1.5 py-0.5 text-[10px] text-red-500">
                              deleted
                            </span>
                          ) : null}
                        </td>
                        <td
                          className="tabular whitespace-nowrap px-3 py-2.5 font-mono text-[11px] text-ink-secondary"
                          title={`Current retry budget: ${ev.retry_count} of ${ev.max_attempts}`}
                        >
                          {ev.retry_count}/{ev.max_attempts}
                        </td>
                        <td
                          className="tabular whitespace-nowrap px-3 py-2.5 font-mono text-[11px] text-ink-muted"
                          title={`Lifetime total attempts: ${ev.total_attempts}`}
                        >
                          {ev.total_attempts}
                        </td>
                        <td className="tabular whitespace-nowrap px-3 py-2.5 text-right font-mono text-[11px] text-ink-muted">
                          {formatRelativeTime(ev.created_at)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>

          <div className="flex items-center justify-between text-xs text-ink-muted">
            <span className="tabular font-mono text-[11px]">
              Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={!hasPrev}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
              >
                <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Previous</span>
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={!hasNext}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
              >
                <span>Next</span>
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
