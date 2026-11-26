import { type ReactNode, useEffect, useState } from "react";
import { Link } from "react-router";

import {
  type CitationCheck,
  type Excerpt,
  type Inquiry,
  excerptSource,
  isCloud,
  isPending,
  passageLink,
  providerName,
} from "../api/inquiries";
import { formatDateTime, plural } from "../format";
import { AnswerTrace, LiveSteps } from "./AnswerSteps";
import { ProblemNote } from "./ProblemNote";

const CITATION = /\[(S\d+(?:,\s*S\d+)*)\]/g;

const INSUFFICIENT_TEXT: Record<string, string> = {
  no_indexed_sources:
    "No source in this case is indexed yet, so there is nothing to search. Add sources and wait until they show Indexed.",
  below_score_floor:
    "No passage in this case is close enough to the question. The closest ones are listed below; add sources or rephrase the question.",
  model_declined: "The model found that the passages do not answer the question.",
  no_valid_citation:
    "The model wrote text without citing the passages, so it is not shown as an answer.",
  unsupported_citations:
    "The model's statements do not match the passages they cite, so the text is not shown as an answer.",
};

function useElapsed(since: string, running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return Math.max(0, Math.round((now - new Date(since).getTime()) / 1000));
}

/** The answer text with citation buttons; sentences that failed the support check are marked. */
/** Why a cited statement is marked: names or numbers first (threat model R10), then similarity. */
export function unsupportedReason(check: CitationCheck): string {
  const reasons: string[] = [];
  if (check.names_elsewhere?.length) {
    reasons.push(
      `it names ${check.names_elsewhere.join(", ")}, found in another passage but not in the one it cites`,
    );
  }
  if (check.numbers_missing?.length) {
    reasons.push(`the passage it cites does not contain ${check.numbers_missing.join(", ")}`);
  }
  if (reasons.length) return `This statement may be misattributed: ${reasons.join("; ")}.`;
  return `This statement does not seem to match the passage it cites (similarity ${check.score.toFixed(2)}).`;
}

function AnswerText({
  text,
  checks,
  excerpts,
  selected,
  onSelect,
}: {
  text: string;
  checks: CitationCheck[];
  excerpts: Excerpt[];
  selected: string | null;
  onSelect: (label: string) => void;
}) {
  const byLabel = new Map(excerpts.map((e) => [e.label, e]));
  const unsupported = checks.filter((c) => !c.supported).sort((a, b) => a.start - b.start);

  function withCitations(piece: string, key: string): ReactNode[] {
    const nodes: ReactNode[] = [];
    let last = 0;
    for (const match of piece.matchAll(CITATION)) {
      if (match.index > last) nodes.push(piece.slice(last, match.index));
      for (const label of (match[1] ?? "").split(/,\s*/)) {
        const excerpt = byLabel.get(label);
        nodes.push(
          <button
            key={`${key}-${match.index}-${label}`}
            type="button"
            className="cite"
            aria-pressed={selected === label}
            aria-label={`Show ${label}${excerpt ? `: ${excerptSource(excerpt)}` : ""}`}
            onClick={() => onSelect(label)}
          >
            {label}
          </button>,
        );
      }
      last = match.index + match[0].length;
    }
    nodes.push(piece.slice(last));
    return nodes;
  }

  const parts: ReactNode[] = [];
  let position = 0;
  unsupported.forEach((check, i) => {
    if (check.start > position) parts.push(...withCitations(text.slice(position, check.start), `t${i}`));
    parts.push(
      <span
        key={`u${i}`}
        className="claim--unsupported"
        title={unsupportedReason(check)}
      >
        {withCitations(text.slice(check.start, check.end), `u${i}`)}
      </span>,
    );
    position = Math.max(position, check.end);
  });
  parts.push(...withCitations(text.slice(position), "end"));
  return <div className="answer__text">{parts}</div>;
}

export function Passage({ caseId, excerpt }: { caseId: string; excerpt: Excerpt }) {
  return (
    <figure className="passage" aria-label={`Passage ${excerpt.label}`}>
      <figcaption>
        <strong>{excerpt.label}</strong> {excerptSource(excerpt)}
        {excerpt.source_name && <span className="muted"> ({excerpt.source_name})</span>}
        <span className="passage__meta">
          {excerpt.page !== null && <span>Page {excerpt.page}</span>}
          <span>Captured {formatDateTime(excerpt.captured_at)}</span>
          <span>Similarity {excerpt.score.toFixed(2)}</span>
        </span>
      </figcaption>
      <blockquote>{excerpt.text}</blockquote>
      <Link to={passageLink(caseId, excerpt)}>Open in the source text</Link>
    </figure>
  );
}

/** Every passage the search found, best first, and what became of it. */
export function ExcerptList({
  caseId,
  excerpts,
  onShow,
}: {
  caseId: string;
  excerpts: Excerpt[];
  onShow: (label: string) => void;
}) {
  if (excerpts.length === 0) {
    return <p className="inspector__empty">The search found no passage for this question.</p>;
  }
  return (
    <div className="excerpts">
      <p className="inspector__note">
        All {excerpts.length} passages the search found, best match first.
      </p>
      <ol>
        {excerpts.map((e) => (
          <li key={e.label}>
            <div className="excerpts__head">
              <button
                type="button"
                className="cite"
                aria-label={`Show ${e.label}: ${excerptSource(e)}`}
                onClick={() => onShow(e.label)}
              >
                {e.label}
              </button>
              <span>{e.score.toFixed(2)}</span>
              {e.cited ? (
                <span className="badge badge--ok">Cited</span>
              ) : e.in_prompt ? (
                <span className="badge badge--neutral">Given, not cited</span>
              ) : (
                <span className="badge badge--neutral">Not given to the model</span>
              )}
              <Link to={passageLink(caseId, e)}>{excerptSource(e)}</Link>
            </div>
            <p className="excerpts__text">{e.text.length > 280 ? `${e.text.slice(0, 280)}…` : e.text}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** The question and its answer. A selected citation opens in the inspector beside it
 * (AskPanel), so the answer stays in view while its passage is read. */
export function AnswerView({
  inquiry,
  selected,
  onSelect,
}: {
  inquiry: Inquiry;
  selected: string | null;
  onSelect: (label: string) => void;
}) {
  const pending = isPending(inquiry.status);
  const elapsed = useElapsed(inquiry.created_at, pending);
  const checks = inquiry.citation_checks ?? [];
  const given = inquiry.excerpts.filter((e) => e.in_prompt).length;

  return (
    <article className="answer" aria-label="Answer">
      <h4 className="answer__question">{inquiry.question}</h4>

      {pending && <LiveSteps inquiry={inquiry} elapsed={elapsed} />}
      {pending && inquiry.error_code && (
        <ProblemNote code={inquiry.error_code} detail={inquiry.error_detail} lead="Retrying" tone="warn" />
      )}

      {inquiry.status === "failed" && inquiry.error_code && (
        <ProblemNote code={inquiry.error_code} detail={inquiry.error_detail} lead="Could not answer" />
      )}

      {inquiry.status === "insufficient_evidence" && (
        <div className="notice" role="status">
          <p>
            <strong>Not enough evidence.</strong>{" "}
            {INSUFFICIENT_TEXT[inquiry.insufficient_reason ?? ""] ?? ""}
          </p>
          {inquiry.uncited_output && (
            <details className="uncited">
              <summary>Show the model's text anyway</summary>
              <p className="uncited__note">Not an answer: it is not backed by the cited passages.</p>
              <AnswerText
                text={inquiry.uncited_output}
                checks={checks}
                excerpts={inquiry.excerpts}
                selected={selected}
                onSelect={onSelect}
              />
            </details>
          )}
        </div>
      )}

      {inquiry.status === "answered" && inquiry.answer && (
        <>
          <AnswerText
            text={inquiry.answer}
            checks={checks}
            excerpts={inquiry.excerpts}
            selected={selected}
            onSelect={onSelect}
          />
          <p className="answer__provenance">
            {isCloud(inquiry.llm_provider) ? (
              <>
                Generated by {inquiry.llm_model} on {providerName(inquiry.llm_provider ?? "")}{" "}
                <span className="pill pill--cloud">cloud</span> from {plural(given, "passage")}; the
                question and these passages were sent to {providerName(inquiry.llm_provider ?? "")}.
              </>
            ) : (
              <>
                Generated by {inquiry.llm_model} on this computer from {plural(given, "passage")}.
              </>
            )}{" "}
            Select a citation to read its passage, and check each one.
          </p>
          {inquiry.unsupported_citations > 0 && (
            <p className="answer__warning">
              {plural(inquiry.unsupported_citations, "statement")} marked with a wavy line{" "}
              {inquiry.unsupported_citations === 1 ? "does" : "do"} not seem to match the passage
              it cites.
            </p>
          )}
          {inquiry.dropped_citations > 0 && (
            <p className="answer__warning">
              The model referred to a source it was not given; that reference was removed.
            </p>
          )}
          {inquiry.answer_truncated && (
            <p className="answer__warning">The answer reached the length limit and may be cut off.</p>
          )}
          {inquiry.mixed_digests && (
            <p className="answer__warning">
              This case holds passages indexed with different versions of the embedding model;
              re-index to rank them consistently.
            </p>
          )}
        </>
      )}

      {!pending && inquiry.status !== "failed" && <AnswerTrace inquiry={inquiry} />}
    </article>
  );
}
