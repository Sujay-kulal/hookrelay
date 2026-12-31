import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { ApiError } from '@/api/client';
import { createApiKey, listApiKeys, revokeApiKey } from '@/api/endpoints';
import type { ApiKeySummary } from '@/api/types';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { CopyButton } from '@/components/ui/CopyButton';
import { Modal } from '@/components/ui/Modal';
import { EmptyState, ErrorState, LoadingBlock } from '@/components/ui/StateViews';
import { formatRelativeTime } from '@/lib/format';

export function ApiKeysPage() {
  const queryClient = useQueryClient();
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState('');
  const [rateLimit, setRateLimit] = useState(60);
  const [formError, setFormError] = useState<string | null>(null);

  // Raw API key held only in transient React state for the one-time reveal modal (never persisted)
  const [createdRawKey, setCreatedRawKey] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<ApiKeySummary | null>(null);

  const keysQuery = useQuery({
    queryKey: ['api-keys'],
    queryFn: listApiKeys,
  });

  const createMutation = useMutation({
    mutationFn: createApiKey,
    onSuccess: (res) => {
      setCreateOpen(false);
      setName('');
      setRateLimit(60);
      setFormError(null);
      setCreatedRawKey(res.api_key);
      void queryClient.invalidateQueries({ queryKey: ['api-keys'] });
    },
    onError: (err) => {
      setFormError(err instanceof ApiError ? err.detail : 'Failed to create API key.');
    },
  });

  const revokeMutation = useMutation({
    mutationFn: revokeApiKey,
    onSuccess: () => {
      setRevokeTarget(null);
      void queryClient.invalidateQueries({ queryKey: ['api-keys'] });
    },
  });

  function handleCreate(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    createMutation.mutate({ name: name.trim(), rate_limit_per_min: Number(rateLimit) });
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight text-ink-primary">API Keys</h1>
          <p className="mt-0.5 text-xs text-ink-muted">
            Authenticate <code className="font-mono text-ink-secondary">POST /api/v1/events</code>{' '}
            via <code className="font-mono text-ink-secondary">X-API-Key</code>. Raw keys are shown
            once on creation.
          </p>
        </div>
        <Button size="sm" onClick={() => setCreateOpen(true)}>
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>New Key</span>
        </Button>
      </div>

      {keysQuery.isLoading ? (
        <LoadingBlock rows={3} />
      ) : keysQuery.isError ? (
        <ErrorState
          message={keysQuery.error instanceof Error ? keysQuery.error.message : 'Failed to load API keys.'}
          onRetry={() => void keysQuery.refetch()}
        />
      ) : keysQuery.data && keysQuery.data.length === 0 ? (
        <EmptyState
          title="No API keys yet"
          description="Create an API key with a per-minute rate limit to start ingesting webhook events."
          action={
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              Create API Key
            </Button>
          }
        />
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-line-subtle text-[11px] uppercase tracking-wider text-ink-muted">
                  <th className="px-4 py-2.5 font-medium">Name</th>
                  <th className="px-4 py-2.5 font-medium">Key Prefix</th>
                  <th className="px-4 py-2.5 font-medium">Rate Limit</th>
                  <th className="px-4 py-2.5 font-medium">Created</th>
                  <th className="px-4 py-2.5 text-right font-medium">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line-subtle">
                {keysQuery.data?.map((key) => (
                  <tr key={key.id} className="transition-colors hover:bg-hover">
                    <td className="px-4 py-3 font-medium text-ink-primary">{key.name}</td>
                    <td className="px-4 py-3 font-mono text-[11px] text-ink-secondary">
                      {key.key_prefix}••••••••
                    </td>
                    <td className="tabular px-4 py-3 font-mono text-[11px] text-ink-secondary">
                      {key.rate_limit_per_min} / min
                    </td>
                    <td className="tabular px-4 py-3 font-mono text-[11px] text-ink-muted">
                      {formatRelativeTime(key.created_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={() => setRevokeTarget(key)}
                        className="rounded-md border border-line-strong px-2.5 py-1 text-[11px] font-medium text-red-500 transition-colors hover:border-red-500/40 hover:bg-red-500/10"
                      >
                        Revoke
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* Create Key Modal */}
      <Modal open={createOpen} title="Create API Key" onClose={() => setCreateOpen(false)}>
        <form onSubmit={handleCreate} className="space-y-4">
          <div>
            <label htmlFor="key-name" className="mb-1 block text-[11px] font-medium text-ink-secondary">
              Key Name
            </label>
            <input
              id="key-name"
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="input-field"
              placeholder="e.g. prod-billing-worker"
            />
          </div>
          <div>
            <label htmlFor="key-rate" className="mb-1 block text-[11px] font-medium text-ink-secondary">
              Rate Limit (requests / minute)
            </label>
            <input
              id="key-rate"
              type="number"
              required
              min={1}
              max={10000}
              value={rateLimit}
              onChange={(e) => setRateLimit(Number(e.target.value))}
              className="input-field font-mono"
            />
          </div>
          {formError ? (
            <p className="text-xs text-red-500" role="alert">
              {formError}
            </p>
          ) : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" size="sm" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={createMutation.isPending}>
              {createMutation.isPending ? 'Creating...' : 'Create Key'}
            </Button>
          </div>
        </form>
      </Modal>

      {/* One-time Raw Key Reveal Modal */}
      <Modal
        open={Boolean(createdRawKey)}
        title="Copy Your New API Key"
        onClose={() => setCreatedRawKey(null)}
      >
        <p className="mb-3 text-xs text-amber-500">
          Copy and store this raw key securely now. It will never be shown again and is not saved in
          your browser.
        </p>
        {createdRawKey ? (
          <div className="flex items-center gap-2 rounded-md border border-line-strong bg-canvas p-2.5">
            <code className="flex-1 break-all font-mono text-xs text-ink-primary">
              {createdRawKey}
            </code>
            <CopyButton value={createdRawKey} label="Copy" />
          </div>
        ) : null}
        <div className="mt-4 flex justify-end">
          <Button size="sm" onClick={() => setCreatedRawKey(null)}>
            Done
          </Button>
        </div>
      </Modal>

      {/* Revoke Confirmation */}
      <ConfirmDialog
        open={Boolean(revokeTarget)}
        title="Revoke API Key"
        description={`Revoke "${revokeTarget?.name ?? ''}"? Any service authenticating with this key will immediately receive 401 Unauthorized.`}
        confirmLabel="Revoke Key"
        isLoading={revokeMutation.isPending}
        onCancel={() => setRevokeTarget(null)}
        onConfirm={() => {
          if (revokeTarget) revokeMutation.mutate(revokeTarget.id);
        }}
      />
    </div>
  );
}
