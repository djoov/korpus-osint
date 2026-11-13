import { apiRequest } from "./client";
import type { Job } from "./sources";

export type FeedStatus = "active" | "failed";

export interface Feed {
  id: string;
  case_id: string;
  submitted_url: string;
  canonical_url: string;
  final_url: string | null;
  title: string | null;
  site_url: string | null;
  status: FeedStatus;
  last_polled_at: string | null;
  last_success_at: string | null;
  /** Sources the last successful poll added. */
  last_new_items: number | null;
  /** Entries in the feed at the last poll. */
  last_seen_items: number | null;
  error_code: string | null;
  error_detail: string | null;
  created_at: string;
  updated_at: string;
  source_count: number;
  latest_job: Job | null;
}

export interface FeedList {
  items: Feed[];
  total: number;
  limit: number;
  offset: number;
}

export interface FeedSubmission {
  feed: Feed;
  duplicate: boolean;
}

export function listFeeds(caseId: string, signal?: AbortSignal): Promise<FeedList> {
  return apiRequest<FeedList>(`/cases/${encodeURIComponent(caseId)}/feeds`, {
    query: { limit: 200 },
    signal,
  });
}

export function registerFeed(caseId: string, url: string): Promise<FeedSubmission> {
  return apiRequest<FeedSubmission>(`/cases/${encodeURIComponent(caseId)}/feeds`, {
    method: "POST",
    body: { url },
  });
}

export function pollFeed(id: string): Promise<Feed> {
  return apiRequest<Feed>(`/feeds/${encodeURIComponent(id)}/poll`, { method: "POST" });
}

/** A poll is queued or running. */
export function isPolling(feed: Feed): boolean {
  return feed.latest_job?.status === "queued" || feed.latest_job?.status === "running";
}

export function feedLabel(feed: Feed): string {
  return feed.title ?? feed.submitted_url;
}

/** Feeds are polled on demand; each poll takes at most this many of the newest entries. */
export const FEED_MAX_ENTRIES_PER_POLL = 50;
