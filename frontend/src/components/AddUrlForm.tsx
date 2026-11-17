import { type FormEvent, useState } from "react";
import { Link } from "react-router";

import { ApiError } from "../api/client";
import { type SourceSubmission, sourceLabel, submitUrl } from "../api/sources";
import { describeError } from "./ErrorMessage";

const REASONS: Record<string, string> = {
  scheme: "Only http:// and https:// links can be added.",
  credentials: "Remove the user name or password from the link.",
  port: "Only standard web ports (80 and 443) are allowed.",
  host: "Local, private, and reserved addresses cannot be fetched.",
  length: "The link is too long.",
};

/** User-facing reason for a refused URL (shared by the URL and feed forms). */
export function urlRejection(error: unknown): string {
  if (error instanceof ApiError && error.code === "url_not_allowed") {
    const reason = (error.details as { reason?: string } | undefined)?.reason;
    return (reason && REASONS[reason]) ?? error.message;
  }
  return describeError(error);
}

interface Props {
  caseId: string;
  onSubmitted: (result: SourceSubmission) => void;
}

export function AddUrlForm({ caseId, onSubmitted }: Props) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState<SourceSubmission | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!url.trim() || busy) return;
    setBusy(true);
    setError(null);
    setDuplicate(null);
    try {
      const result = await submitUrl(caseId, url.trim());
      if (result.duplicate) {
        setDuplicate(result);
      } else {
        setUrl("");
      }
      onSubmitted(result);
    } catch (e) {
      setError(urlRejection(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="intake-form" onSubmit={handleSubmit}>
      <label htmlFor="add-url-input">Add a public web page</label>
      <div className="intake-form__row">
        <input
          id="add-url-input"
          type="url"
          inputMode="url"
          placeholder="https://example.org/article"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          maxLength={2048}
          required
        />
        <button type="submit" disabled={busy || !url.trim()}>
          {busy ? "Adding…" : "Add URL"}
        </button>
      </div>
      <p className="hint">
        Korpus collects the page in the background, keeps the original, and respects the site's
        robots.txt.
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {duplicate && (
        <p className="notice" role="status">
          This URL is already in the case:{" "}
          <Link to={`/cases/${caseId}/sources/${duplicate.source.id}`}>
            {sourceLabel(duplicate.source)}
          </Link>
        </p>
      )}
    </form>
  );
}
