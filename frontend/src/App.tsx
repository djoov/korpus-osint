import { useCallback, useEffect, useState } from "react";

import { type BackendStatus, checkBackend } from "./api/health";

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
        <h1>Korpus</h1>
        <p>Investigative intelligence workspace</p>
      </header>
      <main className="shell__main">
        <p>
          No cases yet. Case management arrives in Phase 1 (see{" "}
          <code>docs/IMPLEMENTATION_PLAN.md</code>).
        </p>
      </main>
      <footer className="shell__footer">
        <StatusLine status={status} />
        <button type="button" onClick={() => refresh()}>
          Recheck
        </button>
      </footer>
    </div>
  );
}
