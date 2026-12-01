import { browserAuthGeneration, requireBrowserAuthGeneration } from "./browser-auth-generation";
import { getChosenGrant, grantHeader } from "./business-grant";
import { authenticatedRequestHeaders } from "./chat-auth-ownership";
import { onBusinessReadFailure, onSessionEnded, type BusinessReadScope } from "./failure-screen";
import { publicApiUrl } from "./public-env";

export type AccountRequestOptions = RequestInit & { expectedUserId?: string; businessRead?: BusinessReadScope };

export const CUADRAO_API_BASE_URL = (() => {
  const configured = publicApiUrl();
  if (configured) {
    return configured;
  }
  if (typeof window !== "undefined") {
    return `${window.location.protocol}//${window.location.hostname}:8000/api/v1`;
  }
  return "http://127.0.0.1:8000/api/v1";
})();

export const ARGUS_CLIENT_CAPABILITIES = [
  "dossier_decision_conversion_v1",
] as const;

/**
 * Whether a request is a Business call: the chosen grant rides only on these.
 * Personal chat and every other route never see the grant, so choosing a
 * client's Business leaves the person's own chats as they were. With no path
 * the caller is a Business fetch (receipt sources, exports) and carries it.
 */
export function carriesChosenGrant(path?: string): boolean {
  if (path === undefined) return true;
  if (path.startsWith("/business")) return true;
  return path.startsWith("/conversations") && /[?&]surface=business(?:&|$)/.test(path);
}

/**
 * The headers of one request. `grant` is the Business the request is for, as
 * the grant that admits the person; the server proves it on every Business
 * request. The caller reads it before its first await, or carries it from the
 * moment the person acted, so a Business switch while authentication is
 * pending never redirects the request. Null means the own Business, or a
 * route that never sees the grant (`carriesChosenGrant`).
 */
export function argusApiRequestHeaders(
  optionsHeaders: HeadersInit | undefined,
  authHeaders: Record<string, string>,
  grant: string | null,
): Headers {
  const headers = new Headers({
    "Content-Type": "application/json",
    ...authHeaders,
  });
  new Headers(optionsHeaders).forEach((value, key) => headers.set(key, value));
  headers.set(
    "X-Argus-Client-Capabilities",
    ARGUS_CLIENT_CAPABILITIES.join(","),
  );
  for (const [key, value] of Object.entries(grantHeader(grant))) headers.set(key, value);
  return headers;
}

/** The server names every response with X-Request-Id (and request_id in error bodies); a failure keeps it so the reference a person reads is the one in the server's logs. */
export function serverRequestId(response: Response, body: Record<string, unknown>): string | undefined {
  const id = response.headers.get("X-Request-Id") ?? body.request_id;
  return typeof id === "string" && id ? id : undefined;
}

/**
 * Every Business request leaves the browser here, so one place hears the
 * answer that the session ended. A request that is not a Business request
 * (the sign-in page's own, the person's WhatsApp link) keeps its 401.
 */
export async function businessFetch(path: string, init?: RequestInit): Promise<Response> {
  const heard = onSessionEnded();
  const response = await fetch(`${CUADRAO_API_BASE_URL}${path}`, init);
  heard(response.status);
  return response;
}

async function apiResponse(path: string, options?: AccountRequestOptions, allowUnchanged = false): Promise<{ response: Response; generation: number }> {
  const { expectedUserId, businessRead, ...requestOptions } = options ?? {};
  const generation = browserAuthGeneration();
  // Read before the auth await: a Business switch in that gap must not redirect the request.
  const grant = carriesChosenGrant(path) ? getChosenGrant() : null;
  const report = businessRead && onBusinessReadFailure(businessRead, grant);
  const authHeaders = await authenticatedRequestHeaders(expectedUserId);
  requireBrowserAuthGeneration(generation);
  requestOptions.signal?.throwIfAborted();

  const init: RequestInit = {
    ...requestOptions,
    credentials: expectedUserId === undefined && (authHeaders.Authorization || process.env.NEXT_PUBLIC_MOCK_AUTH === "true") ? "include" : "omit",
    headers: argusApiRequestHeaders(requestOptions.headers, authHeaders, grant),
  };
  const response = await (carriesChosenGrant(path) ? businessFetch(path, init) : fetch(`${CUADRAO_API_BASE_URL}${path}`, init));
  requireBrowserAuthGeneration(generation);
  if (!response.ok && !(allowUnchanged && response.status === 304)) {
    const error = await apiFailure(response, generation);
    if (!requestOptions.signal?.aborted) report?.(error);
    throw error;
  }
  return { response, generation };
}

export async function apiFailure(response: Response, generation: number) {
  const raw: unknown = await response.json().catch(() => null);
  requireBrowserAuthGeneration(generation);
  const body = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const detail = body.detail;
  const errorMsg =
    typeof detail === "object" && detail !== null
      ? ((detail as { title?: unknown }).title as string)
      : detail;

  const error = new Error(
    (errorMsg as string) ?? `API error ${response.status}`,
  ) as Error & { status: number; code: string; context?: unknown; requestId?: string };
  error.status = response.status;
  error.requestId = serverRequestId(response, body);
  error.code = typeof body.code === "string" ? body.code : "unknown";
  error.context = body.context;
  return error;
}

export async function apiFetch<T>(
  path: string,
  options?: AccountRequestOptions,
): Promise<T> {
  const { response, generation } = await apiResponse(path, options);
  const body = await response.json() as T;
  requireBrowserAuthGeneration(generation);
  return body;
}

export async function apiFetchNoContent(path: string, options: AccountRequestOptions): Promise<void> {
  const { generation } = await apiResponse(path, options);
  requireBrowserAuthGeneration(generation);
}

/**
 * A read that names the version the caller already holds. The server answers
 * 304 with no body when nothing changed, and this answers null. Otherwise it
 * answers the body with the version to send next time.
 */
export async function apiFetchIfChanged<T>(
  path: string,
  known: string | null,
  options?: AccountRequestOptions,
): Promise<{ body: T; version: string | null } | null> {
  const { response, generation } = await apiResponse(path, {
    ...options,
    // The version is compared by the server alone; the browser's own cache stays out of it.
    cache: "no-store",
    headers: known ? { ...Object.fromEntries(new Headers(options?.headers)), "If-None-Match": known } : options?.headers,
  }, true);
  if (response.status === 304) return null;
  const body = await response.json() as T;
  requireBrowserAuthGeneration(generation);
  return { body, version: response.headers.get("ETag") };
}

export async function unauthenticatedApiFetch<T>(
  path: string,
  options?: RequestInit,
): Promise<T> {
  const response = await fetch(`${CUADRAO_API_BASE_URL}${path}`, {
    credentials: "include",
    ...options,
    headers: argusApiRequestHeaders(options?.headers, {}, getChosenGrant()),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = (body as { detail?: unknown }).detail;
    const message =
      typeof detail === "object" && detail !== null && "detail" in detail
        ? String((detail as { detail?: unknown }).detail ?? "")
        : typeof detail === "string"
          ? detail
          : `API error ${response.status}`;
    const error = new Error(message) as Error & {
      status: number;
      code: string;
      requestId?: string;
    };
    error.status = response.status;
    error.requestId = serverRequestId(response, body as Record<string, unknown>);
    error.code = String((body as Record<string, unknown>).code ?? "unknown");
    throw error;
  }
  return response.json() as Promise<T>;
}
