import { type ReactNode, useCallback, useEffect, useState } from "react";

import { listCases } from "../api/cases";
import { type Provider, listProviders } from "../api/discovery";
import { type BackendStatus, checkBackend } from "../api/health";
import { type EmbeddingStatus, type GenerationStatus, getEmbeddingStatus, getGenerationStatus } from "../api/system";
import { Badge } from "../components/StatusBadge";
import { formatDateTime, formatRelative } from "../format";
import { describeProblem } from "../problems";

/** Everything Korpus depends on, in the order a question uses it: the API, the database,
 * the embedding model that indexes and searches, and the models that answer. */

type Check<T> = { state: "checking" } | { state: "done"; value: T } | { state: "error" };

function Card({
  title,
  what,
  ok,
  wide = false,
  children,
}: {
  title: string;
  what: string;
  ok: boolean | null;
  wide?: boolean;
  children: ReactNode;
}) {
  return (
    <article className={wide ? "sys-card sys-card--wide" : "sys-card"}>
      <header className="sys-card__head">
        <h3>{title}</h3>
        {ok === null ? <Badge label="Checking" tone="busy" /> : ok ? <Badge label="Ready" tone="ok" /> : <Badge label="Needs attention" tone="bad" />}
      </header>
      <p className="sys-card__what">{what}</p>
      <div className="sys-card__body">{children}</div>
    </article>
  );
}

function Problems({ problems }: { problems: { code: string; message: string }[] }) {
  if (problems.length === 0) return null;
  return (
    <ul className="sys-problems">
      {problems.map((p) => {
        const { title, hint } = describeProblem(p.code);
        return (
          <li key={`${p.code}-${p.message}`}>
            <strong>{title}</strong> {p.message}
            {hint && <span className="hint">{hint}</span>}
          </li>
        );
      })}
    </ul>
  );
}

export function SystemPage() {
  const [backend, setBackend] = useState<BackendStatus>({ state: "checking" });
  const [database, setDatabase] = useState<Check<number>>({ state: "checking" });
  const [embedding, setEmbedding] = useState<Check<EmbeddingStatus>>({ state: "checking" });
  const [generation, setGeneration] = useState<Check<GenerationStatus>>({ state: "checking" });
  const [providers, setProviders] = useState<Check<Provider[]>>({ state: "checking" });

  const check = useCallback(() => {
    setBackend({ state: "checking" });
    setDatabase({ state: "checking" });
    setEmbedding({ state: "checking" });
    setGeneration({ state: "checking" });
    setProviders({ state: "checking" });
    void checkBackend().then(setBackend);
    listProviders().then(
      (value) => setProviders({ state: "done", value: value.items }),
      () => setProviders({ state: "error" }),
    );
    listCases("active").then(
      (list) => setDatabase({ state: "done", value: list.total }),
      () => setDatabase({ state: "error" }),
    );
    getEmbeddingStatus().then(
      (value) => setEmbedding({ state: "done", value }),
      () => setEmbedding({ state: "error" }),
    );
    getGenerationStatus().then(
      (value) => setGeneration({ state: "done", value }),
      () => setGeneration({ state: "error" }),
    );
  }, []);
  useEffect(check, [check]);

  const emb = embedding.state === "done" ? embedding.value : null;
  const gen = generation.state === "done" ? generation.value : null;

  return (
    <section className="system-page">
      <header className="page-head">
        <div className="page-head__title">
          <h2>System status</h2>
        </div>
        <button type="button" className="secondary" onClick={check}>
          Check again
        </button>
      </header>
      <p className="lede">What Korpus needs to collect, index, and answer. Everything except the cloud models runs on this computer.</p>

      <div className="sys-grid">
        <Card
          title="Backend API"
          what="Receives every request from this page and runs the background jobs."
          ok={backend.state === "checking" ? null : backend.state === "online"}
        >
          {backend.state === "online" && (
            <p>
              {backend.health.service} {backend.health.version} at 127.0.0.1:8000
            </p>
          )}
          {backend.state === "offline" && (
            <p className="error">
              Not reachable: {backend.reason}. Start it with <code>uv run python -m app</code> in <code>backend</code>.
            </p>
          )}
        </Card>

        <Card
          title="Database"
          what="PostgreSQL with pgvector: cases, sources, captured files' records, chunks and their vectors."
          ok={database.state === "checking" ? null : database.state === "done"}
        >
          {database.state === "done" && <p>Reachable · {database.value} active cases</p>}
          {database.state === "error" && (
            <p className="error">
              Not reachable. Start Docker Desktop, then <code>docker compose up -d --wait</code>.
            </p>
          )}
        </Card>

        <Card
          title="Search index"
          what="Splits each document into chunks and turns them into vectors, locally in Ollama, so questions find the right passages."
          ok={embedding.state === "checking" ? null : !!emb?.ready}
        >
          {emb && (
            <p>
              {emb.installed_name ?? emb.model} · {emb.configured_dimension} dimensions
            </p>
          )}
          {emb && <Problems problems={emb.problems} />}
          {embedding.state === "error" && <p className="error">Status unavailable.</p>}
        </Card>

        <Card
          title="Answering models"
          what="Tried in this order; when one fails or its free quota runs out, the next one answers."
          wide
          ok={generation.state === "checking" ? null : !!gen?.ready}
        >
          {gen && (
            <ol className="sys-chain">
              {gen.providers.map((p) => (
                <li key={p.name} className={p.ready ? "sys-chain__item" : "sys-chain__item sys-chain__item--off"}>
                  <span className="sys-chain__name">
                    {p.local ? `${p.model} (this computer)` : `${p.label} · ${p.model}`}
                    {!p.local && <span className="pill pill--cloud">cloud</span>}
                  </span>
                  <span className="sys-chain__state">
                    {p.ready
                      ? gen.next_provider === p.name
                        ? "Answers the next question"
                        : "Ready"
                      : p.resting_s
                        ? `Resting ${Math.ceil(p.resting_s)} s`
                        : (p.problems[0] ? describeProblem(p.problems[0].code).title : "Not ready")}
                  </span>
                </li>
              ))}
            </ol>
          )}
          {gen && gen.without_key.length > 0 && (
            <p className="hint">Not used, no API key in .env: {gen.without_key.join(", ")}.</p>
          )}
          {gen && !gen.ready && <Problems problems={gen.problems} />}
          {gen?.providers.some((p) => !p.local) && (
            <p className="hint">A cloud model receives the question and the closest passages of the case.</p>
          )}
          {generation.state === "error" && <p className="error">Status unavailable.</p>}
        </Card>

        <Card
          title="Discovery providers"
          what="Outside services the Discover step can ask. Each is asked one request at a time and pauses when it asks Korpus to slow down."
          wide
          ok={providers.state === "checking" ? null : providers.state === "done"}
        >
          {providers.state === "done" && (
            <ul className="sys-chain" aria-label="Discovery providers">
              {providers.value.map((p) => (
                <li key={p.name} className="sys-chain__item">
                  <span className="sys-chain__name">
                    {p.label} · sends to {p.sends_to}
                  </span>
                  <span className="sys-chain__state">
                    {p.cooling_down_s > 0
                      ? `Paused ${Math.ceil(p.cooling_down_s)} s at the provider's request`
                      : p.searches === 0
                        ? "Not used yet"
                        : `${p.searches} ${p.searches === 1 ? "search" : "searches"}`}
                    {p.last_success_at && (
                      <span className="meta" title={formatDateTime(p.last_success_at)}>
                        {" "}
                        · last answered {formatRelative(p.last_success_at)}
                      </span>
                    )}
                    {p.last_failure_at && p.last_error_code && (
                      <span className="meta" title={formatDateTime(p.last_failure_at)}>
                        {" "}
                        · last failure {formatRelative(p.last_failure_at)}: {describeProblem(p.last_error_code).title}
                      </span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="hint">
            The words or names looked up are sent to these services. RSS feeds are followed per case, polled
            only when asked (Feeds step).
          </p>
          {providers.state === "error" && <p className="error">Status unavailable.</p>}
        </Card>
      </div>
    </section>
  );
}
