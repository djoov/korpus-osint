import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";

import {
  FEED_MAX_ENTRIES_PER_POLL,
  type Feed,
  type FeedList,
  feedLabel,
  isPolling,
  listFeeds,
  pollFeed,
  registerFeed,
} from "../api/feeds";
import { POLL_MS } from "../api/sources";
import { formatDateTime } from "../format";
import { urlRejection } from "./AddUrlForm";
import { ErrorMessage } from "./ErrorMessage";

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

function AddFeedForm({ caseId, onAdded }: { caseId: string; onAdded: () => void }) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState<Feed | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!url.trim() || busy) return;
    setBusy(true);
    setError(null);
    setDuplicate(null);
    try {
      const result = await registerFeed(caseId, url.trim());
      if (result.duplicate) setDuplicate(result.feed);
      else setUrl("");
      onAdded();
    } catch (e) {
      setError(urlRejection(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="add-url" onSubmit={handleSubmit}>
      <label htmlFor="add-feed-input">Add an RSS or Atom feed</label>
      <div className="add-url__row">
        <input
          id="add-feed-input"
          type="url"
          inputMode="url"
          placeholder="https://…/feed.xml"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          maxLength={2048}
          required
        />
        <button type="submit" disabled={busy || !url.trim()}>
          {busy ? "Adding…" : "Add feed"}
        </button>
      </div>
      <p className="hint">
        Use the feed's own address, not the site's home page. Korpus reads the feed now and again
        whenever you choose Poll now; there is no automatic schedule. Each poll adds up to{" "}
        {FEED_MAX_ENTRIES_PER_POLL} of the newest articles as sources and fetches them.
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {duplicate && (
        <p className="notice" role="status">
          This feed is already in the case: {feedLabel(duplicate)}
        </p>
      )}
    </form>
  );
}

interface Props {
  caseId: string;
  archived: boolean;
  /** Called when a poll finishes, because it may have added sources. */
  onSourcesChanged: () => void;
}

export function FeedsSection({ caseId, archived, onSourcesChanged }: Props) {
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
  }, [caseId, version]);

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
    <section className="feeds" aria-labelledby="feeds-heading">
      <h3 id="feeds-heading">Feeds</h3>
      {!archived && <AddFeedForm caseId={caseId} onAdded={reload} />}
      <ErrorMessage error={error} />
      <ErrorMessage error={actionError} />
      {!data && !error && <p className="muted">Loading feeds…</p>}
      {data && data.items.length === 0 && (
        <p className="muted">{archived ? "This case has no feeds." : "No feeds yet."}</p>
      )}
      {data && data.items.length > 0 && (
        <ul className="source-list">
          {data.items.map((feed) => {
            const result = lastResult(feed);
            return (
              <li key={feed.id}>
                <strong className="feed-title">{feedLabel(feed)}</strong>
                {feed.title && <div className="muted feed-url">{feed.submitted_url}</div>}
                <div className="source-list__meta">
                  <FeedBadge feed={feed} />
                  {feed.last_polled_at && (
                    <span className="meta">Last polled {formatDateTime(feed.last_polled_at)}</span>
                  )}
                  {result && <span className="meta">{result}</span>}
                  <span className="meta">
                    {feed.source_count === 1
                      ? "1 source in this case"
                      : `${feed.source_count} sources in this case`}
                  </span>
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
                {feed.error_code && (
                  <p className="error">
                    {feed.status === "failed" ? "Last poll failed" : "Retrying after an error"}:{" "}
                    {feed.error_code}
                    {feed.error_detail ? `: ${feed.error_detail}` : ""}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
