import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import App from "../App";
import type { Case } from "../api/cases";
import { json, mockFetch } from "../test/fetchMock";

const kase: Case = {
  id: "11111111-1111-4111-8111-111111111111",
  title: "Kasus Peretasan 2026",
  description: null,
  objective: "Siapa yang dirugikan?",
  scope: null,
  status: "active",
  created_at: "2026-11-17T10:00:00Z",
  updated_at: "2026-11-17T11:00:00Z",
  archived_at: null,
};
const health = { status: "ok", service: "korpus-backend", version: "0.1.0" };
const empty = { items: [], total: 0, limit: 200, offset: 0 };
const generation = {
  ready: true,
  next_provider: "groq",
  next_model: "openai/gpt-oss-120b",
  providers: [
    { name: "groq", label: "Groq", model: "openai/gpt-oss-120b", local: false, ready: true, resting_s: null, rest_code: null, problems: [] },
    { name: "ollama", label: "Ollama", model: "gemma3:4b", local: true, ready: true, resting_s: null, rest_code: null, problems: [] },
  ],
  without_key: ["gemini"],
  problems: [],
};
const providers = {
  items: [
    {
      name: "wikidata",
      label: "Wikidata",
      adapter: "wikidata/0.1",
      sends_to: "www.wikidata.org",
      cooling_down_s: 0,
      searches: 3,
      last_success_at: "2026-11-26T10:00:00Z",
      last_failure_at: "2026-11-26T09:00:00Z",
      last_error_code: "provider_rate_limited",
    },
    {
      name: "rdap",
      label: "RDAP",
      adapter: "rdap/0.1",
      sends_to: "rdap.org",
      cooling_down_s: 12.5,
      searches: 0,
      last_success_at: null,
      last_failure_at: null,
      last_error_code: null,
    },
  ],
};
const embedding = {
  ready: true,
  ollama_url: "http://127.0.0.1:11434",
  model: "bge-m3",
  installed_name: "bge-m3:latest",
  model_digest: "d",
  configured_dimension: 1024,
  model_dimension: 1024,
  column_dimension: 1024,
  last_verified_dimension: null,
  problems: [],
};

function serve(overrides: { cases?: () => Response } = {}) {
  return mockFetch((call) => {
    if (call.url === "/api/health") return json(health);
    if (call.url.includes("/system/generation")) return json(generation);
    if (call.url.includes("/system/embedding")) return json(embedding);
    if (call.url === "/api/discovery/providers") return json(providers);
    if (call.url.startsWith("/api/cases?")) {
      return overrides.cases ? overrides.cases() : json({ items: [kase], total: 1, limit: 50, offset: 0 });
    }
    if (/\/(sources|feeds|inquiries|discovery\/searches)\?/.test(call.url)) return json(empty);
    if (call.url.startsWith(`/api/cases/${kase.id}`)) return json(kase);
    return json({ error: { code: "not_found", message: "No." } }, 404);
  });
}

function renderApp(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

afterEach(() => {
  document.documentElement.removeAttribute("data-theme");
  localStorage.clear();
});

describe("Console frame", () => {
  it("lists cases in the sidebar, marks the open one, and shows the connection", async () => {
    serve();
    renderApp(`/cases/${kase.id}`);

    const list = within(await screen.findByRole("navigation", { name: "Case list" }));
    const link = await list.findByRole("link", { name: /Kasus Peretasan 2026/ });
    expect(link.className).toContain("case-link--active");
    expect(await screen.findByText("Connected")).toBeTruthy();
  });

  it("filters the sidebar and toggles it with Ctrl+B", async () => {
    serve();
    renderApp("/");

    const search = await screen.findByRole("searchbox", { name: "Search cases" });
    fireEvent.change(search, { target: { value: "banjir" } });
    expect(await screen.findByText("No case matches.")).toBeTruthy();

    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(screen.queryByRole("navigation", { name: "Case list" })).toBeNull();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(await screen.findByRole("navigation", { name: "Case list" })).toBeTruthy();
  });

  it("says when the backend answers but the database does not", async () => {
    serve({ cases: () => json({ error: { code: "database_unavailable", message: "Down." } }, 503) });
    renderApp("/system");

    expect(await screen.findByText("Database unreachable")).toBeTruthy();
  });

  it("switches to the light theme and remembers it", async () => {
    serve();
    renderApp("/");

    fireEvent.click(await screen.findByRole("button", { name: "Use light theme" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(localStorage.getItem("korpus-theme")).toBe("light");
  });

  it("opens the new-case form from the rail", async () => {
    serve();
    renderApp("/");

    const rail = within(await screen.findByRole("navigation", { name: "Main" }));
    fireEvent.click(rail.getByRole("button", { name: "New case" }));
    expect(await screen.findByRole("button", { name: "Create case" })).toBeTruthy();
  });
});

describe("Overview", () => {
  it("explains the flow from case to cited answer", async () => {
    serve();
    renderApp("/");

    const flow = within(await screen.findByRole("list", { name: "How Korpus works" }));
    expect(flow.getAllByRole("listitem").map((li) => li.querySelector("h3")?.textContent)).toEqual([
      "Create a case",
      "Add sources",
      "Korpus processes them",
      "Ask questions",
    ]);
  });
});

describe("Case workflow", () => {
  it("numbers the steps and points to the next one", async () => {
    serve();
    renderApp(`/cases/${kase.id}`);

    await screen.findByRole("tab", { name: "Ask 0" }); // counts arrive with the panels
    const steps = within(screen.getByRole("tablist", { name: "Case workflow" })).getAllByRole("tab");
    expect(steps.map((s) => s.getAttribute("aria-label"))).toEqual([
      "Sources 0",
      "Discover 0",
      "Feeds 0",
      "Ask 0",
    ]);
    expect((await screen.findByRole("note")).textContent).toContain("Add your first source below");
    // "Add material" belongs to the Sources step, not to Ask.
    fireEvent.click(steps[3] as HTMLElement);
    const ask = document.getElementById("panel-ask") as HTMLElement;
    expect(within(ask).queryByRole("heading", { name: "Add material" })).toBeNull();
    const sources = document.getElementById("panel-sources") as HTMLElement;
    expect(within(sources).getByRole("heading", { name: "Add material", hidden: true })).toBeTruthy();
  });
});

describe("System page", () => {
  it("shows every dependency and the order of the answering models", async () => {
    serve();
    renderApp("/system");

    expect(await screen.findByRole("heading", { name: "System status" })).toBeTruthy();
    expect(await screen.findByText("Reachable · 1 active cases")).toBeTruthy();
    expect(await screen.findByText("bge-m3:latest · 1024 dimensions")).toBeTruthy();
    const chain = await screen.findAllByRole("listitem");
    const text = chain.map((li) => li.textContent).join(" | ");
    expect(text).toContain("Groq · openai/gpt-oss-120bcloudAnswers the next question");
    expect(text).toContain("gemma3:4b (this computer)Ready");
    expect(screen.getByText(/no API key in .env: gemini/)).toBeTruthy();
  });

  it("lists the discovery providers, where they send queries, and their record", async () => {
    serve();
    renderApp("/system");

    const list = within(await screen.findByRole("list", { name: "Discovery providers" }));
    const [wikidata, rdap] = list.getAllByRole("listitem");
    expect(wikidata?.textContent).toContain("Wikidata · sends to www.wikidata.org");
    expect(wikidata?.textContent).toContain("3 searches");
    expect(wikidata?.textContent).toContain("last failure");
    expect(wikidata?.textContent).toContain("The provider asked Korpus to slow down");
    expect(rdap?.textContent).toContain("RDAP · sends to rdap.org");
    expect(rdap?.textContent).toContain("Paused 13 s at the provider's request");
  });
});
