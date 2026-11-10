import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";

import { type CaseList, type CaseStatus, createCase, listCases } from "../api/cases";
import { CaseForm } from "../components/CaseForm";
import { ErrorMessage } from "../components/ErrorMessage";
import { formatDateTime } from "../format";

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
      <div className="page-header">
        <h2>Cases</h2>
        {!creating && (
          <button type="button" onClick={() => setCreating(true)}>
            New case
          </button>
        )}
      </div>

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
        <p className="muted">
          {status === "active" ? "No active cases. Create one to start." : "No archived cases."}
        </p>
      )}
      {data && data.items.length > 0 && (
        <ul className="case-list">
          {data.items.map((c) => (
            <li key={c.id}>
              <Link to={`/cases/${c.id}`}>{c.title}</Link>
              {c.objective && <p className="muted">{c.objective}</p>}
              <p className="meta">Updated {formatDateTime(c.updated_at)}</p>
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
