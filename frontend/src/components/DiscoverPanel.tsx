import { type FormEvent, type ReactNode, useCallback, useEffect, useState } from "react";
import { Link } from "react-router";

import {
  DEFAULT_GDELT,
  type DiscoveryResult,
  type DiscoverySearch,
  type DiscoverySearchDetail,
  type GdeltParams,
  type ProviderName,
  type WikidataLanguage,
  addResult,
  detailText,
  getSearch,
  isPending,
  listSearches,
  runGdeltSearch,
  runRdapLookup,
  runWikidataSearch,
} from "../api/discovery";
import { POLL_MS } from "../api/sources";
import { formatDateTime, formatRelative, plural, safeHttpUrl } from "../format";
import { describeProblem } from "../problems";
import { ErrorMessage } from "./ErrorMessage";
import { ProblemNote } from "./ProblemNote";

const LANGUAGES: { value: WikidataLanguage; label: string }[] = [
  { value: "id", label: "Bahasa Indonesia" },
  { value: "en", label: "English" },
];

interface RunOptions {
  language: WikidataLanguage;
  gdelt: GdeltParams;
}

/** What differs between providers; the search, results, and history work the same. */
interface ProviderView {
  provider: ProviderName;
  tab: string;
  label: string;
  placeholder: string;
  hint: ReactNode;
  withLanguage: boolean;
  empty: string;
  run: (caseId: string, query: string, options: RunOptions) => Promise<DiscoverySearchDetail>;
  source: string;
  details: (result: DiscoveryResult) => ReactNode;
  /** Whether the result's URL opens the item itself (a Wikidata page, a news article). */
  linkResult: boolean;
  submit: string;
}

const TIMESPANS: { value: GdeltParams["timespan"]; label: string }[] = [
  { value: "1d", label: "Last day" },
  { value: "3d", label: "Last 3 days" },
  { value: "7d", label: "Last 7 days" },
  { value: "14d", label: "Last 14 days" },
  { value: "30d", label: "Last 30 days" },
];
const SOURCE_LANGUAGES: { value: GdeltParams["language"]; label: string }[] = [
  { value: "any", label: "Any language" },
  { value: "indonesian", label: "Indonesian sources" },
  { value: "english", label: "English sources" },
];
const COUNTRIES: { value: GdeltParams["country"]; label: string }[] = [
  { value: "any", label: "Any country" },
  { value: "indonesia", label: "Indonesia" },
  { value: "malaysia", label: "Malaysia" },
  { value: "singapore", label: "Singapore" },
  { value: "australia", label: "Australia" },
  { value: "unitedstates", label: "United States" },
  { value: "unitedkingdom", label: "United Kingdom" },
];

const VIEWS: ProviderView[] = [
  {
    provider: "wikidata",
    tab: "Entities",
    label: "Look up an organization, person, or place in Wikidata",
    placeholder: "Bank Indonesia",
    hint: (
      <>
        Your search words are sent to Wikidata (www.wikidata.org). Several items can share a name, so check
        the description before adding one. Wikidata is edited by volunteers: what Korpus keeps is marked
        unverified, and for people only public roles are kept.
      </>
    ),
    withLanguage: true,
    empty: "Wikidata has no item matching these words. Try another spelling or language.",
    run: (caseId, query, options) => runWikidataSearch(caseId, query, options.language),
    source: "Wikidata",
    linkResult: true,
    submit: "Search",
    details: (result) => {
      const description = detailText(result, "description");
      const alias = detailText(result, "matched_alias");
      return (
        <>
          {alias && <div className="source-row__meta">matched “{alias}”</div>}
          <p className={description ? "discover-result__desc" : "discover-result__desc muted"}>
            {description ?? "No description on Wikidata: check the item before adding it."}
          </p>
        </>
      );
    },
  },
  {
    provider: "rdap",
    tab: "Domains & networks",
    label: "Look up who registered a domain, or who holds an IP address (RDAP)",
    placeholder: "kompas.co.id or 8.8.8.8",
    hint: (
      <>
        Only the domain name or address is sent, to rdap.org and the registry it points to; the rest of a
        pasted link is not. Korpus keeps the registrar, dates, status, and name servers, or the network and
        the organization holding it. Contact details are never stored.
      </>
    ),
    withLanguage: false,
    empty: "No registration record found. The domain may not exist, or its registry has no RDAP service.",
    run: (caseId, query) => runRdapLookup(caseId, query),
    source: "RDAP",
    linkResult: false,
    submit: "Look up",
    details: (result) => {
      const facts = [
        detailText(result, "registrar") && `Registrar ${detailText(result, "registrar")}`,
        detailText(result, "holder") && `Held by ${detailText(result, "holder")}`,
        detailText(result, "network") && `Network ${detailText(result, "network")}`,
        detailText(result, "registration") && `Registered ${detailText(result, "registration")}`,
        detailText(result, "expiration") && `Expires ${detailText(result, "expiration")}`,
        detailText(result, "nameservers") && plural(Number(detailText(result, "nameservers")), "name server"),
      ].filter(Boolean);
      return <div className="source-row__meta">{facts.map((f) => <span key={String(f)}>{f}</span>)}</div>;
    },
  },
  {
    provider: "gdelt",
    tab: "News",
    label: "Search recent news worldwide (GDELT), with English keywords",
    placeholder: "flood relief Jakarta",
    hint: (
      <>
        Your keywords are sent to the GDELT Project (api.gdeltproject.org). GDELT matches its English
        translations of each article, so write the keywords in English and choose Indonesian sources below
        if you want them. GDELT often refuses requests: a search can wait several minutes and is tried
        again automatically. News discovery by{" "}
        <a href="https://www.gdeltproject.org/" target="_blank" rel="noopener noreferrer">
          the GDELT Project
        </a>
        .
      </>
    ),
    withLanguage: false,
    empty: "GDELT found no article for these keywords in this period. Try other English keywords or a longer period.",
    run: (caseId, query, options) => runGdeltSearch(caseId, query, options.gdelt),
    source: "GDELT",
    linkResult: true,
    submit: "Search news",
    details: (result) => {
      const seen = detailText(result, "seen_by_gdelt");
      const facts = [
        detailText(result, "domain"),
        detailText(result, "language"),
        detailText(result, "sourcecountry"),
      ].filter(Boolean);
      return (
        <div className="source-row__meta">
          {facts.map((f) => (
            <span key={String(f)}>{f}</span>
          ))}
          {seen && <span title="When GDELT saw the article; not its publication date">seen by GDELT {formatDateTime(seen)}</span>}
        </div>
      );
    },
  },
];

/** Why a search is not done yet, in plain words. */
function PendingNote({ search }: { search: DiscoverySearch }) {
  if (search.status === "running") {
    return (
      <p className="notice" role="status">
        {search.provider === "gdelt" ? "GDELT is searching; this takes 10 to 30 seconds." : "Searching…"}
      </p>
    );
  }
  const attempt =
    search.attempts && search.max_attempts ? ` (attempt ${search.attempts} of ${search.max_attempts})` : "";
  if (search.error_code && search.next_attempt_at) {
    return (
      <p className="notice" role="status">
        {describeProblem(search.error_code).title}
        {search.provider === "gdelt" ? ": GDELT is refusing requests right now" : ""}. Korpus tries again at{" "}
        <time dateTime={search.next_attempt_at}>{formatDateTime(search.next_attempt_at)}</time>
        {attempt}. You can leave this page.
      </p>
    );
  }
  return (
    <p className="notice" role="status">
      Waiting for its turn{attempt}. Searches are sent one at a time.
    </p>
  );
}

function SearchSummary({ search }: { search: DiscoverySearch }) {
  if (search.status === "failed") return <span className="badge badge--bad">Failed</span>;
  if (search.status !== "succeeded") return <span className="badge badge--busy">Searching</span>;
  return <span className="badge badge--neutral">{plural(search.result_count ?? 0, "result")}</span>;
}

function ResultRow({
  caseId,
  view,
  result,
  archived,
  adding,
  onAdd,
}: {
  caseId: string;
  view: ProviderView;
  result: DiscoveryResult;
  archived: boolean;
  adding: boolean;
  onAdd: (result: DiscoveryResult) => void;
}) {
  const link = view.linkResult ? safeHttpUrl(result.url) : null;
  return (
    <li className="feed-row discover-result">
      <div className="feed-row__main">
        <strong className="feed-row__title">{result.title ?? result.external_id}</strong>
        {view.linkResult && (
          <div className="source-row__meta">
            {link ? (
              <a href={link} target="_blank" rel="noopener noreferrer">
                {view.provider === "wikidata" ? result.external_id : "Open the article"}
              </a>
            ) : (
              <span>{result.external_id}</span>
            )}
          </div>
        )}
        {view.details(result)}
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

function ProviderSearch({
  caseId,
  view,
  archived,
  onSourcesChanged,
  onSearched,
}: {
  caseId: string;
  view: ProviderView;
  archived: boolean;
  onSourcesChanged: () => void;
  onSearched: () => void;
}) {
  const [query, setQuery] = useState("");
  const [language, setLanguage] = useState<WikidataLanguage>("id");
  const [gdelt, setGdelt] = useState<GdeltParams>(DEFAULT_GDELT);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [history, setHistory] = useState<DiscoverySearch[] | null>(null);
  const [selected, setSelected] = useState<DiscoverySearchDetail | null>(null);
  const [adding, setAdding] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const reloadHistory = useCallback(() => setVersion((v) => v + 1), []);
  const inputId = `discover-query-${view.provider}`;

  useEffect(() => {
    const controller = new AbortController();
    listSearches(caseId, view.provider, controller.signal).then(
      (list) => setHistory(list.items),
      (e: unknown) => {
        if (!controller.signal.aborted) setError(e);
      },
    );
    return () => controller.abort();
  }, [caseId, view.provider, version]);

  // A background search (GDELT) is followed until it is done.
  const pending = selected !== null && isPending(selected);
  useEffect(() => {
    if (!selected || !isPending(selected)) return;
    const timer = setTimeout(() => {
      getSearch(selected.id).then(
        (fresh) => {
          setSelected(fresh);
          if (!isPending(fresh)) {
            reloadHistory();
            onSearched();
          }
        },
        () => undefined,
      );
    }, POLL_MS * 1.5);
    return () => clearTimeout(timer);
  }, [selected, reloadHistory, onSearched]);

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
      setSelected(await view.run(caseId, text, { language, gdelt }));
      reloadHistory();
      onSearched();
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
    <>
      {!archived && (
        <div className="panel">
          <form className="intake-form" onSubmit={handleSubmit}>
            <label htmlFor={inputId}>{view.label}</label>
            <div className="intake-form__row">
              <input
                id={inputId}
                type="search"
                placeholder={view.placeholder}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                minLength={2}
                maxLength={300}
                required
              />
              {view.withLanguage && (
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
              )}
              <button type="submit" disabled={busy || query.trim().length < 2}>
                {busy ? "Searching…" : view.submit}
              </button>
            </div>
            {view.provider === "gdelt" && (
              <div className="intake-form__row discover-filters">
                <select
                  aria-label="Period"
                  value={gdelt.timespan}
                  onChange={(e) => setGdelt({ ...gdelt, timespan: e.target.value as GdeltParams["timespan"] })}
                >
                  {TIMESPANS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Source language"
                  value={gdelt.language}
                  onChange={(e) => setGdelt({ ...gdelt, language: e.target.value as GdeltParams["language"] })}
                >
                  {SOURCE_LANGUAGES.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Source country"
                  value={gdelt.country}
                  onChange={(e) => setGdelt({ ...gdelt, country: e.target.value as GdeltParams["country"] })}
                >
                  {COUNTRIES.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <p className="hint">{view.hint}</p>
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
              {view.source}, {formatRelative(selected.created_at)}
            </span>
          </header>
          {pending && <PendingNote search={selected} />}
          {selected.status === "failed" && selected.error_code && (
            <ProblemNote code={selected.error_code} detail={selected.error_detail} lead="The search failed" />
          )}
          {selected.status === "succeeded" && selected.results.length === 0 && <p className="muted">{view.empty}</p>}
          {selected.results.length > 0 && (
            <ul className="feed-rows">
              {selected.results.map((result) => (
                <ResultRow
                  key={result.id}
                  caseId={caseId}
                  view={view}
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
                className={selected?.id === search.id ? "feed-row discover-history__row--current" : "feed-row"}
              >
                <div className="feed-row__main">
                  <strong className="feed-row__title">{search.query}</strong>
                  <div className="source-row__meta">
                    <span title={formatDateTime(search.created_at)}>{formatRelative(search.created_at)}</span>
                    {view.withLanguage && (
                      <span>{search.params.language === "en" ? "English" : "Bahasa Indonesia"}</span>
                    )}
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
          <p>This case has no {view.source} lookups.</p>
        </div>
      )}
    </>
  );
}

interface Props {
  caseId: string;
  archived: boolean;
  /** Called after a result became a source, so the sources list reloads. */
  onSourcesChanged: () => void;
  /** Reports the number of searches, for the step label. */
  onCount?: (total: number) => void;
}

export function DiscoverPanel({ caseId, archived, onSourcesChanged, onCount }: Props) {
  const [active, setActive] = useState<ProviderName>("wikidata");
  const [version, setVersion] = useState(0);

  // The step's count covers every provider, whichever tab is open.
  useEffect(() => {
    const controller = new AbortController();
    // A provider whose list fails to load does not hide the others' searches.
    Promise.allSettled(VIEWS.map((v) => listSearches(caseId, v.provider, controller.signal))).then(
      (lists) => {
        if (controller.signal.aborted) return;
        const loaded = lists.flatMap((r) => (r.status === "fulfilled" ? [r.value.total] : []));
        if (loaded.length) onCount?.(loaded.reduce((sum, n) => sum + n, 0));
      },
    );
    return () => controller.abort();
  }, [caseId, version, onCount]);

  const view = VIEWS.find((v) => v.provider === active) ?? VIEWS[0]!;
  return (
    <div className="discover">
      <div className="tabs" role="tablist" aria-label="Discovery sources">
        {VIEWS.map((v) => (
          <button
            key={v.provider}
            type="button"
            role="tab"
            aria-selected={active === v.provider}
            className={active === v.provider ? "tab tab--selected" : "tab"}
            onClick={() => setActive(v.provider)}
          >
            {v.tab}
          </button>
        ))}
      </div>
      <ProviderSearch
        key={`${caseId}-${view.provider}`}
        caseId={caseId}
        view={view}
        archived={archived}
        onSourcesChanged={onSourcesChanged}
        onSearched={() => setVersion((n) => n + 1)}
      />
    </div>
  );
}
