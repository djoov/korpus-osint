import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";

import { type CaseList, type CaseStatus, createCase, listCases } from "../api/cases";
import { CaseForm } from "../components/CaseForm";
import { ErrorMessage } from "../components/ErrorMessage";
import { formatDateTime, formatRelative } from "../format";

export function CasesPage() {
  const navigate = useNavigate();
  const [status, setStatus] = useState<CaseStatus>("active");
  const [data, setData] = useState<CaseList | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<unknown>(null);

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setLoadError(null);
    listCases(status, {}, controller.signal).then(setData, (error: unknown) => {
      if (!controller.signal.aborted) setLoadError(error);
    });
    return () => controller.abort();
  }, [status]);

  async function handleCreate(fields: Parameters<typeof createCase>[0]) {
    setCreateError(null);
    try {
      const created = await createCase(fields);
      navigate(`/cases/${created.id}`);
    } catch (error) {
      setCreateError(error);
    }
  }

  return (
    <section>
      <header className="page-head">
        <div className="page-head__title">
          <h2>Cases</h2>
        </div>
        {!creating && (
          <button type="button" onClick={() => setCreating(true)}>
            New case
          </button>
        )}
      </header>

      {creating && (
        <div className="panel">
          <h3>New case</h3>
          <ErrorMessage error={createError} />
          <CaseForm
            submitLabel="Create case"
            onSubmit={handleCreate}
            onCancel={() => {
              setCreating(false);
              setCreateError(null);
            }}
          />
        </div>
      )}

      <div className="tabs" role="tablist">
        {(["active", "archived"] as const).map((value) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={status === value}
            className={status === value ? "tab tab--selected" : "tab"}
            onClick={() => setStatus(value)}
          >
            {value === "active" ? "Active" : "Archived"}
          </button>
        ))}
      </div>

      <ErrorMessage error={loadError} />
      {!data && !loadError && <p className="muted">Loading…</p>}
      {data && data.items.length === 0 && (
        <div className="empty">
          <p>
            {status === "active"
              ? "No active cases. Create one to start: give it a title, then add web pages, documents, or feeds to it."
              : "No archived cases."}
          </p>
        </div>
      )}
      {data && data.items.length > 0 && (
        <ul className="case-list">
          {data.items.map((c) => (
            <li key={c.id} className="case-row">
              <Link to={`/cases/${c.id}`} className="case-row__title">
                {c.title}
              </Link>
              {c.objective && <p className="case-row__objective">{c.objective}</p>}
              <p className="meta" title={formatDateTime(c.updated_at)}>
                Updated {formatRelative(c.updated_at)}
              </p>
            </li>
          ))}
        </ul>
      )}
      {data && data.total > data.items.length && (
        <p className="muted">
          Showing {data.items.length} of {data.total}. Paging arrives with larger case counts.
        </p>
      )}
    </section>
  );
}
