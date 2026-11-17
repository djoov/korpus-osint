import { type FormEvent, useState } from "react";

import { FEED_MAX_ENTRIES_PER_POLL, type Feed, feedLabel, registerFeed } from "../api/feeds";
import { urlRejection } from "./AddUrlForm";

export function AddFeedForm({ caseId, onAdded }: { caseId: string; onAdded: () => void }) {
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
    <form className="intake-form" onSubmit={handleSubmit}>
      <label htmlFor="add-feed-input">Add an RSS or Atom feed</label>
      <div className="intake-form__row">
        <input
          id="add-feed-input"
          type="url"
          inputMode="url"
          placeholder="https://example.org/feed.xml"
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
        Use the feed's own address, not the site's home page. Korpus reads it now and again each
        time you choose Poll now, adding up to {FEED_MAX_ENTRIES_PER_POLL} of the newest articles.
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
