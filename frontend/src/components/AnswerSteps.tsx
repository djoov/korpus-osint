import {
  type Inquiry,
  type ModelInUse,
  type ProgressStep,
  type ProgressStepKey,
  failureText,
  isCloud,
  providerName,
} from "../api/inquiries";
import { plural } from "../format";

/** Steps of an answer, shown while it is prepared (from `inquiry.progress`) and, once it
 * is finished, rebuilt from what the inquiry stores. These are the pipeline's real steps.
 * Gemma 3 4B does not reason separately; a cloud reasoning model's thinking is shown as
 * such only when the provider returns it (ADR-0007). */

interface Row {
  key: ProgressStepKey | "queue" | "failed";
  state: "running" | "done" | "failed";
  label: string;
  detail?: string;
  seconds?: number;
  cloud?: boolean;
}

function seconds(ms: number): number {
  return Math.round(ms / 100) / 10;
}

function count(step: ProgressStep, name: string): number | undefined {
  return step.counts[name];
}

/** "openai/gpt-oss-120b (Groq)" or "gemma3:4b". */
function who(model: ModelInUse | null | undefined, fallback: string): string {
  if (!model) return fallback;
  return model.local ? model.model : `${model.model} (${model.label})`;
}

function stepRow(step: ProgressStep, name: string, model: ModelInUse | null | undefined): Row {
  const n = (key: string) => count(step, key) ?? 0;
  const base = {
    key: step.key,
    state: step.running ? ("running" as const) : ("done" as const),
    seconds: seconds(step.elapsed_ms),
  };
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
    case "read": {
      const cloud = model ? !model.local : false;
      return {
        ...base,
        cloud,
        label: step.running
          ? `${name} is reading ${plural(n("passages"), "passage")}`
          : `${name} read ${plural(n("passages"), "passage")}`,
        detail: !step.running
          ? undefined
          : cloud
            ? `The question and these passages were sent to ${model?.label}.`
            : "Loading the model and reading the passages; the first word can take a while.",
      };
    }
    case "think":
      return { ...base, label: step.running ? "Thinking" : "Thought it through" };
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

/** Rows while the answer is prepared. A provider that failed shows as a failed `read`,
 * followed by the next provider's steps. Without progress (an older backend, or a poll
 * before the job started) the status alone gives one row. */
function liveRows(inquiry: Inquiry): Row[] {
  const progress = inquiry.progress;
  const steps = progress?.steps ?? [];
  if (steps.length === 0) {
    switch (inquiry.status) {
      case "queued":
        return [{ key: "queue", state: "running", label: "Waiting for a free worker" }];
      case "retrieving":
        return [{ key: "search", state: "running", label: "Searching the case's sources" }];
      default:
        return [{ key: "write", state: "running", label: "Writing the answer" }];
    }
  }
  const failed = progress?.failed ?? [];
  const reads = steps.filter((s) => s.key === "read").length;
  const current = who(progress?.model, inquiry.llm_model ?? "The model");
  // Each attempt starts with `read`. Every attempt but the current one failed; the
  // steps of a failed attempt (it may have started writing) fold into one failed row.
  let attempt = -1;
  let inFailed = false;
  return steps.flatMap((step): Row[] => {
    if (step.key === "read") {
      attempt += 1;
      const failure = attempt < reads - 1 || failed.length >= reads ? failed[attempt] : undefined;
      inFailed = failure !== undefined;
      if (failure) {
        return [
          {
            key: "failed",
            state: "failed",
            seconds: seconds(step.elapsed_ms),
            label: `${failure.label} could not answer`,
            detail: `${failureText(failure.code)}; handing over to the next model.`,
          },
        ];
      }
    } else if (inFailed && step.key !== "check") {
      return [];
    }
    return [stepRow(step, current, progress?.model)];
  });
}

function StepList({ rows, label = "Steps" }: { rows: Row[]; label?: string }) {
  return (
    <ol className="steps" aria-label={label}>
      {rows.map((row, i) => (
        <li key={`${row.key}-${i}`} className={`step step--${row.state}`}>
          <span className="step__icon" aria-hidden="true">
            {row.state === "done" ? "✓" : row.state === "failed" ? "✕" : ""}
          </span>
          <span className="step__body">
            <span className="step__label">
              {row.label}
              {row.cloud && <span className="pill pill--cloud">cloud</span>}
            </span>
            {row.detail && <span className="step__detail">{row.detail}</span>}
          </span>
          {row.seconds !== undefined && <span className="step__time">{row.seconds.toFixed(1)} s</span>}
        </li>
      ))}
    </ol>
  );
}

function Thinking({ text, live }: { text: string; live: boolean }) {
  return (
    <details className="thinking" open={live}>
      <summary>{live ? "The model's thinking (live)" : "The model's thinking"}</summary>
      <p className="thinking__note">Model output, not evidence. Only the cited passages back the answer.</p>
      <div className="thinking__text">{text}</div>
    </details>
  );
}

export function LiveSteps({ inquiry, elapsed }: { inquiry: Inquiry; elapsed: number }) {
  const rows = liveRows(inquiry);
  const current = rows.find((r) => r.state === "running") ?? rows[rows.length - 1];
  const progress = inquiry.progress;
  const draft = progress?.draft;
  const writing = progress?.steps.some((s) => s.key === "write" && s.running) ?? false;
  const thinking = progress?.steps.some((s) => s.key === "think" && s.running) ?? false;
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
      {progress?.reasoning && <Thinking text={progress.reasoning} live={thinking} />}
      {draft && (
        <div className="draft">
          <p className="draft__label">
            Draft, not checked yet. Citations and statements are checked when it is finished.
          </p>
          <div className="draft__text">
            {draft}
            {writing && <span className="draft__caret" aria-hidden="true" />}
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
  const provider = inquiry.llm_provider ?? "ollama";
  const cloud = isCloud(inquiry.llm_provider);
  const model = inquiry.llm_model
    ? cloud
      ? `${inquiry.llm_model} (${providerName(provider)})`
      : inquiry.llm_model
    : "The model";
  const floor = inquiry.retrieval_params?.min_score;
  const rows: Row[] = [];

  if (inquiry.insufficient_reason === "no_indexed_sources") {
    rows.push({ key: "search", state: "done", label: "No indexed source to search" });
  } else if (excerpts.length > 0) {
    rows.push({
      key: "search",
      state: "done",
      label: "Searched the case's sources",
      detail: `${plural(excerpts.length, "passage")} from ${plural(sources, "source")} · best match ${best.toFixed(2)}`,
    });
  }
  if (inquiry.insufficient_reason === "below_score_floor") {
    rows.push({
      key: "read",
      state: "done",
      label: "Stopped before asking the model",
      detail:
        floor === undefined
          ? "No passage is close enough to the question."
          : `The best match is below the minimum of ${floor.toFixed(2)}.`,
    });
  }
  for (const attempt of inquiry.llm_attempts ?? []) {
    rows.push({
      key: "failed",
      state: "failed",
      label: `${providerName(attempt.provider)} could not answer`,
      detail: `${failureText(attempt.error)}; handed over to the next model.`,
    });
  }
  const asked = inquiry.output_tokens !== null || inquiry.prompt_tokens !== null;
  if (asked) {
    rows.push({
      key: "read",
      state: "done",
      cloud,
      label: `${model} read ${plural(given, "passage")}`,
      detail:
        [
          inquiry.prompt_tokens !== null && `${plural(inquiry.prompt_tokens, "token")} of prompt`,
          cloud && `the question and these passages were sent to ${providerName(provider)}`,
        ]
          .filter(Boolean)
          .join(" · ") || undefined,
    });
  }
  if (inquiry.reasoning) {
    rows.push({ key: "think", state: "done", label: "Thought it through" });
  }
  if (inquiry.output_tokens !== null) {
    rows.push({
      key: "write",
      state: "done",
      label: "Wrote the answer",
      detail: plural(inquiry.output_tokens, "token"),
    });
  }
  if (asked) {
    const cited = excerpts.filter((e) => e.cited).length;
    const supported = checks.filter((c) => c.supported).length;
    const parts = [
      cited === 0 ? "no valid citation" : `${plural(cited, "passage")} cited`,
      checks.length > 0 && `${supported} of ${plural(checks.length, "statement")} match their passage`,
      inquiry.dropped_citations > 0 &&
        `${plural(inquiry.dropped_citations, "reference")} to passages not given removed`,
    ].filter(Boolean);
    rows.push({
      key: "check",
      state: "done",
      label: "Checked citations and statements",
      detail: parts.join(" · "),
    });
  }
  if (rows.length === 0) return null;

  const total = inquiry.duration_ms === null ? null : seconds(inquiry.duration_ms);
  return (
    <details className="trace">
      <summary>How this answer was made{total !== null && ` · ${total.toFixed(1)} s`}</summary>
      <StepList rows={rows} />
      {inquiry.reasoning && <Thinking text={inquiry.reasoning} live={false} />}
    </details>
  );
}
