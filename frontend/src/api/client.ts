import type { ApiErrorBody } from './types';

export const JWT_STORAGE_KEY = 'hookrelay_jwt';
export const UNAUTHORIZED_EVENT = 'hookrelay:unauthorized';

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly retryAfter?: string | null;

  constructor(status: number, detail: string, retryAfter?: string | null) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.retryAfter = retryAfter;
  }
}

export function getStoredToken(): string | null {
  try {
    return sessionStorage.getItem(JWT_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string): void {
  try {
    sessionStorage.setItem(JWT_STORAGE_KEY, token);
  } catch {
    // Ignore storage errors in restricted contexts
  }
}

export function clearStoredToken(): void {
  try {
    sessionStorage.removeItem(JWT_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}

interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
  /** Attach Bearer JWT from sessionStorage (default: true). */
  auth?: boolean;
  /** When false, 401 will NOT clear session JWT or trigger login redirect (used for X-API-Key requests). */
  redirectOn401?: boolean;
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {}
): Promise<{ status: number; data: T }> {
  const { body, auth = true, redirectOn401 = true, headers, ...rest } = options;

  const requestHeaders = new Headers(headers);
  if (body !== undefined && !requestHeaders.has('Content-Type')) {
    requestHeaders.set('Content-Type', 'application/json');
  }

  if (auth) {
    const token = getStoredToken();
    if (token) {
      requestHeaders.set('Authorization', `Bearer ${token}`);
    }
  }

  const response = await fetch(path, {
    ...rest,
    headers: requestHeaders,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (response.status === 401 && redirectOn401) {
    clearStoredToken();
    window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
  }

  if (response.status === 204) {
    return { status: 204, data: undefined as T };
  }

  const contentType = response.headers.get('Content-Type') ?? '';
  const isJson = contentType.includes('application/json');
  const parsed: unknown = isJson ? await response.json().catch(() => null) : null;

  if (!response.ok) {
    const detail =
      parsed && typeof parsed === 'object' && 'detail' in parsed && typeof (parsed as ApiErrorBody).detail === 'string'
        ? (parsed as ApiErrorBody).detail
        : `Request failed with HTTP ${response.status}`;
    throw new ApiError(response.status, detail, response.headers.get('Retry-After'));
  }

  return { status: response.status, data: parsed as T };
}
