import { useCallback, useEffect, useState } from "react";
import { Link, Route, Routes } from "react-router";

import { type BackendStatus, checkBackend } from "./api/health";
import { CaseDetailPage } from "./pages/CaseDetailPage";
import { CasesPage } from "./pages/CasesPage";
import { SourceDetailPage } from "./pages/SourceDetailPage";

function BackendIndicator({ status, onRecheck }: { status: BackendStatus; onRecheck: () => void }) {
  const label =
    status.state === "checking"
      ? "Checking backend…"
      : status.state === "online"
        ? "Backend online"
        : `Backend unreachable: ${status.reason}`;
  const title =
    status.state === "online" ? `${status.health.service} ${status.health.version}` : undefined;
  return (
    <div className={`backend backend--${status.state}`} role="status" title={title}>
      <span className="backend__dot" aria-hidden="true" />
      <span>{label}</span>
      {status.state === "offline" && (
        <button type="button" className="quiet" onClick={onRecheck}>
          Recheck
        </button>
      )}
    </div>
  );
}

function NotFound() {
  return (
    <section className="empty">
      <h2>Page not found</h2>
      <p>
        <Link to="/">Go to your cases</Link>
      </p>
    </section>
  );
}

export default function App() {
  const [status, setStatus] = useState<BackendStatus>({ state: "checking" });

  const refresh = useCallback((signal?: AbortSignal) => {
    setStatus({ state: "checking" });
    void checkBackend(signal).then((result) => {
      if (!signal?.aborted) setStatus(result);
    });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  return (
    <div className="shell">
      <header className="topbar">
        <Link to="/" className="brand">
          Korpus
        </Link>
        <span className="brand__tagline">Investigation workspace</span>
        <BackendIndicator status={status} onRecheck={() => refresh()} />
      </header>
      <main className="shell__main">
        <Routes>
          <Route path="/" element={<CasesPage />} />
          <Route path="/cases/:caseId" element={<CaseDetailPage />} />
          <Route path="/cases/:caseId/sources/:sourceId" element={<SourceDetailPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
    </div>
  );
}
