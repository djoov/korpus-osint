import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";

import { POLL_MS, type SourceList, isInProgress, listSources, sourceLabel } from "../api/sources";
import { formatDateTime } from "../format";
import { AddUrlForm } from "./AddUrlForm";
import { ErrorMessage } from "./ErrorMessage";
import { ParseStatusBadge, SourceStatusBadge } from "./StatusBadge";
import { UploadForm } from "./UploadForm";

interface Props {
  caseId: string;
  archived: boolean;
  /** Changes when something else (a feed poll) may have added sources. */
  refreshKey?: number;
}

export function SourcesSection({ caseId, archived, refreshKey = 0 }: Props) {
  const [data, setData] = useState<SourceList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    setData(null);
  }, [caseId]);

  // Load on mount, after a submission, and on each poll. Old data stays visible meanwhile.
  useEffect(() => {
    const controller = new AbortController();
    listSources(caseId, controller.signal).then(
      (result) => {
        setData(result);
        setError(null);
      },
      (e: unknown) => {
        if (!controller.signal.aborted) setError(e);
      },
    );
    return () => controller.abort();
  }, [caseId, version, refreshKey]);

  const busy = data?.items.some((s) => isInProgress(s)) ?? false;
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [busy, data, reload]);

  return (
    <section className="sources" aria-labelledby="sources-heading">
      <h3 id="sources-heading">Sources</h3>
      {!archived && (
        <>
          <AddUrlForm caseId={caseId} onSubmitted={reload} />
          <UploadForm caseId={caseId} onSubmitted={reload} />
        </>
      )}
      <ErrorMessage error={error} />
      {!data && !error && <p className="muted">Loading sources…</p>}
      {data && data.items.length === 0 && (
        <p className="muted">
          {archived ? "This case has no sources." : "No sources yet. Add a URL, upload a document, or add a feed to start."}
        </p>
      )}
      {data && data.items.length > 0 && (
        <ul className="source-list">
          {data.items.map((s) => (
            <li key={s.id}>
              <Link to={`/cases/${caseId}/sources/${s.id}`}>{sourceLabel(s)}</Link>
              <div className="source-list__meta">
                <SourceStatusBadge status={s.status} />
                {s.latest_parse_status && <ParseStatusBadge status={s.latest_parse_status} />}
                {s.source_name && <span className="muted">{s.source_name}</span>}
                <span className="meta">Added {formatDateTime(s.created_at)}</span>
              </div>
              {s.error_code && <p className="error">Error: {s.error_code}</p>}
            </li>
          ))}
        </ul>
      )}
      {data && data.total > data.items.length && (
        <p className="muted">
          Showing {data.items.length} of {data.total} sources.
        </p>
      )}
    </section>
  );
}
