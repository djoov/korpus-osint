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
  // Indexing for search (RAG_DESIGN.md §5)
  ollama_unavailable: {
    title: "Ollama is not reachable",
    hint: "Start Ollama on this computer. Korpus retries by itself.",
  },
  ollama_not_local: {
    title: "Ollama is configured on another machine",
    hint: "Case text would leave this computer. Use a local Ollama, or allow it explicitly with KORPUS_OLLAMA_ALLOW_REMOTE.",
  },
  // The detail from the backend names the model and the exact `ollama pull` command.
  model_missing: { title: "A model Korpus needs is not installed in Ollama" },
  model_not_embedding: {
    title: "The configured model cannot index text",
    hint: "Set KORPUS_EMBEDDING_MODEL to an embedding model such as bge-m3.",
  },
  dimension_mismatch: {
    title: "The model's vectors do not fit the database",
    hint: "KORPUS_EMBEDDING_DIMENSION, the model, and the database column must agree.",
  },
  embedding_invalid: { title: "Ollama returned an unusable answer" },
  ollama_rejected: { title: "Ollama refused the request" },
  input_too_long: { title: "A piece of text is too long for the model" },
  chunk_too_long: { title: "A piece of text could not be split small enough for the model" },
  text_missing: { title: "There is no extracted text to index" },
  lease_lost: { title: "Indexing was interrupted", hint: "Try again." },
  schema_missing: { title: "The database is not up to date", hint: "Run: uv run alembic upgrade head" },
  // Answering questions (RAG_DESIGN.md Part 2)
  model_not_generative: {
    title: "The configured model cannot write answers",
    hint: "Set KORPUS_LLM_MODEL to a text model such as gemma3:4b.",
  },
  generation_invalid: { title: "The model returned an unusable answer" },
  rate_limited: { title: "The cloud model's free quota is used up for now", hint: "Korpus uses the next model; try again in a minute." },
  cloud_unavailable: { title: "The cloud model could not be reached", hint: "Check the internet connection." },
  cloud_auth: { title: "The cloud provider refused the API key", hint: "Check the key in .env and restart the backend." },
  cloud_rejected: { title: "The cloud provider refused the request" },
  providers_resting: { title: "Every answering model failed recently", hint: "The question is tried again shortly." },
  context_overflow: {
    title: "The excerpts did not fit the model's context",
    hint: "Ask a narrower question, or raise KORPUS_LLM_NUM_CTX.",
  },
  context_too_small: { title: "The model's context is smaller than configured" },
  inquiry_missing: { title: "The question no longer exists" },
  // Discovery providers (OSINT_DESIGN.md §4)
  provider_timeout: { title: "The provider took too long to answer", hint: "Try again later." },
  provider_unavailable: {
    title: "The provider could not be reached",
    hint: "Check the internet connection, or try again later.",
  },
  provider_rate_limited: {
    title: "The provider asked Korpus to slow down",
    hint: "Wait a moment and try again. Korpus keeps to each provider's limits.",
  },
  provider_query_rejected: { title: "The provider refused the query", hint: "Change the search words." },
  provider_response_invalid: { title: "The provider returned an unusable answer" },
  entity_not_found: {
    title: "The item no longer exists at the provider",
    hint: "It may have been merged or deleted. Search again.",
  },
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
  answer_inquiry: "Answering a question",
};

export function describeJobKind(kind: string): string {
  return JOB_KINDS[kind] ?? kind.replaceAll("_", " ");
}
