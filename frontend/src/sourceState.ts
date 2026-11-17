import type { IndexStatus, ParseStatus, SourceStatus, SourceSummary } from "./api/sources";

export type Tone = "neutral" | "busy" | "ok" | "warn" | "bad";
/** Filter groups on the case page. */
export type StateGroup = "ready" | "working" | "attention";

export interface SourceState {
  label: string;
  tone: Tone;
  group: StateGroup;
}

/**
 * One status for a source, following it through collection, text extraction, and
 * indexing for search. A source whose text is ready but not indexed (Ollama off, or
 * waiting in the queue) is still usable for reading.
 */
export function sourceState(s: {
  status: SourceStatus;
  latest_parse_status: ParseStatus | null;
  index_status?: IndexStatus;
}): SourceState {
  if (s.status === "captured" && s.index_status === "indexed") {
    return { label: "Indexed", tone: "ok", group: "ready" };
  }
  switch (s.status) {
    case "pending":
      return { label: "Waiting to collect", tone: "busy", group: "working" };
    case "fetching":
      return { label: "Collecting", tone: "busy", group: "working" };
    case "failed":
      return { label: "Collection failed", tone: "bad", group: "attention" };
    case "captured":
      switch (s.latest_parse_status) {
        case "pending":
          return { label: "Extracting text", tone: "busy", group: "working" };
        case "parsed":
          if (s.index_status === "indexing") {
            return { label: "Indexing", tone: "busy", group: "working" };
          }
          if (s.index_status === "failed") {
            return { label: "Indexing failed", tone: "bad", group: "attention" };
          }
          return { label: "Text ready", tone: "ok", group: "ready" };
        case "empty":
          return { label: "No text found", tone: "warn", group: "attention" };
        case "failed":
          return { label: "Text extraction failed", tone: "bad", group: "attention" };
        default:
          return { label: "Collected", tone: "ok", group: "ready" };
      }
  }
}

/** Short tag for how the source entered the case. */
export function originTag(s: Pick<SourceSummary, "retrieval_method" | "original_filename">): string {
  if (s.retrieval_method === "upload") {
    const ext = s.original_filename?.split(".").pop()?.toUpperCase();
    return ext === "PDF" || ext === "TXT" ? ext : "File";
  }
  if (s.retrieval_method === "rss_feed") return "Feed";
  if (s.retrieval_method === "gdelt_api") return "GDELT";
  return "Web";
}
