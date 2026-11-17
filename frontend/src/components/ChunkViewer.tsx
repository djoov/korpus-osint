import { useEffect, useState } from "react";

import { type ChunkInfo, type ChunkList, getChunks } from "../api/sources";
import { plural } from "../format";
import { ErrorMessage } from "./ErrorMessage";

/**
 * The chunks retrieval will see for one capture, verbatim and in order, so a reviewer
 * can check what an answer could cite. Rendered as text only, never as HTML.
 */
export function ChunkViewer({ documentId }: { documentId: string }) {
  const [list, setList] = useState<ChunkList | null>(null);
  const [items, setItems] = useState<ChunkInfo[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setList(null);
    setItems([]);
    setError(null);
    getChunks(documentId, 0, controller.signal).then(
      (page) => {
        setList(page);
        setItems(page.items);
      },
      (e: unknown) => {
        if (!controller.signal.aborted) setError(e);
      },
    );
    return () => controller.abort();
  }, [documentId]);

  async function loadMore() {
    setLoading(true);
    try {
      const page = await getChunks(documentId, items.length);
      setList(page);
      setItems((current) => [...current, ...page.items]);
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  }

  if (error && !list) return <ErrorMessage error={error} />;
  if (!list) return <p className="muted">Loading chunks…</p>;
  if (list.total === 0) return <p className="reader-note">This capture has no chunks yet.</p>;

  return (
    <div className="reader">
      <div className="reader__bar">
        <span>{plural(list.total, "chunk")}</span>
        {list.model && (
          <span className="reader__size" title={list.model_digest ?? undefined}>
            Embedded with {list.model}, chunked by {list.chunker}
          </span>
        )}
      </div>
      <ol className="chunks">
        {items.map((chunk) => (
          <li key={chunk.id} className="chunk">
            <div className="chunk__head">
              <strong>Chunk {chunk.ordinal + 1}</strong>
              {chunk.page_start !== null && <span>Page {chunk.page_start}</span>}
              <span>{plural(chunk.token_count, "token")}</span>
              <span>
                Characters {chunk.char_start.toLocaleString()}–{chunk.char_end.toLocaleString()}
              </span>
            </div>
            <pre>{chunk.text}</pre>
          </li>
        ))}
      </ol>
      <ErrorMessage error={error} />
      {items.length < list.total && (
        <div className="chunks__more">
          <button type="button" className="secondary" disabled={loading} onClick={loadMore}>
            {loading ? "Loading…" : `Show more (${list.total - items.length} left)`}
          </button>
        </div>
      )}
    </div>
  );
}
