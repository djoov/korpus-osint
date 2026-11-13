/**
 * Minimal JSON client for the Korpus API (docs/API_CONVENTIONS.md).
 * Every failure becomes an ApiError with a stable `code`.
 */

export const CLIENT_HEADER = "X-Korpus-Client";
const TIMEOUT_MS = 10_000;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH";
  /** Sent as JSON, or as multipart/form-data when it is a FormData. */
  body?: unknown;
  query?: Record<string, string | number | undefined>;
  signal?: AbortSignal;
  timeoutMs?: number;
}

function buildUrl(path: string, query?: RequestOptions["query"]): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined) params.set(key, String(value));
  }
  const qs = params.toString();
  return `/api${path}${qs ? `?${qs}` : ""}`;
}

async function toApiError(response: Response): Promise<ApiError> {
  try {
    const body: unknown = await response.json();
    const error = (body as { error?: { code?: unknown; message?: unknown; details?: unknown } })
      .error;
    if (error && typeof error.code === "string" && typeof error.message === "string") {
      return new ApiError(response.status, error.code, error.message, error.details);
    }
  } catch {
    // Not our JSON error body, e.g. the Vite proxy's 502 when the backend is down.
  }
  if ([502, 503, 504].includes(response.status)) {
    return new ApiError(response.status, "backend_unreachable", "The backend is not reachable.");
  }
  return new ApiError(response.status, "http_error", `Request failed (HTTP ${response.status}).`);
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, query, signal, timeoutMs = TIMEOUT_MS } = options;
  const timeout = AbortSignal.timeout(timeoutMs);
  const headers: Record<string, string> = { Accept: "application/json", [CLIENT_HEADER]: "web" };
  const isForm = body instanceof FormData;
  // For FormData the browser sets Content-Type itself, including the multipart boundary.
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(buildUrl(path, query), {
      method,
      headers,
      body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    });
  } catch (error) {
    if (signal?.aborted) throw error; // caller cancelled; let it propagate
    if (timeout.aborted) {
      throw new ApiError(0, "timeout", `No response within ${timeoutMs / 1000} s.`);
    }
    throw new ApiError(0, "network_error", "Could not reach the server.");
  }

  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}
