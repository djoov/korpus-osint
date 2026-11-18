import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";

import {
  ANSWER_POLL_MS,
  type Excerpt,
  type Inquiry,
  type InquiryList,
  type InquirySummary,
  QUESTION_MAX,
  askQuestion,
  getInquiry,
  isPending,
  listInquiries,
} from "../api/inquiries";
import { type GenerationStatus, getGenerationStatus } from "../api/system";
import { formatDateTime, formatRelative } from "../format";
import { describeProblem } from "../problems";
import { AnswerView, ExcerptList, Passage } from "./AnswerView";
import { ErrorMessage, describeError } from "./ErrorMessage";
import { Badge } from "./StatusBadge";

const STATUS: Record<InquirySummary["status"], [string, "busy" | "ok" | "warn" | "bad"]> = {
  queued: ["Waiting", "busy"],
  retrieving: ["Searching", "busy"],
  generating: ["Writing", "busy"],
  answered: ["Answered", "ok"],
  insufficient_evidence: ["Not enough evidence", "warn"],
  failed: ["Failed", "bad"],
};

type InspectorTab = "questions" | "passage" | "evidence";

interface Props {
  caseId: string;
  archived: boolean;
  /** Reports the number of questions, for the tab label. */
  onCount?: (total: number) => void;
}

export function AskPanel({ caseId, archived, onCount }: Props) {
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [askError, setAskError] = useState<string | null>(null);
  const [history, setHistory] = useState<InquiryList | null>(null);
  const [historyError, setHistoryError] = useState<unknown>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selected, setSelected] = useState<Inquiry | null>(null);
  const [historyVersion, setHistoryVersion] = useState(0);
  const [generation, setGeneration] = useState<GenerationStatus | null>(null);
  // The inspector beside the answer: the history, a cited passage, or all passages found.
  const [inspector, setInspector] = useState<InspectorTab>("questions");
  const [cited, setCited] = useState<string | null>(null);
  const reloadHistory = useCallback(() => setHistoryVersion((v) => v + 1), []);

  useEffect(() => {
    if (archived) return;
    const controller = new AbortController();
    getGenerationStatus(controller.signal).then(setGeneration, () => setGeneration(null));
    return () => controller.abort();
  }, [archived]);

  useEffect(() => {
    const controller = new AbortController();
    listInquiries(caseId, controller.signal).then(
      (list) => {
        if (!Array.isArray(list.items)) return; // unexpected answer: keep what is shown
        setHistory(list);
        setHistoryError(null);
        setSelectedId((current) => current ?? list.items[0]?.id ?? null);
      },
      (e: unknown) => {
        if (!controller.signal.aborted) setHistoryError(e);
      },
    );
    return () => controller.abort();
  }, [caseId, historyVersion]);

  useEffect(() => {
    if (history) onCount?.(history.total);
  }, [history, onCount]);

  // Load the selected question; poll while it is being answered.
  const [tick, setTick] = useState(0);
  const pendingIds = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    getInquiry(selectedId, controller.signal).then(
      (inquiry) => {
        setSelected(inquiry);
        // The history shows statuses: refresh it when a question we watched finishes.
        if (isPending(inquiry.status)) pendingIds.current.add(inquiry.id);
        else if (pendingIds.current.delete(inquiry.id)) reloadHistory();
      },
      () => undefined,
    );
    return () => controller.abort();
  }, [selectedId, tick, reloadHistory]);
  const waiting = selected !== null && selected.id === selectedId && isPending(selected.status);

  // Another question: its citations are not the previous one's.
  useEffect(() => {
    setCited(null);
    setInspector((tab) => (tab === "passage" ? "questions" : tab));
  }, [selectedId]);

  function showPassage(label: string) {
    setCited(label);
    setInspector("passage");
  }
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setTick((t) => t + 1), ANSWER_POLL_MS);
    return () => clearTimeout(timer);
  }, [waiting, selected]);

  async function handleAsk(event?: FormEvent) {
    event?.preventDefault();
    const text = question.trim();
    if (!text || asking) return;
    setAsking(true);
    setAskError(null);
    try {
      const created = await askQuestion(caseId, text);
      setQuestion("");
      setSelected(created);
      pendingIds.current.add(created.id);
      setSelectedId(created.id);
      reloadHistory();
    } catch (e) {
      setAskError(describeError(e));
    } finally {
      setAsking(false);
    }
  }

  const notReady = generation && generation.ready === false ? generation.problems[0] : undefined;
  // "Groq → Google Gemini → gemma3:4b (this computer)": who answers, in order (ADR-0007).
  const order = generation?.providers
    ?.map((p) => (p.local ? `${p.model} (this computer)` : `${p.label}${p.resting_s ? " (resting)" : ""}`))
    .join(" → ");

  return (
    <div className="ask">
      {!archived && (
        <form className="ask__form" onSubmit={handleAsk}>
          <label htmlFor="question-input">Ask about this case</label>
          <textarea
            id="question-input"
            rows={2}
            maxLength={QUESTION_MAX}
            placeholder="Ask in your own words, for example: Who is named as the victim, and what did they lose?"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void handleAsk();
            }}
          />
          <div className="ask__row">
            <p className="hint">
              Answers come only from this case's indexed sources and cite them. Ctrl+Enter asks.
              {order && (
                <>
                  <br />
                  Answered by: {order}.
                  {generation?.providers.some((p) => !p.local) &&
                    " With a cloud model, the question and the closest passages are sent to it."}
                </>
              )}
            </p>
            <button type="submit" disabled={asking || !question.trim()}>
              {asking ? "Asking…" : "Ask"}
            </button>
          </div>
          {askError && (
            <p className="error" role="alert">
              {askError}
            </p>
          )}
          {notReady && (
            <p className="notice">
              Questions cannot be answered right now: {describeProblem(notReady.code).title}.{" "}
              {notReady.message}
            </p>
          )}
        </form>
      )}

      <ErrorMessage error={historyError} />
      {history && history.items.length === 0 && (
        <div className="empty">
          <p>
            {archived
              ? "No questions were asked in this case."
              : "No questions yet. Ask one above; the answer cites the passages it is based on."}
          </p>
        </div>
      )}

      {history && history.items.length > 0 && (
        <div className="ask__layout">
          <div className="ask__answer">
            {selected && <AnswerView inquiry={selected} selected={cited} onSelect={showPassage} />}
          </div>
          <aside className="inspector" aria-label="Inspector">
            <div className="segmented inspector__tabs" role="tablist" aria-label="Inspector">
              {(
                [
                  ["questions", "Questions", history.total],
                  ["passage", "Passage", null],
                  ["evidence", "Evidence", selected && !isPending(selected.status) ? selected.excerpts.length : null],
                ] as const
              ).map(([id, label, count]) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={inspector === id}
                  aria-pressed={inspector === id}
                  aria-label={count !== null ? `${label} ${count}` : label}
                  onClick={() => setInspector(id)}
                >
                  {label}
                  {count !== null && <span className="tab__count">{count}</span>}
                </button>
              ))}
            </div>
            <div className="inspector__body">
              {inspector === "passage" &&
                (selected && cited && selected.excerpts.some((e) => e.label === cited) ? (
                  <Passage
                    caseId={caseId}
                    excerpt={selected.excerpts.find((e) => e.label === cited) as Excerpt}
                  />
                ) : (
                  <p className="inspector__empty">
                    Select a citation such as <span className="cite">S1</span> in the answer to read
                    its passage here, with its source, page, and a link to the full text.
                  </p>
                ))}
              {inspector === "evidence" &&
                (selected && !isPending(selected.status) ? (
                  <ExcerptList caseId={caseId} excerpts={selected.excerpts} onShow={showPassage} />
                ) : (
                  <p className="inspector__empty">The passages appear here once the answer is ready.</p>
                ))}
              {inspector === "questions" && (
                <nav className="ask__history" aria-label="Earlier questions">
                  <ul>
                    {history.items.map((item) => {
                      const [label, tone] = STATUS[item.status];
                      return (
                        <li key={item.id}>
                          <button
                            type="button"
                            className="history-item"
                            aria-pressed={item.id === selectedId}
                            onClick={() => setSelectedId(item.id)}
                          >
                            <span className="history-item__question">{item.question}</span>
                            <span className="history-item__meta">
                              <Badge label={label} tone={tone} />
                              <span title={formatDateTime(item.created_at)}>
                                {formatRelative(item.created_at)}
                              </span>
                            </span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </nav>
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
