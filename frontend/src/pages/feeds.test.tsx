import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Feed } from "../api/feeds";
import type { Job } from "../api/sources";
import { json, mockFetch } from "../test/fetchMock";
import { CaseMaterial } from "../test/harness";

const caseId = "11111111-1111-4111-8111-111111111111";
const feedId = "33333333-3333-4333-8333-333333333333";
const FEED_URL = "https://kabar.example.org/rss/nasional.xml";

const job = (status: Job["status"]): Job => ({
  id: "44444444-4444-4444-8444-444444444444",
  kind: "poll_feed",
  status,
  attempts: status === "queued" ? 0 : 1,
  max_attempts: 3,
  next_attempt_at: "2026-11-13T10:00:00Z",
  error_code: null,
  error_detail: null,
  created_at: "2026-11-13T10:00:00Z",
  started_at: null,
  finished_at: null,
});

const fresh: Feed = {
  id: feedId,
  case_id: caseId,
  submitted_url: FEED_URL,
  canonical_url: FEED_URL,
  final_url: null,
  title: null,
  site_url: null,
  status: "active",
  last_polled_at: null,
  last_success_at: null,
  last_new_items: null,
  last_seen_items: null,
  error_code: null,
  error_detail: null,
  created_at: "2026-11-13T10:00:00Z",
  updated_at: "2026-11-13T10:00:00Z",
  source_count: 0,
  latest_job: job("queued"),
};

const polled: Feed = {
  ...fresh,
  title: "Kabar Contoh - Nasional",
  final_url: FEED_URL,
  site_url: "https://kabar.example.org/",
  last_polled_at: "2026-11-13T10:00:01Z",
  last_success_at: "2026-11-13T10:00:02Z",
  last_new_items: 12,
  last_seen_items: 20,
  source_count: 12,
  latest_job: job("succeeded"),
};

const page = (items: Feed[]) => ({ items, total: items.length, limit: 200, offset: 0 });

function renderSection(archived = false, onSourcesChanged = () => {}) {
  return render(
    <CaseMaterial
      caseId={caseId}
      list="feeds"
      kind="feed"
      archived={archived}
      onSourcesChanged={onSourcesChanged}
    />,
  );
}

afterEach(() => {
  vi.useRealTimers();
});

describe("Feeds", () => {
  it("adds a feed and shows it", async () => {
    let added = false;
    const calls = mockFetch((call) => {
      if (call.method === "POST") {
        added = true;
        return json({ feed: fresh, duplicate: false }, 202);
      }
      return json(page(added ? [polled] : []));
    });
    renderSection();
    expect(await screen.findByText(/No feeds yet/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Add an RSS or Atom feed"), {
      target: { value: ` ${FEED_URL} ` },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add feed" }));

    expect(await screen.findByText("Kabar Contoh - Nasional")).toBeTruthy();
    expect(screen.getByText(FEED_URL)).toBeTruthy();
    expect(screen.getByText("Last poll: 12 new sources from 20 entries")).toBeTruthy();
    expect(screen.getByText("12 sources in this case")).toBeTruthy();
    expect(screen.getByText("Active")).toBeTruthy();
    const post = calls.find((c) => c.method === "POST");
    expect(post?.url).toBe(`/api/cases/${caseId}/feeds`);
    expect(post?.body).toEqual({ url: FEED_URL });
    expect(post?.headers["x-korpus-client"]).toBeTruthy();
  });

  it("explains a refused address and a duplicate", async () => {
    let attempt = 0;
    mockFetch((call) => {
      if (call.method !== "POST") return json(page([polled]));
      attempt += 1;
      return attempt === 1
        ? json(
            {
              error: {
                code: "url_not_allowed",
                message: "Private, local, and reserved addresses are not allowed.",
                details: { reason: "host" },
              },
            },
            422,
          )
        : json({ feed: polled, duplicate: true });
    });
    renderSection();
    const input = await screen.findByLabelText("Add an RSS or Atom feed");

    fireEvent.change(input, { target: { value: "http://10.0.0.5/rss" } });
    fireEvent.click(screen.getByRole("button", { name: "Add feed" }));
    expect(
      await screen.findByText("Local, private, and reserved addresses cannot be fetched."),
    ).toBeTruthy();

    fireEvent.change(input, { target: { value: FEED_URL } });
    fireEvent.click(screen.getByRole("button", { name: "Add feed" }));
    expect(
      await screen.findByText("This feed is already in the case: Kabar Contoh - Nasional"),
    ).toBeTruthy();
  });

  it("polls on request and tells the sources list when the poll is done", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const onSourcesChanged = vi.fn();
    let state: Feed = polled;
    const calls = mockFetch((call) => {
      if (call.method === "POST") {
        state = { ...polled, latest_job: job("running") };
        return json(state, 202);
      }
      return json(page([state]));
    });
    renderSection(false, onSourcesChanged);

    fireEvent.click(await screen.findByRole("button", { name: "Poll now" }));

    expect(await screen.findByText("Polling")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Poll now" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
    expect(calls.find((c) => c.method === "POST")?.url).toBe(`/api/feeds/${feedId}/poll`);
    expect(onSourcesChanged).not.toHaveBeenCalled();

    state = { ...polled, last_new_items: 3, source_count: 15 };
    await act(() => vi.advanceTimersByTimeAsync(2100));

    expect(await screen.findByText("Last poll: 3 new sources from 20 entries")).toBeTruthy();
    expect(onSourcesChanged).toHaveBeenCalledTimes(1);
    const settled = calls.length;
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(calls.length).toBe(settled);
  });

  it("shows why the last poll failed", async () => {
    mockFetch(() =>
      json(
        page([
          {
            ...fresh,
            status: "failed",
            error_code: "unsupported_content_type",
            error_detail: "This address serves a web page, not an RSS or Atom feed.",
            latest_job: { ...job("failed"), error_code: "unsupported_content_type" },
          },
        ]),
      ),
    );
    renderSection();

    const problem = await screen.findByRole("alert");
    expect(problem.textContent).toContain("Last poll failed: This kind of content is not supported");
    expect(problem.textContent).toContain(
      "This address serves a web page, not an RSS or Atom feed.",
    );
    expect(problem.textContent).toContain("unsupported_content_type");
    expect(screen.getByText("Failed")).toBeTruthy();
    expect(screen.queryByText("Not polled yet")).toBeNull();
  });

  it("is read-only in an archived case", async () => {
    mockFetch(() => json(page([polled])));
    renderSection(true);

    expect(await screen.findByText("Kabar Contoh - Nasional")).toBeTruthy();
    expect(screen.queryByLabelText("Add an RSS or Atom feed")).toBeNull();
    expect(screen.queryByRole("button", { name: "Poll now" })).toBeNull();
  });
});
