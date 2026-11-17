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

export interface GenerationStatus {
  ready: boolean;
  model: string;
  installed_name: string | null;
  model_digest: string | null;
  context_length: number | null;
  num_ctx: number;
  problems: { code: string; message: string }[];
}

/** Whether questions can be answered now (the answering model). */
export function getGenerationStatus(signal?: AbortSignal): Promise<GenerationStatus> {
  return apiRequest<GenerationStatus>("/system/generation", { signal, timeoutMs: 30_000 });
}
