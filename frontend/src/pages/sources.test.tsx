import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";

import type { DocumentInfo, SourceDetail, SourceSummary } from "../api/sources";
import { SourcesSection } from "../components/SourcesSection";
import { json, mockFetch } from "../test/fetchMock";
import { SourceDetailPage } from "./SourceDetailPage";

const caseId = "11111111-1111-4111-8111-111111111111";
const sourceId = "22222222-2222-4222-8222-222222222222";

const summary: SourceSummary = {
  id: sourceId,
  case_id: caseId,
  source_type: "web_page",
  retrieval_method: "manual_url",
  title: "Budget report 2025",
  source_name: "Example News",
  submitted_url: "https://example.org/a",
  original_filename: null,
  feed_id: null,
  status: "captured",
  error_code: null,
  published_at: "2026-11-09T08:00:00Z",
  first_collected_at: "2026-11-10T10:00:00Z",
  created_at: "2026-11-10T10:00:00Z",
  updated_at: "2026-11-10T10:00:00Z",
  latest_parse_status: "parsed",
  index_status: "not_indexed",
  document_count: 1,
};

const doc: DocumentInfo = {
  id: "33333333-3333-4333-8333-333333333333",
  source_id: sourceId,
  captured_at: "2026-11-10T10:00:00Z",
  http_status: 200,
  content_type: "application/pdf",
  byte_size: 2048,
  content_sha256: "a".repeat(64),
  parse_status: "parsed",
  parser: "pypdf/7.0.1",
  parse_error: null,
  text_char_count: 25,
  text_sha256: "b".repeat(64),
  language: null,
  page_count: 2,
  index_status: "not_indexed",
  index_error: null,
  chunk_count: 0,
  index_progress: null,
  blob_available: true,
  created_at: "2026-11-10T10:00:00Z",
};

const detail: SourceDetail = {
  ...summary,
  adapter: null,
  canonical_url: "https://example.org/a",
  final_url: "https://example.org/a/",
  author: null,
  published_at_raw: "Mon, 09 Nov 2026 15:00:00 +0700",
  error_detail: null,
  last_attempt_at: "2026-11-10T10:00:00Z",
  documents: [doc],
  latest_job: null,
};

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={[`/cases/${caseId}/sources/${sourceId}`]}>
      <Routes>
        <Route path="/cases/:caseId/sources/:sourceId" element={<SourceDetailPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("SourcesSection", () => {
  it("lists sources with status badges and links to the detail page", async () => {
    mockFetch(() => json({ items: [summary], total: 1, limit: 200, offset: 0 }));

    render(
      <MemoryRouter>
        <SourcesSection caseId={caseId} archived={false} />
      </MemoryRouter>,
    );

    const link = await screen.findByRole("link", { name: "Budget report 2025" });
    expect(link.getAttribute("href")).toBe(`/cases/${caseId}/sources/${sourceId}`);
    expect(screen.getByText("Text ready", { selector: ".badge" })).toBeTruthy();
    expect(screen.getByText("Example News")).toBeTruthy();
    expect(screen.getByText("example.org")).toBeTruthy();
  });

  it("falls back to file name and explains the error", async () => {
    mockFetch(() =>
      json({
        items: [
          { ...summary, title: null, original_filename: "scan.pdf", status: "failed", error_code: "too_large" },
        ],
        total: 1,
        limit: 200,
        offset: 0,
      }),
    );

    render(
      <MemoryRouter>
        <SourcesSection caseId={caseId} archived={false} />
      </MemoryRouter>,
    );

    expect(await screen.findByRole("link", { name: "scan.pdf" })).toBeTruthy();
    expect(screen.getByText("The file is larger than the limit")).toBeTruthy();
    expect(screen.getByText("Collection failed")).toBeTruthy();
  });

  it("shows an empty state", async () => {
    mockFetch(() => json({ items: [], total: 0, limit: 200, offset: 0 }));

    render(
      <MemoryRouter>
        <SourcesSection caseId={caseId} archived={false} />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/No sources yet/)).toBeTruthy();
  });
});

describe("SourceDetailPage", () => {
  it("shows provenance and capture metadata", async () => {
    mockFetch(() => json(detail));

    renderDetail();

    expect(await screen.findByRole("heading", { name: "Budget report 2025" })).toBeTruthy();
    expect(screen.getByText("https://example.org/a/")).toBeTruthy();
    expect(screen.getByText(/as stated: Mon, 09 Nov 2026 15:00:00 \+0700/)).toBeTruthy();
    expect(screen.getByText("a".repeat(64))).toBeTruthy();
    expect(screen.getByText("pypdf/7.0.1")).toBeTruthy();
  });

  it("shows the extracted text as plain text with page markers", async () => {
    const calls = mockFetch((call) =>
      call.url.endsWith("/text")
        ? json({
            document_id: doc.id,
            parse_status: "parsed",
            char_count: 33,
            text: "First page <script>x</script>\fSecond",
          })
        : json(detail),
    );
    renderDetail();

    expect(await screen.findByText("Page 2")).toBeTruthy();
    expect(screen.getByText("First page <script>x</script>")).toBeTruthy(); // shown, not executed
    expect(document.querySelector(".reader script")).toBeNull();
    expect(calls.some((c) => c.url === `/api/documents/${doc.id}/text`)).toBe(true);
  });

  it("flags a missing original file and a failed job", async () => {
    mockFetch(() =>
      json({
        ...detail,
        status: "failed",
        error_code: "timeout",
        error_detail: "No response",
        documents: [{ ...doc, blob_available: false }],
        latest_job: {
          id: "j",
          kind: "fetch_source",
          status: "failed",
          attempts: 3,
          max_attempts: 3,
          next_attempt_at: "2026-11-10T10:00:00Z",
          error_code: "timeout",
          error_detail: "No response",
          created_at: "2026-11-10T10:00:00Z",
          started_at: "2026-11-10T10:00:00Z",
          finished_at: "2026-11-10T10:01:00Z",
        },
      }),
    );

    renderDetail();

    expect(await screen.findByText("Original file missing")).toBeTruthy();
    const problem = screen.getByRole("alert");
    expect(problem.textContent).toContain("The site took too long to answer");
    expect(problem.textContent).toContain("No response");
    expect(screen.getByText(/Attempt 3 of 3/)).toBeTruthy();
    expect(screen.getByText("Fetching the page")).toBeTruthy();
  });

  it("reports an unknown source", async () => {
    mockFetch(() => json({ error: { code: "source_not_found", message: "Source not found." } }, 404));

    renderDetail();

    expect(await screen.findByText("This source does not exist.")).toBeTruthy();
  });
});
