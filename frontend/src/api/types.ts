/**
 * Central API contract definitions for HookRelay.
 *
 * All schema assumptions where backend list wrappers or optional fields
 * are not finalized are explicitly marked with `ASSUMPTION:` so they can
 * be adjusted in one place.
 */

export type EventStatus =
  | 'pending'
  | 'delivering'
  | 'delivered'
  | 'retrying'
  | 'dead_letter';

export interface ApiErrorBody {
  detail: string;
}

// --- Auth ---
export interface AuthCredentials {
  email: string;
  password: string;
}

export interface RegisterResponse {
  id: string;
  email: string;
  created_at: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
}

// --- API Keys ---
export interface CreateApiKeyRequest {
  name: string;
  rate_limit_per_min: number;
}

export interface CreateApiKeyResponse {
  id: string;
  name: string;
  key_prefix: string;
  api_key: string; // Shown once; never persisted in browser storage
  rate_limit_per_min: number;
  // ASSUMPTION: backend may also include created_at on creation
  created_at?: string;
}

export interface ApiKeySummary {
  id: string;
  name: string;
  key_prefix: string;
  rate_limit_per_min: number;
  // ASSUMPTION: created_at returned as ISO-8601 string
  created_at: string;
}

// ASSUMPTION: GET /api-keys returns either a plain array or { items: [...] }.
// The API layer normalizes both shapes into ApiKeySummary[].
export type ApiKeyListRaw = ApiKeySummary[] | { items: ApiKeySummary[] };

// --- Endpoints ---
export interface CreateEndpointRequest {
  url: string;
  description: string;
}

export interface CreateEndpointResponse {
  id: string;
  url: string;
  description: string;
  is_active: boolean;
  signing_secret: string; // Shown once; never persisted in browser storage
  // ASSUMPTION: created_at may be included
  created_at?: string;
}

export interface UpdateEndpointRequest {
  url?: string;
  description?: string;
  is_active?: boolean;
}

export interface EndpointSummary {
  id: string;
  url: string;
  description: string;
  is_active: boolean;
  // ASSUMPTION: created_at returned as ISO-8601 string
  created_at: string;
}

// ASSUMPTION: GET /endpoints returns either EndpointSummary[] or { items: EndpointSummary[] }.
export type EndpointListRaw = EndpointSummary[] | { items: EndpointSummary[] };

// --- Events & Deliveries ---
export interface SendEventRequest {
  endpoint_id: string;
  event_type: string;
  payload: Record<string, unknown>;
}

export interface SendEventResponse {
  id: string;
  status: EventStatus;
  idempotency_key: string | null;
  deduplicated: boolean;
}

export interface SendEventResult {
  httpStatus: 200 | 202;
  data: SendEventResponse;
}

export interface DeliveryAttempt {
  id: string;
  attempt_number: number;
  response_status: number | null;
  response_body_snippet?: string | null;
  error_message: string | null;
  duration_ms: number | null;
  created_at: string;
}

export interface WebhookEvent {
  id: string;
  endpoint_id: string;
  endpoint_url?: string;
  endpoint_deleted: boolean;
  event_type: string;
  status: EventStatus;
  retry_count: number;
  max_attempts: number;
  total_attempts: number;
  next_retry_at?: string | null;
  last_error?: string | null;
  created_at: string;
  updated_at?: string;
  payload?: Record<string, unknown>;
}

export interface WebhookEventDetail extends WebhookEvent {
  payload: Record<string, unknown>;
  ai_summary?: string | null;
  delivery_attempts: DeliveryAttempt[];
}

export interface EventSummarizeResponse {
  event_id: string;
  ai_summary: string;
  cached: boolean;
  model: string;
  embedding_stored: boolean;
}

export interface SimilarEventItem {
  event_id: string;
  event_type: string;
  status: EventStatus;
  endpoint_url: string;
  endpoint_deleted: boolean;
  last_error: string | null;
  similarity: number;
  created_at: string;
}

export interface SimilarEventsResponse {
  event_id: string;
  items: SimilarEventItem[];
}

export interface EventListParams {
  status?: EventStatus | '';
  endpoint_id?: string;
  limit?: number;
  offset?: number;
}

// ASSUMPTION: GET /events returns { items, total, limit, offset } OR a plain WebhookEvent[].
// The API layer normalizes both into PaginatedEvents.
export interface PaginatedEvents {
  items: WebhookEvent[];
  total: number;
  limit: number;
  offset: number;
}

export type EventListRaw =
  | WebhookEvent[]
  | {
      items: WebhookEvent[];
      total?: number;
      limit?: number;
      offset?: number;
    };

export interface ReplayEventResponse {
  // ASSUMPTION: 202 response returns updated id & status (or empty body)
  id?: string;
  status?: EventStatus;
}

// --- Health ---
export interface HealthResponse {
  status: string;
  postgres: string;
  redis: string;
}
