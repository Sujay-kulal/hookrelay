import { useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Send } from 'lucide-react';
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { getSystemHealth, listEvents } from '@/api/endpoints';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { EmptyState, ErrorState, LoadingBlock } from '@/components/ui/StateViews';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { formatRelativeTime, formatUrlParts } from '@/lib/format';

export function OverviewPage() {
  const navigate = useNavigate();

  // No dedicated stats endpoint exists — compute recent numbers from GET /api/v1/events
  const eventsQuery = useQuery({
    queryKey: ['events', 'overview'],
    queryFn: () => listEvents({ limit: 50, offset: 0 }),
  });

  const healthQuery = useQuery({
    queryKey: ['health'],
    queryFn: getSystemHealth,
    retry: 1,
  });

  const events = eventsQuery.data?.items ?? [];

  const metrics = useMemo(() => {
    const counts = {
      total: events.length,
      delivered: 0,
      delivering: 0,
      pending: 0,
      retrying: 0,
      dead_letter: 0,
    };
    for (const ev of events) {
      counts[ev.status] += 1;
    }
    const successRate = counts.total ? Math.round((counts.delivered / counts.total) * 100) : 0;
    return { ...counts, successRate };
  }, [events]);

  // Group recent events into 12 five-minute buckets over the last 60 minutes
  const chartData = useMemo(() => {
    const labels = [
      '-55m', '-50m', '-45m', '-40m', '-35m', '-30m',
      '-25m', '-20m', '-15m', '-10m', '-5m', 'Now',
    ];
    const buckets = labels.map((bucket) => ({
      bucket,
      delivered: 0,
      inflight: 0,
      retrying: 0,
      dead_letter: 0,
    }));
    const nowMs = Date.now();
    for (const ev of events) {
      const ageMin = Math.max(0, (nowMs - new Date(ev.created_at).getTime()) / 60_000);
      const idx = Math.max(0, Math.min(11, 11 - Math.floor(ageMin / 5)));
      const target = buckets[idx]!;
      if (ev.status === 'delivered') target.delivered += 1;
      else if (ev.status === 'retrying') target.retrying += 1;
      else if (ev.status === 'dead_letter') target.dead_letter += 1;
      else target.inflight += 1;
    }
    return buckets;
  }, [events]);

  const pct = (n: number) => (metrics.total > 0 ? (n / metrics.total) * 100 : 0);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight text-ink-primary">Overview</h1>
          <p className="mt-0.5 text-xs text-ink-muted">
            Live delivery stream and recent webhook outcomes.
          </p>
        </div>
        <Link to="/send-event">
          <Button size="sm">
            <Send className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Send Test Event</span>
          </Button>
        </Link>
      </div>

      {eventsQuery.isLoading ? (
        <LoadingBlock rows={5} />
      ) : eventsQuery.isError ? (
        <ErrorState
          message={eventsQuery.error instanceof Error ? eventsQuery.error.message : 'Failed to load recent events.'}
          onRetry={() => void eventsQuery.refetch()}
        />
      ) : (
        <>
          {/* Unified hairline metric strip + 2px proportional status bar */}
          <Card className="overflow-hidden">
            <div className="grid grid-cols-2 divide-x divide-y divide-line-subtle lg:grid-cols-4 lg:divide-y-0">
              <div className="px-4 py-3.5">
                <div className="text-[11px] font-medium text-ink-muted">Recent Events</div>
                <div className="mt-1 flex items-baseline gap-2">
                  <span className="tabular font-mono text-2xl font-semibold text-ink-primary">
                    {metrics.total}
                  </span>
                  <span className="font-mono text-[11px] text-ink-muted">loaded</span>
                </div>
              </div>
              <div className="px-4 py-3.5">
                <div className="text-[11px] font-medium text-ink-muted">Recent Delivered</div>
                <div className="mt-1 flex items-baseline gap-2">
                  <span className="tabular font-mono text-2xl font-semibold text-ink-primary">
                    {metrics.delivered}
                  </span>
                  <span className="font-mono text-[11px] text-emerald-600 dark:text-emerald-400">
                    {metrics.successRate}%
                  </span>
                </div>
              </div>
              <div className="px-4 py-3.5">
                <div className="text-[11px] font-medium text-ink-muted">Recent Retrying</div>
                <div className="mt-1 flex items-baseline gap-2">
                  <span className="tabular font-mono text-2xl font-semibold text-ink-primary">
                    {metrics.retrying}
                  </span>
                  <span className="font-mono text-[11px] text-amber-600 dark:text-amber-400">
                    {metrics.delivering + metrics.pending} queued
                  </span>
                </div>
              </div>
              <div className="px-4 py-3.5">
                <div className="text-[11px] font-medium text-ink-muted">Recent Dead Letter</div>
                <div className="mt-1 flex items-baseline gap-2">
                  <span
                    className={`tabular font-mono text-2xl font-semibold ${
                      metrics.dead_letter > 0 ? 'text-red-500' : 'text-ink-primary'
                    }`}
                  >
                    {metrics.dead_letter}
                  </span>
                  <span className="font-mono text-[11px] text-ink-muted">exhausted</span>
                </div>
              </div>
            </div>
            <div className="flex h-[2px] w-full bg-line-subtle" aria-hidden="true">
              <div style={{ width: `${pct(metrics.delivered)}%` }} className="bg-emerald-500/80" />
              <div
                style={{ width: `${pct(metrics.delivering + metrics.pending)}%` }}
                className="bg-blue-500/80"
              />
              <div style={{ width: `${pct(metrics.retrying)}%` }} className="bg-amber-500/80" />
              <div style={{ width: `${pct(metrics.dead_letter)}%` }} className="bg-red-500/80" />
            </div>
          </Card>

          {/* Throughput Chart (Recharts) + System Health */}
          <Card className="p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-xs font-semibold text-ink-primary">Recent Delivery Throughput</h2>
                <p className="text-[11px] text-ink-muted">
                  Recent events grouped into 5-minute windows · System:{' '}
                  <span className="font-mono text-ink-secondary">
                    {healthQuery.data
                      ? `postgres=${healthQuery.data.postgres}, redis=${healthQuery.data.redis}`
                      : healthQuery.isError
                      ? 'health check unavailable'
                      : 'checking...'}
                  </span>
                </p>
              </div>
              <div className="flex items-center gap-3 text-[11px] text-ink-secondary">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-[2px] bg-emerald-500" />
                  Delivered
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-[2px] bg-blue-500" />
                  In Flight
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-[2px] bg-amber-500" />
                  Retrying
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-[2px] bg-red-500" />
                  Dead Letter
                </span>
              </div>
            </div>

            <div className="h-44 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData} margin={{ top: 4, right: 4, left: -24, bottom: 0 }}>
                  <XAxis
                    dataKey="bucket"
                    tick={{ fontSize: 10, fill: '#767680', fontFamily: 'JetBrains Mono' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    allowDecimals={false}
                    tick={{ fontSize: 10, fill: '#767680', fontFamily: 'JetBrains Mono' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    cursor={{ fill: 'var(--bg-hover)' }}
                    contentStyle={{
                      backgroundColor: 'var(--bg-elevated)',
                      border: '1px solid var(--border-strong)',
                      borderRadius: 6,
                      fontSize: 11,
                      fontFamily: 'JetBrains Mono',
                    }}
                  />
                  <Bar dataKey="delivered" stackId="a" fill="#10b981" radius={[2, 2, 0, 0]} maxBarSize={22} />
                  <Bar dataKey="inflight" stackId="a" fill="#3b82f6" radius={[2, 2, 0, 0]} maxBarSize={22} />
                  <Bar dataKey="retrying" stackId="a" fill="#f59e0b" radius={[2, 2, 0, 0]} maxBarSize={22} />
                  <Bar dataKey="dead_letter" stackId="a" fill="#ef4444" radius={[2, 2, 0, 0]} maxBarSize={22} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </Card>

          {/* Recent Events Table */}
          {events.length === 0 ? (
            <EmptyState
              title="No recent events"
              description="Send a test webhook event to populate delivery metrics and inspect attempt timelines."
              action={
                <Link to="/send-event">
                  <Button size="sm">Send Test Event</Button>
                </Link>
              }
            />
          ) : (
            <Card className="overflow-hidden">
              <div className="flex items-center justify-between border-b border-line-subtle px-4 py-3">
                <h2 className="text-xs font-semibold text-ink-primary">Recent Deliveries</h2>
                <Link to="/deliveries" className="text-[11px] font-medium text-accent hover:underline">
                  View all &rarr;
                </Link>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full table-fixed text-left text-xs">
                  <thead>
                    <tr className="border-b border-line-subtle text-[11px] uppercase tracking-wider text-ink-muted">
                      <th className="w-[118px] px-3 py-2.5 font-medium">Status</th>
                      <th className="px-3 py-2.5 font-medium">Event</th>
                      <th className="hidden px-3 py-2.5 font-medium lg:table-cell">Destination</th>
                      <th className="w-[62px] px-3 py-2.5 font-medium">Retry</th>
                      <th className="w-[54px] px-3 py-2.5 font-medium">Total</th>
                      <th className="w-[70px] px-3 py-2.5 text-right font-medium">Time</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line-subtle">
                    {events.slice(0, 6).map((ev) => {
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
                          <td className="truncate px-3 py-2.5">
                            <span className="font-medium text-ink-primary">{ev.event_type}</span>
                            <span className="ml-2 font-mono text-[11px] text-ink-muted" title={ev.id}>
                              {shortId}
                            </span>
                          </td>
                          <td className="hidden truncate px-3 py-2.5 font-mono text-[11px] lg:table-cell" title={ev.endpoint_url ?? ev.endpoint_id}>
                            <span className="text-ink-secondary">{parts.host}</span>
                            <span className="text-ink-muted">{parts.path}</span>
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
          )}
        </>
      )}
    </div>
  );
}
