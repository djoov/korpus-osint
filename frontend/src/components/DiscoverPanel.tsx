import { type FormEvent, useCallback, useEffect, useState } from "react";
import { Link } from "react-router";

import {
  type DiscoveryResult,
  type DiscoverySearch,
  type DiscoverySearchDetail,
  type WikidataLanguage,
  addResult,
  detailText,
  getSearch,
  listSearches,
  runWikidataSearch,
} from "../api/discovery";
import { formatDateTime, formatRelative, plural, safeHttpUrl } from "../format";
import { ErrorMessage } from "./ErrorMessage";
import { ProblemNote } from "./ProblemNote";

const LANGUAGES: { value: WikidataLanguage; label: string }[] = [
  { value: "id", label: "Bahasa Indonesia" },
  { value: "en", label: "English" },
];

interface Props {
  caseId: string;
  archived: boolean;
  /** Called after a result became a source, so the sources list reloads. */
  onSourcesChanged: () => void;
  /** Reports the number of searches, for the step label. */
  onCount?: (total: number) => void;
}

function SearchSummary({ search }: { search: DiscoverySearch }) {
  if (search.status === "failed") return <span className="badge badge--bad">Failed</span>;
  if (search.status !== "succeeded") return <span className="badge badge--busy">Searching</span>;
  return <span className="badge badge--neutral">{plural(search.result_count ?? 0, "result")}</span>;
}

function ResultRow({
  caseId,
  result,
  archived,
  adding,
  onAdd,
}: {
  caseId: string;
  result: DiscoveryResult;
  archived: boolean;
  adding: boolean;
  onAdd: (result: DiscoveryResult) => void;
}) {
  const description = detailText(result, "description");
  const alias = detailText(result, "matched_alias");
  const link = safeHttpUrl(result.url);
  return (
    <li className="feed-row discover-result">
      <div className="feed-row__main">
        <strong className="feed-row__title">{result.title ?? result.external_id}</strong>
        <div className="source-row__meta">
          {link ? (
            <a href={link} target="_blank" rel="noopener noreferrer">
              {result.external_id}
            </a>
          ) : (
            <span>{result.external_id}</span>
          )}
          {alias && <span>matched “{alias}”</span>}
        </div>
        <p className={description ? "discover-result__desc" : "discover-result__desc muted"}>
          {description ?? "No description on Wikidata: check the item before adding it."}
        </p>
      </div>
      <div className="feed-row__side">
        {result.source_id ? (
          <Link className="badge badge--ok" to={`/cases/${caseId}/sources/${result.source_id}`}>
            In this case
          </Link>
        ) : (
          !archived && (
            <button type="button" className="secondary" disabled={adding} onClick={() => onAdd(result)}>
              {adding ? "Adding…" : "Add to case"}
            </button>
          )
        )}
      </div>
    </li>
  );
}

export function DiscoverPanel({ caseId, archived, onSourcesChanged, onCount }: Props) {
  const [query, setQuery] = useState("");
  const [language, setLanguage] = useState<WikidataLanguage>("id");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [history, setHistory] = useState<DiscoverySearch[] | null>(null);
  const [selected, setSelected] = useState<DiscoverySearchDetail | null>(null);
  const [adding, setAdding] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const reloadHistory = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    setSelected(null);
    setHistory(null);
  }, [caseId]);

  useEffect(() => {
    const controller = new AbortController();
    listSearches(caseId, "wikidata", controller.signal).then(
      (list) => setHistory(list.items),
      (e: unknown) => {
        if (!controller.signal.aborted) setError(e);
      },
    );
    return () => controller.abort();
  }, [caseId, version]);

  useEffect(() => {
    if (history) onCount?.(history.length);
  }, [history, onCount]);

  async function open(id: string) {
    setError(null);
    try {
      setSelected(await getSearch(id));
    } catch (e) {
      setError(e);
    }
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const text = query.trim();
    if (text.length < 2 || busy) return;
    setBusy(true);
    setError(null);
    try {
      setSelected(await runWikidataSearch(caseId, text, language));
      reloadHistory();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  async function handleAdd(result: DiscoveryResult) {
    if (!selected) return;
    setAdding(result.id);
    setError(null);
    try {
      await addResult(result.id);
      setSelected(await getSearch(selected.id));
      onSourcesChanged();
    } catch (e) {
      setError(e);
    } finally {
      setAdding(null);
    }
  }

  return (
    <div className="discover">
      {!archived && (
        <div className="panel">
          <form className="intake-form" onSubmit={handleSubmit}>
            <label htmlFor="discover-query">Look up an organization, person, or place in Wikidata</label>
            <div className="intake-form__row">
              <input
                id="discover-query"
                type="search"
                placeholder="Bank Indonesia"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                minLength={2}
                maxLength={300}
                required
              />
              <select
                aria-label="Search language"
                value={language}
                onChange={(e) => setLanguage(e.target.value as WikidataLanguage)}
              >
                {LANGUAGES.map((l) => (
                  <option key={l.value} value={l.value}>
                    {l.label}
                  </option>
                ))}
              </select>
              <button type="submit" disabled={busy || query.trim().length < 2}>
                {busy ? "Searching…" : "Search"}
              </button>
            </div>
            <p className="hint">
              Your search words are sent to Wikidata (www.wikidata.org). Several items can share a
              name, so check the description before adding one. Wikidata is edited by volunteers:
              what Korpus keeps is marked unverified, and for people only public roles are kept.
            </p>
          </form>
        </div>
      )}

      <ErrorMessage error={error} />

      {selected && (
        <section className="discover-results" aria-label="Search results">
          <header className="discover-results__head">
            <h3>
              Results for <q>{selected.query}</q>
            </h3>
            <span className="meta" title={formatDateTime(selected.created_at)}>
              Wikidata, {formatRelative(selected.created_at)}
            </span>
          </header>
          {selected.status === "failed" && selected.error_code && (
            <ProblemNote code={selected.error_code} detail={selected.error_detail} lead="The search failed" />
          )}
          {selected.status === "succeeded" && selected.results.length === 0 && (
            <p className="muted">Wikidata has no item matching these words. Try another spelling or language.</p>
          )}
          {selected.results.length > 0 && (
            <ul className="feed-rows">
              {selected.results.map((result) => (
                <ResultRow
                  key={result.id}
                  caseId={caseId}
                  result={result}
                  archived={archived}
                  adding={adding === result.id}
                  onAdd={handleAdd}
                />
              ))}
            </ul>
          )}
        </section>
      )}

      {history && history.length > 0 && (
        <section className="discover-history" aria-label="Search history">
          <h3>Search history</h3>
          <p className="hint">Every lookup is kept, so each added source shows how it was found.</p>
          <ul className="feed-rows">
            {history.map((search) => (
              <li
                key={search.id}
                className={
                  selected?.id === search.id ? "feed-row discover-history__row--current" : "feed-row"
                }
              >
                <div className="feed-row__main">
                  <strong className="feed-row__title">{search.query}</strong>
                  <div className="source-row__meta">
                    <span title={formatDateTime(search.created_at)}>{formatRelative(search.created_at)}</span>
                    <span>{search.params.language === "en" ? "English" : "Bahasa Indonesia"}</span>
                  </div>
                </div>
                <div className="feed-row__side">
                  <SearchSummary search={search} />
                  <button
                    type="button"
                    className="secondary"
                    disabled={selected?.id === search.id}
                    onClick={() => open(search.id)}
                  >
                    {selected?.id === search.id ? "Shown" : "Show"}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
      {history && history.length === 0 && archived && (
        <div className="empty">
          <p>This case has no discovery searches.</p>
        </div>
      )}
    </div>
  );
}
