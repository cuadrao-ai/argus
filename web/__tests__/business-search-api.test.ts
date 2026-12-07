import { afterEach, beforeEach, describe, expect, test } from "bun:test";

import { liveBusinessDataSource } from "@/components/business-app/business-data";
import {
  addBusinessSearchRecent,
  clearBusinessSearchRecents,
  listBusinessSearchRecents,
  removeBusinessSearchRecent,
  searchBusiness,
} from "@/lib/business-search-api";

type Call = { url: string; method: string; body: unknown; signal?: AbortSignal | null };
type Reply = { status: number; body?: unknown; headers?: Record<string, string> };

function respond(...replies: Reply[]): Call[] {
  const calls: Call[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ signal: init?.signal, url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
    const reply = replies.shift();
    if (!reply) throw new Error("Unexpected request");
    if (reply.body === undefined) return new Response(null, { status: reply.status, headers: reply.headers });
    return new Response(JSON.stringify(reply.body), { status: reply.status, headers: { "Content-Type": "application/json", ...reply.headers } });
  }) as typeof fetch;
  return calls;
}

const params = (call: Call) => Object.fromEntries(new URL(call.url).searchParams);

describe("Business search client", () => {
  const originalFetch = globalThis.fetch;
  const originalMockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  beforeEach(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; });
  afterEach(() => {
    globalThis.fetch = originalFetch;
    if (originalMockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
    else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMockAuth;
  });

  test("grouped search sends only q and forwards cancellation", async () => {
    const controller = new AbortController();
    const groups = [{ kind: "documents", total: 23, rows: [{ id: "r1" }] }];
    const calls = respond({ status: 200, body: { groups } });
    const reply = await searchBusiness("peña", controller.signal);
    expect(params(calls[0])).toEqual({ q: "peña" });
    expect(calls[0].signal === controller.signal).toBe(true);
    expect(reply).toEqual({ groups });
  });

  test("Bandeja asks the server for only its palette kinds", async () => {
    const calls = respond({ status: 200, body: { groups: [] } });
    await liveBusinessDataSource.search("peña", undefined, "bandeja");
    expect(params(calls[0])).toEqual({ q: "peña", scope: "bandeja" });
  });

  test("the query goes as typed; the server reads grouped amounts like 3,450", async () => {
    const calls = respond({ status: 200, body: { groups: [] } }, { status: 200, body: { groups: [] } });
    await searchBusiness("RD$ 3,450");
    await liveBusinessDataSource.search("3,450.00");
    expect(calls.map(params)).toEqual([{ q: "RD$ 3,450" }, { q: "3,450.00" }]);
  });

  test("recents list, add, remove and clear use the recents routes, and empty answers do not break", async () => {
    const calls = respond(
      { status: 200, body: { items: [{ id: "r1", q: "ferretería", searched_at: "2026-10-01T10:00:00Z" }, { nope: true }] } },
      { status: 201, body: {}, headers: { "content-length": "0" } },
      { status: 201 },
      { status: 204 },
      { status: 204 },
    );
    expect(await listBusinessSearchRecents()).toEqual([{ id: "r1", q: "ferretería", searched_at: "2026-10-01T10:00:00Z" }]);
    await addBusinessSearchRecent("peña");
    await addBusinessSearchRecent("peña");
    await removeBusinessSearchRecent("r 1");
    await clearBusinessSearchRecents();
    expect(calls.map((call) => [call.method, new URL(call.url).pathname.replace(/^.*\/business/, "/business"), call.body])).toEqual([
      ["GET", "/business/search/recents", null],
      ["POST", "/business/search/recents", { q: "peña" }],
      ["POST", "/business/search/recents", { q: "peña" }],
      ["DELETE", "/business/search/recents/r%201", null],
      ["DELETE", "/business/search/recents", null],
    ]);
  });

  test("a backend without the recents routes answers 404 and the call rejects for the caller to degrade", async () => {
    respond({ status: 404, body: { detail: "Not Found" } });
    const error = await listBusinessSearchRecents().catch((failure) => failure);
    expect((error as { status: number }).status).toBe(404);
  });
});
