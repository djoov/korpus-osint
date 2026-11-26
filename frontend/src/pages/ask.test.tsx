import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Excerpt, Inquiry, InquirySummary } from "../api/inquiries";
import { AskPanel } from "../components/AskPanel";
import { type Call, json, mockFetch } from "../test/fetchMock";
import { SourceDetailPage } from "./SourceDetailPage";

const caseId = "11111111-1111-4111-8111-111111111111";
const sourceId = "22222222-2222-4222-8222-222222222222";
const docId = "33333333-3333-4333-8333-333333333333";

function excerpt(rank: number, fields: Partial<Excerpt> = {}): Excerpt {
  return {
    label: `S${rank}`,
    rank,
    score: 0.8 - rank / 100,
    in_prompt: true,
    cited: rank === 1,
    chunk_id: `c${rank}`,
    document_id: docId,
    source_id: sourceId,
    source_title: `Laporan ${rank}`,
    source_name: "Kabar Contoh",
    source_url: null,
    original_filename: null,
    captured_at: "2026-11-11T10:00:00Z",
    page: rank === 1 ? 2 : null,
    char_start: 10,
    char_end: 52,
    text: `Audit menemukan selisih Rp 3 miliar (${rank}).`,
    ...fields,
  };
}

function inquiry(fields: Partial<Inquiry> = {}): Inquiry {
  return {
    id: "q1",
    case_id: caseId,
    question: "Berapa selisih anggaran banjir?",
    status: "answered",
    insufficient_reason: null,
    created_at: "2026-11-17T10:00:00Z",
    finished_at: "2026-11-17T10:00:30Z",
    answer: "Audit menemukan selisih Rp 3 miliar [S1]. Pompa dibeli dua kali [S2].",
    uncited_output: null,
    answer_truncated: false,
    dropped_citations: 0,
    citation_checks: [
      { start: 0, end: 41, labels: [1], score: 0.9, supported: true },
      { start: 42, end: 70, labels: [2], score: 0.41, supported: false },
    ],
    unsupported_citations: 1,
    mixed_digests: false,
    llm_model: "gemma3:4b",
    llm_model_digest: "g".repeat(64),
    embedding_model: "bge-m3",
    prompt_version: "answer/1",
    retrieval_params: { top_k: 8 },
    prompt_tokens: 1200,
    output_tokens: 40,
    duration_ms: 30000,
    error_code: null,
    error_detail: null,
    excerpts: [excerpt(1), excerpt(2, { cited: true }), excerpt(3, { in_prompt: false, cited: false })],
    ...fields,
  };
}

const summary = (i: Inquiry): InquirySummary => ({
  id: i.id,
  case_id: i.case_id,
  question: i.question,
  status: i.status,
  insufficient_reason: i.insufficient_reason,
  created_at: i.created_at,
  finished_at: i.finished_at,
});
const list = (items: Inquiry[]) => ({
  items: items.map(summary),
  total: items.length,
  limit: 50,
  offset: 0,
});
const local = {
  name: "ollama",
  label: "Ollama",
  model: "gemma3:4b",
  local: true,
  ready: true,
  resting_s: null,
  rest_code: null,
  problems: [],
};
const ready = {
  ready: true,
  next_provider: "ollama",
  next_model: "gemma3:4b",
  providers: [local],
  without_key: [],
  problems: [],
};

function serve(
  inquiries: Inquiry[],
  handlers: { post?: (call: Call) => Response; generation?: unknown } = {},
): Call[] {
  return mockFetch((call) => {
    if (call.method === "POST" && handlers.post) return handlers.post(call);
    if (call.url.includes("/system/generation")) return json(handlers.generation ?? ready);
    if (call.url.includes("/inquiries?")) return json(list(inquiries));
    const id = call.url.split("/inquiries/")[1];
    const found = inquiries.find((i) => i.id === id);
    return found ? json(found) : json({ error: { code: "inquiry_not_found", message: "No." } }, 404);
  });
}

function renderPanel(archived = false) {
  return render(
    <MemoryRouter>
      <AskPanel caseId={caseId} archived={archived} />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.useRealTimers();
});

describe("Ask", () => {
  it("asks a question and shows the answer when it is ready", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let state: Inquiry = inquiry({ status: "generating", answer: null, citation_checks: null, excerpts: [] });
    const calls = mockFetch((call) => {
      if (call.method === "POST") return json(state, 202);
      if (call.url.includes("/system/generation")) return json(ready);
      if (call.url.includes("/inquiries?")) return json(list([state]));
      return json(state);
    });
    renderPanel();

    fireEvent.change(await screen.findByLabelText("Ask about this case"), {
      target: { value: "  Berapa selisih anggaran banjir?  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect((await screen.findByRole("status")).textContent).toBe("Writing the answer");
    const post = calls.find((c) => c.method === "POST");
    expect(post?.url).toBe(`/api/cases/${caseId}/inquiries`);
    expect(post?.body).toEqual({ question: "Berapa selisih anggaran banjir?" });
    expect(post?.headers["x-korpus-client"]).toBeTruthy();

    state = inquiry();
    await act(() => vi.advanceTimersByTimeAsync(2100));

    expect(await screen.findByText(/Generated by gemma3:4b on this computer from 2 passages/)).toBeTruthy();
    expect(screen.queryByText(/Writing the answer/)).toBeNull();
  });

  it("opens a cited passage and links to it in the source text", async () => {
    serve([inquiry()]);
    renderPanel();

    const answer = await screen.findByRole("article", { name: "Answer" });
    fireEvent.click(within(answer).getByRole("button", { name: "Show S1: Laporan 1" }));

    // The passage opens in the inspector beside the answer.
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(within(inspector).getByRole("tab", { name: "Passage" }).getAttribute("aria-selected")).toBe("true");
    const passage = within(inspector).getByRole("figure", { name: "Passage S1" });
    expect(within(passage).getByText("Audit menemukan selisih Rp 3 miliar (1).")).toBeTruthy();
    expect(within(passage).getByText("Page 2")).toBeTruthy();
    expect(
      within(passage).getByRole("link", { name: "Open in the source text" }).getAttribute("href"),
    ).toBe(`/cases/${caseId}/sources/${sourceId}?doc=${docId}&from=10&to=52`);
  });

  it("marks statements that do not match the passage they cite", async () => {
    serve([inquiry()]);
    renderPanel();

    const marked = await screen.findByTitle(/does not seem to match the passage it cites/);
    expect(marked.textContent).toContain("Pompa dibeli dua kali");
    expect(marked.className).toBe("claim--unsupported");
    expect(screen.getByText(/1 statement marked with a wavy line does not seem to match/)).toBeTruthy();
  });

  it("says when a marked statement names another passage or lacks a number (R10)", async () => {
    serve([
      inquiry({
        citation_checks: [
          { start: 0, end: 41, labels: [1], score: 0.9, supported: true },
          {
            start: 42,
            end: 70,
            labels: [2],
            score: 0.88,
            names_elsewhere: ["Dimas"],
            numbers_missing: ["30"],
            supported: false,
          },
        ],
      }),
    ]);
    renderPanel();

    const marked = await screen.findByTitle(/may be misattributed/);
    expect(marked.getAttribute("title")).toBe(
      "This statement may be misattributed: it names Dimas, found in another passage but not in the one it cites; " +
        "the passage it cites does not contain 30.",
    );
    expect(marked.className).toBe("claim--unsupported");
  });

  it("lists every retrieved passage and whether it was given and cited", async () => {
    serve([inquiry()]);
    renderPanel();

    fireEvent.click(await screen.findByRole("tab", { name: "Evidence 3" }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(within(inspector).getAllByText("Cited")).toHaveLength(2);
    expect(within(inspector).getByText("Not given to the model")).toBeTruthy();

    // A passage in the list opens in the Passage tab.
    fireEvent.click(within(inspector).getByRole("button", { name: "Show S3: Laporan 3" }));
    expect(within(inspector).getByRole("figure", { name: "Passage S3" })).toBeTruthy();
  });

  it.each([
    ["below_score_floor", /No passage in this case is close enough/],
    ["no_indexed_sources", /No source in this case is indexed yet/],
    ["model_declined", /passages do not answer the question/],
  ] as const)("explains insufficient evidence (%s)", async (reason, text) => {
    serve([
      inquiry({ status: "insufficient_evidence", insufficient_reason: reason, answer: null }),
    ]);
    renderPanel();

    expect(await screen.findByText("Not enough evidence.")).toBeTruthy();
    expect(screen.getByText(text)).toBeTruthy();
    expect(screen.queryByText(/Generated by/)).toBeNull();
  });

  it("keeps uncited model text out of sight unless asked for", async () => {
    serve([
      inquiry({
        status: "insufficient_evidence",
        insufficient_reason: "unsupported_citations",
        answer: null,
        uncited_output: "HTTP cache rules apply [S1].",
        citation_checks: [{ start: 0, end: 28, labels: [1], score: 0.3, supported: false }],
      }),
    ]);
    renderPanel();

    expect(await screen.findByText(/statements do not match the passages they cite/)).toBeTruthy();
    const details = screen.getByText("Show the model's text anyway").closest("details");
    expect(details?.open).toBe(false);
    expect(within(details as HTMLElement).getByText(/Not an answer/)).toBeTruthy();
  });

  it("warns about removed references and cut-off answers", async () => {
    serve([inquiry({ dropped_citations: 1, answer_truncated: true })]);
    renderPanel();

    expect(await screen.findByText(/referred to a source it was not given/)).toBeTruthy();
    expect(screen.getByText(/may be cut off/)).toBeTruthy();
  });

  it("explains a failure", async () => {
    serve([
      inquiry({
        status: "failed",
        answer: null,
        error_code: "model_missing",
        error_detail: "Run: ollama pull gemma3:4b",
      }),
    ]);
    renderPanel();

    const problem = await screen.findByRole("alert");
    expect(problem.textContent).toContain("Could not answer: A model Korpus needs is not installed");
    expect(problem.textContent).toContain("Run: ollama pull gemma3:4b");
    expect(problem.textContent).not.toContain("bge-m3");
  });

  it("shows each step and the unchecked draft while the answer is written", async () => {
    serve([
      inquiry({
        status: "generating",
        finished_at: null,
        answer: null,
        citation_checks: null,
        duration_ms: null,
        progress: {
          steps: [
            { key: "search", running: false, elapsed_ms: 1240, counts: { passages: 6, sources: 2, best: 0.612 } },
            { key: "read", running: false, elapsed_ms: 8000, counts: { passages: 3 } },
            { key: "write", running: true, elapsed_ms: 2500, counts: { tokens: 41 } },
          ],
          draft: "Audit menemukan selisih [S1",
        },
      }),
    ]);
    renderPanel();

    const steps = within(await screen.findByRole("list", { name: "Steps" })).getAllByRole("listitem");
    const texts = steps.map((s) => s.textContent);
    expect(texts[0]).toContain("Searched the case's sources6 passages from 2 sources · best match 0.61");
    expect(texts[0]).toContain("1.2 s");
    expect(texts[1]).toContain("gemma3:4b read 3 passages");
    expect(steps[2]?.className).toContain("step--running");
    expect(texts[2]).toContain("Writing the answer41 tokens");
    expect(screen.getByText(/Draft, not checked yet/)).toBeTruthy();
    expect(screen.getByText("Audit menemukan selisih [S1")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("Writing the answer");
    // The draft is not an answer: no citation buttons, no trace yet.
    expect(screen.queryByRole("button", { name: /Show S1/ })).toBeNull();
    expect(screen.queryByText(/How this answer was made/)).toBeNull();
  });

  it("tells how a finished answer was made", async () => {
    serve([inquiry()]);
    renderPanel();

    const trace = (await screen.findByText(/How this answer was made · 30.0 s/)).closest("details");
    expect(trace).toBeTruthy();
    const text = trace?.textContent ?? "";
    expect(text).toContain("3 passages from 1 source · best match 0.79");
    expect(text).toContain("gemma3:4b read 2 passages1,200 tokens of prompt");
    expect(text).toContain("Wrote the answer40 tokens");
    expect(text).toContain("2 passages cited · 1 of 2 statements match their passage");
  });

  it("tells that the model was not asked below the score floor", async () => {
    serve([
      inquiry({
        status: "insufficient_evidence",
        insufficient_reason: "below_score_floor",
        answer: null,
        citation_checks: null,
        prompt_tokens: null,
        output_tokens: null,
        llm_model: null,
        retrieval_params: { min_score: 0.45 },
        excerpts: [excerpt(1, { score: 0.31, in_prompt: false, cited: false })],
      }),
    ]);
    renderPanel();

    const trace = (await screen.findByText(/How this answer was made/)).closest("details");
    const text = trace?.textContent ?? "";
    expect(text).toContain("best match 0.31");
    expect(text).toContain("The best match is below the minimum of 0.45.");
    expect(text).not.toContain("Wrote the answer");
  });

  it("names the cloud model at work, a provider that failed, and the model's thinking", async () => {
    serve([
      inquiry({
        status: "generating",
        finished_at: null,
        answer: null,
        citation_checks: null,
        duration_ms: null,
        llm_model: null,
        progress: {
          steps: [
            { key: "search", running: false, elapsed_ms: 900, counts: { passages: 4, sources: 1, best: 0.53 } },
            { key: "read", running: false, elapsed_ms: 400, counts: { passages: 4 } },
            { key: "read", running: false, elapsed_ms: 700, counts: { passages: 4 } },
            { key: "think", running: true, elapsed_ms: 1500, counts: {} },
          ],
          draft: null,
          reasoning: "The question asks who lost US$ 6.36 billion; S1 names Binance.",
          model: { provider: "gemini", label: "Google Gemini", model: "gemini-flash-lite-latest", local: false },
          failed: [{ provider: "groq", label: "Groq", code: "rate_limited" }],
        },
      }),
    ]);
    renderPanel();

    const list = within(await screen.findByRole("list", { name: "Steps" }));
    const texts = list.getAllByRole("listitem").map((s) => s.textContent);
    expect(texts[1]).toContain("Groq could not answer");
    expect(texts[1]).toContain("its free quota is used up for now; handing over to the next model.");
    expect(texts[2]).toContain("gemini-flash-lite-latest (Google Gemini) read 4 passages");
    expect(texts[2]).toContain("cloud");
    expect(texts[3]).toContain("Thinking");
    expect(screen.getByText(/S1 names Binance/)).toBeTruthy();
    expect(screen.getByText(/Model output, not evidence/)).toBeTruthy();
  });

  it("says which cloud model answered and what was sent", async () => {
    serve([
      inquiry({
        llm_provider: "groq",
        llm_model: "openai/gpt-oss-120b",
        prompt_tokens: null,
        reasoning: "S1 and S2 answer it.",
        llm_attempts: [{ provider: "gemini", model: "gemini-flash-lite-latest", error: "cloud_unavailable" }],
      }),
    ]);
    renderPanel();

    const provenance = await screen.findByText(/Generated by openai\/gpt-oss-120b on Groq/);
    expect(provenance.textContent).toContain("the question and these passages were sent to Groq");
    const trace = screen.getByText(/How this answer was made/).closest("details");
    const text = trace?.textContent ?? "";
    expect(text).toContain("Google Gemini could not answer");
    expect(text).toContain("openai/gpt-oss-120b (Groq) read 2 passages");
    expect(text).toContain("Thought it through");
    expect(text).toContain("S1 and S2 answer it.");
  });

  it("shows the order in which models answer", async () => {
    serve([inquiry()], {
      generation: {
        ...ready,
        next_provider: "gemini",
        providers: [
          { ...local, name: "groq", label: "Groq", model: "openai/gpt-oss-120b", local: false, ready: false, resting_s: 40, rest_code: "rate_limited" },
          { ...local, name: "gemini", label: "Google Gemini", model: "gemini-flash-lite-latest", local: false },
          local,
        ],
      },
    });
    renderPanel();

    expect(
      await screen.findByText(/Answered by: Groq \(resting\) → Google Gemini → gemma3:4b \(this computer\)\./),
    ).toBeTruthy();
    expect(screen.getByText(/the question and the closest passages are sent to it/)).toBeTruthy();
  });

  it("switches between earlier questions", async () => {
    const second = inquiry({ id: "q2", question: "Siapa auditornya?", answer: "Inspektorat [S1].", citation_checks: [] });
    serve([second, inquiry()]);
    renderPanel();

    expect(await screen.findByRole("heading", { name: "Siapa auditornya?" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Berapa selisih anggaran banjir/ }));

    expect(await screen.findByRole("heading", { name: "Berapa selisih anggaran banjir?" })).toBeTruthy();
  });

  it("is read-only in an archived case and says when no model can answer", async () => {
    serve([inquiry()]);
    const { unmount } = renderPanel(true);
    expect(await screen.findByRole("heading", { name: "Berapa selisih anggaran banjir?" })).toBeTruthy();
    expect(screen.queryByLabelText("Ask about this case")).toBeNull();
    unmount();

    serve([], {
      generation: { ready: false, problems: [{ code: "model_missing", message: "Run: ollama pull gemma3:4b" }] },
    });
    renderPanel();
    expect(await screen.findByText(/Questions cannot be answered right now/)).toBeTruthy();
    expect(screen.getByText(/No questions yet/)).toBeTruthy();
  });
});

describe("Source page passage", () => {
  it("marks the cited passage in the text", async () => {
    const text = "Halaman satu.\fBagian awal. Audit menemukan selisih Rp 3 miliar. Penutup.";
    const start = text.indexOf("Audit");
    const end = start + "Audit menemukan selisih Rp 3 miliar.".length;
    mockFetch((call) => {
      if (call.url.endsWith("/text")) {
        return json({ document_id: docId, parse_status: "parsed", char_count: text.length, text });
      }
      if (call.url.includes("/sources/")) {
        return json({
          id: sourceId,
          case_id: caseId,
          source_type: "upload",
          retrieval_method: "upload",
          title: "Laporan",
          source_name: null,
          submitted_url: null,
          original_filename: "laporan.pdf",
          feed_id: null,
          status: "captured",
          error_code: null,
          published_at: null,
          first_collected_at: null,
          created_at: "2026-11-11T10:00:00Z",
          updated_at: "2026-11-11T10:00:00Z",
          latest_parse_status: "parsed",
          index_status: "indexed",
          document_count: 1,
          adapter: null,
          canonical_url: null,
          final_url: null,
          author: null,
          published_at_raw: null,
          error_detail: null,
          last_attempt_at: null,
          latest_job: null,
          documents: [
            {
              id: docId,
              source_id: sourceId,
              captured_at: "2026-11-11T10:00:00Z",
              http_status: null,
              content_type: "application/pdf",
              byte_size: 10,
              content_sha256: "a".repeat(64),
              parse_status: "parsed",
              parser: "pypdfium2",
              parse_error: null,
              text_char_count: text.length,
              text_sha256: "b".repeat(64),
              language: null,
              page_count: 2,
              index_status: "indexed",
              index_error: null,
              chunk_count: 2,
              index_progress: null,
              blob_available: true,
              created_at: "2026-11-11T10:00:00Z",
            },
          ],
        });
      }
      return json({ id: caseId, title: "Dana banjir" });
    });
    render(
      <MemoryRouter
        initialEntries={[`/cases/${caseId}/sources/${sourceId}?doc=${docId}&from=${start}&to=${end}`]}
      >
        <Routes>
          <Route path="/cases/:caseId/sources/:sourceId" element={<SourceDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const mark = await screen.findByLabelText("Cited passage");
    expect(mark.textContent).toBe("Audit menemukan selisih Rp 3 miliar.");
    expect(mark.closest(".sheet__page")?.textContent).toContain("Page 2");
  });
});

describe("Inspector", () => {
  it("goes back to the questions when another question is opened", async () => {
    const second = inquiry({ id: "q2", question: "Siapa auditornya?", answer: "Inspektorat [S1].", citation_checks: [] });
    serve([inquiry(), second]);
    renderPanel();

    const answer = await screen.findByRole("article", { name: "Answer" });
    fireEvent.click(within(answer).getByRole("button", { name: "Show S1: Laporan 1" }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(within(inspector).getByRole("figure", { name: "Passage S1" })).toBeTruthy();

    fireEvent.click(within(inspector).getByRole("tab", { name: "Questions 2" }));
    fireEvent.click(within(inspector).getByRole("button", { name: /Siapa auditornya/ }));
    expect(await screen.findByRole("heading", { name: "Siapa auditornya?" })).toBeTruthy();
    fireEvent.click(within(inspector).getByRole("tab", { name: "Passage" }));
    expect(within(inspector).queryByRole("figure")).toBeNull();
    expect(within(inspector).getByText(/Select a citation such as/)).toBeTruthy();
  });
});
