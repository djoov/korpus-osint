import { useCallback, useEffect, useState } from "react";
import { Link, Route, Routes } from "react-router";

import { type BackendStatus, checkBackend } from "./api/health";
import { CaseDetailPage } from "./pages/CaseDetailPage";
import { CasesPage } from "./pages/CasesPage";
import { SourceDetailPage } from "./pages/SourceDetailPage";

function StatusLine({ status }: { status: BackendStatus }) {
  switch (status.state) {
    case "checking":
      return <span className="status status--checking">Checking backend…</span>;
    case "online":
      return (
        <span className="status status--online">
          Backend online ({status.health.service} {status.health.version})
        </span>
      );
    case "offline":
      return <span className="status status--offline">Backend unreachable: {status.reason}</span>;
  }
}

function NotFound() {
  return (
    <section>
      <p>Page not found.</p>
      <Link to="/">Back to cases</Link>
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
      <header className="shell__header">
        <h1>
          <Link to="/">Korpus</Link>
        </h1>
        <p>Investigative intelligence workspace</p>
      </header>
      <main className="shell__main">
        <Routes>
          <Route path="/" element={<CasesPage />} />
          <Route path="/cases/:caseId" element={<CaseDetailPage />} />
          <Route path="/cases/:caseId/sources/:sourceId" element={<SourceDetailPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
      <footer className="shell__footer">
        <StatusLine status={status} />
        <button type="button" className="secondary" onClick={() => refresh()}>
          Recheck
        </button>
      </footer>
    </div>
  );
}
