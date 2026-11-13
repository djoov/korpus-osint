import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SourceDetail, SourceSummary } from "../api/sources";
import { SourcesSection } from "../components/SourcesSection";
import { json, mockFetch } from "../test/fetchMock";

const caseId = "11111111-1111-4111-8111-111111111111";
const sourceId = "33333333-3333-4333-8333-333333333333";

const summary: SourceSummary = {
  id: sourceId,
  case_id: caseId,
  source_type: "upload",
  retrieval_method: "upload",
  title: null,
  source_name: null,
  submitted_url: null,
  original_filename: "laporan.pdf",
  feed_id: null,
  status: "captured",
  error_code: null,
  published_at: null,
  first_collected_at: "2026-11-11T10:00:00Z",
  created_at: "2026-11-11T10:00:00Z",
  updated_at: "2026-11-11T10:00:00Z",
  latest_parse_status: "pending",
  document_count: 1,
};

const detail: SourceDetail = {
  ...summary,
  adapter: null,
  canonical_url: null,
  final_url: null,
  author: null,
  published_at_raw: null,
  error_detail: null,
  last_attempt_at: null,
  documents: [],
  latest_job: null,
};

const page = (items: SourceSummary[]) => ({ items, total: items.length, limit: 200, offset: 0 });

function renderSection() {
  return render(
    <MemoryRouter>
      <SourcesSection caseId={caseId} archived={false} />
    </MemoryRouter>,
  );
}

function pdf(name = "laporan.pdf", type = "application/pdf"): File {
  return new File(["%PDF-1.7 test"], name, { type });
}

async function choose(file: File) {
  fireEvent.change(await screen.findByLabelText("Upload a document"), {
    target: { files: [file] },
  });
}

afterEach(() => {
  vi.useRealTimers();
});

describe("Upload", () => {
  it("sends the file as multipart with the client header and lists it", async () => {
    let uploaded = false;
    const calls = mockFetch((call) => {
      if (call.method === "POST") {
        uploaded = true;
        return json({ source: detail, duplicate: false }, 201);
      }
      return json(page(uploaded ? [{ ...summary, latest_parse_status: "parsed" }] : []));
    });
    renderSection();

    const file = pdf();
    await choose(file);
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));

    expect(await screen.findByRole("link", { name: "laporan.pdf" })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST");
    expect(post?.url).toBe(`/api/cases/${caseId}/uploads`);
    expect(post?.headers["x-korpus-client"]).toBe("web");
    // The browser sets the multipart Content-Type with its boundary; we must not.
    expect(post?.headers["content-type"]).toBeUndefined();
    expect(post?.rawBody).toBeInstanceOf(FormData);
    expect((post?.rawBody as FormData).get("file")).toBe(file);
  });

  it.each([
    [new File(["x"], "foto.png", { type: "image/png" }), /Only PDF files and plain-text/],
    [new File([], "kosong.txt", { type: "text/plain" }), /empty/],
  ])("checks the file before sending (%s)", async (file, message) => {
    const calls = mockFetch(() => json(page([])));
    renderSection();

    await choose(file);

    expect((await screen.findByRole("alert")).textContent).toMatch(message);
    expect((screen.getByRole("button", { name: "Upload" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("refuses a PDF over the size limit", async () => {
    mockFetch(() => json(page([])));
    renderSection();
    const big = pdf();
    Object.defineProperty(big, "size", { value: 26 * 1024 * 1024 });

    await choose(big);

    expect((await screen.findByRole("alert")).textContent).toMatch(/larger than 25 MB/);
  });

  it("explains a file whose content is not a PDF", async () => {
    mockFetch((call) =>
      call.method === "POST"
        ? json({ error: { code: "unsupported_content_type", message: "No." } }, 415)
        : json(page([])),
    );
    renderSection();

    await choose(pdf("palsu.pdf"));
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));

    expect((await screen.findByRole("alert")).textContent).toMatch(/checks the content/);
  });

  it("points to the existing source for the same file", async () => {
    mockFetch((call) =>
      call.method === "POST"
        ? json({ source: { ...detail, title: "Laporan Audit" }, duplicate: true })
        : json(page([])),
    );
    renderSection();

    await choose(pdf());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));

    expect((await screen.findByRole("status")).textContent).toMatch(/already in the case/);
    expect(screen.getByRole("link", { name: "Laporan Audit" })).toBeTruthy();
  });
});

describe("parsing status", () => {
  it("polls while text extraction is pending", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let listCalls = 0;
    mockFetch(() => {
      listCalls += 1;
      return json(
        page([{ ...summary, latest_parse_status: listCalls === 1 ? "pending" : "parsed" }]),
      );
    });
    renderSection();

    expect(await screen.findByText("Text pending")).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(await screen.findByText("Text extracted")).toBeTruthy();

    const settled = listCalls;
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(listCalls).toBe(settled);
  });
});
