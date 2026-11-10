export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
}

export type BackendStatus =
  | { state: "checking" }
  | { state: "online"; health: HealthResponse }
  | { state: "offline"; reason: string };

const TIMEOUT_MS = 5000;

function isHealthResponse(value: unknown): value is HealthResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return v.status === "ok" && typeof v.service === "string" && typeof v.version === "string";
}

/** Calls GET /api/health. Never throws: every failure becomes an "offline" status. */
export async function checkBackend(signal?: AbortSignal): Promise<BackendStatus> {
  const timeout = AbortSignal.timeout(TIMEOUT_MS);
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
  try {
    const response = await fetch("/api/health", { signal: combined });
    if (!response.ok) {
      return { state: "offline", reason: `HTTP ${response.status}` };
    }
    const body: unknown = await response.json();
    if (!isHealthResponse(body)) {
      return { state: "offline", reason: "Unexpected response format" };
    }
    return { state: "online", health: body };
  } catch (error) {
    if (timeout.aborted) {
      return { state: "offline", reason: `No response within ${TIMEOUT_MS / 1000} s` };
    }
    return { state: "offline", reason: error instanceof Error ? error.message : "Network error" };
  }
}
