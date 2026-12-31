import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { ApiError } from '@/api/client';
import {
  createEndpoint,
  deleteEndpoint,
  listEndpoints,
  updateEndpoint,
} from '@/api/endpoints';
import type { EndpointSummary } from '@/api/types';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { CopyButton } from '@/components/ui/CopyButton';
import { Modal } from '@/components/ui/Modal';
import { EmptyState, ErrorState, LoadingBlock } from '@/components/ui/StateViews';

export function EndpointsPage() {
  const queryClient = useQueryClient();

  const [createOpen, setCreateOpen] = useState(false);
  const [url, setUrl] = useState('');
  const [description, setDescription] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  // Signing secret kept only in transient state for one-time reveal (never stored)
  const [createdSecret, setCreatedSecret] = useState<string | null>(null);

  const [editTarget, setEditTarget] = useState<EndpointSummary | null>(null);
  const [editUrl, setEditUrl] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editError, setEditError] = useState<string | null>(null);

  const [deleteTarget, setDeleteTarget] = useState<EndpointSummary | null>(null);

  const endpointsQuery = useQuery({
    queryKey: ['endpoints'],
    queryFn: listEndpoints,
  });

  const createMutation = useMutation({
    mutationFn: createEndpoint,
    onSuccess: (res) => {
      setCreateOpen(false);
      setUrl('');
      setDescription('');
      setFormError(null);
      setCreatedSecret(res.signing_secret);
      void queryClient.invalidateQueries({ queryKey: ['endpoints'] });
    },
    onError: (err) => {
      setFormError(err instanceof ApiError ? err.detail : 'Failed to create endpoint.');
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: { url?: string; description?: string; is_active?: boolean } }) =>
      updateEndpoint(id, patch),
    onSuccess: () => {
      setEditTarget(null);
      setEditError(null);
      void queryClient.invalidateQueries({ queryKey: ['endpoints'] });
    },
    onError: (err) => {
      setEditError(err instanceof ApiError ? err.detail : 'Failed to update endpoint.');
    },
  });

  const deleteMutation = useMutation({
    mutationFn: deleteEndpoint,
    onSuccess: () => {
      setDeleteTarget(null);
      void queryClient.invalidateQueries({ queryKey: ['endpoints'] });
      void queryClient.invalidateQueries({ queryKey: ['events'] });
    },
  });

  function handleCreate(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    createMutation.mutate({ url: url.trim(), description: description.trim() });
  }

  function openEdit(ep: EndpointSummary) {
    setEditTarget(ep);
    setEditUrl(ep.url);
    setEditDesc(ep.description);
    setEditError(null);
  }

  function handleEdit(e: FormEvent) {
    e.preventDefault();
    if (!editTarget) return;
    setEditError(null);
    updateMutation.mutate({
      id: editTarget.id,
      patch: { url: editUrl.trim(), description: editDesc.trim() },
    });
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight text-ink-primary">Endpoints</h1>
          <p className="mt-0.5 text-xs text-ink-muted">
            Webhook receiver URLs with per-endpoint HMAC signing secrets.
          </p>
        </div>
        <Button size="sm" onClick={() => setCreateOpen(true)}>
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Add Endpoint</span>
        </Button>
      </div>

      {endpointsQuery.isLoading ? (
        <LoadingBlock rows={3} />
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
          title="No endpoints configured"
          description="Add a destination HTTPS URL to begin receiving signed webhook deliveries."
          action={
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              Add Endpoint
            </Button>
          }
        />
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-line-subtle text-[11px] uppercase tracking-wider text-ink-muted">
                  <th className="px-4 py-2.5 font-medium">State</th>
                  <th className="px-4 py-2.5 font-medium">URL &amp; Description</th>
                  <th className="px-4 py-2.5 font-medium">ID</th>
                  <th className="px-4 py-2.5 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line-subtle">
                {endpointsQuery.data?.map((ep) => (
                  <tr key={ep.id} className="transition-colors hover:bg-hover">
                    <td className="whitespace-nowrap px-4 py-3">
                      <span
                        className={`inline-flex items-center gap-1.5 text-[11px] font-medium ${
                          ep.is_active
                            ? 'text-emerald-600 dark:text-emerald-400'
                            : 'text-ink-muted'
                        }`}
                      >
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${
                            ep.is_active ? 'bg-emerald-500' : 'bg-zinc-500'
                          }`}
                        />
                        {ep.is_active ? 'Active' : 'Paused'}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <div className="break-all font-mono text-xs text-ink-primary">{ep.url}</div>
                      <div className="mt-0.5 text-[11px] text-ink-muted">
                        {ep.description || '—'}
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-mono text-[11px] text-ink-muted">
                      {ep.id}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => openEdit(ep)}
                          className="rounded-md border border-line-strong bg-elevated px-2.5 py-1 text-[11px] font-medium text-ink-secondary transition-colors hover:text-ink-primary"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            updateMutation.mutate({
                              id: ep.id,
                              patch: { is_active: !ep.is_active },
                            })
                          }
                          className="rounded-md border border-line-strong bg-elevated px-2.5 py-1 text-[11px] font-medium text-ink-secondary transition-colors hover:text-ink-primary"
                        >
                          {ep.is_active ? 'Pause' : 'Resume'}
                        </button>
                        <button
                          type="button"
                          onClick={() => setDeleteTarget(ep)}
                          className="rounded-md border border-line-strong px-2.5 py-1 text-[11px] font-medium text-red-500 transition-colors hover:border-red-500/40 hover:bg-red-500/10"
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* Create Endpoint Modal */}
      <Modal open={createOpen} title="Add Webhook Endpoint" onClose={() => setCreateOpen(false)}>
        <form onSubmit={handleCreate} className="space-y-4">
          <div>
            <label htmlFor="ep-url" className="mb-1 block text-[11px] font-medium text-ink-secondary">
              Destination URL
            </label>
            <input
              id="ep-url"
              type="url"
              required
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              className="input-field font-mono"
              placeholder="https://api.example.com/webhooks"
            />
          </div>
          <div>
            <label htmlFor="ep-desc" className="mb-1 block text-[11px] font-medium text-ink-secondary">
              Description
            </label>
            <input
              id="ep-desc"
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              className="input-field"
              placeholder="Billing service receiver"
            />
          </div>
          {formError ? (
            <p className="rounded-md border border-red-500/25 bg-red-500/10 px-3 py-2 text-xs text-red-500" role="alert">
              {formError}
            </p>
          ) : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" size="sm" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={createMutation.isPending}>
              {createMutation.isPending ? 'Creating...' : 'Create Endpoint'}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Edit Endpoint Modal */}
      <Modal open={Boolean(editTarget)} title="Edit Endpoint" onClose={() => setEditTarget(null)}>
        <form onSubmit={handleEdit} className="space-y-4">
          <div>
            <label htmlFor="edit-ep-url" className="mb-1 block text-[11px] font-medium text-ink-secondary">
              Destination URL
            </label>
            <input
              id="edit-ep-url"
              type="url"
              required
              value={editUrl}
              onChange={(e) => setEditUrl(e.target.value)}
              className="input-field font-mono"
            />
          </div>
          <div>
            <label htmlFor="edit-ep-desc" className="mb-1 block text-[11px] font-medium text-ink-secondary">
              Description
            </label>
            <input
              id="edit-ep-desc"
              type="text"
              value={editDesc}
              onChange={(e) => setEditDesc(e.target.value)}
              className="input-field"
            />
          </div>
          {editError ? (
            <p className="rounded-md border border-red-500/25 bg-red-500/10 px-3 py-2 text-xs text-red-500" role="alert">
              {editError}
            </p>
          ) : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" size="sm" onClick={() => setEditTarget(null)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={updateMutation.isPending}>
              {updateMutation.isPending ? 'Saving...' : 'Save Changes'}
            </Button>
          </div>
        </form>
      </Modal>

      {/* One-time Signing Secret Reveal Modal */}
      <Modal
        open={Boolean(createdSecret)}
        title="Copy Signing Secret"
        onClose={() => setCreatedSecret(null)}
      >
        <p className="mb-3 text-xs text-amber-500">
          Save this HMAC signing secret now to verify incoming signatures. It is shown only once and
          never stored in browser storage.
        </p>
        {createdSecret ? (
          <div className="flex items-center gap-2 rounded-md border border-line-strong bg-canvas p-2.5">
            <code className="flex-1 break-all font-mono text-xs text-ink-primary">
              {createdSecret}
            </code>
            <CopyButton value={createdSecret} label="Copy" />
          </div>
        ) : null}
        <div className="mt-4 flex justify-end">
          <Button size="sm" onClick={() => setCreatedSecret(null)}>
            Done
          </Button>
        </div>
      </Modal>

      {/* Delete Confirmation */}
      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Delete Endpoint"
        description={`Delete "${deleteTarget?.url ?? ''}"? Historical deliveries stay viewable, but replaying events for this endpoint will be blocked (409).`}
        confirmLabel="Delete Endpoint"
        isLoading={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (deleteTarget) deleteMutation.mutate(deleteTarget.id);
        }}
      />
    </div>
  );
}
