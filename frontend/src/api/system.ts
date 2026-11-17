import { apiRequest } from "./client";

export interface EmbeddingStatus {
  ready: boolean;
  ollama_url: string;
  model: string;
  installed_name: string | null;
  model_digest: string | null;
  configured_dimension: number;
  model_dimension: number | null;
  column_dimension: number | null;
  last_verified_dimension: number | null;
  problems: { code: string; message: string }[];
}

/** Whether documents can be indexed now (Ollama, model, dimensions). */
export function getEmbeddingStatus(signal?: AbortSignal): Promise<EmbeddingStatus> {
  return apiRequest<EmbeddingStatus>("/system/embedding", { signal, timeoutMs: 30_000 });
}

export interface ProviderStatus {
  name: string;
  label: string;
  model: string;
  local: boolean;
  ready: boolean;
  /** Seconds until a provider that failed recently is used again. */
  resting_s: number | null;
  rest_code: string | null;
  problems: { code: string; message: string }[];
}

export interface GenerationStatus {
  ready: boolean;
  /** The provider the next question goes to. */
  next_provider: string | null;
  next_model: string | null;
  /** In the order they are tried (ADR-0007). */
  providers: ProviderStatus[];
  /** Cloud providers listed in the configuration but without an API key. */
  without_key: string[];
  /** When no provider is ready: why. */
  problems: { code: string; message: string }[];
}

/** Whether questions can be answered now, and by which models. */
export function getGenerationStatus(signal?: AbortSignal): Promise<GenerationStatus> {
  return apiRequest<GenerationStatus>("/system/generation", { signal, timeoutMs: 30_000 });
}
