import { apiRequest } from "./client";

export type SourceType =
  | "web_page"
  | "rss_item"
  | "news_article"
  | "upload"
  | "wikidata_entity"
  | "rdap_record";
export type RetrievalMethod =
  | "manual_url"
  | "rss_feed"
  | "gdelt_api"
  | "upload"
  | "wikidata_api"
  | "rdap";
export type SourceStatus = "pending" | "fetching" | "captured" | "failed";
export type ParseStatus = "pending" | "parsed" | "empty" | "failed";
export type JobStatus = "queued" | "running" | "succeeded" | "failed";
export type IndexStatus = "not_indexed" | "indexing" | "indexed" | "failed";

interface SourceBase {
  id: string;
  case_id: string;
  source_type: SourceType;
  retrieval_method: RetrievalMethod;
  title: string | null;
  source_name: string | null;
  submitted_url: string | null;
  original_filename: string | null;
  /** The feed that produced an rss_item source. */
  feed_id: string | null;
  status: SourceStatus;
  error_code: string | null;
  published_at: string | null;
  first_collected_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SourceSummary extends SourceBase {
  latest_parse_status: ParseStatus | null;
  /** "indexed" if any capture is indexed, else "indexing" or "failed" if one is. */
  index_status: IndexStatus;
  document_count: number;
}

export interface SourceList {
  items: SourceSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface Job {
  id: string;
  kind: string;
  /** The capture a parse or index job works on. */
  document_id?: string | null;
  status: JobStatus;
  attempts: number;
  max_attempts: number;
  next_attempt_at: string;
  error_code: string | null;
  error_detail: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface DocumentInfo {
  id: string;
  source_id: string;
  captured_at: string;
  http_status: number | null;
  content_type: string;
  byte_size: number;
  content_sha256: string;
  parse_status: ParseStatus;
  parser: string | null;
  parse_error: string | null;
  text_char_count: number | null;
  text_sha256: string | null;
  language: string | null;
  page_count: number | null;
  index_status: IndexStatus;
  /** "code: detail"; "same_text: <document id>" when an earlier capture is indexed instead. */
  index_error: string | null;
  chunk_count: number;
  /** How the text was split, e.g. "paragraph/1 target=1600 max=2400 overlap=300". */
  chunker?: string | null;
  /** Model of the chunk vectors, e.g. "bge-m3". */
  embedding_model?: string | null;
  /** Chunks embedded so far while indexing runs. */
  index_progress: { done: number; total: number } | null;
  blob_available: boolean;
  created_at: string;
}

/** The discovery search a source was added from (docs/OSINT_DESIGN.md §9). */
export interface FoundVia {
  search_id: string;
  provider: string;
  adapter: string;
  query: string;
  searched_at: string;
  /** Position in the provider's answer, from 1. */
  rank: number;
  external_id: string;
}

export interface SourceDetail extends SourceBase {
  adapter: string | null;
  found_via?: FoundVia | null;
  canonical_url: string | null;
  final_url: string | null;
  author: string | null;
  published_at_raw: string | null;
  error_detail: string | null;
  last_attempt_at: string | null;
  documents: DocumentInfo[];
  latest_job: Job | null;
  /** The source's jobs, oldest first: each processing step with its times. */
  jobs?: Job[];
}

export interface DocumentText {
  document_id: string;
  parse_status: ParseStatus;
  char_count: number;
  text: string | null;
}

export function listSources(caseId: string, signal?: AbortSignal): Promise<SourceList> {
  return apiRequest<SourceList>(`/cases/${encodeURIComponent(caseId)}/sources`, {
    query: { limit: 200 },
    signal,
  });
}

export function getSource(id: string, signal?: AbortSignal): Promise<SourceDetail> {
  return apiRequest<SourceDetail>(`/sources/${encodeURIComponent(id)}`, { signal });
}

export function getDocumentText(id: string, signal?: AbortSignal): Promise<DocumentText> {
  return apiRequest<DocumentText>(`/documents/${encodeURIComponent(id)}/text`, { signal });
}

/** Display name: title, else file name, else URL. */
export function sourceLabel(s: SourceBase): string {
  return s.title ?? s.original_filename ?? s.submitted_url ?? "Untitled source";
}

export interface SourceSubmission {
  source: SourceDetail;
  duplicate: boolean;
}

export function submitUrl(caseId: string, url: string): Promise<SourceSubmission> {
  return apiRequest<SourceSubmission>(`/cases/${encodeURIComponent(caseId)}/sources`, {
    method: "POST",
    body: { url },
  });
}

/** Upload limits; the backend enforces its own (KORPUS_UPLOAD_MAX_*), these give early feedback. */
export const UPLOAD_MAX_PDF_BYTES = 25 * 1024 * 1024;
export const UPLOAD_MAX_TEXT_BYTES = 10 * 1024 * 1024;
export const UPLOAD_ACCEPT = ".pdf,.txt,application/pdf,text/plain";

export function uploadFile(caseId: string, file: File): Promise<SourceSubmission> {
  const form = new FormData();
  form.append("file", file);
  return apiRequest<SourceSubmission>(`/cases/${encodeURIComponent(caseId)}/uploads`, {
    method: "POST",
    body: form,
    timeoutMs: 120_000,
  });
}

export function retrySource(id: string): Promise<SourceDetail> {
  return apiRequest<SourceDetail>(`/sources/${encodeURIComponent(id)}/retry`, { method: "POST" });
}

export function refetchSource(id: string): Promise<SourceDetail> {
  return apiRequest<SourceDetail>(`/sources/${encodeURIComponent(id)}/refetch`, {
    method: "POST",
  });
}

/** Sources still being worked on; their views refresh until this turns false. */
export function isInProgress(
  s: { status: SourceStatus; latest_parse_status?: ParseStatus | null; index_status?: IndexStatus },
  job?: Job | null,
): boolean {
  return (
    s.status === "pending" ||
    s.status === "fetching" ||
    s.latest_parse_status === "pending" ||
    s.index_status === "indexing" ||
    job?.status === "queued" ||
    job?.status === "running"
  );
}

export function canFetch(s: { source_type: SourceType; submitted_url: string | null }): boolean {
  return (
    (s.source_type === "web_page" ||
      s.source_type === "rss_item" ||
      s.source_type === "wikidata_entity") &&
    !!s.submitted_url
  );
}

export const POLL_MS = 2000;

export interface ChunkInfo {
  id: string;
  ordinal: number;
  text: string;
  char_start: number;
  char_end: number;
  page_start: number | null;
  page_end: number | null;
  token_count: number;
}

export interface ChunkList {
  document_id: string;
  items: ChunkInfo[];
  total: number;
  limit: number;
  offset: number;
  chunker: string | null;
  model: string | null;
  model_digest: string | null;
}

export function getChunks(
  documentId: string,
  offset = 0,
  signal?: AbortSignal,
): Promise<ChunkList> {
  return apiRequest<ChunkList>(`/documents/${encodeURIComponent(documentId)}/chunks`, {
    query: { limit: 100, offset },
    signal,
  });
}

/** Queue indexing of one capture again; answers with the updated source. */
export function reindexDocument(documentId: string): Promise<SourceDetail> {
  return apiRequest<SourceDetail>(`/documents/${encodeURIComponent(documentId)}/index`, {
    method: "POST",
  });
}

export function retryFailedIndexing(caseId: string): Promise<{ queued: number }> {
  return apiRequest<{ queued: number }>(
    `/cases/${encodeURIComponent(caseId)}/index/retry-failed`,
    { method: "POST" },
  );
}
