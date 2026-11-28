import { apiRequest } from "./client";
import type { SourceSubmission } from "./sources";

/** OSINT discovery (docs/OSINT_DESIGN.md). */

export type ProviderName = "wikidata" | "rdap" | "gdelt";
export type SearchStatus = "queued" | "running" | "succeeded" | "failed";
export type WikidataLanguage = "id" | "en";

export interface Provider {
  name: ProviderName;
  label: string;
  adapter: string;
  /** Host that receives the query text. */
  sends_to: string;
  /** Seconds until the provider may be asked again; 0 when it can be asked now. */
  cooling_down_s: number;
  /** Searches sent to this provider, in all cases. */
  searches: number;
  last_success_at: string | null;
  last_failure_at: string | null;
  last_error_code: string | null;
}

export interface DiscoveryResult {
  id: string;
  rank: number;
  /** The provider's identifier, e.g. a Wikidata Q-ID. */
  external_id: string;
  url: string;
  title: string | null;
  /** Only fields the provider returned, e.g. `description`, `matched_alias`. */
  details: Record<string, unknown>;
  /** The case's source for this result, when it is already one. */
  source_id: string | null;
}

export interface DiscoverySearch {
  id: string;
  case_id: string;
  provider: ProviderName;
  adapter: string;
  query: string;
  params: Record<string, unknown>;
  status: SearchStatus;
  error_code: string | null;
  error_detail: string | null;
  result_count: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  /** Background searches (GDELT): tries so far, the limit, and when it is tried next. */
  attempts?: number | null;
  max_attempts?: number | null;
  next_attempt_at?: string | null;
  /** Background searches: every try so far, oldest first. */
  attempt_log?: SearchAttempt[];
}

/** One try of a background search. `held`: Korpus did not send it because the provider is
 * paused after a refusal; it does not count as a try. */
export interface SearchAttempt {
  attempt: number;
  started_at: string;
  finished_at: string | null;
  outcome: "running" | "answered" | "held" | "failed";
  code: string | null;
  result_count: number | null;
  retry_at: string | null;
  until: string | null;
}

export interface DiscoverySearchDetail extends DiscoverySearch {
  results: DiscoveryResult[];
}

export interface DiscoverySearchList {
  items: DiscoverySearch[];
  total: number;
  limit: number;
  offset: number;
}

export function listProviders(signal?: AbortSignal): Promise<{ items: Provider[] }> {
  return apiRequest<{ items: Provider[] }>("/discovery/providers", { signal });
}

/** A Wikidata lookup runs inside the request; it can wait for its turn for up to 10 s. */
const SEARCH_TIMEOUT_MS = 30_000;

export function runWikidataSearch(
  caseId: string,
  query: string,
  language: WikidataLanguage,
): Promise<DiscoverySearchDetail> {
  return apiRequest<DiscoverySearchDetail>(
    `/cases/${encodeURIComponent(caseId)}/discovery/searches`,
    {
      method: "POST",
      body: { provider: "wikidata", query, params: { language } },
      timeoutMs: SEARCH_TIMEOUT_MS,
    },
  );
}

/** RDAP: a domain name, a public IP address, or a URL (only its host is sent). */
export function runRdapLookup(caseId: string, query: string): Promise<DiscoverySearchDetail> {
  return apiRequest<DiscoverySearchDetail>(
    `/cases/${encodeURIComponent(caseId)}/discovery/searches`,
    { method: "POST", body: { provider: "rdap", query }, timeoutMs: SEARCH_TIMEOUT_MS },
  );
}

export interface GdeltParams {
  timespan: "1d" | "3d" | "7d" | "14d" | "30d";
  language: "any" | "indonesian" | "english";
  country: "any" | "indonesia" | "malaysia" | "singapore" | "australia" | "unitedstates" | "unitedkingdom";
  max_records: number;
  sort: "date" | "relevance";
}

export const DEFAULT_GDELT: GdeltParams = {
  timespan: "7d",
  language: "any",
  country: "any",
  max_records: 50,
  sort: "date",
};

/** GDELT: queued and answered in the background (201 with status "queued"). */
export function runGdeltSearch(caseId: string, query: string, params: GdeltParams): Promise<DiscoverySearchDetail> {
  return apiRequest<DiscoverySearchDetail>(`/cases/${encodeURIComponent(caseId)}/discovery/searches`, {
    method: "POST",
    body: { provider: "gdelt", query, params },
  });
}

/** A search still waiting for or doing its work. */
export function isPending(search: DiscoverySearch): boolean {
  return search.status === "queued" || search.status === "running";
}

export function listSearches(
  caseId: string,
  provider: ProviderName,
  signal?: AbortSignal,
): Promise<DiscoverySearchList> {
  return apiRequest<DiscoverySearchList>(
    `/cases/${encodeURIComponent(caseId)}/discovery/searches`,
    { query: { provider, limit: 50 }, signal },
  );
}

export function getSearch(id: string, signal?: AbortSignal): Promise<DiscoverySearchDetail> {
  return apiRequest<DiscoverySearchDetail>(`/discovery/searches/${encodeURIComponent(id)}`, {
    signal,
  });
}

export function addResult(id: string): Promise<SourceSubmission> {
  return apiRequest<SourceSubmission>(`/discovery/results/${encodeURIComponent(id)}/add`, {
    method: "POST",
  });
}

export function detailText(result: DiscoveryResult, key: string): string | null {
  const value = result.details[key];
  if (typeof value === "number") return String(value);
  return typeof value === "string" && value ? value : null;
}
