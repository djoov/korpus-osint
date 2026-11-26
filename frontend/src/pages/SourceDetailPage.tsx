import { type ReactNode, useEffect, useState } from "react";
import { useParams, useSearchParams } from "react-router";

import { getCase } from "../api/cases";
import { ApiError } from "../api/client";
import {
  type DocumentInfo,
  POLL_MS,
  type SourceDetail,
  canFetch,
  getSource,
  isInProgress,
  refetchSource,
  reindexDocument,
  retrySource,
  sourceLabel,
} from "../api/sources";
import { Breadcrumbs } from "../components/Breadcrumbs";
import { ChunkViewer } from "../components/ChunkViewer";
import { ErrorMessage } from "../components/ErrorMessage";
import { PipelineTimeline } from "../components/PipelineTimeline";
import { ProblemNote } from "../components/ProblemNote";
import { Badge, JobStatusBadge, ParseStatusBadge } from "../components/StatusBadge";
import { TextViewer } from "../components/TextViewer";
import { formatBytes, formatDateTime, formatRelative, safeHttpUrl } from "../format";
import { describeJobKind } from "../problems";
import { sourceState } from "../sourceState";

const METHOD_LABEL: Record<SourceDetail["retrieval_method"], string> = {
  manual_url: "Added by URL",
  rss_feed: "From an RSS feed",
  gdelt_api: "From GDELT",
  upload: "Uploaded file",
  wikidata_api: "Looked up in Wikidata",
  rdap: "Looked up in RDAP",
};

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="tag__row">
      <dt>{label}</dt>
      <dd>{children ?? <span className="muted">Not available</span>}</dd>
    </div>
  );
}

function When({ iso }: { iso: string }) {
  return <time dateTime={iso}>{formatDateTime(iso)}</time>;
}

function UrlValue({ url }: { url: string }) {
  const safe = safeHttpUrl(url);
  return safe ? (
    <a href={safe} target="_blank" rel="noopener noreferrer" className="url">
      {url}
    </a>
  ) : (
    <span className="url">{url}</span>
  );
}

/** What the reader shows for a capture that has no readable text (yet). */
function TextStatus({ doc }: { doc: DocumentInfo }) {
  switch (doc.parse_status) {
    case "pending":
      return <p className="reader-note">Extracting text… this page updates by itself.</p>;
    case "empty":
      return (
        <p className="reader-note">
          No text found in this capture. A scanned PDF without a text layer looks like this;
          Korpus does not run OCR.
        </p>
      );
    case "failed":
      return (
        <p className="reader-note reader-note--bad">
          Text could not be extracted{doc.parse_error ? `: ${doc.parse_error}` : "."}
        </p>
      );
    default:
      return null;
  }
}

function CaptureList({
  docs,
  selected,
  onSelect,
}: {
  docs: DocumentInfo[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <ul className="captures">
      {docs.map((doc, i) => (
        <li key={doc.id}>
          <button
            type="button"
            className="capture-pick"
            aria-pressed={selected === doc.id}
            onClick={() => onSelect(doc.id)}
          >
            <span className="capture-pick__when">
              {formatDateTime(doc.captured_at)}
              {i === 0 && docs.length > 1 && <span className="muted"> (latest)</span>}
            </span>
            <span className="capture-pick__meta">
              {formatBytes(doc.byte_size)} <ParseStatusBadge status={doc.parse_status} />
            </span>
          </button>
          {!doc.blob_available && <span className="badge badge--bad">Original file missing</span>}
        </li>
      ))}
    </ul>
  );
}

function sameText(doc: DocumentInfo): boolean {
  return doc.index_error?.startsWith("same_text") ?? false;
}

/** Code and detail from "code: detail". */
function splitError(text: string): { code: string; detail: string | null } {
  const at = text.indexOf(": ");
  return at < 0 ? { code: text, detail: null } : { code: text.slice(0, at), detail: text.slice(at + 2) };
}

function IndexBlock({
  doc,
  busy,
  onRetry,
}: {
  doc: DocumentInfo;
  busy: boolean;
  onRetry: () => void;
}) {
  if (doc.parse_status !== "parsed") return null;
  const error = doc.index_error && !sameText(doc) ? splitError(doc.index_error) : null;
  const progress = doc.index_progress;
  const canRetry =
    doc.index_status === "failed" || (doc.index_status === "not_indexed" && !sameText(doc));
  return (
    <div className="tag__block">
      <h4>Search index</h4>
      {doc.index_status === "indexed" && (
        <p>
          <Badge label="Indexed" tone="ok" /> {doc.chunk_count} chunks
        </p>
      )}
      {doc.index_status === "indexing" && (
        <>
          <p>
            <Badge label={progress ? "Indexing" : "Waiting to index"} tone="busy" />
          </p>
          {progress && (
            <>
              <progress className="progress" max={progress.total} value={progress.done} />
              <p className="meta">
                {progress.done} of {progress.total} chunks embedded
              </p>
            </>
          )}
          {error && <ProblemNote code={error.code} detail={error.detail} lead="Retrying" tone="warn" />}
        </>
      )}
      {doc.index_status === "failed" && (
        <>
          <p>
            <Badge label="Indexing failed" tone="bad" />
          </p>
          {error && <ProblemNote code={error.code} detail={error.detail} />}
        </>
      )}
      {doc.index_status === "not_indexed" && (
        <p className="meta">
          {sameText(doc)
            ? "Not indexed: an earlier capture with the same text is indexed instead."
            : "Not indexed yet."}
        </p>
      )}
      {canRetry && (
        <button type="button" className="secondary" disabled={busy} onClick={onRetry}>
          {doc.index_status === "failed" ? "Retry indexing" : "Index now"}
        </button>
      )}
    </div>
  );
}

function TechnicalDetails({ source, doc }: { source: SourceDetail; doc: DocumentInfo | null }) {
  return (
    <details className="technical">
      <summary>Technical details</summary>
      <dl>
        {source.canonical_url && (
          <Row label="Canonical URL">
            <UrlValue url={source.canonical_url} />
          </Row>
        )}
        {source.final_url && (
          <Row label="Final URL (after redirects)">
            <UrlValue url={source.final_url} />
          </Row>
        )}
        {source.adapter && <Row label="Adapter">{source.adapter}</Row>}
        {doc && (
          <>
            <Row label="Content type">{doc.content_type}</Row>
            <Row label="Size">{formatBytes(doc.byte_size)}</Row>
            {doc.http_status !== null && <Row label="HTTP status">{doc.http_status}</Row>}
            <Row label="SHA-256 of the original">
              <code className="hash">{doc.content_sha256}</code>
            </Row>
            <Row label="Parser">{doc.parser}</Row>
            {doc.page_count !== null && <Row label="Pages">{doc.page_count}</Row>}
            {doc.parse_error && <Row label="Parse error">{doc.parse_error}</Row>}
          </>
        )}
      </dl>
    </details>
  );
}

export function SourceDetailPage() {
  const { caseId = "", sourceId = "" } = useParams();
  const [source, setSource] = useState<SourceDetail | null>(null);
  const [caseTitle, setCaseTitle] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [acting, setActing] = useState(false);
  const [searchParams] = useSearchParams();
  // A link from an answer's citation: ?doc=<capture>&from=<offset>&to=<offset>.
  const citedDoc = searchParams.get("doc");
  const citedFrom = Number(searchParams.get("from"));
  const citedTo = Number(searchParams.get("to"));
  const cited =
    citedDoc && Number.isInteger(citedFrom) && Number.isInteger(citedTo) && citedFrom < citedTo
      ? { doc: citedDoc, start: citedFrom, end: citedTo }
      : null;
  const [chosenDoc, setChosenDoc] = useState<string | null>(citedDoc);
  const [view, setView] = useState<"text" | "chunks">("text");
  const [version, setVersion] = useState(0);

  useEffect(() => {
    setSource(null);
    setError(null);
    setChosenDoc(citedDoc);
  }, [sourceId, citedDoc]);

  // Only for the breadcrumb: the page works without it.
  useEffect(() => {
    const controller = new AbortController();
    getCase(caseId, controller.signal).then(
      (c) => setCaseTitle(c.title),
      () => undefined,
    );
    return () => controller.abort();
  }, [caseId]);

  useEffect(() => {
    const controller = new AbortController();
    getSource(sourceId, controller.signal).then(setSource, (e: unknown) => {
      if (!controller.signal.aborted) setError(e);
    });
    return () => controller.abort();
  }, [sourceId, version]);

  // Collection work blocks Retry and Fetch again; indexing does not, but both refresh the page.
  const capturing = source
    ? isInProgress(
        { status: source.status, latest_parse_status: source.documents[0]?.parse_status ?? null },
        source.latest_job?.kind === "index_document" ? null : source.latest_job,
      )
    : false;
  const indexing = source?.documents.some((d) => d.index_status === "indexing") ?? false;
  const working = capturing || indexing;
  useEffect(() => {
    if (!working) return;
    const timer = setTimeout(() => setVersion((v) => v + 1), POLL_MS);
    return () => clearTimeout(timer);
  }, [working, source]);

  async function act(action: (id: string) => Promise<SourceDetail>) {
    setActing(true);
    setActionError(null);
    try {
      setSource(await action(sourceId));
    } catch (e) {
      setActionError(e);
    } finally {
      setActing(false);
    }
  }

  const crumbs = [
    { label: "Cases", to: "/" },
    { label: caseTitle ?? "Case", to: `/cases/${caseId}` },
  ];

  if (error) {
    const notFound = error instanceof ApiError && [404, 422].includes(error.status);
    return (
      <section>
        <Breadcrumbs items={[...crumbs, { label: "Source" }]} />
        {notFound ? (
          <p className="error" role="alert">
            This source does not exist.
          </p>
        ) : (
          <ErrorMessage error={error} />
        )}
      </section>
    );
  }
  if (!source) return <p className="muted">Loading…</p>;

  const job = source.latest_job;
  const docs = source.documents;
  // Show the chosen capture, else the newest one with text, else the newest.
  const doc =
    docs.find((d) => d.id === chosenDoc) ??
    docs.find((d) => d.parse_status === "parsed") ??
    docs[0] ??
    null;
  const state = sourceState({
    status: source.status,
    latest_parse_status: docs[0]?.parse_status ?? null,
    index_status: docs.some((d) => d.index_status === "indexed")
      ? "indexed"
      : docs.some((d) => d.index_status === "indexing")
        ? "indexing"
        : docs.some((d) => d.index_status === "failed")
          ? "failed"
          : "not_indexed",
  });
  const original = safeHttpUrl(source.final_url ?? source.submitted_url);

  return (
    <section className="source-page">
      <Breadcrumbs items={[...crumbs, { label: sourceLabel(source) }]} />
      <header className="page-head">
        <div className="page-head__title">
          <h2>{sourceLabel(source)}</h2>
          <Badge label={state.label} tone={state.tone} />
        </div>
        <div className="actions">
          {original && (
            <a className="button secondary" href={original} target="_blank" rel="noopener noreferrer">
              Open original
            </a>
          )}
          {canFetch(source) && source.status === "failed" && (
            <button type="button" disabled={acting || capturing} onClick={() => act(retrySource)}>
              Retry
            </button>
          )}
          {canFetch(source) && source.status === "captured" && (
            <button
              type="button"
              className="secondary"
              disabled={acting || capturing}
              onClick={() => act(refetchSource)}
            >
              Fetch again
            </button>
          )}
        </div>
      </header>
      {working && (
        <p className="live-note">
          {capturing ? "Working on it…" : "Indexing for search…"} this page updates automatically.
        </p>
      )}

      {source.error_code && (
        <ProblemNote
          code={source.error_code}
          detail={source.error_detail}
          lead={source.status === "captured" ? "Last fetch failed" : undefined}
          tone={source.status === "captured" ? "warn" : "bad"}
        />
      )}
      <ErrorMessage error={actionError} />
      <PipelineTimeline source={source} doc={doc} working={working} />

      <div className="source-layout">
        <div className="source-layout__main">
          {doc === null ? (
            <p className="reader-note">Nothing collected yet.</p>
          ) : doc.parse_status === "parsed" ? (
            <>
              {doc.chunk_count > 0 && (
                <div className="segmented view-switch" role="group" aria-label="Show">
                  <button type="button" aria-pressed={view === "text"} onClick={() => setView("text")}>
                    Text
                  </button>
                  <button
                    type="button"
                    aria-pressed={view === "chunks"}
                    onClick={() => setView("chunks")}
                  >
                    Chunks ({doc.chunk_count})
                  </button>
                </div>
              )}
              {view === "chunks" && doc.chunk_count > 0 ? (
                <ChunkViewer documentId={doc.id} />
              ) : (
                <TextViewer
                  documentId={doc.id}
                  passage={cited && cited.doc === doc.id ? cited : null}
                />
              )}
            </>
          ) : (
            <TextStatus doc={doc} />
          )}
        </div>

        <aside className="tag" aria-label="Source record">
          <h3>Source record</h3>
          <dl>
            <Row label="How it was added">{METHOD_LABEL[source.retrieval_method]}</Row>
            {source.found_via && (
              <Row label="Found via">
                Search for <q>{source.found_via.query}</q>, result {source.found_via.rank}
                <span className="muted">
                  {" "}
                  ({source.found_via.external_id}, <When iso={source.found_via.searched_at} />)
                </span>
              </Row>
            )}
            {source.submitted_url && (
              <Row label="Address">
                <UrlValue url={source.submitted_url} />
              </Row>
            )}
            {source.original_filename && <Row label="File name">{source.original_filename}</Row>}
            <Row label="Publisher">{source.source_name}</Row>
            <Row label="Author">{source.author}</Row>
            <Row label="Published">
              {source.published_at || source.published_at_raw ? (
                <>
                  {source.published_at && <When iso={source.published_at} />}
                  {source.published_at_raw && (
                    <span className="muted"> (as stated: {source.published_at_raw})</span>
                  )}
                </>
              ) : null}
            </Row>
            <Row label={source.retrieval_method === "upload" ? "Uploaded" : "First collected"}>
              {source.first_collected_at ? <When iso={source.first_collected_at} /> : null}
            </Row>
            <Row label="Added to case">
              <When iso={source.created_at} />
            </Row>
          </dl>

          {job && (
            <div className="tag__block">
              <h4>Latest processing</h4>
              <p>
                <JobStatusBadge status={job.status} /> {describeJobKind(job.kind)}
              </p>
              <p className="meta">
                Attempt {job.attempts} of {job.max_attempts}
                {job.finished_at && `, finished ${formatRelative(job.finished_at)}`}
                {job.status === "queued" && job.attempts > 0 && (
                  <>, next try {formatDateTime(job.next_attempt_at)}</>
                )}
              </p>
              {job.error_code &&
                job.error_code !== source.error_code &&
                job.kind !== "index_document" && (
                <ProblemNote code={job.error_code} detail={job.error_detail} tone="warn" />
              )}
            </div>
          )}

          {doc && (
            <IndexBlock
              doc={doc}
              busy={acting}
              onRetry={() => act(() => reindexDocument(doc.id))}
            />
          )}

          {docs.length > 0 && (
            <div className="tag__block">
              <h4>{docs.length === 1 ? "Capture" : `Captures (${docs.length})`}</h4>
              <CaptureList docs={docs} selected={doc?.id ?? null} onSelect={setChosenDoc} />
            </div>
          )}

          <TechnicalDetails source={source} doc={doc} />
        </aside>
      </div>
    </section>
  );
}
