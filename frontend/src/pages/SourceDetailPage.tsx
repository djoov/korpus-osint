import { type ReactNode, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError } from "../api/client";
import {
  type DocumentInfo,
  POLL_MS,
  type SourceDetail,
  canFetch,
  getSource,
  isInProgress,
  refetchSource,
  retrySource,
  sourceLabel,
} from "../api/sources";
import { ErrorMessage } from "../components/ErrorMessage";
import { JobStatusBadge, ParseStatusBadge, SourceStatusBadge } from "../components/StatusBadge";
import { TextViewer } from "../components/TextViewer";
import { formatDateTime } from "../format";

const METHOD_LABEL: Record<SourceDetail["retrieval_method"], string> = {
  manual_url: "Manual URL",
  rss_feed: "RSS feed",
  gdelt_api: "GDELT API",
  upload: "Upload",
};

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="field">
      <dt>{label}</dt>
      <dd>{children ?? <span className="muted">Not available</span>}</dd>
    </div>
  );
}

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function Capture({ doc, open, onToggle }: { doc: DocumentInfo; open: boolean; onToggle: () => void }) {
  return (
    <li className="capture">
      <div className="capture__head">
        <strong>{formatDateTime(doc.captured_at)}</strong>
        <ParseStatusBadge status={doc.parse_status} />
        {!doc.blob_available && <span className="badge badge--bad">Original file missing</span>}
      </div>
      <dl className="fields fields--compact">
        <Row label="Content type">{doc.content_type}</Row>
        <Row label="Size">{formatBytes(doc.byte_size)}</Row>
        {doc.http_status !== null && <Row label="HTTP status">{doc.http_status}</Row>}
        <Row label="SHA-256">
          <code className="hash">{doc.content_sha256}</code>
        </Row>
        <Row label="Parser">{doc.parser}</Row>
        {doc.page_count !== null && <Row label="Pages">{doc.page_count}</Row>}
        {doc.parse_error && <Row label="Parse error">{doc.parse_error}</Row>}
      </dl>
      <button type="button" className="secondary" onClick={onToggle}>
        {open ? "Hide extracted text" : "Show extracted text"}
      </button>
      {open && <TextViewer documentId={doc.id} />}
    </li>
  );
}

export function SourceDetailPage() {
  const { caseId = "", sourceId = "" } = useParams();
  const [source, setSource] = useState<SourceDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [acting, setActing] = useState(false);
  const [openDoc, setOpenDoc] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    setSource(null);
    setError(null);
  }, [sourceId]);

  useEffect(() => {
    const controller = new AbortController();
    getSource(sourceId, controller.signal).then(setSource, (e: unknown) => {
      if (!controller.signal.aborted) setError(e);
    });
    return () => controller.abort();
  }, [sourceId, version]);

  const working = source ? isInProgress(source, source.latest_job) : false;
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

  const back = <Link to={`/cases/${caseId}`}>← Case</Link>;

  if (error) {
    const notFound = error instanceof ApiError && [404, 422].includes(error.status);
    return (
      <section>
        <p>{back}</p>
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
  return (
    <section>
      <p>{back}</p>
      <div className="page-header">
        <h2>{sourceLabel(source)}</h2>
        <SourceStatusBadge status={source.status} />
      </div>

      {source.error_code && (
        <p className="error" role="alert">
          {source.status === "captured" ? "Last fetch failed: " : ""}
          {source.error_code}
          {source.error_detail ? `: ${source.error_detail}` : ""}
        </p>
      )}
      <ErrorMessage error={actionError} />
      {canFetch(source) && (
        <div className="actions">
          {source.status === "failed" && (
            <button type="button" disabled={acting || working} onClick={() => act(retrySource)}>
              Retry
            </button>
          )}
          {source.status === "captured" && (
            <button
              type="button"
              className="secondary"
              disabled={acting || working}
              onClick={() => act(refetchSource)}
            >
              Fetch again
            </button>
          )}
          {working && <span className="muted">Working… this page updates automatically.</span>}
        </div>
      )}

      <h3>Provenance</h3>
      <dl className="fields">
        <Row label="Retrieval method">
          {METHOD_LABEL[source.retrieval_method]}
          {source.adapter ? ` (${source.adapter})` : ""}
        </Row>
        {source.submitted_url && <Row label="Submitted URL">{source.submitted_url}</Row>}
        {source.canonical_url && <Row label="Canonical URL">{source.canonical_url}</Row>}
        {source.final_url && <Row label="Final URL (after redirects)">{source.final_url}</Row>}
        {source.original_filename && <Row label="File name">{source.original_filename}</Row>}
        <Row label="Publisher">{source.source_name}</Row>
        <Row label="Author">{source.author}</Row>
        <Row label="Published">
          {source.published_at || source.published_at_raw ? (
            <>
              {source.published_at && formatDateTime(source.published_at)}
              {source.published_at_raw && (
                <span className="muted"> (as stated: {source.published_at_raw})</span>
              )}
            </>
          ) : null}
        </Row>
        <Row label={source.retrieval_method === "upload" ? "Uploaded" : "First collected"}>
          {source.first_collected_at ? formatDateTime(source.first_collected_at) : null}
        </Row>
        <Row label="Added to case">{formatDateTime(source.created_at)}</Row>
      </dl>

      {job && (
        <>
          <h3>Latest processing job</h3>
          <p>
            <JobStatusBadge status={job.status} /> {job.kind} · attempt {job.attempts} of{" "}
            {job.max_attempts}
            {job.status === "queued" && job.attempts > 0 && (
              <> · next try {formatDateTime(job.next_attempt_at)}</>
            )}
          </p>
          {job.error_code && (
            <p className="error">
              {job.error_code}
              {job.error_detail ? `: ${job.error_detail}` : ""}
            </p>
          )}
        </>
      )}

      <h3>Captures</h3>
      {source.documents.length === 0 ? (
        <p className="muted">Nothing captured yet.</p>
      ) : (
        <ul className="capture-list">
          {source.documents.map((doc) => (
            <Capture
              key={doc.id}
              doc={doc}
              open={openDoc === doc.id}
              onToggle={() => setOpenDoc(openDoc === doc.id ? null : doc.id)}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
