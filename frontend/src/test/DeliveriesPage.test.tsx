import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as endpoints from '@/api/endpoints';
import { DeliveriesPage } from '@/pages/DeliveriesPage';

describe('DeliveriesPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(endpoints, 'listEndpoints').mockResolvedValue([
      {
        id: 'ep_01',
        url: 'https://api.example.com/webhooks',
        description: 'Primary',
        is_active: true,
        created_at: new Date().toISOString(),
      },
    ]);
  });

  it('renders deliveries and re-queries when status filter changes', async () => {
    const listEventsSpy = vi.spyOn(endpoints, 'listEvents').mockResolvedValue({
      items: [
        {
          id: 'evt_abc123',
          endpoint_id: 'ep_01',
          endpoint_url: 'https://api.example.com/webhooks',
          endpoint_deleted: false,
          event_type: 'invoice.paid',
          status: 'delivered',
          retry_count: 2,
          max_attempts: 8,
          total_attempts: 10,
          created_at: new Date().toISOString(),
        },
      ],
      total: 1,
      limit: 20,
      offset: 0,
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <DeliveriesPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText('evt_abc123')).toBeInTheDocument();
    expect(screen.getByText('2/8')).toBeInTheDocument();
    expect(screen.getByText('10')).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText(/filter by status/i), 'dead_letter');
    await waitFor(() => {
      expect(listEventsSpy).toHaveBeenCalledWith(
        expect.objectContaining({ status: 'dead_letter', offset: 0 })
      );
    });
  });
});
