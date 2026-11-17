import { type ReactNode, useEffect, useState } from "react";
import { Link } from "react-router";

import {
  type CitationCheck,
  type Excerpt,
  type Inquiry,
  excerptSource,
  isPending,
  passageLink,
} from "../api/inquiries";
import { formatDateTime, plural } from "../format";
import { ProblemNote } from "./ProblemNote";

const CITATION = /\[(S\d+(?:,\s*S\d+)*)\]/g;

const PENDING_TEXT: Record<string, string> = {
  queued: "Waiting for a free worker…",
  retrieving: "Searching the case's sources…",
  generating: "Writing the answer…",
};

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
        title={`This statement does not seem to match the passage it cites (similarity ${check.score.toFixed(2)}).`}
      >
        {withCitations(text.slice(check.start, check.end), `u${i}`)}
      </span>,
    );
    position = Math.max(position, check.end);
  });
  parts.push(...withCitations(text.slice(position), "end"));
  return <div className="answer__text">{parts}</div>;
}

function Passage({ caseId, excerpt }: { caseId: string; excerpt: Excerpt }) {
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

function ExcerptList({ caseId, excerpts }: { caseId: string; excerpts: Excerpt[] }) {
  if (excerpts.length === 0) return null;
  return (
    <details className="excerpts">
      <summary>All retrieved passages ({excerpts.length})</summary>
      <ol>
        {excerpts.map((e) => (
          <li key={e.label}>
            <div className="excerpts__head">
              <strong>{e.label}</strong>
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
    </details>
  );
}

export function AnswerView({ inquiry }: { inquiry: Inquiry }) {
  const [selected, setSelected] = useState<string | null>(null);
  const pending = isPending(inquiry.status);
  const elapsed = useElapsed(inquiry.created_at, pending);
  const checks = inquiry.citation_checks ?? [];
  const given = inquiry.excerpts.filter((e) => e.in_prompt).length;
  const chosen = inquiry.excerpts.find((e) => e.label === selected) ?? null;

  useEffect(() => setSelected(null), [inquiry.id]);

  return (
    <article className="answer" aria-label="Answer">
      <h4 className="answer__question">{inquiry.question}</h4>

      {pending && (
        <p className="live-note" role="status">
          {PENDING_TEXT[inquiry.status]} {elapsed} s
          {inquiry.status === "generating" && " (usually 20–90 s on this machine)"}
        </p>
      )}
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
                onSelect={setSelected}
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
            onSelect={setSelected}
          />
          <p className="answer__provenance">
            Generated by {inquiry.llm_model} from {plural(given, "passage")}. Select a citation
            to read its passage, and check each one.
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

      {chosen && <Passage caseId={inquiry.case_id} excerpt={chosen} />}
      {!pending && <ExcerptList caseId={inquiry.case_id} excerpts={inquiry.excerpts} />}
    </article>
  );
}
