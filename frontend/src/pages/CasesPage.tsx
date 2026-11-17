import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { type CaseList, type CaseStatus, createCase, listCases } from "../api/cases";
import { CaseForm } from "../components/CaseForm";
import { ErrorMessage } from "../components/ErrorMessage";
import { Icon, type IconName } from "../components/Icon";
import { announceCasesChanged } from "../components/Shell";
import { formatDateTime, formatRelative } from "../format";

/** How a case is worked, in the order the app supports it. */
const FLOW: { icon: IconName; title: string; text: string }[] = [
  { icon: "folder", title: "Create a case", text: "Name the investigation and write what it should answer." },
  {
    icon: "file",
    title: "Add sources",
    text: "Paste a web address, upload a PDF or text file, or follow an RSS feed.",
  },
  {
    icon: "pulse",
    title: "Korpus processes them",
    text: "Downloaded, text extracted, split into chunks and indexed for search, automatically.",
  },
  {
    icon: "chat",
    title: "Ask questions",
    text: "Answers come only from the case’s passages, each with a citation you can open.",
  },
];

export function CasesPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [status, setStatus] = useState<CaseStatus>("active");
  const [data, setData] = useState<CaseList | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [creating, setCreating] = useState(searchParams.get("new") === "1");
  const [createError, setCreateError] = useState<unknown>(null);

  // "New case" in the rail or the sidebar links here with ?new=1.
  useEffect(() => {
    if (searchParams.get("new") === "1") setCreating(true);
  }, [searchParams]);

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
      announceCasesChanged();
      navigate(`/cases/${created.id}`);
    } catch (error) {
      setCreateError(error);
    }
  }

  function closeForm() {
    setCreating(false);
    setCreateError(null);
    if (searchParams.has("new")) setSearchParams({}, { replace: true });
  }

  return (
    <section className="overview">
      <header className="hero">
        <img className="hero__logo" src="/korpus.png" alt="" width={72} height={72} />
        <div className="hero__text">
          <p className="eyebrow">Investigation workspace</p>
          <h2>Korpus</h2>
          <p className="lede">
            Collect public sources, let Korpus index them, then ask questions that are answered only from that
            evidence, with citations back to the exact passage.
          </p>
        </div>
        {!creating && (
          <button type="button" className="hero__cta" onClick={() => setCreating(true)}>
            New case
          </button>
        )}
      </header>

      {creating && (
        <div className="panel panel--focus">
          <h3>New case</h3>
          <p className="hint">Step 1 of the flow. You add sources on the next page.</p>
          <ErrorMessage error={createError} />
          <CaseForm submitLabel="Create case" onSubmit={handleCreate} onCancel={closeForm} />
        </div>
      )}

      <ol className="flow" aria-label="How Korpus works">
        {FLOW.map((step, i) => (
          <li key={step.title} className="flow__step">
            <span className="flow__num">{i + 1}</span>
            <span className="flow__icon">
              <Icon name={step.icon} />
            </span>
            <h3>{step.title}</h3>
            <p>{step.text}</p>
          </li>
        ))}
      </ol>

      <div className="section-head">
        <h3>Your cases</h3>
        <div className="segmented" role="tablist" aria-label="Case status">
          {(["active", "archived"] as const).map((value) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={status === value}
              aria-pressed={status === value}
              onClick={() => setStatus(value)}
            >
              {value === "active" ? "Active" : "Archived"}
            </button>
          ))}
        </div>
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
        <ul className="case-grid">
          {data.items.map((c) => (
            <li key={c.id} className="case-card">
              <Link to={`/cases/${c.id}`} className="case-card__title">
                {c.title}
              </Link>
              {c.objective && <p className="case-card__objective">{c.objective}</p>}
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
