import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import type { DiscoveryResult, DiscoverySearch, DiscoverySearchDetail } from "../api/discovery";
import { DiscoverPanel } from "../components/DiscoverPanel";
import { type Call, json, mockFetch } from "../test/fetchMock";

const caseId = "11111111-1111-4111-8111-111111111111";
const searchId = "55555555-5555-4555-8555-555555555555";
const sourceId = "22222222-2222-4222-8222-222222222222";

const result = (n: number, fields: Partial<DiscoveryResult> = {}): DiscoveryResult => ({
  id: `66666666-6666-4666-8666-66666666666${n}`,
  rank: n,
  external_id: `Q${n}`,
  url: `https://www.wikidata.org/wiki/Q${n}`,
  title: "Joko Widodo",
  details: { language: "id" },
  source_id: null,
  ...fields,
});

const summary: DiscoverySearch = {
  id: searchId,
  case_id: caseId,
  provider: "wikidata",
  adapter: "wikidata/0.1",
  query: "Joko Widodo",
  params: { language: "id" },
  status: "succeeded",
  error_code: null,
  error_detail: null,
  result_count: 2,
  created_at: "2026-11-26T10:00:00Z",
  started_at: "2026-11-26T10:00:00Z",
  finished_at: "2026-11-26T10:00:01Z",
};

const detail = (results: DiscoveryResult[]): DiscoverySearchDetail => ({
  ...summary,
  result_count: results.length,
  results,
});

const found = detail([
  result(1, { details: { language: "id", description: "Presiden Indonesia ke-7" } }),
  result(2, { details: { language: "id", description: "Indonesian politician (born 1961)" } }),
]);

function renderPanel(archived = false, onSourcesChanged = () => {}) {
  return render(
    <MemoryRouter>
      <DiscoverPanel caseId={caseId} archived={archived} onSourcesChanged={onSourcesChanged} />
    </MemoryRouter>,
  );
}

function list(items: DiscoverySearch[]) {
  return json({ items, total: items.length, limit: 50, offset: 0 });
}

describe("Discover", () => {
  it("searches Wikidata and says where the query goes", async () => {
    let searched = false;
    const calls = mockFetch((call: Call) => {
      if (call.method === "POST") {
        searched = true;
        return json(found, 201);
      }
      if (call.url.includes("/discovery/searches?")) return list(searched ? [summary] : []);
      return json({ error: { code: "not_found", message: "No." } }, 404);
    });
    renderPanel();

    expect(screen.getByText(/sent to Wikidata \(www\.wikidata\.org\)/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Look up an organization/), {
      target: { value: "  Joko Widodo " },
    });
    fireEvent.change(screen.getByLabelText("Search language"), { target: { value: "en" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    const results = within(await screen.findByRole("region", { name: "Search results" }));
    expect(results.getByText("Presiden Indonesia ke-7")).toBeTruthy();
    expect(results.getByText("Indonesian politician (born 1961)")).toBeTruthy();
    const link = results.getByRole("link", { name: "Q1" });
    expect(link.getAttribute("href")).toBe("https://www.wikidata.org/wiki/Q1");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");

    const post = calls.find((c) => c.method === "POST");
    expect(post?.url).toBe(`/api/cases/${caseId}/discovery/searches`);
    expect(post?.body).toEqual({ provider: "wikidata", query: "Joko Widodo", params: { language: "en" } });
    // The search history (collection log) shows the new search.
    expect(await screen.findByRole("region", { name: "Search history" })).toBeTruthy();
  });

  it("adds a result to the case and then links to the source", async () => {
    let added = false;
    const onSourcesChanged = vi.fn();
    const calls = mockFetch((call: Call) => {
      if (call.url.endsWith("/add")) {
        added = true;
        return json({ source: { id: sourceId }, duplicate: false }, 202);
      }
      if (call.url === `/api/discovery/searches/${searchId}`) {
        return json(added ? detail([{ ...found.results[0]!, source_id: sourceId }, found.results[1]!]) : found);
      }
      if (call.url.includes("/discovery/searches?")) return list([summary]);
      return json({ error: { code: "not_found", message: "No." } }, 404);
    });
    renderPanel(false, onSourcesChanged);

    fireEvent.click(await screen.findByRole("button", { name: "Show" }));
    const results = within(await screen.findByRole("region", { name: "Search results" }));
    fireEvent.click(results.getAllByRole("button", { name: "Add to case" })[0] as HTMLElement);

    const inCase = await results.findByRole("link", { name: "In this case" });
    expect(inCase.getAttribute("href")).toBe(`/cases/${caseId}/sources/${sourceId}`);
    expect(results.getAllByRole("button", { name: "Add to case" })).toHaveLength(1);
    expect(calls.some((c) => c.method === "POST" && c.url === `/api/discovery/results/${found.results[0]!.id}/add`)).toBe(true);
    expect(onSourcesChanged).toHaveBeenCalledTimes(1);
  });

  it("shows a failed search in plain language", async () => {
    const failed = {
      ...detail([]),
      status: "failed" as const,
      error_code: "provider_rate_limited",
      error_detail: "Waiting for a lagged server.",
      result_count: null,
    };
    mockFetch((call: Call) => {
      if (call.method === "POST") return json(failed, 201);
      if (call.url.includes("/discovery/searches?")) return list([]);
      return json({ error: { code: "not_found", message: "No." } }, 404);
    });
    renderPanel();
    fireEvent.change(screen.getByLabelText(/Look up an organization/), { target: { value: "Pertamina" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The search failed: The provider asked Korpus to slow down");
    expect(alert.textContent).toContain("Waiting for a lagged server.");
  });

  it("is read-only in an archived case", async () => {
    mockFetch((call: Call) => {
      if (call.url.includes("/discovery/searches?")) return list([summary]);
      if (call.url === `/api/discovery/searches/${searchId}`) return json(found);
      return json({ error: { code: "not_found", message: "No." } }, 404);
    });
    renderPanel(true);
    fireEvent.click(await screen.findByRole("button", { name: "Show" }));
    await screen.findByRole("region", { name: "Search results" });
    expect(screen.queryByLabelText(/Look up an organization/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Add to case" })).toBeNull();
  });
});

describe("Discover: domains and networks (RDAP)", () => {
  const rdapSearch: DiscoverySearchDetail = {
    ...summary,
    id: "77777777-7777-4777-8777-777777777777",
    provider: "rdap",
    adapter: "rdap/0.1",
    query: "https://www.kompas.co.id/read/berita",
    params: {},
    result_count: 1,
    results: [
      {
        id: "88888888-8888-4888-8888-888888888888",
        rank: 1,
        external_id: "kompas.co.id",
        url: "https://rdap.org/domain/kompas.co.id",
        title: "kompas.co.id",
        details: {
          kind: "domain",
          registrar: "PT Jetcoms Netindo",
          nameservers: 4,
          registration: "1998-01-01",
          expiration: "2029-09-01",
        },
        source_id: null,
      },
    ],
  };

  it("looks up a domain and explains what is sent", async () => {
    const calls = mockFetch((call: Call) => {
      if (call.method === "POST") return json(rdapSearch, 201);
      if (call.url.includes("/discovery/searches?")) return list([]);
      return json({ error: { code: "not_found", message: "No." } }, 404);
    });
    renderPanel();

    fireEvent.click(screen.getByRole("tab", { name: "Domains & networks" }));
    expect(screen.getByText(/Only the domain name or address is sent/)).toBeTruthy();
    expect(screen.queryByLabelText("Search language")).toBeNull();
    fireEvent.change(screen.getByLabelText(/Look up who registered a domain/), {
      target: { value: "https://www.kompas.co.id/read/berita" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Look up" }));

    const results = within(await screen.findByRole("region", { name: "Search results" }));
    expect(results.getByText("kompas.co.id")).toBeTruthy();
    expect(results.getByText("Registrar PT Jetcoms Netindo")).toBeTruthy();
    expect(results.getByText("Registered 1998-01-01")).toBeTruthy();
    expect(results.getByText("4 name servers")).toBeTruthy();
    expect(results.queryByRole("link", { name: "kompas.co.id" })).toBeNull(); // no outbound link
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ provider: "rdap", query: "https://www.kompas.co.id/read/berita" });
  });

  it("counts the searches of every provider for the step label", async () => {
    const onCount = vi.fn();
    mockFetch((call: Call) => {
      if (call.url.includes("provider=wikidata")) return list([summary]);
      if (call.url.includes("provider=rdap")) return list([summary, summary]);
      if (call.url.includes("provider=gdelt")) return list([summary, summary, summary]);
      return json({ error: { code: "not_found", message: "No." } }, 404);
    });
    render(
      <MemoryRouter>
        <DiscoverPanel caseId={caseId} archived={false} onSourcesChanged={() => {}} onCount={onCount} />
      </MemoryRouter>,
    );
    await vi.waitFor(() => expect(onCount).toHaveBeenCalledWith(6));
  });
});

describe("Discover: news (GDELT)", () => {
  const queued: DiscoverySearchDetail = {
    ...summary,
    id: "99999999-9999-4999-8999-999999999999",
    provider: "gdelt",
    adapter: "gdelt/0.1",
    query: "flood relief Jakarta",
    params: { timespan: "3d", language: "indonesian", country: "indonesia", max_records: 50, sort: "date" },
    status: "queued",
    result_count: null,
    started_at: null,
    finished_at: null,
    attempts: 0,
    max_attempts: 4,
    next_attempt_at: null,
    results: [],
  };
  const answered: DiscoverySearchDetail = {
    ...queued,
    status: "succeeded",
    result_count: 1,
    attempts: 1,
    results: [
      {
        id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        rank: 1,
        external_id: "https://news.example.co.id/banjir",
        url: "https://news.example.co.id/banjir",
        title: "Banjir Jakarta meluas",
        details: {
          domain: "news.example.co.id",
          language: "Indonesian",
          sourcecountry: "Indonesia",
          seen_by_gdelt: "2026-11-24T06:30:00Z",
        },
        source_id: null,
      },
    ],
  };

  it("sends English keywords with the filters and follows the search until it is answered", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let polls = 0;
      const calls = mockFetch((call: Call) => {
        if (call.method === "POST") return json(queued, 201);
        if (call.url === `/api/discovery/searches/${queued.id}`) {
          polls += 1;
          return json(answered);
        }
        if (call.url.includes("/discovery/searches?")) return list([]);
        return json({ error: { code: "not_found", message: "No." } }, 404);
      });
      renderPanel();

      fireEvent.click(screen.getByRole("tab", { name: "News" }));
      expect(screen.getByRole("link", { name: "the GDELT Project" }).getAttribute("rel")).toBe("noopener noreferrer");
      fireEvent.change(screen.getByLabelText(/Search recent news worldwide/), {
        target: { value: "flood relief Jakarta" },
      });
      fireEvent.change(screen.getByLabelText("Period"), { target: { value: "3d" } });
      fireEvent.change(screen.getByLabelText("Source language"), { target: { value: "indonesian" } });
      fireEvent.change(screen.getByLabelText("Source country"), { target: { value: "indonesia" } });
      fireEvent.click(screen.getByRole("button", { name: "Search news" }));

      // No attempt yet, so no "(attempt …)" part.
      expect(await screen.findByText(/Waiting for its turn\. Searches are sent one at a time/)).toBeTruthy();
      const post = calls.find((c) => c.method === "POST");
      expect(post?.body).toEqual({
        provider: "gdelt",
        query: "flood relief Jakarta",
        params: { timespan: "3d", language: "indonesian", country: "indonesia", max_records: 50, sort: "date" },
      });

      await vi.advanceTimersByTimeAsync(3500);
      const results = within(await screen.findByRole("region", { name: "Search results" }));
      expect(await results.findByText("Banjir Jakarta meluas")).toBeTruthy();
      expect(results.getByText(/seen by GDELT/).getAttribute("title")).toBe(
        "When GDELT saw the article; not its publication date",
      );
      expect(results.getByRole("link", { name: "Open the article" }).getAttribute("href")).toBe(
        "https://news.example.co.id/banjir",
      );
      expect(polls).toBeGreaterThanOrEqual(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("says when a refused search is tried again", async () => {
    const waiting = {
      ...queued,
      attempts: 1,
      error_code: "provider_rate_limited",
      error_detail: "GDELT asked Korpus to slow down.",
      next_attempt_at: "2026-11-27T05:00:00Z",
    };
    mockFetch((call: Call) => {
      if (call.method === "POST") return json(waiting, 201);
      if (call.url.includes("/discovery/searches?")) return list([]);
      if (call.url === `/api/discovery/searches/${queued.id}`) return json(waiting);
      return json({ error: { code: "not_found", message: "No." } }, 404);
    });
    renderPanel();
    fireEvent.click(screen.getByRole("tab", { name: "News" }));
    fireEvent.change(screen.getByLabelText(/Search recent news worldwide/), { target: { value: "flood" } });
    fireEvent.click(screen.getByRole("button", { name: "Search news" }));

    const note = await screen.findByText(/GDELT is refusing requests right now/);
    expect(note.textContent).toContain("The provider asked Korpus to slow down");
    expect(note.textContent).toContain("(attempt 1 of 4)");
    expect(note.querySelector("time")?.getAttribute("datetime")).toBe("2026-11-27T05:00:00Z");
  });
});
