import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";

import type { DocumentInfo, Job, SourceDetail, SourceSummary } from "../api/sources";
import { type Call, json, mockFetch } from "../test/fetchMock";
import { CaseMaterial } from "../test/harness";
import { CaseDetailPage } from "./CaseDetailPage";
import { SourceDetailPage } from "./SourceDetailPage";

const caseId = "11111111-1111-4111-8111-111111111111";
const sourceId = "22222222-2222-4222-8222-222222222222";
const docId = "33333333-3333-4333-8333-333333333333";
const page = (items: unknown[]) => ({ items, total: items.length, limit: 200, offset: 0 });

function summary(id: string, fields: Partial<SourceSummary>): SourceSummary {
  return {
    id,
    case_id: caseId,
    source_type: "web_page",
    retrieval_method: "manual_url",
    title: id,
    source_name: null,
    submitted_url: null,
    original_filename: null,
    feed_id: null,
    status: "captured",
    error_code: null,
    published_at: null,
    first_collected_at: null,
    created_at: "2026-11-11T10:00:00Z",
    updated_at: "2026-11-11T10:00:00Z",
    latest_parse_status: "parsed",
    index_status: "not_indexed",
    document_count: 1,
    ...fields,
  };
}

function doc(fields: Partial<DocumentInfo>): DocumentInfo {
  return {
    id: docId,
    source_id: sourceId,
    captured_at: "2026-11-11T10:00:00Z",
    http_status: 200,
    content_type: "text/html",
    byte_size: 100,
    content_sha256: "a".repeat(64),
    parse_status: "parsed",
    parser: "trafilatura/2.3.1",
    parse_error: null,
    text_char_count: 40,
    text_sha256: "b".repeat(64),
    language: null,
    page_count: null,
    index_status: "indexed",
    index_error: null,
    chunk_count: 2,
    index_progress: null,
    blob_available: true,
    created_at: "2026-11-11T10:00:00Z",
    ...fields,
  };
}

function detail(document: DocumentInfo, job: Job | null = null): SourceDetail {
  return {
    ...summary(sourceId, { title: "Audit banjir", submitted_url: "https://kabar.example.org/a" }),
    adapter: null,
    canonical_url: null,
    final_url: null,
    author: null,
    published_at_raw: null,
    error_detail: null,
    last_attempt_at: null,
    latest_job: job,
    documents: [document],
  };
}

const chunks = {
  document_id: docId,
  items: [
    { id: "c1", ordinal: 0, text: "Dana banjir dipotong.", char_start: 0, char_end: 21, page_start: null, page_end: null, token_count: 6 },
    { id: "c2", ordinal: 1, text: "Laporan audit menyebut selisih.", char_start: 22, char_end: 53, page_start: null, page_end: null, token_count: 8 },
  ],
  total: 3,
  limit: 100,
  offset: 0,
  chunker: "paragraph/1 target=1600 max=2400 overlap=300",
  model: "bge-m3",
  model_digest: "d".repeat(64),
};

function renderSource(source: SourceDetail, onPost?: (call: Call) => Response): Call[] {
  const calls = mockFetch((call) => {
    if (call.method === "POST" && onPost) return onPost(call);
    if (call.url.includes("/chunks")) {
      return call.url.includes("offset=2")
        ? json({ ...chunks, offset: 2, items: [{ ...chunks.items[0], id: "c3", ordinal: 2, text: "Ketiga." }] })
        : json(chunks);
    }
    if (call.url.endsWith("/text")) {
      return json({ document_id: docId, parse_status: "parsed", char_count: 21, text: "Dana banjir dipotong." });
    }
    if (call.url.includes("/sources/")) return json(source);
    return json({ id: caseId, title: "Dana banjir" });
  });
  render(
    <MemoryRouter initialEntries={[`/cases/${caseId}/sources/${sourceId}`]}>
      <Routes>
        <Route path="/cases/:caseId/sources/:sourceId" element={<SourceDetailPage />} />
      </Routes>
    </MemoryRouter>,
  );
  return calls;
}

function indexBlock(): HTMLElement {
  return screen.getByRole("heading", { name: "Search index" }).parentElement as HTMLElement;
}

describe("Sources list and indexing", () => {
  it("shows index states, the indexed count, and retries failed indexing", async () => {
    let retried = false;
    const calls = mockFetch((call) => {
      if (call.method === "POST") {
        retried = true;
        return json({ queued: 1 }, 202);
      }
      return json(
        page([
          summary("Sudah", { index_status: "indexed" }),
          summary("Sedang", { index_status: "indexing" }),
          summary("Gagal", { index_status: retried ? "indexing" : "failed" }),
          summary("Menunggu", { index_status: "not_indexed" }),
        ]),
      );
    });
    render(<CaseMaterial caseId={caseId} list="sources" />);

    expect(await screen.findByText("Indexed for search: 1 of 4 sources")).toBeTruthy();
    const badge = (title: string) =>
      within(screen.getByRole("link", { name: title }).closest("li") as HTMLElement).getByText(
        /./,
        { selector: ".badge" },
      ).textContent;
    expect(badge("Sudah")).toBe("Indexed");
    expect(badge("Sedang")).toBe("Indexing");
    expect(badge("Gagal")).toBe("Indexing failed");
    expect(badge("Menunggu")).toBe("Text ready");

    fireEvent.click(screen.getByRole("button", { name: "Retry failed indexing (1)" }));

    expect(await screen.findByText("Indexing", { selector: "li:nth-child(3) .badge" })).toBeTruthy();
    expect(calls.find((c) => c.method === "POST")?.url).toBe(
      `/api/cases/${caseId}/index/retry-failed`,
    );
    expect(screen.queryByRole("button", { name: /Retry failed indexing/ })).toBeNull();
  });
});

describe("Source page index", () => {
  it("shows the chunk count and the chunks retrieval will see", async () => {
    const calls = renderSource(detail(doc({})));

    await screen.findByRole("heading", { name: "Search index" });
    expect(within(indexBlock()).getByText(/2 chunks/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Chunks (2)" }));
    expect(await screen.findByText("Laporan audit menyebut selisih.")).toBeTruthy();
    expect(screen.getByText("Chunk 2")).toBeTruthy();
    expect(screen.getByText("Embedded with bge-m3, chunked by paragraph/1 target=1600 max=2400 overlap=300")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Show more (1 left)" }));
    expect(await screen.findByText("Ketiga.")).toBeTruthy();
    expect(calls.some((c) => c.url === `/api/documents/${docId}/chunks?limit=100&offset=2`)).toBe(true);
    expect(screen.queryByRole("button", { name: /Show more/ })).toBeNull();
  });

  it("shows progress while indexing and keeps Fetch again available", async () => {
    const job: Job = {
      id: "j",
      kind: "index_document",
      status: "running",
      attempts: 1,
      max_attempts: 3,
      next_attempt_at: "2026-11-11T10:00:00Z",
      error_code: null,
      error_detail: null,
      created_at: "2026-11-11T10:00:00Z",
      started_at: "2026-11-11T10:00:00Z",
      finished_at: null,
    };
    renderSource(
      detail(doc({ index_status: "indexing", chunk_count: 0, index_progress: { done: 12, total: 45 } }), job),
    );

    expect(await screen.findByText("12 of 45 chunks embedded")).toBeTruthy();
    expect(screen.getByText(/Indexing for search…/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Fetch again" }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText("Indexing for search")).toBeTruthy(); // the job, in plain words
  });

  it("explains a failure and retries indexing", async () => {
    const calls = renderSource(
      detail(doc({ index_status: "failed", chunk_count: 0, index_error: "model_missing: Run: ollama pull bge-m3" })),
      () => json(detail(doc({ index_status: "indexing", chunk_count: 0 })), 202),
    );

    await screen.findByRole("heading", { name: "Search index" });
    const block = indexBlock();
    expect(within(block).getByText("A model Korpus needs is not installed in Ollama")).toBeTruthy();
    expect(within(block).getByText("Run: ollama pull bge-m3")).toBeTruthy();
    fireEvent.click(within(block).getByRole("button", { name: "Retry indexing" }));

    expect(await within(indexBlock()).findByText("Waiting to index")).toBeTruthy();
    expect(calls.find((c) => c.method === "POST")?.url).toBe(`/api/documents/${docId}/index`);
  });

  it("says when an earlier capture with the same text is indexed instead", async () => {
    renderSource(
      detail(doc({ index_status: "not_indexed", chunk_count: 0, index_error: "same_text: 4444" })),
    );

    expect(await screen.findByText(/earlier capture with the same text is indexed instead/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Retry indexing|Index now/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Chunks/ })).toBeNull();
  });
});

describe("Case page", () => {
  it("warns when indexing cannot run", async () => {
    mockFetch((call) => {
      if (call.url.includes("/sources")) return json(page([]));
      if (call.url.includes("/feeds")) return json(page([]));
      if (call.url.includes("/inquiries")) return json(page([]));
      if (call.url.includes("/system/embedding")) {
        return json({
          ready: false,
          problems: [{ code: "ollama_unavailable", message: "Ollama is not reachable at http://127.0.0.1:11434." }],
        });
      }
      return json({
        id: caseId,
        title: "Dana banjir",
        description: null,
        objective: null,
        scope: null,
        status: "active",
        created_at: "2026-11-11T10:00:00Z",
        updated_at: "2026-11-11T10:00:00Z",
        archived_at: null,
      });
    });
    render(
      <MemoryRouter initialEntries={[`/cases/${caseId}`]}>
        <Routes>
          <Route path="/cases/:caseId" element={<CaseDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Indexing for search is paused: Ollama is not reachable")).toBeTruthy();
    expect(screen.getByText(/http:\/\/127.0.0.1:11434/)).toBeTruthy();
  });
});

describe("Processing pipeline on the source page", () => {
  const job = (fields: Partial<Job>): Job => ({
    id: "j",
    kind: "fetch_source",
    document_id: null,
    status: "succeeded",
    attempts: 1,
    max_attempts: 3,
    next_attempt_at: "2026-11-11T09:59:00Z",
    error_code: null,
    error_detail: null,
    created_at: "2026-11-11T09:59:00Z",
    started_at: "2026-11-11T09:59:01Z",
    finished_at: "2026-11-11T09:59:02.500Z",
    ...fields,
  });

  it("shows every step behind the scenes with its numbers and times", async () => {
    const indexed = doc({
      content_type: "application/pdf",
      byte_size: 250_000,
      page_count: 10,
      text_char_count: 18_400,
      parser: "pdfium",
      chunk_count: 24,
      chunker: "paragraph/1 target=1600 max=2400 overlap=300",
      embedding_model: "bge-m3",
    });
    renderSource({
      ...detail(indexed),
      jobs: [
        job({ id: "f" }),
        job({ id: "p", kind: "parse_document", document_id: docId, started_at: "2026-11-11T10:00:00Z", finished_at: "2026-11-11T10:00:01.200Z" }),
        job({ id: "i", kind: "index_document", document_id: docId, started_at: "2026-11-11T10:00:02Z", finished_at: "2026-11-11T10:00:16Z" }),
      ],
    });

    const steps = within(await screen.findByRole("list", { name: "Processing steps" }))
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(steps[0]).toContain("URL added");
    expect(steps[1]).toContain("Downloaded from kabar.example.org");
    expect(steps[1]).toContain("HTTP 200 · application/pdf");
    expect(steps[1]).toContain("1.5 s");
    expect(steps[2]).toContain("Extracted the text10 pages · 18,400 characters · with pdfium");
    expect(steps[2]).toContain("1.2 s");
    expect(steps[3]).toContain("Split into 24 chunks");
    expect(steps[3]).toContain("about 1,600 characters each, split at paragraphs; 300 characters shared with the next");
    expect(steps[4]).toContain("Embedded 24 chunks with bge-m3");
    expect(steps[4]).toContain("14.0 s");
    expect(steps[5]).toContain("Ready for questions");
    expect(screen.getByRole("link", { name: "Ask about it" }).getAttribute("href")).toBe(`/cases/${caseId}?tab=ask`);
    expect(screen.getByText(/how this source was processed · 16.7 s of work/)).toBeTruthy();
  });

  it("marks the running step and shows embedding progress", async () => {
    const indexing = doc({ index_status: "indexing", chunk_count: 0, index_progress: { done: 9, total: 24 } });
    renderSource({
      ...detail(indexing),
      jobs: [job({ id: "f" }), job({ id: "i", kind: "index_document", document_id: docId, status: "running", finished_at: null })],
    });

    const list = within(await screen.findByRole("list", { name: "Processing steps" }));
    const items = list.getAllByRole("listitem");
    expect(items[3]?.className).toContain("step--done");
    expect(items[3]?.textContent).toContain("Split into 24 chunks");
    expect(items[4]?.className).toContain("step--running");
    expect(items[4]?.textContent).toContain("Turning chunks into vectors9 of 24 chunks");
    expect(items[5]?.className).toContain("step--waiting");
    expect(screen.getAllByRole("status").some((s) => s.textContent === "Turning chunks into vectors")).toBe(true);
  });

  it("stops at a scanned PDF and explains why", async () => {
    renderSource({ ...detail(doc({ parse_status: "empty", index_status: "not_indexed", chunk_count: 0 })), jobs: [] });

    const items = within(await screen.findByRole("list", { name: "Processing steps" })).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[2]?.textContent).toContain("No text foundA scanned PDF has no text layer; OCR is not supported yet.");
  });
});
