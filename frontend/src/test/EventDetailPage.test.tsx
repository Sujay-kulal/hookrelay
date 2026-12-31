import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/api/client';
import * as endpoints from '@/api/endpoints';
import { EventDetailPage } from '@/pages/EventDetailPage';

function renderDetail() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/deliveries/evt_fail_1']}>
        <Routes>
          <Route path="/deliveries/:id" element={<EventDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('EventDetailPage AI Insights', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(endpoints, 'getEventDetail').mockResolvedValue({
      id: 'evt_fail_1',
      endpoint_id: 'ep_01',
      endpoint_url: 'https://hooks.example.com/receiver',
      endpoint_deleted: false,
      event_type: 'invoice.paid',
      status: 'dead_letter',
      retry_count: 8,
      max_attempts: 8,
      total_attempts: 8,
      last_error: 'Receiver returned HTTP 503',
      created_at: new Date().toISOString(),
      payload: { invoice_id: 'inv_1' },
      delivery_attempts: [
        {
          id: 'att_1',
          attempt_number: 1,
          response_status: 503,
          error_message: 'Service unavailable',
          duration_ms: 300,
          created_at: new Date().toISOString(),
        },
      ],
    });
  });

  it('summarizes failure and shows similar errors', async () => {
    vi.spyOn(endpoints, 'summarizeEvent').mockResolvedValue({
      event_id: 'evt_fail_1',
      ai_summary: 'Upstream returned 503. Verify capacity and replay.',
      cached: false,
      model: 'gemini-3.5-flash-lite',
      embedding_stored: true,
    });
    vi.spyOn(endpoints, 'getSimilarEvents').mockResolvedValue({
      event_id: 'evt_fail_1',
      items: [
        {
          event_id: 'evt_sim_2',
          event_type: 'charge.failed',
          status: 'retrying',
          endpoint_url: 'https://hooks.example.com/receiver',
          endpoint_deleted: false,
          last_error: 'HTTP 503 pool exhausted',
          similarity: 0.92,
          created_at: new Date().toISOString(),
        },
      ],
    });

    const user = userEvent.setup();
    renderDetail();

    const sumBtn = await screen.findByRole('button', { name: /summarize failure/i });
    await user.click(sumBtn);
    const summaryEl = await screen.findByText(
      /upstream returned 503\. verify capacity and replay\./i
    );
    expect(summaryEl).toBeInTheDocument();
    expect(summaryEl).toHaveClass('whitespace-pre-line');

    await user.click(screen.getByRole('button', { name: /find similar/i }));
    expect(await screen.findByText('charge.failed')).toBeInTheDocument();
    expect(screen.getByText('92%')).toBeInTheDocument();
  });

  it('replaces cached summary when Refresh Summary is clicked', async () => {
    vi.spyOn(endpoints, 'getEventDetail').mockResolvedValue({
      id: 'evt_fail_1',
      endpoint_id: 'ep_01',
      endpoint_url: 'https://hooks.example.com/receiver',
      endpoint_deleted: false,
      event_type: 'invoice.paid',
      status: 'dead_letter',
      retry_count: 8,
      max_attempts: 8,
      total_attempts: 8,
      last_error: 'Receiver returned HTTP 503',
      ai_summary: 'Old cached summary text.',
      created_at: new Date().toISOString(),
      payload: { invoice_id: 'inv_1' },
      delivery_attempts: [
        {
          id: 'att_1',
          attempt_number: 1,
          response_status: 503,
          error_message: 'Service unavailable',
          duration_ms: 300,
          created_at: new Date().toISOString(),
        },
      ],
    });
    const sumSpy = vi.spyOn(endpoints, 'summarizeEvent').mockResolvedValue({
      event_id: 'evt_fail_1',
      ai_summary: 'Latest attempt returned HTTP 503.\n\n1. Check receiver.\n2. Replay.',
      cached: false,
      model: 'gemini-3.5-flash-lite',
      embedding_stored: true,
    });

    const user = userEvent.setup();
    renderDetail();

    expect(await screen.findByText('Old cached summary text.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /refresh summary/i }));
    await waitFor(() => {
      expect(sumSpy).toHaveBeenCalledWith('evt_fail_1', true);
    });
    const updated = await screen.findByText(/Latest attempt returned HTTP 503\./);
    expect(updated).toHaveClass('whitespace-pre-line');
    expect(screen.queryByText('Old cached summary text.')).not.toBeInTheDocument();
  });

  it('shows graceful quota error when AI returns 429', async () => {
    vi.spyOn(endpoints, 'summarizeEvent').mockRejectedValue(
      new ApiError(429, 'Gemini quota or rate limit exceeded. Please try again later.')
    );

    const user = userEvent.setup();
    renderDetail();

    const sumBtn = await screen.findByRole('button', { name: /summarize failure/i });
    await user.click(sumBtn);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/quota or rate limit exceeded/i);
    });
  });
});
