import { afterEach, describe, expect, it, vi } from "vitest";
import { onRequest } from "../functions/api/[[path]]";

describe("Pages API proxy", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("enables edge caching only for versioned public GET tiles", async () => {
    const fetchMock = vi.fn<(request: Request, init?: RequestInit) => Promise<Response>>().mockResolvedValue(new Response("ok"));
    vi.stubGlobal("fetch", fetchMock);
    const env = { API_ORIGIN: "https://origin.example" };
    await onRequest({ request: new Request("https://example.com/api/tiles/v7/forecast/current/forecast/1/10/1/1.png"), env });
    expect(fetchMock.mock.calls[0][1]).toEqual({ cf: { cacheEverything: true, cacheTtlByStatus: { "300-599": -1 } } });
    await onRequest({ request: new Request("https://example.com/api/admin/preview/tiles/10/1/1.png"), env });
    expect(fetchMock.mock.calls[1]).toHaveLength(1);
    await onRequest({ request: new Request("https://example.com/api/tiles/forecast/1/10/1/1.png"), env });
    expect(fetchMock.mock.calls[2]).toHaveLength(1);
  });
});
