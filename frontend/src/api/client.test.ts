import { describe, expect, it, vi } from "vitest";

import { json, mockFetch } from "../test/fetchMock";
import { ApiError, apiRequest } from "./client";

describe("apiRequest", () => {
  it("sends the client header and JSON body under /api", async () => {
    const calls = mockFetch(() => json({ ok: true }));

    await apiRequest("/cases", { method: "POST", body: { title: "x" } });

    expect(calls).toHaveLength(1);
    expect(calls[0]?.url).toBe("/api/cases");
    expect(calls[0]?.method).toBe("POST");
    expect(calls[0]?.headers["x-korpus-client"]).toBe("web");
    expect(calls[0]?.headers["content-type"]).toBe("application/json");
    expect(calls[0]?.body).toEqual({ title: "x" });
  });

  it("encodes query parameters and skips undefined ones", async () => {
    const calls = mockFetch(() => json({}));

    await apiRequest("/cases", { query: { status: "all", limit: 10, offset: undefined } });

    expect(calls[0]?.url).toBe("/api/cases?status=all&limit=10");
  });

  it("turns the API error body into an ApiError", async () => {
    mockFetch(() => json({ error: { code: "case_archived", message: "Read-only." } }, 409));

    const error = await apiRequest("/cases/1").catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 409, code: "case_archived", message: "Read-only." });
  });

  it("maps a non-JSON proxy 502 to backend_unreachable", async () => {
    mockFetch(() => new Response("Bad Gateway", { status: 502 }));

    await expect(apiRequest("/cases")).rejects.toMatchObject({ code: "backend_unreachable" });
  });

  it("maps a network failure to network_error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(apiRequest("/cases")).rejects.toMatchObject({ code: "network_error", status: 0 });
  });
});
