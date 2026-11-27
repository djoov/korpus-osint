import { useEffect, useState } from "react";
import { Link } from "react-router";

import type { DocumentInfo, Job, SourceDetail } from "../api/sources";
import { formatBytes, hostOf, plural } from "../format";
import { describeProblem } from "../problems";

/** How a source went through the pipeline behind the scenes: collect, extract text, split
 * into chunks, embed, ready for questions (RAG_DESIGN.md §6). Built from the source's jobs
 * (with their start and end times) and the capture's stored counts; steps not reached yet
 * are shown greyed, so the whole pipeline is visible from the start. */

type State = "done" | "running" | "waiting" | "failed" | "skipped";

interface Stage {
  key: string;
  state: State;
  label: string;
  detail?: string;
  seconds?: number | null;
  progress?: { done: number; total: number };
  link?: { to: string; label: string };
}

function seconds(job: Job | undefined, now: number): number | null {
  if (!job?.started_at) return null;
  const end = job.finished_at ? Date.parse(job.finished_at) : now;
  return Math.max(0, (end - Date.parse(job.started_at)) / 1000);
}

function last(jobs: Job[], test: (j: Job) => boolean): Job | undefined {
  return [...jobs].reverse().find(test);
}

/** "paragraph/1 target=1600 max=2400 overlap=300" -> "about 1,600 characters each, 300 overlapping". */
function describeChunker(chunker: string | null | undefined): string | undefined {
  if (!chunker) return undefined;
  const target = /target=(\d+)/.exec(chunker)?.[1];
  const overlap = /overlap=(\d+)/.exec(chunker)?.[1];
  if (!target) return chunker;
  const parts = [`about ${Number(target).toLocaleString()} characters each, split at paragraphs`];
  if (overlap) parts.push(`${Number(overlap).toLocaleString()} characters shared with the next`);
  return parts.join("; ");
}

function sameText(doc: DocumentInfo): boolean {
  return doc.index_error?.startsWith("same_text") ?? false;
}

function errorText(text: string | null): string | undefined {
  if (!text) return undefined;
  const at = text.indexOf(": ");
  const code = at < 0 ? text : text.slice(0, at);
  const detail = at < 0 ? null : text.slice(at + 2);
  return detail ? `${describeProblem(code).title}: ${detail}` : describeProblem(code).title;
}

export function pipelineStages(source: SourceDetail, doc: DocumentInfo | null, now: number): Stage[] {
  const jobs = source.jobs ?? [];
  const upload = source.retrieval_method === "upload";
  // Collected through a provider's API instead of downloading a page (OSINT_DESIGN.md §6).
  const lookup =
    source.retrieval_method === "wikidata_api" ? "Wikidata" : source.retrieval_method === "rdap" ? "RDAP" : null;
  const host = hostOf(source.final_url ?? source.submitted_url);
  const stages: Stage[] = [];

  stages.push({
    key: "added",
    state: "done",
    label: upload
      ? "File uploaded"
      : source.retrieval_method === "rss_feed"
        ? "Found in an RSS feed"
        : lookup
          ? `Added from a ${lookup} search`
          : "URL added",
    detail: upload ? (source.original_filename ?? undefined) : (source.submitted_url ?? undefined),
  });

  // 1. Collect: download the page or file, or store the upload.
  const fetchJob = last(
    jobs,
    (j) => j.kind === "fetch_source" && (!doc || Date.parse(j.created_at) <= Date.parse(doc.created_at)),
  );
  if (doc) {
    stages.push({
      key: "collect",
      state: "done",
      label: upload
        ? "Stored the original file"
        : lookup
          ? `Looked up in ${lookup}; ${lookup === "RDAP" ? "kept the registration facts, no contact details" : "kept only the allowed statements"}`
          : `Downloaded from ${host ?? "the site"}`,
      detail: [
        doc.http_status !== null && `HTTP ${doc.http_status}`,
        doc.content_type,
        formatBytes(doc.byte_size),
        `SHA-256 ${doc.content_sha256.slice(0, 12)}…`,
      ]
        .filter(Boolean)
        .join(" · "),
      seconds: upload ? null : seconds(fetchJob, now),
    });
  } else if (source.status === "failed") {
    stages.push({
      key: "collect",
      state: "failed",
      label: lookup ? `${lookup} lookup failed` : "Download failed",
      detail: source.error_code ? describeProblem(source.error_code).title : undefined,
    });
  } else {
    const running = fetchJob?.status === "running";
    stages.push({
      key: "collect",
      state: running ? "running" : "waiting",
      label: lookup
        ? running
          ? `Looking up the item in ${lookup}`
          : `Look up the item in ${lookup}`
        : running
          ? `Downloading from ${host ?? "the site"}`
          : "Download the page or file",
      detail: running && !lookup ? "Checking the address, robots.txt, size and type limits." : undefined,
      seconds: running ? seconds(fetchJob, now) : null,
    });
  }

  // 2. Extract text.
  const parseJob = doc ? last(jobs, (j) => j.kind === "parse_document" && j.document_id === doc.id) : undefined;
  if (!doc || doc.parse_status === "pending") {
    const running = parseJob?.status === "running";
    stages.push({
      key: "extract",
      state: running ? "running" : "waiting",
      label: running ? "Extracting the text" : "Extract the text",
      seconds: running ? seconds(parseJob, now) : null,
    });
  } else if (doc.parse_status === "parsed") {
    stages.push({
      key: "extract",
      state: "done",
      label: "Extracted the text",
      detail: [
        doc.page_count !== null && plural(doc.page_count, "page"),
        doc.text_char_count !== null && plural(doc.text_char_count, "character"),
        doc.parser && `with ${doc.parser}`,
      ]
        .filter(Boolean)
        .join(" · "),
      seconds: seconds(parseJob, now),
    });
  } else {
    stages.push({
      key: "extract",
      state: "failed",
      label: doc.parse_status === "empty" ? "No text found" : "Text extraction failed",
      detail:
        doc.parse_status === "empty"
          ? "A scanned PDF has no text layer; OCR is not supported yet."
          : errorText(doc.parse_error),
    });
    return stages; // nothing to index
  }

  // 3–5. Index: split into chunks, embed each, ready for questions.
  const indexJob = doc ? last(jobs, (j) => j.kind === "index_document" && j.document_id === doc.id) : undefined;
  const status = doc?.parse_status === "parsed" ? doc.index_status : null;
  const progress = doc?.index_progress ?? null;
  const total = progress?.total ?? doc?.chunk_count ?? 0;

  if (doc && status === "not_indexed" && sameText(doc)) {
    stages.push({
      key: "chunk",
      state: "skipped",
      label: "Not indexed again",
      detail: "An earlier capture with the same text is already indexed and searchable.",
    });
    return stages;
  }
  if (doc && status === "failed") {
    stages.push({
      key: "index",
      state: "failed",
      label: "Indexing failed",
      detail: errorText(doc.index_error),
      seconds: seconds(indexJob, now),
    });
    return stages;
  }

  const chunked = status === "indexed" || progress !== null;
  const splitting = status === "indexing" && !progress && indexJob?.status === "running";
  stages.push({
    key: "chunk",
    state: chunked ? "done" : splitting ? "running" : "waiting",
    label: chunked ? `Split into ${plural(total, "chunk")}` : splitting ? "Splitting into chunks" : "Split into chunks",
    detail: chunked
      ? describeChunker(doc?.chunker) ?? "about 1,600 characters each, split at paragraphs"
      : status === "indexing" && !splitting
        ? "Queued; waits while a question is being answered."
        : undefined,
  });

  const embedding = status === "indexing" && progress !== null;
  stages.push({
    key: "embed",
    state: status === "indexed" ? "done" : embedding ? "running" : "waiting",
    label:
      status === "indexed"
        ? `Embedded ${plural(total, "chunk")}${doc?.embedding_model ? ` with ${doc.embedding_model}` : ""}`
        : embedding
          ? "Turning chunks into vectors"
          : "Turn chunks into vectors",
    detail:
      status === "indexed"
        ? "Stored in PostgreSQL with pgvector for similarity search"
        : embedding
          ? `${progress.done} of ${plural(progress.total, "chunk")}`
          : undefined,
    progress: embedding ? progress : undefined,
    seconds: status === "indexed" || embedding ? seconds(indexJob, now) : null,
  });

  stages.push({
    key: "ready",
    state: status === "indexed" ? "done" : "waiting",
    label: "Ready for questions",
    link:
      status === "indexed" ? { to: `/cases/${source.case_id}?tab=ask`, label: "Ask about it" } : undefined,
  });
  return stages;
}

const ICON: Record<State, string> = { done: "✓", running: "", waiting: "", failed: "!", skipped: "–" };

export function PipelineTimeline({
  source,
  doc,
  working,
}: {
  source: SourceDetail;
  doc: DocumentInfo | null;
  working: boolean;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [working]);
  // Each poll brings new data; move the clock with it.
  useEffect(() => setNow(Date.now()), [source]);

  const stages = pipelineStages(source, doc, now);
  const total = stages.reduce((sum, s) => sum + (s.seconds ?? 0), 0);
  const current = stages.find((s) => s.state === "running");
  return (
    // Open by default; the reader may close it, and it stays as they left it.
    <details className="pipeline" open>
      <summary>
        Behind the scenes: how this source was processed
        {!working && total > 0 && ` · ${total.toFixed(1)} s of work`}
      </summary>
      <p className="visually-hidden" role="status">
        {current?.label}
      </p>
      <ol className="steps" aria-label="Processing steps">
        {stages.map((stage) => (
          <li key={stage.key} className={`step step--${stage.state}`}>
            <span className="step__icon" aria-hidden="true">
              {ICON[stage.state]}
            </span>
            <span className="step__body">
              <span className="step__label">{stage.label}</span>
              {stage.detail && <span className="step__detail">{stage.detail}</span>}
              {stage.progress && (
                <progress className="progress" max={stage.progress.total} value={stage.progress.done} />
              )}
              {stage.link && (
                <Link className="step__link" to={stage.link.to}>
                  {stage.link.label}
                </Link>
              )}
            </span>
            {stage.seconds !== null && stage.seconds !== undefined && (
              <span className="step__time">{stage.seconds.toFixed(1)} s</span>
            )}
          </li>
        ))}
      </ol>
    </details>
  );
}
