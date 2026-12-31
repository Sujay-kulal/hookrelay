import { ApiError } from './client';
import {
  createInitialApiKeys,
  createInitialEndpoints,
  createInitialEvents,
  DEMO_API_KEY,
  DEMO_EMAIL,
  DEMO_PASSWORD,
} from './mockData';
import type {
  ApiKeySummary,
  AuthCredentials,
  CreateApiKeyRequest,
  CreateApiKeyResponse,
  CreateEndpointRequest,
  CreateEndpointResponse,
  EndpointSummary,
  EventListParams,
  EventSummarizeResponse,
  HealthResponse,
  LoginResponse,
  PaginatedEvents,
  RegisterResponse,
  ReplayEventResponse,
  SendEventRequest,
  SendEventResult,
  SimilarEventsResponse,
  UpdateEndpointRequest,
  WebhookEventDetail,
} from './types';

let users = new Map<string, { id: string; email: string; password: string; created_at: string }>([
  [
    DEMO_EMAIL,
    {
      id: 'usr_demo_01',
      email: DEMO_EMAIL,
      password: DEMO_PASSWORD,
      created_at: new Date(Date.now() - 86_400_000 * 7).toISOString(),
    },
  ],
]);

let apiKeys: ApiKeySummary[] = createInitialApiKeys();
let endpoints: EndpointSummary[] = createInitialEndpoints();
let events: WebhookEventDetail[] = createInitialEvents();
let idempotencyMap = new Map<string, string>();
let validMockRawKeys = new Set<string>([DEMO_API_KEY]);

export function resetMockState(): void {
  users = new Map([
    [
      DEMO_EMAIL,
      {
        id: 'usr_demo_01',
        email: DEMO_EMAIL,
        password: DEMO_PASSWORD,
        created_at: new Date(Date.now() - 86_400_000 * 7).toISOString(),
      },
    ],
  ]);
  apiKeys = createInitialApiKeys();
  endpoints = createInitialEndpoints();
  events = createInitialEvents();
  idempotencyMap = new Map();
  validMockRawKeys = new Set([DEMO_API_KEY]);
}

function delay(ms = 180): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function randHex(len: number): string {
  let out = '';
  while (out.length < len) {
    out += Math.random().toString(16).slice(2);
  }
  return out.slice(0, len);
}

export const mockApi = {
  async register(creds: AuthCredentials): Promise<RegisterResponse> {
    await delay();
    const email = creds.email.trim().toLowerCase();
    if (users.has(email)) {
      throw new ApiError(409, 'An account with this email already exists.');
    }
    const created_at = new Date().toISOString();
    const id = `usr_${randHex(8)}`;
    users.set(email, { id, email, password: creds.password, created_at });
    return { id, email, created_at };
  },

  async login(creds: AuthCredentials): Promise<LoginResponse> {
    await delay();
    const email = creds.email.trim().toLowerCase();
    const user = users.get(email);
    if (!user || user.password !== creds.password) {
      throw new ApiError(401, 'Invalid email or password.');
    }
    return {
      access_token: `mock.jwt.${randHex(16)}`,
      token_type: 'bearer',
    };
  },

  async getHealth(): Promise<HealthResponse> {
    await delay(80);
    return { status: 'ok', postgres: 'healthy', redis: 'healthy' };
  },

  async listApiKeys(): Promise<ApiKeySummary[]> {
    await delay();
    return [...apiKeys];
  },

  async createApiKey(req: CreateApiKeyRequest): Promise<CreateApiKeyResponse> {
    await delay();
    const suffix = randHex(4);
    const key_prefix = `hr_live_${suffix}`;
    const api_key = `${key_prefix}_${randHex(20)}`;
    const id = `key_${randHex(6)}`;
    const created_at = new Date().toISOString();

    apiKeys = [
      { id, name: req.name.trim(), key_prefix, rate_limit_per_min: req.rate_limit_per_min, created_at },
      ...apiKeys,
    ];
    validMockRawKeys.add(api_key);

    return {
      id,
      name: req.name.trim(),
      key_prefix,
      api_key,
      rate_limit_per_min: req.rate_limit_per_min,
      created_at,
    };
  },

  async revokeApiKey(id: string): Promise<void> {
    await delay();
    apiKeys = apiKeys.filter((k) => k.id !== id);
  },

  async listEndpoints(): Promise<EndpointSummary[]> {
    await delay();
    return [...endpoints];
  },

  async createEndpoint(req: CreateEndpointRequest): Promise<CreateEndpointResponse> {
    await delay();
    const url = req.url.trim();
    if (/localhost|127\.0\.0\.1|169\.254\.|10\.\d+\./i.test(url)) {
      throw new ApiError(422, 'Endpoint URL is blocked by SSRF protection (private or loopback host).');
    }
    const id = `ep_${randHex(6)}`;
    const signing_secret = `whsec_${randHex(24)}`;
    const created_at = new Date().toISOString();
    const item: EndpointSummary = {
      id,
      url,
      description: req.description.trim(),
      is_active: true,
      created_at,
    };
    endpoints = [item, ...endpoints];
    return { ...item, signing_secret };
  },

  async updateEndpoint(id: string, patch: UpdateEndpointRequest): Promise<EndpointSummary> {
    await delay();
    const idx = endpoints.findIndex((e) => e.id === id);
    if (idx === -1) {
      throw new ApiError(404, 'Endpoint not found.');
    }
    const current = endpoints[idx]!;
    const nextUrl = patch.url !== undefined ? patch.url.trim() : current.url;
    if (/localhost|127\.0\.0\.1|169\.254\.|10\.\d+\./i.test(nextUrl)) {
      throw new ApiError(422, 'Endpoint URL is blocked by SSRF protection.');
    }
    const updated: EndpointSummary = {
      ...current,
      url: nextUrl,
      description: patch.description !== undefined ? patch.description.trim() : current.description,
      is_active: patch.is_active !== undefined ? patch.is_active : current.is_active,
    };
    endpoints = endpoints.map((e) => (e.id === id ? updated : e));
    return updated;
  },

  async deleteEndpoint(id: string): Promise<void> {
    await delay();
    endpoints = endpoints.filter((e) => e.id !== id);
    events = events.map((ev) => (ev.endpoint_id === id ? { ...ev, endpoint_deleted: true } : ev));
  },

  async sendEvent(
    req: SendEventRequest,
    apiKey: string,
    idempotencyKey?: string
  ): Promise<SendEventResult> {
    await delay(220);
    const trimmedKey = apiKey.trim();
    if (!trimmedKey || (!validMockRawKeys.has(trimmedKey) && !trimmedKey.startsWith('hr_live_'))) {
      throw new ApiError(401, 'Invalid or revoked X-API-Key.');
    }
    if (trimmedKey === 'hr_live_ratelimit') {
      throw new ApiError(429, 'Rate limit exceeded for this API key.', '15');
    }
    const ep = endpoints.find((e) => e.id === req.endpoint_id);
    if (!ep) {
      throw new ApiError(404, 'Target endpoint not found.');
    }

    const idem = idempotencyKey?.trim() || null;
    if (idem && idempotencyMap.has(idem)) {
      const existingId = idempotencyMap.get(idem)!;
      const existing = events.find((e) => e.id === existingId);
      return {
        httpStatus: 200,
        data: {
          id: existingId,
          status: existing?.status ?? 'delivered',
          idempotency_key: idem,
          deduplicated: true,
        },
      };
    }

    const id = `evt_${randHex(8)}`;
    const nowIso = new Date().toISOString();
    const newEvent: WebhookEventDetail = {
      id,
      endpoint_id: ep.id,
      endpoint_url: ep.url,
      endpoint_deleted: false,
      event_type: req.event_type.trim(),
      status: ep.is_active ? 'delivered' : 'pending',
      retry_count: 0,
      max_attempts: 8,
      total_attempts: ep.is_active ? 1 : 0,
      created_at: nowIso,
      payload: req.payload,
      delivery_attempts: ep.is_active
        ? [
            {
              id: `att_${randHex(6)}`,
              attempt_number: 1,
              response_status: 200,
              response_body_snippet: '{"received":true}',
              error_message: null,
              duration_ms: 124,
              created_at: nowIso,
            },
          ]
        : [],
    };
    events = [newEvent, ...events];
    if (idem) {
      idempotencyMap.set(idem, id);
    }

    return {
      httpStatus: 202,
      data: {
        id,
        status: 'pending',
        idempotency_key: idem,
        deduplicated: false,
      },
    };
  },

  async listEvents(params: EventListParams = {}): Promise<PaginatedEvents> {
    await delay(140);
    const limit = params.limit ?? 20;
    const offset = params.offset ?? 0;

    const filtered = events.filter((ev) => {
      if (params.status && ev.status !== params.status) return false;
      if (params.endpoint_id && ev.endpoint_id !== params.endpoint_id) return false;
      return true;
    });

    return {
      items: filtered.slice(offset, offset + limit),
      total: filtered.length,
      limit,
      offset,
    };
  },

  async getEvent(id: string): Promise<WebhookEventDetail> {
    await delay(120);
    const found = events.find((e) => e.id === id);
    if (!found) {
      throw new ApiError(404, 'Event not found.');
    }
    return { ...found, delivery_attempts: [...found.delivery_attempts] };
  },

  async replayEvent(id: string): Promise<ReplayEventResponse> {
    await delay(200);
    const idx = events.findIndex((e) => e.id === id);
    if (idx === -1) {
      throw new ApiError(404, 'Event not found.');
    }
    const ev = events[idx]!;
    if (ev.status === 'delivering') {
      throw new ApiError(409, 'Event is currently being delivered and cannot be replayed.');
    }
    if (ev.endpoint_deleted) {
      throw new ApiError(409, 'Cannot replay event because its destination endpoint was deleted.');
    }
    const nextAttemptNumber = ev.delivery_attempts.length + 1;
    const updated: WebhookEventDetail = {
      ...ev,
      status: 'delivered',
      retry_count: 1,
      total_attempts: ev.total_attempts + 1,
      delivery_attempts: [
        ...ev.delivery_attempts,
        {
          id: `att_${randHex(6)}`,
          attempt_number: nextAttemptNumber,
          response_status: 200,
          response_body_snippet: '{"received":true}',
          error_message: null,
          duration_ms: 136,
          created_at: new Date().toISOString(),
        },
      ],
    };
    events = events.map((e) => (e.id === id ? updated : e));
    return { id: updated.id, status: updated.status };
  },

  async summarizeEvent(id: string, refresh = false): Promise<EventSummarizeResponse> {
    await delay(220);
    const ev = events.find((e) => e.id === id);
    if (!ev) throw new ApiError(404, 'Event not found.');
    const wasCached = Boolean(ev.ai_summary) && !refresh;
    const summary =
      wasCached && ev.ai_summary
        ? ev.ai_summary
        : `Receiver returned repeated failures for ${ev.event_type}.\n\n1. Check upstream database pool limits and receiver timeouts.\n2. Replay the event once the receiver is healthy.`;
    events = events.map((e) => (e.id === id ? { ...e, ai_summary: summary } : e));
    return {
      event_id: id,
      ai_summary: summary,
      cached: wasCached,
      model: 'gemini-3.5-flash-lite',
      embedding_stored: true,
    };
  },

  async getSimilarEvents(id: string): Promise<SimilarEventsResponse> {
    await delay(180);
    const ev = events.find((e) => e.id === id);
    if (!ev) throw new ApiError(404, 'Event not found.');
    const items = events
      .filter((other) => other.id !== id && (other.status === 'retrying' || other.status === 'dead_letter'))
      .slice(0, 5)
      .map((other, idx) => ({
        event_id: other.id,
        event_type: other.event_type,
        status: other.status,
        endpoint_url: other.endpoint_url ?? other.endpoint_id,
        endpoint_deleted: other.endpoint_deleted,
        last_error: other.delivery_attempts[other.delivery_attempts.length - 1]?.error_message ?? null,
        similarity: Math.max(0.5, 0.93 - idx * 0.08),
        created_at: other.created_at,
      }));
    return { event_id: id, items };
  },
};
