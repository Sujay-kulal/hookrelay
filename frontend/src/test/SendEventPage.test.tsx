import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as endpoints from '@/api/endpoints';
import { SendEventPage } from '@/pages/SendEventPage';

function renderWithProviders() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SendEventPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('SendEventPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(endpoints, 'listEndpoints').mockResolvedValue([
      {
        id: 'ep_01',
        url: 'https://api.example.com/webhooks',
        description: 'Billing',
        is_active: true,
        created_at: new Date().toISOString(),
      },
    ]);
  });

  it('validates invalid JSON and disables submit button', async () => {
    const user = userEvent.setup();
    renderWithProviders();

    const textarea = await screen.findByLabelText(/json payload/i);
    await user.clear(textarea);
    await user.type(textarea, '{{broken');

    expect(screen.getByText(/invalid json/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /send request/i })).toBeDisabled();
  });

  it('shows 202 Accepted response after submitting valid payload', async () => {
    vi.spyOn(endpoints, 'sendTestEvent').mockResolvedValue({
      httpStatus: 202,
      data: {
        id: 'evt_12345',
        status: 'pending',
        idempotency_key: 'idem_1',
        deduplicated: false,
      },
    });

    const user = userEvent.setup();
    renderWithProviders();

    const apiKeyInput = await screen.findByLabelText(/x-api-key/i);
    await user.clear(apiKeyInput);
    await user.type(apiKeyInput, 'hr_live_test_key');
    await user.click(screen.getByRole('button', { name: /send request/i }));

    await waitFor(() => {
      expect(screen.getByText(/http 202 accepted/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/evt_12345/)).toBeInTheDocument();
  });
});
