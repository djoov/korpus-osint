import { useEffect, useState } from "react";
import { Link } from "react-router";

import { type SourceList, listSources, sourceLabel } from "../api/sources";
import { formatDateTime } from "../format";
import { ErrorMessage } from "./ErrorMessage";
import { ParseStatusBadge, SourceStatusBadge } from "./StatusBadge";

export function SourcesSection({ caseId }: { caseId: string }) {
  const [data, setData] = useState<SourceList | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setError(null);
    listSources(caseId, controller.signal).then(setData, (e: unknown) => {
      if (!controller.signal.aborted) setError(e);
    });
    return () => controller.abort();
  }, [caseId]);

  return (
    <section className="sources" aria-labelledby="sources-heading">
      <h3 id="sources-heading">Sources</h3>
      <ErrorMessage error={error} />
      {!data && !error && <p className="muted">Loading sources…</p>}
      {data && data.items.length === 0 && (
        <p className="muted">
          No sources yet. Adding URLs, files, and feeds becomes available in the next steps of
          Phase 2.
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
