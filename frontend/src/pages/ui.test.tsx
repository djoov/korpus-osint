import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";

import type { SourceDetail, SourceSummary } from "../api/sources";
import { formatRelative, hostOf, safeHttpUrl } from "../format";
import { describeJobKind, describeProblem } from "../problems";
import { json, mockFetch } from "../test/fetchMock";
import { CaseMaterial } from "../test/harness";
import { CaseDetailPage } from "./CaseDetailPage";
import { SourceDetailPage } from "./SourceDetailPage";

const caseId = "11111111-1111-4111-8111-111111111111";

function source(id: string, fields: Partial<SourceSummary>): SourceSummary {
  return {
    id,
    case_id: caseId,
    source_type: "web_page",
    retrieval_method: "manual_url",
    title: null,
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

const sources = [
  source("a", { title: "Audit banjir 2025", source_name: "Kabar Contoh", submitted_url: "https://kabar.example.org/a" }),
  source("b", { title: "Rapat anggaran", source_name: "Warta Lain", submitted_url: "https://warta.example.net/b" }),
  source("c", { title: "Laporan hilang", status: "failed", error_code: "http_404", latest_parse_status: null }),
  source("d", { title: "Sedang diambil", status: "fetching", latest_parse_status: null }),
];
const page = (items: unknown[]) => ({ items, total: items.length, limit: 200, offset: 0 });

function titles(): string[] {
  return screen.queryAllByRole("link").map((a) => a.textContent ?? "");
}

describe("Sources list", () => {
  it("filters by status with counts", async () => {
    mockFetch(() => json(page(sources)));
    render(<CaseMaterial caseId={caseId} list="sources" archived />);
    await screen.findByText("Audit banjir 2025");

    const filters = screen.getByRole("group", { name: "Filter by status" });
    expect(within(filters).getByRole("button", { name: "All 4" })).toBeTruthy();
    fireEvent.click(within(filters).getByRole("button", { name: "Needs attention 1" }));
    expect(titles()).toEqual(["Laporan hilang"]);
    expect(screen.getByText("The page was not found (HTTP 404)")).toBeTruthy();

    fireEvent.click(within(filters).getByRole("button", { name: "In progress 1" }));
    expect(titles()).toEqual(["Sedang diambil"]);
    fireEvent.click(within(filters).getByRole("button", { name: "Ready 2" }));
    expect(titles()).toEqual(["Audit banjir 2025", "Rapat anggaran"]);
  });

  it("searches titles, publishers, and addresses", async () => {
    mockFetch(() => json(page(sources)));
    render(<CaseMaterial caseId={caseId} list="sources" archived />);
    await screen.findByText("Audit banjir 2025");
    const search = screen.getByRole("searchbox", { name: "Search sources" });

    fireEvent.change(search, { target: { value: "warta" } });
    expect(await screen.findByText("Rapat anggaran")).toBeTruthy();
    expect(titles()).toEqual(["Rapat anggaran"]);

    fireEvent.change(search, { target: { value: "KABAR.example" } });
    expect(await screen.findByText("Audit banjir 2025")).toBeTruthy();
    expect(titles()).toEqual(["Audit banjir 2025"]);

    fireEvent.change(search, { target: { value: "tidak ada" } });
    expect(await screen.findByText("No sources match.")).toBeTruthy();
  });
});

describe("Add material", () => {
  it("switches between web page, file, and feed", async () => {
    mockFetch(() => json(page([])));
    render(<CaseMaterial caseId={caseId} list="sources" />);

    expect(await screen.findByLabelText("Add a public web page")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "File" }));
    expect(screen.getByLabelText("Upload a document")).toBeTruthy();
    expect(screen.queryByLabelText("Add a public web page")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Feed" }));
    expect(screen.getByLabelText("Add an RSS or Atom feed")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Feed" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("accepts a dropped file and refuses several at once", async () => {
    mockFetch(() => json(page([])));
    render(<CaseMaterial caseId={caseId} list="sources" kind="file" />);
    const zone = (await screen.findByText(/Drop a PDF/)).closest(".dropzone") as HTMLElement;
    const file = new File(["%PDF-1.7"], "laporan.pdf", { type: "application/pdf" });

    fireEvent.drop(zone, { dataTransfer: { files: [file] } });
    expect(screen.getByText("laporan.pdf")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Upload" }) as HTMLButtonElement).disabled).toBe(false);

    fireEvent.drop(zone, { dataTransfer: { files: [file, file] } });
    expect(screen.getByRole("alert").textContent).toBe("Drop one file at a time.");
  });
});

describe("Case page", () => {
  const kase = {
    id: caseId,
    title: "Dana banjir",
    description: null,
    objective: "Ke mana dana mengalir?",
    scope: null,
    status: "active",
    created_at: "2026-11-11T10:00:00Z",
    updated_at: "2026-11-11T10:00:00Z",
    archived_at: null,
  };

  it("shows sources and feeds as tabs with counts", async () => {
    mockFetch((call) => {
      if (call.url.includes("/sources")) return json(page(sources));
      if (call.url.includes("/feeds")) return json(page([]));
      if (call.url.includes("/inquiries")) return json(page([]));
      return json(kase);
    });
    render(
      <MemoryRouter initialEntries={[`/cases/${caseId}`]}>
        <Routes>
          <Route path="/cases/:caseId" element={<CaseDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("heading", { name: "Dana banjir" })).toBeTruthy();
    expect(screen.getByText("Ke mana dana mengalir?")).toBeTruthy();
    expect(await screen.findByRole("tab", { name: "Sources 4" })).toBeTruthy();
    const feedsTab = await screen.findByRole("tab", { name: "Feeds 0" });
    expect(screen.getByRole("link", { name: "Audit banjir 2025" })).toBeTruthy();

    fireEvent.click(feedsTab);
    expect(feedsTab.getAttribute("aria-selected")).toBe("true");
    expect(screen.queryByRole("link", { name: "Audit banjir 2025" })).toBeNull(); // hidden panel
    expect(screen.getByText(/No feeds yet/)).toBeTruthy();
  });
});

describe("Source page", () => {
  const sourceId = "22222222-2222-4222-8222-222222222222";
  const docId = "33333333-3333-4333-8333-333333333333";
  const detail: SourceDetail = {
    ...source(sourceId, { title: "Audit banjir 2025", submitted_url: "https://kabar.example.org/a" }),
    adapter: null,
    canonical_url: "https://kabar.example.org/a",
    final_url: "https://kabar.example.org/a",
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
        http_status: 200,
        content_type: "text/html",
        byte_size: 100,
        content_sha256: "a".repeat(64),
        parse_status: "parsed",
        parser: "trafilatura/2.3.1",
        parse_error: null,
        text_char_count: 60,
        text_sha256: "b".repeat(64),
        language: null,
        page_count: null,
        index_status: "not_indexed",
        index_error: null,
        chunk_count: 0,
        index_progress: null,
        blob_available: true,
        created_at: "2026-11-11T10:00:00Z",
      },
    ],
  };

  function renderSource() {
    mockFetch((call) => {
      if (call.url.endsWith("/text")) {
        return json({
          document_id: docId,
          parse_status: "parsed",
          char_count: 60,
          text: "Dana banjir dipotong. Laporan menyebut dana (banjir) lagi.",
        });
      }
      if (call.url.includes("/sources/")) return json(detail);
      return json({ id: caseId, title: "Dana banjir" });
    });
    render(
      <MemoryRouter initialEntries={[`/cases/${caseId}/sources/${sourceId}`]}>
        <Routes>
          <Route path="/cases/:caseId/sources/:sourceId" element={<SourceDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
  }

  it("names the case in the breadcrumb and links to the original", async () => {
    renderSource();

    const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });
    expect(await within(crumbs).findByRole("link", { name: "Dana banjir" })).toBeTruthy();
    const original = screen.getByRole("link", { name: "Open original" });
    expect(original.getAttribute("href")).toBe("https://kabar.example.org/a");
    expect(original.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("marks matches in the text and steps through them", async () => {
    renderSource();
    const find = await screen.findByRole("searchbox", { name: "Find in text" });
    await screen.findByText(/Dana banjir dipotong/);

    fireEvent.change(find, { target: { value: "(banjir)" } });
    expect(await screen.findByText("1 of 1")).toBeTruthy(); // regex characters are literal

    fireEvent.change(find, { target: { value: "dana" } });
    expect(await screen.findByText("1 of 2")).toBeTruthy();
    const marks = document.querySelectorAll("mark");
    expect([...marks].map((m) => m.textContent)).toEqual(["Dana", "dana"]);
    expect(marks[0]?.className).toBe("mark--current");

    fireEvent.click(screen.getByRole("button", { name: "Next match" }));
    expect(await screen.findByText("2 of 2")).toBeTruthy();
    expect(document.querySelectorAll("mark")[1]?.className).toBe("mark--current");

    fireEvent.keyDown(find, { key: "Enter" });
    expect(await screen.findByText("1 of 2")).toBeTruthy();

    fireEvent.change(find, { target: { value: "korupsi" } });
    expect(await screen.findByText("No matches")).toBeTruthy();
  });
});

describe("plain-language helpers", () => {
  it("names error codes and job kinds", () => {
    expect(describeProblem("blocked_by_robots").title).toMatch(/does not allow automated/);
    expect(describeProblem("http_404").title).toBe("The page was not found (HTTP 404)");
    expect(describeProblem("http_403").hint).toMatch(/does not log in/);
    expect(describeProblem("http_503").title).toBe("The site had a server error (HTTP 503)");
    expect(describeProblem("something_new").title).toBe("something new");
    expect(describeJobKind("parse_document")).toBe("Extracting text");
  });

  it("formats relative times and only links http(s) addresses", () => {
    const now = Date.parse("2026-11-17T12:00:00Z");
    expect(formatRelative("2026-11-17T11:59:30Z", now)).toBe("just now");
    expect(formatRelative("2026-11-17T09:00:00Z", now)).toMatch(/3 hours ago/);
    expect(formatRelative("not a date", now)).toBe("not a date");
    expect(safeHttpUrl("javascript:alert(1)")).toBeNull();
    expect(safeHttpUrl("https://example.org/x")).toBe("https://example.org/x");
    expect(hostOf("https://www.example.org/x")).toBe("example.org");
    expect(hostOf(null)).toBeNull();
  });
});
