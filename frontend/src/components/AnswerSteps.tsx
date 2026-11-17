import type { Inquiry, ProgressStep, ProgressStepKey } from "../api/inquiries";
import { plural } from "../format";

/** Steps of an answer, shown while it is prepared (from `inquiry.progress`) and, once it
 * is finished, rebuilt from what the inquiry stores. Gemma 3 4B does not reason in a
 * separate pass, so these are the pipeline's real steps, not the model's thoughts. */

interface Row {
  key: ProgressStepKey | "queue";
  running: boolean;
  label: string;
  detail?: string;
  seconds?: number;
}

function seconds(ms: number): number {
  return Math.round(ms / 100) / 10;
}

function count(step: ProgressStep, name: string): number | undefined {
  return step.counts[name];
}

function stepRow(step: ProgressStep, model: string): Row {
  const n = (name: string) => count(step, name) ?? 0;
  const base = { key: step.key, running: step.running, seconds: seconds(step.elapsed_ms) };
  switch (step.key) {
    case "search": {
      const best = count(step, "best");
      return {
        ...base,
        label: step.running ? "Searching the case's sources" : "Searched the case's sources",
        detail:
          count(step, "passages") === undefined
            ? undefined
            : n("passages") === 0
              ? "No indexed passage found"
              : `${plural(n("passages"), "passage")} from ${plural(n("sources"), "source")}` +
                (best === undefined ? "" : ` · best match ${best.toFixed(2)}`),
      };
    }
    case "read":
      return {
        ...base,
        label: step.running
          ? `${model} is reading ${plural(n("passages"), "passage")}`
          : `${model} read ${plural(n("passages"), "passage")}`,
        detail: step.running
          ? "Loading the model and reading the passages; the first word can take a while."
          : undefined,
      };
    case "write":
      return {
        ...base,
        label: step.running ? "Writing the answer" : "Wrote the answer",
        detail: plural(n("tokens"), "token"),
      };
    case "check":
      return {
        ...base,
        label: step.running
          ? "Checking citations and statements against the passages"
          : "Checked citations and statements",
        detail:
          count(step, "statements") === undefined
            ? undefined
            : `${n("supported")} of ${plural(n("statements"), "statement")} match their passage`,
      };
  }
}

/** Rows while the answer is prepared. Without progress (an older backend, or a poll
 * before the job started) the status alone gives one row. */
function liveRows(inquiry: Inquiry): Row[] {
  const model = inquiry.llm_model ?? "The model";
  const steps = inquiry.progress?.steps ?? [];
  if (steps.length > 0) return steps.map((s) => stepRow(s, model));
  switch (inquiry.status) {
    case "queued":
      return [{ key: "queue", running: true, label: "Waiting for a free worker" }];
    case "retrieving":
      return [{ key: "search", running: true, label: "Searching the case's sources" }];
    default:
      return [{ key: "write", running: true, label: "Writing the answer" }];
  }
}

function StepList({ rows }: { rows: Row[] }) {
  return (
    <ol className="steps" aria-label="Steps">
      {rows.map((row) => (
        <li key={row.key} className={row.running ? "step step--running" : "step"}>
          <span className="step__icon" aria-hidden="true">
            {row.running ? "" : "✓"}
          </span>
          <span className="step__body">
            <span className="step__label">{row.label}</span>
            {row.detail && <span className="step__detail">{row.detail}</span>}
          </span>
          {row.seconds !== undefined && <span className="step__time">{row.seconds.toFixed(1)} s</span>}
        </li>
      ))}
    </ol>
  );
}

export function LiveSteps({ inquiry, elapsed }: { inquiry: Inquiry; elapsed: number }) {
  const rows = liveRows(inquiry);
  const current = rows.find((r) => r.running) ?? rows[rows.length - 1];
  const draft = inquiry.progress?.draft;
  return (
    <div className="working">
      <p className="working__head">
        <span className="working__pulse" aria-hidden="true" />
        Working · {elapsed} s
      </p>
      {/* Screen readers hear the step changes, not every token. */}
      <p className="visually-hidden" role="status">
        {current?.label}
      </p>
      <StepList rows={rows} />
      {draft && (
        <div className="draft">
          <p className="draft__label">
            Draft, not checked yet. Citations and statements are checked when it is finished.
          </p>
          <div className="draft__text">
            {draft}
            {inquiry.progress?.steps.some((s) => s.key === "write" && s.running) && (
              <span className="draft__caret" aria-hidden="true" />
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/** "How this answer was made", from the stored inquiry. */
export function AnswerTrace({ inquiry }: { inquiry: Inquiry }) {
  const excerpts = inquiry.excerpts;
  const sources = new Set(excerpts.map((e) => e.source_id)).size;
  const best = excerpts.reduce((top, e) => Math.max(top, e.score), 0);
  const given = excerpts.filter((e) => e.in_prompt).length;
  const checks = inquiry.citation_checks ?? [];
  const model = inquiry.llm_model ?? "The model";
  const floor = inquiry.retrieval_params?.min_score;
  const rows: Row[] = [];

  if (inquiry.insufficient_reason === "no_indexed_sources") {
    rows.push({ key: "search", running: false, label: "No indexed source to search" });
  } else if (excerpts.length > 0) {
    rows.push({
      key: "search",
      running: false,
      label: "Searched the case's sources",
      detail: `${plural(excerpts.length, "passage")} from ${plural(sources, "source")} · best match ${best.toFixed(2)}`,
    });
  }
  if (inquiry.insufficient_reason === "below_score_floor") {
    rows.push({
      key: "read",
      running: false,
      label: "Stopped before asking the model",
      detail:
        floor === undefined
          ? "No passage is close enough to the question."
          : `The best match is below the minimum of ${floor.toFixed(2)}.`,
    });
  }
  if (inquiry.prompt_tokens !== null) {
    rows.push({
      key: "read",
      running: false,
      label: `${model} read ${plural(given, "passage")}`,
      detail: `${plural(inquiry.prompt_tokens, "token")} of prompt`,
    });
  }
  if (inquiry.output_tokens !== null) {
    rows.push({
      key: "write",
      running: false,
      label: "Wrote the answer",
      detail: plural(inquiry.output_tokens, "token"),
    });
  }
  if (inquiry.prompt_tokens !== null) {
    const cited = excerpts.filter((e) => e.cited).length;
    const supported = checks.filter((c) => c.supported).length;
    const parts = [
      cited === 0 ? "no valid citation" : `${plural(cited, "passage")} cited`,
      checks.length > 0 &&
        `${supported} of ${plural(checks.length, "statement")} match their passage`,
      inquiry.dropped_citations > 0 &&
        `${plural(inquiry.dropped_citations, "reference")} to passages not given removed`,
    ].filter(Boolean);
    rows.push({
      key: "check",
      running: false,
      label: "Checked citations and statements",
      detail: parts.join(" · "),
    });
  }
  if (rows.length === 0) return null;

  const total = inquiry.duration_ms === null ? null : seconds(inquiry.duration_ms);
  return (
    <details className="trace">
      <summary>
        How this answer was made{total !== null && ` · ${total.toFixed(1)} s`}
      </summary>
      <StepList rows={rows} />
    </details>
  );
}
