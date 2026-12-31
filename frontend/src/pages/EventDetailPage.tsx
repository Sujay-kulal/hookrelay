import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, RotateCcw } from 'lucide-react';
import { ApiError } from '@/api/client';
import { getEventDetail, replayEvent } from '@/api/endpoints';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { CopyButton } from '@/components/ui/CopyButton';
import { ErrorState, LoadingBlock } from '@/components/ui/StateViews';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { formatRelativeTime, formatTimestamp } from '@/lib/format';

export function EventDetailPage() {
  const { id = '' } = useParams();
  const queryClient = useQueryClient();
  const [replayFeedback, setReplayFeedback] = useState<{ tone: 'ok' | 'err'; text: string } | null>(
    null
  );

  const eventQuery = useQuery({
    queryKey: ['event', id],
    queryFn: () => getEventDetail(id),
    enabled: Boolean(id),
  });

  const replayMutation = useMutation({
    mutationFn: () => replayEvent(id),
    onSuccess: () => {
      setReplayFeedback({ tone: 'ok', text: 'Replay accepted (202). Refreshing attempt timeline.' });
      void queryClient.invalidateQueries({ queryKey: ['event', id] });
      void queryClient.invalidateQueries({ queryKey: ['events'] });
    },
    onError: (err) => {
      setReplayFeedback({
        tone: 'err',
        text: err instanceof ApiError ? err.detail : 'Unable to replay event.',
      });
    },
  });

  if (eventQuery.isLoading) {
    return <LoadingBlock rows={5} />;
  }

  if (eventQuery.isError || !eventQuery.data) {
    return (
      <ErrorState
        message={
          eventQuery.error instanceof Error ? eventQuery.error.message : 'Event could not be loaded.'
        }
        onRetry={() => void eventQuery.refetch()}
      />
    );
  }

  const ev = eventQuery.data;
  const replayBlockedReason =
    ev.status === 'delivering'
      ? 'Cannot replay while event is currently delivering.'
      : ev.endpoint_deleted
      ? 'Cannot replay because the target endpoint was deleted.'
      : null;

  const formattedPayload = JSON.stringify(ev.payload ?? {}, null, 2);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line-subtle pb-4">
        <div className="flex items-center gap-3">
          <Link
            to="/deliveries"
            className="rounded-md border border-line-strong bg-elevated p-1.5 text-ink-secondary hover:text-ink-primary"
            aria-label="Back to deliveries"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          </Link>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="font-mono text-base font-semibold text-ink-primary">{ev.id}</h1>
              <StatusBadge status={ev.status} />
            </div>
            <p className="mt-0.5 font-mono text-xs text-ink-muted">
              {ev.event_type} &rarr; {ev.endpoint_url ?? ev.endpoint_id}
              {ev.endpoint_deleted ? (
                <span className="ml-2 text-red-500">(endpoint deleted)</span>
              ) : null}
            </p>
          </div>
        </div>

        <Button
          size="sm"
          disabled={Boolean(replayBlockedReason) || replayMutation.isPending}
          title={replayBlockedReason ?? 'Replay this webhook event'}
          onClick={() => {
            setReplayFeedback(null);
            replayMutation.mutate();
          }}
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{replayMutation.isPending ? 'Replaying...' : 'Replay Event'}</span>
        </Button>
      </div>

      {replayBlockedReason ? (
        <p className="rounded-md border border-amber-500/25 bg-amber-500/10 px-3 py-2 text-xs text-amber-500">
          {replayBlockedReason}
        </p>
      ) : null}

      {replayFeedback ? (
        <p
          role={replayFeedback.tone === 'err' ? 'alert' : 'status'}
          className={`rounded-md border px-3 py-2 text-xs ${
            replayFeedback.tone === 'ok'
              ? 'border-emerald-500/25 bg-emerald-500/10 text-emerald-500'
              : 'border-red-500/25 bg-red-500/10 text-red-500'
          }`}
        >
          {replayFeedback.text}
        </p>
      ) : null}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Connected Attempt Timeline */}
        <Card className="p-4 lg:col-span-7">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-xs font-semibold text-ink-primary">Attempt Timeline</h2>
            <span className="tabular font-mono text-[11px] text-ink-muted">
              {ev.delivery_attempts.length} attempt(s)
            </span>
          </div>

          {ev.delivery_attempts.length === 0 ? (
            <p className="font-mono text-xs text-ink-muted">
              No delivery attempts recorded yet.
            </p>
          ) : (
            <ol className="relative ml-2 space-y-4 border-l border-line-strong">
              {ev.delivery_attempts.map((attempt) => {
                const isOk =
                  attempt.response_status !== null &&
                  attempt.response_status >= 200 &&
                  attempt.response_status < 300;
                const dotColor = isOk
                  ? 'bg-emerald-500'
                  : attempt.response_status !== null
                  ? 'bg-red-500'
                  : 'bg-blue-500';

                return (
                  <li key={attempt.id} className="relative pl-5">
                    <span
                      className={`absolute -left-[4.5px] top-1.5 h-2 w-2 rounded-full ${dotColor}`}
                      aria-hidden="true"
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-xs font-medium text-ink-primary">
                          Attempt #{attempt.attempt_number}
                        </span>
                        <span
                          className={`tabular font-mono text-[11px] font-medium ${
                            isOk
                              ? 'text-emerald-500'
                              : attempt.response_status !== null
                              ? 'text-red-500'
                              : 'text-blue-400'
                          }`}
                        >
                          {attempt.response_status !== null ? `HTTP ${attempt.response_status}` : 'In Flight'}
                        </span>
                        <span className="tabular font-mono text-[11px] text-ink-muted">
                          {attempt.duration_ms !== null ? `${attempt.duration_ms}ms` : '—'}
                        </span>
                      </div>
                      <span className="tabular font-mono text-[11px] text-ink-muted">
                        {formatTimestamp(attempt.created_at)}
                      </span>
                    </div>
                    {attempt.error_message ? (
                      <div className="mt-1.5 rounded-md border border-red-500/20 bg-red-500/5 px-2.5 py-1.5 font-mono text-[11px] text-red-500">
                        {attempt.error_message}
                      </div>
                    ) : (
                      <p className="mt-1 text-[11px] text-ink-muted">
                        Response accepted without error.
                      </p>
                    )}
                  </li>
                );
              })}
            </ol>
          )}
        </Card>

        {/* Metadata & Payload */}
        <div className="space-y-4 lg:col-span-5">
          <Card className="p-4">
            <h2 className="mb-3 text-xs font-semibold text-ink-primary">Delivery Metadata</h2>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-xs">
              <div>
                <dt className="text-[11px] text-ink-muted">retry_count</dt>
                <dd className="tabular mt-0.5 font-mono text-ink-primary">{ev.retry_count}</dd>
              </div>
              <div>
                <dt className="text-[11px] text-ink-muted">max_attempts</dt>
                <dd className="tabular mt-0.5 font-mono text-ink-primary">{ev.max_attempts}</dd>
              </div>
              <div>
                <dt className="text-[11px] text-ink-muted">total_attempts</dt>
                <dd className="tabular mt-0.5 font-mono text-ink-primary">{ev.total_attempts}</dd>
              </div>
              <div>
                <dt className="text-[11px] text-ink-muted">created_at</dt>
                <dd className="tabular mt-0.5 font-mono text-ink-primary">
                  {formatRelativeTime(ev.created_at)}
                </dd>
              </div>
            </dl>
          </Card>

          <Card className="overflow-hidden">
            <div className="flex items-center justify-between border-b border-line-subtle bg-elevated/40 px-4 py-2.5">
              <span className="text-xs font-semibold text-ink-primary">Payload</span>
              <CopyButton value={formattedPayload} label="Copy" />
            </div>
            <pre className="overflow-x-auto bg-canvas p-3.5 font-mono text-xs leading-relaxed text-ink-primary">
              {formattedPayload}
            </pre>
          </Card>
        </div>
      </div>
    </div>
  );
}
