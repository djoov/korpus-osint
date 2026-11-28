import { useEffect, useState } from "react";
import type { DiscoverySearch, SearchAttempt } from "../api/discovery";
import { describeProblem } from "../problems";

type State = "done" | "running" | "waiting" | "failed" | "skipped";

interface Step {
  key: string;
  state: State;
  label: string;
  detail?: string;
  seconds?: number | null;
}

const ICON: Record<State, string> = { done: "✓", running: "", waiting: "", failed: "!", skipped: "–" };

const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function timeOf(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : clock.format(date);
}

/** "45 s", "4 min 12 s", "1 h 5 min". */
export function formatSpan(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

function secondsBetween(from: string, to: string | number): number {
  const end = typeof to === "number" ? to : new Date(to).getTime();
  return (end - new Date(from).getTime()) / 1000;
}

/** Ticks once a second while `active`, so elapsed times and countdowns move. */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}

function providerName(search: DiscoverySearch): string {
  return search.provider === "gdelt" ? "GDELT" : search.provider;
}

function attemptStep(search: DiscoverySearch, entry: SearchAttempt, index: number, now: number): Step {
  const name = providerName(search);
  const of = search.max_attempts ? ` of ${search.max_attempts}` : "";
  const key = `attempt-${index}`;
  switch (entry.outcome) {
    case "running":
      return {
        key,
        state: "running",
        label: `Try ${entry.attempt}${of}: asking ${name}`,
        detail:
          search.provider === "gdelt"
            ? "GDELT usually answers in 10 to 30 seconds; opening the connection alone takes about 10."
            : undefined,
        seconds: secondsBetween(entry.started_at, now),
      };
    case "answered":
      return {
        key,
        state: "done",
        label: `Try ${entry.attempt}: ${name} answered`,
        detail: `${entry.result_count ?? 0} result${entry.result_count === 1 ? "" : "s"}`,
        seconds: entry.finished_at ? secondsBetween(entry.started_at, entry.finished_at) : null,
      };
    case "held":
      return {
        key,
        state: "skipped",
        label: `Held back by Korpus`,
        detail: entry.until
          ? `${name} is paused after a refusal until ${timeOf(entry.until)}. This did not use a try.`
          : `${name} is paused after a refusal. This did not use a try.`,
      };
    case "failed": {
      const problem = entry.code ? describeProblem(entry.code).title : "The try failed";
      const refused = entry.code === "provider_rate_limited";
      return {
        key,
        state: "failed",
        label: `Try ${entry.attempt}: ${refused ? `${name} refused the request` : problem}`,
        detail: refused ? `${name} limits how often it answers.` : undefined,
        seconds: entry.finished_at ? secondsBetween(entry.started_at, entry.finished_at) : null,
      };
    }
  }
}

/** What a background search (GDELT) has done and what it is doing now: queued, every try
 * with its outcome, and the next try with a countdown. */
export function SearchProgress({ search }: { search: DiscoverySearch }) {
  const pending = search.status === "queued" || search.status === "running";
  const now = useNow(pending);
  const log = search.attempt_log ?? [];

  const steps: Step[] = [
    { key: "queued", state: "done", label: "Search queued", detail: `at ${timeOf(search.created_at)}` },
    ...log.map((entry, i) => attemptStep(search, entry, i, now)),
  ];

  const last: SearchAttempt | undefined = log[log.length - 1];
  if (pending && last?.outcome !== "running") {
    const tries = search.attempts ?? 0;
    const of = search.max_attempts ? ` of ${search.max_attempts}` : "";
    const due = search.next_attempt_at ?? (last?.outcome === "held" ? last.until : null) ?? null;
    if (due) {
      const left = secondsBetween(new Date(now).toISOString(), due);
      steps.push({
        key: "next",
        state: "waiting",
        label: `Next try${last?.outcome === "held" ? "" : ` (${tries + 1}${of})`} at ${timeOf(due)}`,
        detail:
          left > 0
            ? `In ${formatSpan(left)}. You can leave this page; the search continues.`
            : "Due now; it starts as soon as the worker is free.",
      });
    } else {
      steps.push({
        key: "next",
        state: "waiting",
        label: "Waiting for its turn",
        detail: "Searches are sent one at a time.",
      });
    }
  }

  // The job counts tries (held-back ones excluded); the log may start later for older searches.
  const tries = search.attempts ?? log.filter((e) => e.outcome !== "held").length;
  const total = log.length > 0 ? secondsBetween(search.created_at, search.finished_at ?? now) : 0;
  const current = steps.find((s) => s.state === "running") ?? steps[steps.length - 1];
  return (
    <details className="pipeline search-progress" open={pending}>
      <summary>
        {pending ? "Progress" : "How this search went"}
        {tries > 0 && ` · ${tries} ${tries === 1 ? "try" : "tries"}`}
        {total > 0 && ` · ${formatSpan(total)}`}
      </summary>
      <p className="visually-hidden" role="status">
        {pending ? current?.label : ""}
      </p>
      <ol className="steps" aria-label="Search progress">
        {steps.map((step) => (
          <li key={step.key} className={`step step--${step.state}`}>
            <span className="step__icon" aria-hidden="true">
              {ICON[step.state]}
            </span>
            <span className="step__body">
              <span className="step__label">{step.label}</span>
              {step.detail && <span className="step__detail">{step.detail}</span>}
            </span>
            {step.seconds !== null && step.seconds !== undefined && (
              <span className="step__time">{formatSpan(step.seconds)}</span>
            )}
          </li>
        ))}
      </ol>
    </details>
  );
}
