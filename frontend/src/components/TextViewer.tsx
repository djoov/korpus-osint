import { type ReactNode, useDeferredValue, useEffect, useMemo, useRef, useState } from "react";

import { type DocumentText, getDocumentText } from "../api/sources";
import { plural } from "../format";
import { ErrorMessage } from "./ErrorMessage";

/** More marks than this slow the page down; the count still covers every match. */
const MAX_MARKS = 2000;

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Splits `text` into plain strings and <mark>s for `pattern`, numbering marks from `first`. */
function highlight(
  text: string,
  pattern: RegExp | null,
  first: number,
  current: number,
): { nodes: ReactNode[]; marks: number } {
  if (!pattern) return { nodes: [text], marks: 0 };
  const nodes: ReactNode[] = [];
  let last = 0;
  let marks = 0;
  for (const match of text.matchAll(pattern)) {
    const index = first + marks;
    if (index >= MAX_MARKS) break;
    const start = match.index;
    if (start > last) nodes.push(text.slice(last, start));
    nodes.push(
      <mark key={start} data-mark={index} className={index === current ? "mark--current" : undefined}>
        {match[0]}
      </mark>,
    );
    last = start + match[0].length;
    marks += 1;
  }
  nodes.push(text.slice(last));
  return { nodes, marks };
}

/**
 * The extracted text of one capture, as a reading sheet with find-in-text.
 * Source content is untrusted: it is only ever rendered as text, never as HTML.
 * PDF page breaks (form feed, \f) become page labels.
 */
export interface PassageRange {
  /** Character offsets into the whole extracted text (form feeds included). */
  start: number;
  end: number;
}

export function TextViewer({
  documentId,
  passage,
}: {
  documentId: string;
  /** A cited passage to mark and scroll to. */
  passage?: PassageRange | null;
}) {
  const [data, setData] = useState<DocumentText | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [query, setQuery] = useState("");
  const [current, setCurrent] = useState(0);
  const deferred = useDeferredValue(query.trim());
  const sheet = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setError(null);
    getDocumentText(documentId, controller.signal).then(setData, (e: unknown) => {
      if (!controller.signal.aborted) setError(e);
    });
    return () => controller.abort();
  }, [documentId]);

  const pattern = useMemo(
    () => (deferred.length >= 2 ? new RegExp(escapeRegExp(deferred), "giu") : null),
    [deferred],
  );
  const total = useMemo(() => {
    if (!pattern || !data?.text) return 0;
    return data.text.match(pattern)?.length ?? 0;
  }, [pattern, data]);

  useEffect(() => setCurrent(0), [pattern]);

  useEffect(() => {
    const mark = sheet.current?.querySelector(`[data-mark="${current}"]`);
    mark?.scrollIntoView?.({ block: "center" });
  }, [current, pattern]);

  const passageStart = passage?.start;
  useEffect(() => {
    if (passageStart === undefined || !data) return;
    sheet.current?.querySelector(".passage-mark")?.scrollIntoView?.({ block: "center" });
  }, [passageStart, data]);

  if (error) return <ErrorMessage error={error} />;
  if (!data) return <p className="muted">Loading text…</p>;
  if (!data.text) {
    return <p className="muted">No extracted text for this capture.</p>;
  }

  const pages = data.text.split("\f");
  const shown = Math.min(total, MAX_MARKS);
  let first = 0;
  let pageStart = 0;
  const rendered = pages.map((page, i) => {
    // The cited passage, if it lies on this page (chunks never cross a page).
    const from = passage ? passage.start - pageStart : -1;
    const to = passage ? passage.end - pageStart : -1;
    const segments: [string, boolean][] =
      from >= 0 && to <= page.length && from < to
        ? [
            [page.slice(0, from), false],
            [page.slice(from, to), true],
            [page.slice(to), false],
          ]
        : [[page, false]];
    pageStart += page.length + 1;
    const nodes = segments.map(([text, isPassage], k) => {
      const result = highlight(text, pattern, first, current);
      first += result.marks;
      return isPassage ? (
        <mark key={k} className="passage-mark" aria-label="Cited passage">
          {result.nodes}
        </mark>
      ) : (
        <span key={k}>{result.nodes}</span>
      );
    });
    return (
      <div key={i} className="sheet__page">
        {pages.length > 1 && <p className="page-marker">Page {i + 1}</p>}
        <pre>{nodes}</pre>
      </div>
    );
  });

  function step(delta: number) {
    if (shown === 0) return;
    setCurrent((c) => (c + delta + shown) % shown);
  }

  return (
    <div className="reader">
      <div className="reader__bar">
        <input
          type="search"
          placeholder="Find in text"
          aria-label="Find in text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              step(e.shiftKey ? -1 : 1);
            }
          }}
        />
        {pattern && (
          <span className="reader__count" aria-live="polite">
            {total === 0
              ? "No matches"
              : `${current + 1} of ${total.toLocaleString()}${total > MAX_MARKS ? ` (first ${MAX_MARKS} marked)` : ""}`}
          </span>
        )}
        {shown > 1 && (
          <span className="reader__steps">
            <button type="button" className="quiet" onClick={() => step(-1)} aria-label="Previous match">
              Previous
            </button>
            <button type="button" className="quiet" onClick={() => step(1)} aria-label="Next match">
              Next
            </button>
          </span>
        )}
        <span className="reader__size">
          {plural(data.char_count, "character")}
          {pages.length > 1 && `, ${plural(pages.length, "page")}`}
        </span>
      </div>
      <div className="sheet" ref={sheet}>
        {rendered}
      </div>
    </div>
  );
}
