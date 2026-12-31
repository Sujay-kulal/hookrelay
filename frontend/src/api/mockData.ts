import type { ApiKeySummary, EndpointSummary, WebhookEventDetail } from './types';

const now = Date.now();
const minsAgo = (m: number): string => new Date(now - m * 60_000).toISOString();

export const DEMO_EMAIL = 'dev@hookrelay.local';
export const DEMO_PASSWORD = 'password123';
export const DEMO_API_KEY = 'hr_live_9f8a_demo_key_for_testing';

const EP_BILLING = 'https://api.acme-billing.example/webhooks/hookrelay';
const EP_ALERTS = 'https://hooks.ops-alerts.example/v1/ingest';
const EP_CRM = 'https://legacy-crm.example/inbound/events';

export function createInitialApiKeys(): ApiKeySummary[] {
  return [
    {
      id: 'key_01',
      name: 'prod-billing-worker',
      key_prefix: 'hr_live_9f8a',
      rate_limit_per_min: 120,
      created_at: minsAgo(4320),
    },
    {
      id: 'key_02',
      name: 'staging-ci-runner',
      key_prefix: 'hr_live_3c1d',
      rate_limit_per_min: 30,
      created_at: minsAgo(1440),
    },
  ];
}

export function createInitialEndpoints(): EndpointSummary[] {
  return [
    {
      id: 'ep_01',
      url: EP_BILLING,
      description: 'Primary billing & invoice processor',
      is_active: true,
      created_at: minsAgo(5200),
    },
    {
      id: 'ep_02',
      url: EP_ALERTS,
      description: 'Ops notification relay',
      is_active: true,
      created_at: minsAgo(2800),
    },
    {
      id: 'ep_03',
      url: EP_CRM,
      description: 'Legacy CRM sync (paused during migration)',
      is_active: false,
      created_at: minsAgo(9000),
    },
  ];
}

function makeDelivered(
  id: string,
  endpoint_id: string,
  endpoint_url: string,
  event_type: string,
  ageMin: number,
  durationMs: number,
  payload: Record<string, unknown>
): WebhookEventDetail {
  return {
    id,
    endpoint_id,
    endpoint_url,
    endpoint_deleted: false,
    event_type,
    status: 'delivered',
    retry_count: 1,
    max_attempts: 8,
    total_attempts: 1,
    created_at: minsAgo(ageMin),
    payload,
    delivery_attempts: [
      {
        id: `att_${id.slice(-4)}`,
        attempt_number: 1,
        response_status: 200,
        response_body_snippet: '{"received":true}',
        error_message: null,
        duration_ms: durationMs,
        created_at: minsAgo(ageMin),
      },
    ],
  };
}

export function createInitialEvents(): WebhookEventDetail[] {
  return [
    {
      id: 'evt_3d88f2a0',
      endpoint_id: 'ep_01',
      endpoint_url: EP_BILLING,
      endpoint_deleted: false,
      event_type: 'subscription.renewed',
      status: 'delivering',
      retry_count: 0,
      max_attempts: 8,
      total_attempts: 1,
      created_at: minsAgo(1),
      payload: { sub_id: 'sub_4410', seats: 12 },
      delivery_attempts: [
        {
          id: 'att_401',
          attempt_number: 1,
          response_status: null,
          error_message: null,
          duration_ms: 95,
          created_at: minsAgo(1),
        },
      ],
    },
    {
      id: 'evt_1a64c9b2',
      endpoint_id: 'ep_02',
      endpoint_url: EP_ALERTS,
      endpoint_deleted: false,
      event_type: 'user.invited',
      status: 'pending',
      retry_count: 0,
      max_attempts: 8,
      total_attempts: 0,
      created_at: minsAgo(2),
      payload: { email: 'engineer@acme.example', role: 'admin' },
      delivery_attempts: [],
    },
    makeDelivered('evt_9f2a8c41', 'ep_01', EP_BILLING, 'invoice.paid', 3, 142, {
      invoice_id: 'inv_8839',
      amount_cents: 12900,
      currency: 'USD',
    }),
    makeDelivered('evt_6b10d3e8', 'ep_01', EP_BILLING, 'charge.succeeded', 4, 118, {
      charge_id: 'ch_9044',
      amount_cents: 4900,
    }),
    {
      id: 'evt_7b4e11d9',
      endpoint_id: 'ep_02',
      endpoint_url: EP_ALERTS,
      endpoint_deleted: false,
      event_type: 'deployment.failed',
      status: 'retrying',
      retry_count: 2,
      max_attempts: 8,
      total_attempts: 2,
      created_at: minsAgo(8),
      payload: { service: 'checkout-api', env: 'prod', sha: 'a91f3c2' },
      delivery_attempts: [
        {
          id: 'att_201',
          attempt_number: 1,
          response_status: 503,
          error_message: 'Upstream service temporarily unavailable',
          duration_ms: 814,
          created_at: minsAgo(8),
        },
        {
          id: 'att_202',
          attempt_number: 2,
          response_status: 502,
          error_message: 'Bad gateway from origin proxy',
          duration_ms: 632,
          created_at: minsAgo(5),
        },
      ],
    },
    makeDelivered('evt_4c92a7f1', 'ep_02', EP_ALERTS, 'alert.resolved', 11, 131, {
      alert_id: 'al_319',
      severity: 'medium',
    }),
    makeDelivered('evt_2a18f6b4', 'ep_01', EP_BILLING, 'invoice.paid', 14, 109, {
      invoice_id: 'inv_8832',
      amount_cents: 2900,
    }),
    {
      id: 'evt_5c19a0e4',
      endpoint_id: 'ep_03',
      endpoint_url: EP_CRM,
      endpoint_deleted: false,
      event_type: 'customer.updated',
      status: 'dead_letter',
      retry_count: 8,
      max_attempts: 8,
      total_attempts: 8,
      created_at: minsAgo(18),
      payload: { customer_id: 'cus_9921', plan: 'enterprise' },
      delivery_attempts: [
        { id: 'att_301', attempt_number: 1, response_status: 500, error_message: 'Internal server error', duration_ms: 410, created_at: minsAgo(18) },
        { id: 'att_302', attempt_number: 2, response_status: 500, error_message: 'Internal server error', duration_ms: 392, created_at: minsAgo(17) },
        { id: 'att_303', attempt_number: 3, response_status: 504, error_message: 'Gateway timeout after 10000ms', duration_ms: 10004, created_at: minsAgo(16) },
        { id: 'att_304', attempt_number: 4, response_status: 500, error_message: 'Database pool exhausted', duration_ms: 521, created_at: minsAgo(15) },
        { id: 'att_305', attempt_number: 5, response_status: 502, error_message: 'Bad gateway', duration_ms: 460, created_at: minsAgo(13) },
        { id: 'att_306', attempt_number: 6, response_status: 503, error_message: 'Service unavailable', duration_ms: 515, created_at: minsAgo(11) },
        { id: 'att_307', attempt_number: 7, response_status: 500, error_message: 'Internal server error', duration_ms: 447, created_at: minsAgo(10) },
        { id: 'att_308', attempt_number: 8, response_status: 500, error_message: 'Max retry attempts reached', duration_ms: 488, created_at: minsAgo(9) },
      ],
    },
    makeDelivered('evt_0d44c8e2', 'ep_01', EP_BILLING, 'subscription.created', 22, 154, {
      sub_id: 'sub_4399',
      plan: 'pro',
    }),
    makeDelivered('evt_9a31e5c7', 'ep_01', EP_BILLING, 'charge.succeeded', 26, 121, {
      charge_id: 'ch_9031',
      amount_cents: 9900,
    }),
    makeDelivered('evt_7e55b2a9', 'ep_02', EP_ALERTS, 'deploy.completed', 31, 167, {
      service: 'billing-worker',
      sha: 'f82c10a',
    }),
    {
      id: 'evt_8e11b7c3',
      endpoint_id: 'ep_01',
      endpoint_url: EP_BILLING,
      endpoint_deleted: false,
      event_type: 'invoice.paid',
      status: 'delivered',
      retry_count: 2,
      max_attempts: 8,
      total_attempts: 2,
      created_at: minsAgo(36),
      payload: { invoice_id: 'inv_8812', amount_cents: 4900, currency: 'USD' },
      delivery_attempts: [
        { id: 'att_501', attempt_number: 1, response_status: 429, error_message: 'Rate limit exceeded', duration_ms: 118, created_at: minsAgo(36) },
        { id: 'att_502', attempt_number: 2, response_status: 200, error_message: null, duration_ms: 164, created_at: minsAgo(34) },
      ],
    },
    makeDelivered('evt_3f09d1c6', 'ep_01', EP_BILLING, 'customer.created', 41, 138, {
      customer_id: 'cus_9914',
    }),
    makeDelivered('evt_2f90d4a8', 'ep_02', EP_ALERTS, 'alert.resolved', 44, 129, {
      alert_id: 'al_302',
      severity: 'high',
    }),
    {
      id: 'evt_6d72a4b0',
      endpoint_id: 'ep_03',
      endpoint_url: EP_CRM,
      endpoint_deleted: false,
      event_type: 'lead.synced',
      status: 'retrying',
      retry_count: 1,
      max_attempts: 8,
      total_attempts: 1,
      created_at: minsAgo(48),
      payload: { lead_id: 'ld_509' },
      delivery_attempts: [
        { id: 'att_801', attempt_number: 1, response_status: 503, error_message: 'CRM maintenance window', duration_ms: 502, created_at: minsAgo(48) },
      ],
    },
    makeDelivered('evt_4a77e1f0', 'ep_01', EP_BILLING, 'charge.succeeded', 52, 112, {
      charge_id: 'ch_9012',
      amount_cents: 2900,
    }),
    makeDelivered('evt_1c83b9d5', 'ep_01', EP_BILLING, 'invoice.paid', 56, 146, {
      invoice_id: 'inv_8799',
      amount_cents: 19900,
    }),
  ];
}
