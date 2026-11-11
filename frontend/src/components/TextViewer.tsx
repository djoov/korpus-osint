import { useEffect, useState } from "react";

import { type DocumentText, getDocumentText } from "../api/sources";
import { ErrorMessage } from "./ErrorMessage";

/**
 * Shows extracted text as plain text. Source content is untrusted: it is never rendered
 * as HTML. PDF page breaks (form feed, \f) are shown as page markers.
 */
export function TextViewer({ documentId }: { documentId: string }) {
  const [data, setData] = useState<DocumentText | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    const controller = new AbortController();
    getDocumentText(documentId, controller.signal).then(setData, (e: unknown) => {
      if (!controller.signal.aborted) setError(e);
    });
    return () => controller.abort();
  }, [documentId]);

  if (error) return <ErrorMessage error={error} />;
  if (!data) return <p className="muted">Loading text…</p>;
  if (data.text === null || data.text === "") {
    return <p className="muted">No extracted text for this capture ({data.parse_status}).</p>;
  }

  const pages = data.text.split("\f");
  return (
    <div className="text-viewer">
      <p className="meta">{data.char_count.toLocaleString()} characters</p>
      {pages.map((page, i) => (
        <div key={i}>
          {pages.length > 1 && <p className="page-marker">Page {i + 1}</p>}
          <pre>{page}</pre>
        </div>
      ))}
    </div>
  );
}
