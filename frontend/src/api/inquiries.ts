import { apiRequest } from "./client";

export type InquiryStatus =
  | "queued"
  | "retrieving"
  | "generating"
  | "answered"
  | "insufficient_evidence"
  | "failed";

export type InsufficientReason =
  | "no_indexed_sources"
  | "below_score_floor"
  | "model_declined"
  | "no_valid_citation"
  | "unsupported_citations";

export interface Excerpt {
  /** How the answer cites it, e.g. "S2". */
  label: string;
  rank: number;
  score: number;
  in_prompt: boolean;
  cited: boolean;
  chunk_id: string | null;
  document_id: string;
  source_id: string;
  source_title: string | null;
  source_name: string | null;
  source_url: string | null;
  original_filename: string | null;
  captured_at: string;
  page: number | null;
  char_start: number;
  char_end: number;
  text: string;
}

export interface CitationCheck {
  /** Offsets of the cited sentence in the answer (or the uncited output). */
  start: number;
  end: number;
  labels: number[];
  /** Best similarity to a sentence of the cited passages. */
  score: number;
  /** Share of the sentence's words found in the cited passages. */
  lexical?: number | null;
  /** Names absent from the cited passages but present in another excerpt (threat model R10). */
  names_elsewhere?: string[];
  /** Numbers the cited passages do not contain (threat model R10). */
  numbers_missing?: string[];
  supported: boolean;
}

export type ProgressStepKey = "search" | "read" | "think" | "write" | "check";

/** One step of a running answer job. Counts per step: search (passages, sources, best),
 * read (passages), write (tokens), check (citations, statements, supported). */
export interface ProgressStep {
  key: ProgressStepKey;
  running: boolean;
  elapsed_ms: number;
  counts: Record<string, number>;
}

export interface ModelInUse {
  provider: string;
  label: string;
  model: string;
  local: boolean;
}

export interface AnswerProgress {
  steps: ProgressStep[];
  /** The model's text so far, before any check. Not an answer. */
  draft: string | null;
  /** A reasoning model's thinking so far, when the provider returns it. */
  reasoning?: string | null;
  /** The model working on the question now. */
  model?: ModelInUse | null;
  /** Providers that failed on this question, in order. */
  failed?: { provider: string; label: string; code: string }[];
}

export interface InquirySummary {
  id: string;
  case_id: string;
  question: string;
  status: InquiryStatus;
  insufficient_reason: InsufficientReason | null;
  created_at: string;
  finished_at: string | null;
}

export interface Inquiry extends InquirySummary {
  answer: string | null;
  uncited_output: string | null;
  answer_truncated: boolean;
  dropped_citations: number;
  citation_checks: CitationCheck[] | null;
  unsupported_citations: number;
  mixed_digests: boolean;
  /** "ollama" (this machine) or the cloud provider that answered, e.g. "groq". */
  llm_provider?: string | null;
  llm_model: string | null;
  llm_model_digest: string | null;
  /** Providers that failed before the one that answered. */
  llm_attempts?: { provider: string; model: string; error: string }[] | null;
  /** The model's thinking before the answer, when it returned it. */
  reasoning?: string | null;
  embedding_model: string | null;
  prompt_version: string | null;
  retrieval_params: Record<string, number> | null;
  prompt_tokens: number | null;
  output_tokens: number | null;
  duration_ms: number | null;
  error_code: string | null;
  error_detail: string | null;
  excerpts: Excerpt[];
  /** What the answer job is doing; only while the question is pending. */
  progress?: AnswerProgress | null;
}

export interface InquiryList {
  items: InquirySummary[];
  total: number;
  limit: number;
  offset: number;
}

export const QUESTION_MAX = 1000;
/** Polling interval while a question is answered: often enough to show the draft grow. */
export const ANSWER_POLL_MS = 750;

export function isPending(status: InquiryStatus): boolean {
  return status === "queued" || status === "retrieving" || status === "generating";
}

export function askQuestion(caseId: string, question: string): Promise<Inquiry> {
  return apiRequest<Inquiry>(`/cases/${encodeURIComponent(caseId)}/inquiries`, {
    method: "POST",
    body: { question },
  });
}

export function getInquiry(id: string, signal?: AbortSignal): Promise<Inquiry> {
  return apiRequest<Inquiry>(`/inquiries/${encodeURIComponent(id)}`, { signal });
}

export function listInquiries(caseId: string, signal?: AbortSignal): Promise<InquiryList> {
  return apiRequest<InquiryList>(`/cases/${encodeURIComponent(caseId)}/inquiries`, {
    query: { limit: 50 },
    signal,
  });
}

const PROVIDER_NAMES: Record<string, string> = {
  groq: "Groq",
  gemini: "Google Gemini",
  ollama: "Ollama",
};

/** Display name of a model provider. */
export function providerName(provider: string): string {
  return PROVIDER_NAMES[provider] ?? provider;
}

export function isCloud(provider: string | null | undefined): boolean {
  return !!provider && provider !== "ollama";
}

const FAILURE_TEXT: Record<string, string> = {
  rate_limited: "its free quota is used up for now",
  cloud_unavailable: "it could not be reached",
  cloud_auth: "it refused the API key",
  model_missing: "the model is not available",
  input_too_long: "the question and passages were too long for it",
  generation_invalid: "its answer was unusable",
  cloud_rejected: "it refused the request",
  ollama_unavailable: "Ollama could not be reached",
};

/** Why a provider could not answer, in a few words. */
export function failureText(code: string): string {
  return FAILURE_TEXT[code] ?? code.replace(/_/g, " ");
}

/** Display name of an excerpt's source. */
export function excerptSource(e: Excerpt): string {
  return e.source_title ?? e.original_filename ?? e.source_url ?? "Untitled source";
}

/** Link to the source page with the passage highlighted in its text. */
export function passageLink(caseId: string, e: Excerpt): string {
  const query = new URLSearchParams({
    doc: e.document_id,
    from: String(e.char_start),
    to: String(e.char_end),
  });
  return `/cases/${caseId}/sources/${e.source_id}?${query.toString()}`;
}
