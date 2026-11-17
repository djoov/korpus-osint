import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SourceDetail, SourceSummary } from "../api/sources";
import { json, mockFetch } from "../test/fetchMock";
import { CaseMaterial } from "../test/harness";
import { SourceDetailPage } from "./SourceDetailPage";

const caseId = "11111111-1111-4111-8111-111111111111";
const sourceId = "22222222-2222-4222-8222-222222222222";
const URL = "https://news.example.org/a";

const summary: SourceSummary = {
  id: sourceId,
  case_id: caseId,
  source_type: "web_page",
  retrieval_method: "manual_url",
  title: null,
  source_name: null,
  submitted_url: URL,
  original_filename: null,
  feed_id: null,
  status: "pending",
  error_code: null,
  published_at: null,
  first_collected_at: null,
  created_at: "2026-11-11T10:00:00Z",
  updated_at: "2026-11-11T10:00:00Z",
  latest_parse_status: null,
  index_status: "not_indexed",
  document_count: 0,
};

const detail: SourceDetail = {
  ...summary,
  adapter: null,
  canonical_url: URL,
  final_url: null,
  author: null,
  published_at_raw: null,
  error_detail: null,
  last_attempt_at: null,
  documents: [],
  latest_job: null,
};

const page = (items: SourceSummary[]) => ({ items, total: items.length, limit: 200, offset: 0 });

function renderSection(archived = false) {
  return render(<CaseMaterial caseId={caseId} list="sources" archived={archived} />);
}

afterEach(() => {
  vi.useRealTimers();
});

describe("Add URL", () => {
  it("submits the URL and refreshes the list", async () => {
    let added = false;
    const calls = mockFetch((call) => {
      if (call.method === "POST") {
        added = true;
        return json({ source: detail, duplicate: false }, 202);
      }
      return json(page(added ? [{ ...summary, status: "captured" }] : []));
    });
    renderSection();

    fireEvent.change(await screen.findByLabelText("Add a public web page"), {
      target: { value: `  ${URL}  ` },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add URL" }));

    expect(await screen.findByRole("link", { name: URL })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST");
    expect(post?.url).toBe(`/api/cases/${caseId}/sources`);
    expect(post?.body).toEqual({ url: URL });
    expect(post?.headers["x-korpus-client"]).toBe("web");
    expect((screen.getByLabelText("Add a public web page") as HTMLInputElement).value).toBe("");
  });

  it("points to the existing source for a duplicate", async () => {
    mockFetch((call) =>
      call.method === "POST"
        ? json({ source: { ...detail, title: "Existing article" }, duplicate: true })
        : json(page([])),
    );
    renderSection();

    fireEvent.change(await screen.findByLabelText("Add a public web page"), {
      target: { value: URL },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add URL" }));

    const notice = await screen.findByRole("status");
    expect(notice.textContent).toMatch(/already in the case/);
    expect(screen.getByRole("link", { name: "Existing article" }).getAttribute("href")).toBe(
      `/cases/${caseId}/sources/${sourceId}`,
    );
  });

  it.each([
    ["host", /Local, private, and reserved addresses/],
    ["scheme", /Only http:\/\/ and https:\/\//],
    ["port", /standard web ports/],
  ])("explains a rejected URL (%s)", async (reason, message) => {
    mockFetch((call) =>
      call.method === "POST"
        ? json(
            { error: { code: "url_not_allowed", message: "Not allowed.", details: { reason } } },
            422,
          )
        : json(page([])),
    );
    renderSection();

    fireEvent.change(await screen.findByLabelText("Add a public web page"), {
      target: { value: "http://127.0.0.1/" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add URL" }));

    expect((await screen.findByRole("alert")).textContent).toMatch(message);
  });

  it("is hidden for archived cases", async () => {
    mockFetch(() => json(page([])));
    renderSection(true);

    expect(await screen.findByText("This case has no sources.")).toBeTruthy();
    expect(screen.queryByLabelText("Add a public web page")).toBeNull();
  });
});

describe("live status", () => {
  it("polls while a source is pending and stops when it is done", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let listCalls = 0;
    mockFetch(() => {
      listCalls += 1;
      return json(page([{ ...summary, status: listCalls === 1 ? "pending" : "captured" }]));
    });
    renderSection();

    expect(await screen.findByText("Waiting to collect")).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(await screen.findByText("Collected")).toBeTruthy();

    const settled = listCalls;
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(listCalls).toBe(settled);
  });
});

describe("retry and fetch again", () => {
  function renderDetail() {
    return render(
      <MemoryRouter initialEntries={[`/cases/${caseId}/sources/${sourceId}`]}>
        <Routes>
          <Route path="/cases/:caseId/sources/:sourceId" element={<SourceDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
  }

  it("retries a failed source", async () => {
    const calls = mockFetch((call) =>
      call.method === "POST"
        ? json({ ...detail, status: "pending" }, 202)
        : json({ ...detail, status: "failed", error_code: "http_404" }),
    );
    renderDetail();

    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText(/updates automatically/)).toBeTruthy();
    expect(calls.find((c) => c.method === "POST")?.url).toBe(`/api/sources/${sourceId}/retry`);
  });

  it("offers fetch again for a captured page and explains a failed refetch", async () => {
    mockFetch(() =>
      json({ ...detail, status: "captured", error_code: "http_410", error_detail: "Gone" }),
    );
    renderDetail();

    expect(await screen.findByRole("button", { name: "Fetch again" })).toBeTruthy();
    const problem = screen.getByRole("alert");
    expect(problem.textContent).toContain("Last fetch failed: The page was not found (HTTP 410)");
    expect(problem.textContent).toContain("Gone");
    expect(problem.textContent).toContain("http_410");
  });

  it("shows no fetch actions for uploads", async () => {
    mockFetch(() =>
      json({
        ...detail,
        source_type: "upload",
        retrieval_method: "upload",
        submitted_url: null,
        original_filename: "a.pdf",
        status: "captured",
      }),
    );
    renderDetail();

    expect(await screen.findByRole("heading", { name: "a.pdf" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Fetch again" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });
});
