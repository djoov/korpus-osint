import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { type Case, type CaseFields, archiveCase, getCase, reopenCase, updateCase } from "../api/cases";
import { ApiError } from "../api/client";
import { type EmbeddingStatus, getEmbeddingStatus } from "../api/system";
import { AddMaterial, type MaterialKind } from "../components/AddMaterial";
import { AskPanel } from "../components/AskPanel";
import { Breadcrumbs } from "../components/Breadcrumbs";
import { CaseForm } from "../components/CaseForm";
import { ErrorMessage } from "../components/ErrorMessage";
import { FeedsSection } from "../components/FeedsSection";
import { SourcesSection } from "../components/SourcesSection";
import { formatDateTime, formatRelative } from "../format";
import { describeProblem } from "../problems";

type Tab = "sources" | "feeds" | "ask";

/** Shown only when documents cannot be indexed now; reading still works. */
function IndexingPaused({ status }: { status: EmbeddingStatus | null }) {
  if (!status || status.ready !== false || !Array.isArray(status.problems)) return null;
  const [first] = status.problems;
  if (!first) return null;
  const { title, hint } = describeProblem(first.code);
  return (
    <div className="problem problem--warn" role="status">
      <p className="problem__title">Indexing for search is paused: {title}</p>
      <p className="problem__detail">{first.message}</p>
      {hint && <p className="problem__hint">{hint}</p>}
      <p className="problem__hint">
        Sources are still collected and readable; they are indexed once this is fixed.
      </p>
    </div>
  );
}

function CaseBrief({ kase, onEdit }: { kase: Case; onEdit?: () => void }) {
  const fields = [
    { label: "Objective", value: kase.objective },
    { label: "Scope", value: kase.scope },
    { label: "Description", value: kase.description },
  ].filter((f) => f.value);

  if (fields.length === 0) {
    return onEdit ? (
      <p className="brief brief--empty">
        Write down what this case should answer and what is in or out of scope, so the material
        you collect stays focused.{" "}
        <button type="button" className="link" onClick={onEdit}>
          Add objective and scope
        </button>
      </p>
    ) : null;
  }
  return (
    <dl className="brief">
      {fields.map((f) => (
        <div key={f.label} className="brief__item">
          <dt>{f.label}</dt>
          <dd>{f.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function CaseDetailPage() {
  const { caseId = "" } = useParams();
  const [kase, setKase] = useState<Case | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [searchParams] = useSearchParams();
  const requested = searchParams.get("tab");
  const [tab, setTab] = useState<Tab>(
    requested === "feeds" || requested === "ask" ? requested : "sources",
  );
  const [refreshKey, setRefreshKey] = useState(0);
  const [sourceCount, setSourceCount] = useState<number | null>(null);
  const [feedCount, setFeedCount] = useState<number | null>(null);
  const [askCount, setAskCount] = useState<number | null>(null);
  const refresh = useCallback(() => setRefreshKey((n) => n + 1), []);
  const [embedding, setEmbedding] = useState<EmbeddingStatus | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getEmbeddingStatus(controller.signal).then(setEmbedding, () => setEmbedding(null));
    return () => controller.abort();
  }, [refreshKey]);

  useEffect(() => {
    const controller = new AbortController();
    setKase(null);
    setLoadError(null);
    getCase(caseId, controller.signal).then(setKase, (error: unknown) => {
      if (!controller.signal.aborted) setLoadError(error);
    });
    return () => controller.abort();
  }, [caseId]);

  async function run(action: () => Promise<Case>) {
    setActionError(null);
    setBusy(true);
    try {
      setKase(await action());
      setEditing(false);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleSave(fields: CaseFields) {
    await run(() => updateCase(caseId, fields));
  }

  function handleAdded(kind: MaterialKind) {
    refresh();
    setTab(kind === "feed" ? "feeds" : "sources");
  }

  if (loadError) {
    const notFound = loadError instanceof ApiError && [404, 422].includes(loadError.status);
    return (
      <section className="empty">
        {notFound ? (
          <p className="error" role="alert">
            This case does not exist.
          </p>
        ) : (
          <ErrorMessage error={loadError} />
        )}
        <Link to="/">Back to cases</Link>
      </section>
    );
  }
  if (!kase) return <p className="muted">Loading…</p>;

  const archived = kase.status === "archived";
  const tabs: { id: Tab; label: string; count: number | null }[] = [
    { id: "sources", label: "Sources", count: sourceCount },
    { id: "feeds", label: "Feeds", count: feedCount },
    { id: "ask", label: "Ask", count: askCount },
  ];

  return (
    <section className="case-page">
      <Breadcrumbs items={[{ label: "Cases", to: "/" }, { label: kase.title }]} />
      <header className="page-head">
        <div className="page-head__title">
          <h2>{kase.title}</h2>
          <span className={archived ? "badge badge--neutral" : "badge badge--ok"}>
            {archived ? "Archived" : "Active"}
          </span>
        </div>
        {!editing && (
          <div className="actions">
            {!archived && (
              <button type="button" className="secondary" onClick={() => setEditing(true)} disabled={busy}>
                Edit
              </button>
            )}
            {archived ? (
              <button type="button" onClick={() => run(() => reopenCase(kase.id))} disabled={busy}>
                Reopen
              </button>
            ) : (
              <button
                type="button"
                className="secondary"
                onClick={() => run(() => archiveCase(kase.id))}
                disabled={busy}
              >
                Archive
              </button>
            )}
          </div>
        )}
      </header>
      <p className="meta" title={`Created ${formatDateTime(kase.created_at)}`}>
        Updated {formatRelative(kase.updated_at)}
        {kase.archived_at && `, archived ${formatRelative(kase.archived_at)}`}
      </p>

      {archived && (
        <p className="notice">This case is archived and read-only. Reopen it to make changes.</p>
      )}
      <ErrorMessage error={actionError} />

      {editing ? (
        <div className="panel">
          <CaseForm
            initial={kase}
            submitLabel="Save changes"
            onSubmit={handleSave}
            onCancel={() => setEditing(false)}
          />
        </div>
      ) : (
        <CaseBrief kase={kase} onEdit={archived ? undefined : () => setEditing(true)} />
      )}

      {!archived && <IndexingPaused status={embedding} />}
      {!archived && <AddMaterial caseId={kase.id} onAdded={handleAdded} />}

      <div className="tabs" role="tablist" aria-label="Case material">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`tab-${t.id}`}
            aria-selected={tab === t.id}
            aria-controls={`panel-${t.id}`}
            className={tab === t.id ? "tab tab--selected" : "tab"}
            onClick={() => setTab(t.id)}
          >
            {t.label}
            {t.count !== null && <> <span className="tab__count">{t.count}</span></>}
          </button>
        ))}
      </div>
      {/* Both panels stay mounted so their counts and polling keep working. */}
      <div role="tabpanel" id="panel-sources" aria-labelledby="tab-sources" hidden={tab !== "sources"}>
        <SourcesSection
          caseId={kase.id}
          archived={archived}
          refreshKey={refreshKey}
          onCount={setSourceCount}
        />
      </div>
      <div role="tabpanel" id="panel-ask" aria-labelledby="tab-ask" hidden={tab !== "ask"}>
        <AskPanel caseId={kase.id} archived={archived} onCount={setAskCount} />
      </div>
      <div role="tabpanel" id="panel-feeds" aria-labelledby="tab-feeds" hidden={tab !== "feeds"}>
        <FeedsSection
          caseId={kase.id}
          archived={archived}
          refreshKey={refreshKey}
          onSourcesChanged={refresh}
          onCount={setFeedCount}
        />
      </div>
    </section>
  );
}
