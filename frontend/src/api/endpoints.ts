import { apiRequest } from './client';
import { mockApi } from './mockHandlers';
import type {
  ApiKeyListRaw,
  ApiKeySummary,
  AuthCredentials,
  CreateApiKeyRequest,
  CreateApiKeyResponse,
  CreateEndpointRequest,
  CreateEndpointResponse,
  EndpointListRaw,
  EndpointSummary,
  EventListParams,
  EventListRaw,
  EventSummarizeResponse,
  HealthResponse,
  LoginResponse,
  PaginatedEvents,
  RegisterResponse,
  ReplayEventResponse,
  SendEventRequest,
  SendEventResponse,
  SendEventResult,
  SimilarEventsResponse,
  UpdateEndpointRequest,
  WebhookEventDetail,
} from './types';

export const USE_MOCK = import.meta.env.VITE_USE_MOCK === 'true';

const API_BASE = '/api/v1';

export async function registerUser(creds: AuthCredentials): Promise<RegisterResponse> {
  if (USE_MOCK) return mockApi.register(creds);
  const { data } = await apiRequest<RegisterResponse>(`${API_BASE}/auth/register`, {
    method: 'POST',
    body: creds,
    auth: false,
    redirectOn401: false,
  });
  return data;
}

export async function loginUser(creds: AuthCredentials): Promise<LoginResponse> {
  if (USE_MOCK) return mockApi.login(creds);
  const { data } = await apiRequest<LoginResponse>(`${API_BASE}/auth/login`, {
    method: 'POST',
    body: creds,
    auth: false,
    redirectOn401: false,
  });
  return data;
}

export async function getSystemHealth(): Promise<HealthResponse> {
  if (USE_MOCK) return mockApi.getHealth();
  const { data } = await apiRequest<HealthResponse>('/health', {
    method: 'GET',
    auth: false,
    redirectOn401: false,
  });
  return data;
}

export async function listApiKeys(): Promise<ApiKeySummary[]> {
  if (USE_MOCK) return mockApi.listApiKeys();
  const { data } = await apiRequest<ApiKeyListRaw>(`${API_BASE}/api-keys`);
  return Array.isArray(data) ? data : data.items;
}

export async function createApiKey(req: CreateApiKeyRequest): Promise<CreateApiKeyResponse> {
  if (USE_MOCK) return mockApi.createApiKey(req);
  const { data } = await apiRequest<CreateApiKeyResponse>(`${API_BASE}/api-keys`, {
    method: 'POST',
    body: req,
  });
  return data;
}

export async function revokeApiKey(id: string): Promise<void> {
  if (USE_MOCK) return mockApi.revokeApiKey(id);
  await apiRequest<void>(`${API_BASE}/api-keys/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

export async function listEndpoints(): Promise<EndpointSummary[]> {
  if (USE_MOCK) return mockApi.listEndpoints();
  const { data } = await apiRequest<EndpointListRaw>(`${API_BASE}/endpoints`);
  return Array.isArray(data) ? data : data.items;
}

export async function createEndpoint(req: CreateEndpointRequest): Promise<CreateEndpointResponse> {
  if (USE_MOCK) return mockApi.createEndpoint(req);
  const { data } = await apiRequest<CreateEndpointResponse>(`${API_BASE}/endpoints`, {
    method: 'POST',
    body: req,
  });
  return data;
}

export async function updateEndpoint(
  id: string,
  patch: UpdateEndpointRequest
): Promise<EndpointSummary> {
  if (USE_MOCK) return mockApi.updateEndpoint(id, patch);
  const { data } = await apiRequest<EndpointSummary>(`${API_BASE}/endpoints/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    body: patch,
  });
  return data;
}

export async function deleteEndpoint(id: string): Promise<void> {
  if (USE_MOCK) return mockApi.deleteEndpoint(id);
  await apiRequest<void>(`${API_BASE}/endpoints/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

export async function sendTestEvent(
  req: SendEventRequest,
  apiKey: string,
  idempotencyKey?: string
): Promise<SendEventResult> {
  if (USE_MOCK) return mockApi.sendEvent(req, apiKey, idempotencyKey);
  const headers: Record<string, string> = {
    'X-API-Key': apiKey.trim(),
  };
  if (idempotencyKey && idempotencyKey.trim()) {
    headers['Idempotency-Key'] = idempotencyKey.trim();
  }
  const { status, data } = await apiRequest<SendEventResponse>(`${API_BASE}/events`, {
    method: 'POST',
    body: req,
    headers,
    auth: false,
    redirectOn401: false, // 401 here means invalid X-API-Key, not expired JWT
  });
  return {
    httpStatus: status === 200 ? 200 : 202,
    data,
  };
}

export async function listEvents(params: EventListParams = {}): Promise<PaginatedEvents> {
  if (USE_MOCK) return mockApi.listEvents(params);
  const search = new URLSearchParams();
  if (params.status) search.set('status', params.status);
  if (params.endpoint_id) search.set('endpoint_id', params.endpoint_id);
  const limit = params.limit ?? 20;
  const offset = params.offset ?? 0;
  search.set('limit', String(limit));
  search.set('offset', String(offset));

  const { data } = await apiRequest<EventListRaw>(`${API_BASE}/events?${search.toString()}`);
  if (Array.isArray(data)) {
    return { items: data, total: data.length, limit, offset };
  }
  return {
    items: data.items,
    total: data.total ?? data.items.length,
    limit: data.limit ?? limit,
    offset: data.offset ?? offset,
  };
}

export async function getEventDetail(id: string): Promise<WebhookEventDetail> {
  if (USE_MOCK) return mockApi.getEvent(id);
  const { data } = await apiRequest<WebhookEventDetail>(
    `${API_BASE}/events/${encodeURIComponent(id)}`
  );
  return data;
}

export async function replayEvent(id: string): Promise<ReplayEventResponse> {
  if (USE_MOCK) return mockApi.replayEvent(id);
  const { data } = await apiRequest<ReplayEventResponse>(
    `${API_BASE}/events/${encodeURIComponent(id)}/replay`,
    { method: 'POST' }
  );
  return data ?? {};
}

export async function summarizeEvent(
  id: string,
  refresh = false
): Promise<EventSummarizeResponse> {
  if (USE_MOCK) return mockApi.summarizeEvent(id, refresh);
  const query = refresh ? '?refresh=true' : '';
  const { data } = await apiRequest<EventSummarizeResponse>(
    `${API_BASE}/events/${encodeURIComponent(id)}/summarize${query}`,
    { method: 'POST' }
  );
  return data;
}

export async function getSimilarEvents(id: string): Promise<SimilarEventsResponse> {
  if (USE_MOCK) return mockApi.getSimilarEvents(id);
  const { data } = await apiRequest<SimilarEventsResponse>(
    `${API_BASE}/events/${encodeURIComponent(id)}/similar`
  );
  return data;
}
