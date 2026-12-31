import { useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Send } from 'lucide-react';
import { ApiError } from '@/api/client';
import { listEndpoints, sendTestEvent, USE_MOCK } from '@/api/endpoints';
import { DEMO_API_KEY } from '@/api/mockData';
import type { SendEventResult } from '@/api/types';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { EmptyState, ErrorState, LoadingBlock } from '@/components/ui/StateViews';
import { formatUrlParts, safeJsonParse } from '@/lib/format';

const DEFAULT_PAYLOAD = JSON.stringify(
  {
    invoice_id: 'inv_2026_8841',
    amount_cents: 4900,
    currency: 'USD',
    customer: 'acme_corp',
  },
  null,
  2
);

export function SendEventPage() {
  const queryClient = useQueryClient();
  const endpointsQuery = useQuery({
    queryKey: ['endpoints'],
    queryFn: listEndpoints,
  });

  const [endpointId, setEndpointId] = useState('');
  const [eventType, setEventType] = useState('invoice.paid');
  // Raw API key is kept strictly in component state — never written to localStorage/sessionStorage
  const [apiKey, setApiKey] = useState(USE_MOCK ? DEMO_API_KEY : '');
  const [idempotencyKey, setIdempotencyKey] = useState('');
  const [payloadText, setPayloadText] = useState(DEFAULT_PAYLOAD);
  const [result, setResult] = useState<SendEventResult | null>(null);
  const [submitError, setSubmitError] = useState<{ status?: number; message: string } | null>(null);

  useEffect(() => {
    if (!endpointId && endpointsQuery.data && endpointsQuery.data.length > 0) {
      setEndpointId(endpointsQuery.data[0]!.id);
    }
  }, [endpointId, endpointsQuery.data]);

  const parsedJson = safeJsonParse(payloadText);

  const sendMutation = useMutation({
    mutationFn: () => {
      if (!parsedJson.ok) {
        throw new Error(parsedJson.error);
      }
      return sendTestEvent(
        {
          endpoint_id: endpointId,
          event_type: eventType.trim(),
          payload: parsedJson.value,
        },
        apiKey,
        idempotencyKey || undefined
      );
    },
    onSuccess: (res) => {
      setSubmitError(null);
      setResult(res);
      void queryClient.invalidateQueries({ queryKey: ['events'] });
    },
    onError: (err) => {
      setResult(null);
      if (err instanceof ApiError) {
        const retryMsg =
          err.status === 429 && err.retryAfter
            ? ` Retry after ${err.retryAfter}s.`
            : '';
        setSubmitError({ status: err.status, message: `${err.detail}${retryMsg}` });
      } else {
        setSubmitError({
          message: err instanceof Error ? err.message : 'Failed to send event.',
        });
      }
    },
  });

  function handleFormatJson() {
    if (parsedJson.ok) {
      setPayloadText(JSON.stringify(parsedJson.value, null, 2));
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!parsedJson.ok) return;
    setSubmitError(null);
    sendMutation.mutate();
  }

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-lg font-semibold tracking-tight text-ink-primary">Send Test Event</h1>
        <p className="mt-0.5 text-xs text-ink-muted">
          Dispatch a webhook to <code className="font-mono text-ink-secondary">POST /api/v1/events</code>{' '}
          and inspect <code className="font-mono">202 Accepted</code> or{' '}
          <code className="font-mono">200 OK</code> deduplication responses.
        </p>
      </div>

      {endpointsQuery.isLoading ? (
        <LoadingBlock rows={4} />
      ) : endpointsQuery.isError ? (
        <ErrorState
          message={
            endpointsQuery.error instanceof Error
              ? endpointsQuery.error.message
              : 'Failed to load endpoints.'
          }
          onRetry={() => void endpointsQuery.refetch()}
        />
      ) : endpointsQuery.data && endpointsQuery.data.length === 0 ? (
        <EmptyState
          title="No endpoints available"
          description="Create at least one webhook endpoint before sending a test event."
          action={
            <Link to="/endpoints">
              <Button size="sm">Go to Endpoints</Button>
            </Link>
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <Card className="p-4 lg:col-span-7">
            <form onSubmit={handleSubmit} className="space-y-4">
              <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                <div>
                  <label htmlFor="se-endpoint" className="mb-1 block text-[11px] font-medium text-ink-secondary">
                    Endpoint
                  </label>
                  <select
                    id="se-endpoint"
                    value={endpointId}
                    onChange={(e) => setEndpointId(e.target.value)}
                    className="input-field font-mono"
                    required
                  >
                    {endpointsQuery.data?.map((ep) => (
                      <option key={ep.id} value={ep.id}>
                        {ep.id} — {formatUrlParts(ep.url).host}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label htmlFor="se-type" className="mb-1 block text-[11px] font-medium text-ink-secondary">
                    Event Type
                  </label>
                  <input
                    id="se-type"
                    type="text"
                    required
                    value={eventType}
                    onChange={(e) => setEventType(e.target.value)}
                    className="input-field font-mono"
                    placeholder="invoice.paid"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                <div>
                  <label htmlFor="se-apikey" className="mb-1 block text-[11px] font-medium text-ink-secondary">
                    X-API-Key <span className="text-ink-muted">(never stored)</span>
                  </label>
                  <input
                    id="se-apikey"
                    type="password"
                    required
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    className="input-field font-mono"
                    placeholder="hr_live_..."
                  />
                </div>

                <div>
                  <label htmlFor="se-idemp" className="mb-1 block text-[11px] font-medium text-ink-secondary">
                    Idempotency-Key <span className="text-ink-muted">(optional)</span>
                  </label>
                  <input
                    id="se-idemp"
                    type="text"
                    value={idempotencyKey}
                    onChange={(e) => setIdempotencyKey(e.target.value)}
                    className="input-field font-mono"
                    placeholder="idem_invoice_8841"
                  />
                </div>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label htmlFor="se-payload" className="text-[11px] font-medium text-ink-secondary">
                    JSON Payload
                  </label>
                  <div className="flex items-center gap-2.5">
                    <span
                      className={`font-mono text-[11px] ${
                        parsedJson.ok ? 'text-emerald-500' : 'text-red-500'
                      }`}
                    >
                      {parsedJson.ok ? 'Valid JSON' : 'Invalid JSON'}
                    </span>
                    <button
                      type="button"
                      onClick={handleFormatJson}
                      disabled={!parsedJson.ok}
                      className="font-mono text-[11px] text-accent hover:underline disabled:opacity-40"
                    >
                      Format
                    </button>
                  </div>
                </div>
                <textarea
                  id="se-payload"
                  rows={8}
                  value={payloadText}
                  onChange={(e) => setPayloadText(e.target.value)}
                  className="input-field font-mono leading-relaxed"
                  spellCheck={false}
                />
                {!parsedJson.ok ? (
                  <p className="mt-1 font-mono text-[11px] text-red-500" role="alert">
                    {parsedJson.error}
                  </p>
                ) : null}
              </div>

              <div className="flex justify-end">
                <Button type="submit" size="sm" disabled={!parsedJson.ok || sendMutation.isPending}>
                  <Send className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{sendMutation.isPending ? 'Sending...' : 'Send Request'}</span>
                </Button>
              </div>
            </form>
          </Card>

          <Card className="flex flex-col overflow-hidden lg:col-span-5">
            <div className="flex items-center justify-between border-b border-line-subtle bg-elevated/50 px-4 py-2.5">
              <span className="text-xs font-medium text-ink-primary">Response</span>
              {result ? (
                <span
                  className={`font-mono text-[11px] font-semibold ${
                    result.httpStatus === 202 ? 'text-emerald-500' : 'text-blue-400'
                  }`}
                >
                  HTTP {result.httpStatus} {result.data.deduplicated ? 'OK (deduplicated)' : 'Accepted'}
                </span>
              ) : submitError ? (
                <span className="font-mono text-[11px] font-semibold text-red-500">
                  {submitError.status ? `HTTP ${submitError.status}` : 'Error'}
                </span>
              ) : (
                <span className="font-mono text-[11px] text-ink-muted">Idle</span>
              )}
            </div>

            <div className="flex flex-1 flex-col p-4">
              {submitError ? (
                <div
                  className="rounded-md border border-red-500/25 bg-red-500/10 p-3 font-mono text-xs text-red-500"
                  role="alert"
                >
                  {submitError.message}
                </div>
              ) : result ? (
                <>
                  <pre className="overflow-x-auto rounded-md border border-line-subtle bg-canvas p-3 font-mono text-xs leading-relaxed text-ink-primary">
                    {JSON.stringify(result.data, null, 2)}
                  </pre>
                  <div className="mt-3 flex items-center justify-between border-t border-line-subtle pt-3">
                    <span className="text-[11px] text-ink-muted">
                      {result.data.deduplicated
                        ? 'Matched existing Idempotency-Key'
                        : 'Event accepted for delivery'}
                    </span>
                    <Link
                      to={`/deliveries/${result.data.id}`}
                      className="text-xs font-medium text-accent hover:underline"
                    >
                      Inspect &rarr;
                    </Link>
                  </div>
                </>
              ) : (
                <div className="flex flex-1 items-center justify-center font-mono text-xs text-ink-muted">
                  Submit the form to view the API response.
                </div>
              )}
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
