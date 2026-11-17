/**
 * Plain-language names for the error codes the backend records on sources, captures,
 * jobs, and feeds. The backend's own detail text, when present, is shown underneath.
 */

interface Problem {
  /** What happened, in a few words. */
  title: string;
  /** What the user can do about it, if anything. */
  hint?: string;
}

const PROBLEMS: Record<string, Problem> = {
  blocked_by_robots: {
    title: "The site does not allow automated collection of this page",
    hint: "Korpus respects robots.txt. Save the page yourself and upload it if you may use it.",
  },
  robots_unavailable: {
    title: "The site's robots.txt could not be read",
    hint: "Korpus tries again automatically.",
  },
  blocked_address: {
    title: "The address points to a private or local network",
    hint: "Only public web addresses can be collected.",
  },
  url_not_allowed: { title: "This link cannot be collected" },
  connection_error: {
    title: "The site could not be reached",
    hint: "Check the address, or try again later.",
  },
  timeout: { title: "The site took too long to answer", hint: "Try again later." },
  too_large: { title: "The file is larger than the limit" },
  too_many_redirects: { title: "The page redirected too many times" },
  decoding_error: { title: "The page's text encoding could not be read" },
  unsupported_content_type: {
    title: "This kind of content is not supported",
    hint: "Korpus collects web pages, PDF files, and plain text.",
  },
  feed_unreadable: {
    title: "This is not a readable RSS or Atom feed",
    hint: "Use the feed's own address, not the site's home page.",
  },
  no_url: { title: "The entry has no link to collect" },
  blob_missing: {
    title: "The stored original file is missing",
    hint: "Fetch the page again or upload the file again.",
  },
  blob_corrupt: {
    title: "The stored original file has changed since it was collected",
    hint: "Fetch the page again or upload the file again.",
  },
  case_archived: { title: "The case was archived before this finished" },
  source_missing: { title: "The source no longer exists" },
  document_missing: { title: "The capture no longer exists" },
  feed_missing: { title: "The feed no longer exists" },
  abandoned: { title: "Processing stopped repeatedly and was abandoned", hint: "Try again." },
  internal_error: { title: "Korpus hit an internal error", hint: "Check the backend log." },
  no_handler: { title: "This kind of work is not supported by this version" },
};

export function describeProblem(code: string): Problem {
  const known = PROBLEMS[code];
  if (known) return known;
  const http = /^http_(\d{3})$/.exec(code);
  if (http) {
    const status = Number(http[1]);
    if (status === 404 || status === 410) return { title: "The page was not found (HTTP " + status + ")" };
    if (status === 401 || status === 403) {
      return {
        title: `The site refused access (HTTP ${status})`,
        hint: "Korpus does not log in or bypass access controls.",
      };
    }
    if (status === 429) return { title: "The site asked Korpus to slow down (HTTP 429)", hint: "Korpus tries again later." };
    if (status >= 500) return { title: `The site had a server error (HTTP ${status})`, hint: "Try again later." };
    return { title: `The site answered HTTP ${status}` };
  }
  // Unknown code: show it as is, it is still more useful than nothing.
  return { title: code.replaceAll("_", " ") };
}

const JOB_KINDS: Record<string, string> = {
  fetch_source: "Fetching the page",
  parse_document: "Extracting text",
  poll_feed: "Reading the feed",
  index_document: "Indexing for search",
};

export function describeJobKind(kind: string): string {
  return JOB_KINDS[kind] ?? kind.replaceAll("_", " ");
}
