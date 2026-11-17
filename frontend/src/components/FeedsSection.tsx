import { useCallback, useEffect, useRef, useState } from "react";

import { type Feed, type FeedList, feedLabel, isPolling, listFeeds, pollFeed } from "../api/feeds";
import { POLL_MS } from "../api/sources";
import { formatDateTime, formatRelative, plural } from "../format";
import { ErrorMessage } from "./ErrorMessage";
import { ProblemNote } from "./ProblemNote";

function FeedBadge({ feed }: { feed: Feed }) {
  if (isPolling(feed)) return <span className="badge badge--busy">Polling</span>;
  if (feed.status === "failed") return <span className="badge badge--bad">Failed</span>;
  if (!feed.last_success_at) return <span className="badge badge--neutral">Not polled yet</span>;
  return <span className="badge badge--ok">Active</span>;
}

function lastResult(feed: Feed): string | null {
  if (feed.last_new_items === null) return null;
  const added = feed.last_new_items === 1 ? "1 new source" : `${feed.last_new_items} new sources`;
  return feed.last_seen_items === null ? added : `${added} from ${feed.last_seen_items} entries`;
}

interface Props {
  caseId: string;
  archived: boolean;
  /** Changes when a feed was added elsewhere on the page. */
  refreshKey?: number;
  /** Called when a poll finishes, because it may have added sources. */
  onSourcesChanged: () => void;
  /** Reports the number of feeds, for the tab label. */
  onCount?: (total: number) => void;
}

export function FeedsSection({
  caseId,
  archived,
  refreshKey = 0,
  onSourcesChanged,
  onCount,
}: Props) {
  const [data, setData] = useState<FeedList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [acting, setActing] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const polling = useRef<Set<string>>(new Set());

  useEffect(() => {
    setData(null);
    polling.current = new Set();
  }, [caseId]);

  useEffect(() => {
    const controller = new AbortController();
    listFeeds(caseId, controller.signal).then(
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
    if (data) onCount?.(data.items.length);
  }, [data, onCount]);

  // A poll that just finished may have added sources: tell the sources list.
  useEffect(() => {
    if (!data) return;
    const now = new Set(data.items.filter(isPolling).map((f) => f.id));
    const finished = [...polling.current].some((id) => !now.has(id));
    polling.current = now;
    if (finished) onSourcesChanged();
  }, [data, onSourcesChanged]);

  const busy = data?.items.some(isPolling) ?? false;
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [busy, data, reload]);

  async function handlePoll(feed: Feed) {
    setActing(feed.id);
    setActionError(null);
    try {
      await pollFeed(feed.id);
    } catch (e) {
      setActionError(e);
    } finally {
      setActing(null);
      reload();
    }
  }

  return (
    <div className="feeds">
      <ErrorMessage error={error} />
      <ErrorMessage error={actionError} />
      {!data && !error && <p className="muted">Loading feeds…</p>}
      {data && data.items.length === 0 && (
        <div className="empty">
          <p>
            {archived
              ? "This case has no feeds."
              : "No feeds yet. Choose Feed under Add material to follow a site's RSS or Atom feed."}
          </p>
        </div>
      )}
      {data && data.items.length > 0 && (
        <ul className="feed-rows">
          {data.items.map((feed) => {
            const result = lastResult(feed);
            return (
              <li key={feed.id} className="feed-row">
                <div className="feed-row__main">
                  <strong className="feed-row__title">{feedLabel(feed)}</strong>
                  {feed.title && <div className="feed-row__url">{feed.submitted_url}</div>}
                  <div className="source-row__meta">
                    <span>{plural(feed.source_count, "source")} in this case</span>
                    {feed.last_polled_at && (
                      <span title={formatDateTime(feed.last_polled_at)}>
                        Polled {formatRelative(feed.last_polled_at)}
                      </span>
                    )}
                    {result && <span>Last poll: {result}</span>}
                  </div>
                  {feed.error_code && (
                    <ProblemNote
                      code={feed.error_code}
                      detail={feed.error_detail}
                      lead={feed.status === "failed" ? "Last poll failed" : "Retrying after an error"}
                      tone={feed.status === "failed" ? "bad" : "warn"}
                    />
                  )}
                </div>
                <div className="feed-row__side">
                  <FeedBadge feed={feed} />
                  {!archived && (
                    <button
                      type="button"
                      className="secondary"
                      disabled={isPolling(feed) || acting === feed.id}
                      onClick={() => handlePoll(feed)}
                    >
                      Poll now
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
