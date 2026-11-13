import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { type Case, type CaseFields, archiveCase, getCase, reopenCase, updateCase } from "../api/cases";
import { ApiError } from "../api/client";
import { CaseForm } from "../components/CaseForm";
import { ErrorMessage } from "../components/ErrorMessage";
import { FeedsSection } from "../components/FeedsSection";
import { SourcesSection } from "../components/SourcesSection";
import { formatDateTime } from "../format";

function Field({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="field">
      <dt>{label}</dt>
      <dd>{value ?? <span className="muted">Not set</span>}</dd>
    </div>
  );
}

export function CaseDetailPage() {
  const { caseId = "" } = useParams();
  const [kase, setKase] = useState<Case | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sourcesRefresh, setSourcesRefresh] = useState(0);
  const refreshSources = useCallback(() => setSourcesRefresh((n) => n + 1), []);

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

  if (loadError) {
    const notFound = loadError instanceof ApiError && [404, 422].includes(loadError.status);
    return (
      <section>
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

  return (
    <section>
      <p>
        <Link to="/">← Cases</Link>
      </p>
      <div className="page-header">
        <h2>{kase.title}</h2>
        <span className={archived ? "badge badge--archived" : "badge"}>
          {archived ? "Archived" : "Active"}
        </span>
      </div>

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
        <dl className="fields">
          <Field label="Objective" value={kase.objective} />
          <Field label="Scope" value={kase.scope} />
          <Field label="Description" value={kase.description} />
        </dl>
      )}

      <p className="meta">
        Created {formatDateTime(kase.created_at)} · Updated {formatDateTime(kase.updated_at)}
        {kase.archived_at && <> · Archived {formatDateTime(kase.archived_at)}</>}
      </p>

      {!editing && (
        <div className="actions">
          {!archived && (
            <button type="button" onClick={() => setEditing(true)} disabled={busy}>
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

      <SourcesSection caseId={kase.id} archived={archived} refreshKey={sourcesRefresh} />
      <FeedsSection caseId={kase.id} archived={archived} onSourcesChanged={refreshSources} />
    </section>
  );
}
