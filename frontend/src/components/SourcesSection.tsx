import { useCallback, useDeferredValue, useEffect, useState } from "react";
import { Link } from "react-router";

import {
  POLL_MS,
  type SourceList,
  isInProgress,
  listSources,
  retryFailedIndexing,
  sourceLabel,
} from "../api/sources";
import { formatDateTime, formatRelative, hostOf, plural } from "../format";
import { describeProblem } from "../problems";
import { type StateGroup, originTag, sourceState } from "../sourceState";
import { ErrorMessage } from "./ErrorMessage";
import { Badge } from "./StatusBadge";

const GROUPS: { group: StateGroup; label: string }[] = [
  { group: "ready", label: "Ready" },
  { group: "working", label: "In progress" },
  { group: "attention", label: "Needs attention" },
];

interface Props {
  caseId: string;
  archived: boolean;
  /** Changes when something else (an upload, a feed poll) may have added sources. */
  refreshKey?: number;
  /** Reports the number of sources, for the tab label. */
  onCount?: (total: number) => void;
}

export function SourcesSection({ caseId, archived, refreshKey = 0, onCount }: Props) {
  const [data, setData] = useState<SourceList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState<StateGroup | "all">("all");
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<unknown>(null);
  const deferredQuery = useDeferredValue(query);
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

  useEffect(() => {
    if (data) onCount?.(data.total);
  }, [data, onCount]);

  const busy = data?.items.some((s) => isInProgress(s)) ?? false;
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [busy, data, reload]);

  if (error && !data) return <ErrorMessage error={error} />;
  if (!data) return <p className="muted">Loading sources…</p>;
  if (data.items.length === 0) {
    return (
      <div className="empty">
        <p>
          {archived
            ? "This case has no sources."
            : "No sources yet. Add a web page, upload a document, or add a feed above to start."}
        </p>
      </div>
    );
  }

  async function handleRetryIndexing() {
    setRetrying(true);
    setRetryError(null);
    try {
      await retryFailedIndexing(caseId);
      reload();
    } catch (e) {
      setRetryError(e);
    } finally {
      setRetrying(false);
    }
  }

  const indexed = data.items.filter((s) => s.index_status === "indexed").length;
  const indexFailed = data.items.filter((s) => s.index_status === "failed").length;
  const counts = { ready: 0, working: 0, attention: 0 };
  const rows = data.items.map((s) => {
    const state = sourceState(s);
    counts[state.group] += 1;
    return { source: s, state };
  });
  const needle = deferredQuery.trim().toLowerCase();
  const visible = rows.filter(({ source: s, state }) => {
    if (group !== "all" && state.group !== group) return false;
    if (!needle) return true;
    return [s.title, s.source_name, s.submitted_url, s.original_filename].some((field) =>
      field?.toLowerCase().includes(needle),
    );
  });

  return (
    <div className="sources">
      <ErrorMessage error={error} />
      <div className="toolbar">
        <input
          type="search"
          className="toolbar__search"
          placeholder="Search titles, publishers, addresses"
          aria-label="Search sources"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="chips" role="group" aria-label="Filter by status">
          <button type="button" aria-pressed={group === "all"} onClick={() => setGroup("all")}>
            All <span className="chips__count">{data.items.length}</span>
          </button>
          {GROUPS.filter((g) => counts[g.group] > 0 || group === g.group).map((g) => (
            <button
              key={g.group}
              type="button"
              aria-pressed={group === g.group}
              className={`chip--${g.group}`}
              onClick={() => setGroup(g.group)}
            >
              {g.label} <span className="chips__count">{counts[g.group]}</span>
            </button>
          ))}
        </div>
      </div>
      <div className="index-summary">
        <span>
          Indexed for search: {indexed} of {plural(data.items.length, "source")}
        </span>
        {indexFailed > 0 && !archived && (
          <button type="button" className="quiet" disabled={retrying} onClick={handleRetryIndexing}>
            {retrying ? "Queueing…" : `Retry failed indexing (${indexFailed})`}
          </button>
        )}
      </div>
      <ErrorMessage error={retryError} />
      {busy && <p className="live-note">Some sources are still being processed. This list updates by itself.</p>}

      {visible.length === 0 ? (
        <p className="muted">No sources match.</p>
      ) : (
        <ul className="source-rows">
          {visible.map(({ source: s, state }) => {
            const host = hostOf(s.submitted_url);
            return (
              <li key={s.id} className="source-row">
                <span className="origin" title={`Added as ${originTag(s)}`}>
                  {originTag(s)}
                </span>
                <div className="source-row__main">
                  <Link to={`/cases/${caseId}/sources/${s.id}`} className="source-row__title">
                    {sourceLabel(s)}
                  </Link>
                  <div className="source-row__meta">
                    {s.source_name && <span>{s.source_name}</span>}
                    {host && host !== s.source_name && <span>{host}</span>}
                    <span title={formatDateTime(s.created_at)}>
                      Added {formatRelative(s.created_at)}
                    </span>
                  </div>
                  {s.error_code && (
                    <p className="source-row__problem">{describeProblem(s.error_code).title}</p>
                  )}
                </div>
                <Badge label={state.label} tone={state.tone} />
              </li>
            );
          })}
        </ul>
      )}
      {data.total > data.items.length && (
        <p className="muted">
          Showing the newest {data.items.length} of {plural(data.total, "source")}.
        </p>
      )}
    </div>
  );
}
