import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";

import type { Case } from "../api/cases";
import { json, mockFetch } from "../test/fetchMock";
import { CaseDetailPage } from "./CaseDetailPage";
import { CasesPage } from "./CasesPage";

const base: Case = {
  id: "11111111-1111-4111-8111-111111111111",
  title: "Flood relief funds",
  description: null,
  objective: "Where did the money go?",
  scope: null,
  status: "active",
  created_at: "2026-11-10T10:00:00Z",
  updated_at: "2026-11-10T11:00:00Z",
  archived_at: null,
};

const noSources = { items: [], total: 0, limit: 200, offset: 0 };
/** The case page also lists its sources and feeds. */
const isEmptyList = (url: string) => /\/((sources|feeds)\?limit=200|inquiries\?limit=50)$/.test(url);

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/" element={<CasesPage />} />
        <Route path="/cases/:caseId" element={<CaseDetailPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("CasesPage", () => {
  it("lists active cases", async () => {
    const calls = mockFetch(() => json({ items: [base], total: 1, limit: 50, offset: 0 }));

    renderAt("/");

    expect(await screen.findByRole("link", { name: "Flood relief funds" })).toBeTruthy();
    expect(screen.getByText("Where did the money go?")).toBeTruthy();
    expect(calls[0]?.url).toBe("/api/cases?status=active");
  });

  it("shows an empty state", async () => {
    mockFetch(() => json({ items: [], total: 0, limit: 50, offset: 0 }));

    renderAt("/");

    expect(await screen.findByText(/No active cases/)).toBeTruthy();
  });

  it("explains when the backend is down", async () => {
    mockFetch(() => new Response("Bad Gateway", { status: 502 }));

    renderAt("/");

    expect((await screen.findByRole("alert")).textContent).toMatch(/not reachable/);
  });

  it("creates a case with trimmed fields and opens it", async () => {
    const calls = mockFetch((call) => {
      if (call.method === "POST") return json({ ...base, title: "New case" }, 201);
      if (isEmptyList(call.url)) return json(noSources);
      if (call.url.startsWith("/api/cases/")) return json({ ...base, title: "New case" });
      return json({ items: [], total: 0, limit: 50, offset: 0 });
    });
    renderAt("/");

    fireEvent.click(await screen.findByRole("button", { name: "New case" }));
    const submit = screen.getByRole("button", { name: "Create case" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true); // title is required

    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "  New case  " } });
    fireEvent.change(screen.getByLabelText(/Objective/), { target: { value: "   " } });
    fireEvent.click(submit);

    expect(await screen.findByRole("heading", { name: "New case" })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ title: "New case", description: null, objective: null, scope: null });
  });
});

describe("CaseDetailPage", () => {
  it("shows an archived case as read-only with a reopen action", async () => {
    mockFetch((call) =>
      isEmptyList(call.url)
        ? json(noSources)
        : json({ ...base, status: "archived", archived_at: "2026-11-10T12:00:00Z" }),
    );

    renderAt(`/cases/${base.id}`);

    expect(await screen.findByText(/archived and read-only/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.getByRole("button", { name: "Reopen" })).toBeTruthy();
  });

  it("archives an active case", async () => {
    const calls = mockFetch((call) => {
      if (call.method === "POST") {
        return json({ ...base, status: "archived", archived_at: "2026-11-10T12:00:00Z" });
      }
      return isEmptyList(call.url) ? json(noSources) : json(base);
    });
    renderAt(`/cases/${base.id}`);

    fireEvent.click(await screen.findByRole("button", { name: "Archive" }));

    expect(await screen.findByRole("button", { name: "Reopen" })).toBeTruthy();
    // The page's panels load their lists in parallel, so the archive call need not be last.
    expect(calls.some((c) => c.method === "POST" && c.url === `/api/cases/${base.id}/archive`)).toBe(true);
  });

  it("reports an unknown case", async () => {
    mockFetch(() => json({ error: { code: "case_not_found", message: "Case not found." } }, 404));

    renderAt(`/cases/${base.id}`);

    expect(await screen.findByText("This case does not exist.")).toBeTruthy();
  });
});
