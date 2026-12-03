import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessDataSource } from "@/components/business-app/business-data";
import { apiFetch } from "@/lib/argus-api-transport";
import { invalidateBrowserAuth } from "@/lib/browser-auth-generation";
import { getBusinessActivity } from "@/lib/business-activity-api";
import * as api from "@/lib/business-api";
import { listInvoices } from "@/lib/business-invoices-api";
import { getBusinessNotices } from "@/lib/business-notifications";
import { businessSettingsRequest } from "@/lib/business-profile-api";
import { leaveSession } from "@/lib/logout-flow";
import { listBusinessReportViews } from "@/lib/business-reports-api";
import { businessScope, createReadCache, readKey } from "@/lib/read-cache";

const WEB = `${import.meta.dir}/..`;
const SIGN_IN = "/?return_to=%2Fbiz%3Fview%3Dregistros&auth=login&notice=session_ended";
const original = { fetch: globalThis.fetch, mockAuth: process.env.NEXT_PUBLIC_MOCK_AUTH, upload: globalThis.XMLHttpRequest };

/** What the stand-in server answers every request with, and the requests it has not answered yet. */
const server = { status: 401, hold: false, waiting: [] as (() => void)[] };
const answer = () => Response.json({ code: "unknown" }, { status: server.status });
const navigations: string[] = [];

class UploadWithProgress {
  upload: { onprogress?: unknown } = {};
  status = 0;
  responseText = "{}";
  onload?: () => void;
  withCredentials = false;
  open() {}
  setRequestHeader() {}
  getResponseHeader() { return null; }
  send() {
    const finish = () => { this.status = server.status; this.onload?.(); };
    if (server.hold) server.waiting.push(finish); else queueMicrotask(finish);
  }
}

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz?view=registros" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
});
beforeEach(() => {
  Object.assign(server, { status: 401, hold: false, waiting: [] });
  navigations.length = 0;
  window.location.replace = (url: string | URL) => void navigations.push(String(url));
  globalThis.XMLHttpRequest = UploadWithProgress as unknown as typeof XMLHttpRequest;
  globalThis.fetch = (() => server.hold
    ? new Promise<Response>(resolve => { server.waiting.push(() => resolve(answer())); })
    : Promise.resolve(answer())) as unknown as typeof fetch;
});
afterEach(() => { globalThis.fetch = original.fetch; globalThis.XMLHttpRequest = original.upload; });
afterAll(async () => {
  if (original.mockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = original.mockAuth;
  await GlobalRegistrator.unregister();
});

const turn = () => new Promise(resolve => setTimeout(resolve, 0));

const scope = { userId: "owner", businessId: "9b0c3d2e-5a41-4f6e-8d7c-1a2b3c4d5e6f", grantId: null };
const file = new File(["receipt"], "receipt.pdf", { type: "application/pdf" });
/** One request through every way a Business request leaves the browser. */
const REQUESTS: [string, () => Promise<unknown>][] = [
  ["the workspace", () => api.getBusinessWorkspace("es-419")],
  ["the month", () => api.getBusinessOverview("2026-11-01", "2026-11-30")],
  ["the Bandeja list", () => api.getBusinessReceiptPage("inbox")],
  ["the change check", () => api.getBusinessReceiptChanges("list-1")],
  ["the activity", () => getBusinessActivity(null)],
  ["the bell", () => getBusinessNotices()],
  ["Registros", () => listBusinessReportViews(scope)],
  ["the invoices", () => listInvoices(scope, { page: 1, page_size: 25, search: "" })],
  ["Ajustes", () => businessSettingsRequest("/business/access")],
  ["a receipt's file", () => api.fetchBusinessReceiptSource("r1")],
  ["an export", () => api.fetchBusinessExport("2026-11-01", "2026-11-30")],
  ["a note", () => api.captureBusinessNote({ text: "Pago de luz" }, "note-key")],
  ["the access line", () => api.markBusinessAccessSeen("1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f")],
  ["an upload", () => api.uploadBusinessReceipt(file, true, "upload-key")],
  ["an upload that reports progress", () => api.uploadBusinessReceipt(file, true, "progress-key", null, () => {})],
];

/** What a screen kept before the session ended, and a read of it that is still out. */
function keptScreen() {
  const cache = createReadCache();
  const key = readKey(businessScope(null), null, ["month", "2026-11"]);
  cache.put(key, "kept month");
  const late = cache.begin<string>(key);
  return { shows: () => cache.peek<string>(key) ?? null, late };
}

test.each(REQUESTS)("%s answered that the session ended opens sign-in once and empties what the screens kept", async (_name, request) => {
  const screen = keptScreen();
  await request().catch(() => undefined);
  screen.late("answer of the ended session");
  assert.deepEqual(navigations, [SIGN_IN]);
  assert.equal(screen.shows(), null);
});

test("every screen's request failing at once opens sign-in exactly once", async () => {
  const screen = keptScreen();
  server.hold = true;
  const sent = REQUESTS.map(([, request]) => request().catch(() => undefined));
  await turn();
  assert.equal(server.waiting.length, REQUESTS.length, "every request is out before the first answer");
  for (const release of server.waiting) release();
  await Promise.all(sent);
  assert.deepEqual(navigations, [SIGN_IN]);
  assert.equal(screen.shows(), null);
});

test.each([403, 500])("a %d keeps the person where they are and keeps what the screens show", async (status) => {
  server.status = status;
  const screen = keptScreen();
  await Promise.all(REQUESTS.map(([, request]) => request().catch(() => undefined)));
  assert.deepEqual(navigations, []);
  assert.equal(screen.shows(), "kept month");
});

test("an answer for a session the person already left does not open sign-in", async () => {
  server.hold = true;
  const read = api.getBusinessWorkspace("es-419").catch(() => undefined);
  await turn();
  invalidateBrowserAuth();
  for (const release of server.waiting) release();
  await read;
  assert.deepEqual(navigations, []);
});

test("a 401 answered while the person signs out here leaves the way out to that sign-out", async () => {
  const landed: string[] = [];
  const left = await leaveSession({
    boundary: { beginConversion() {}, finishConversion() {} },
    currentUserId: "owner",
    signOut: async () => {
      invalidateBrowserAuth();
      await api.getBusinessWorkspace("es-419").catch(() => undefined);
      return { revocation: "complete", cookieSync: "cleared" };
    },
    clearLocalState() {},
    navigate: (href) => landed.push(href),
    businessBuild: true,
  });
  assert.equal(left, "left");
  assert.deepEqual(navigations, []);
  assert.deepEqual(landed, ["/?auth=login"]);
});

test("a request that is not a Business request leaves a 401 to its caller", async () => {
  const failure = await apiFetch("/me").then(() => null, (error: { status?: number }) => error.status ?? null);
  assert.equal(failure, 401);
  assert.deepEqual(navigations, []);
});

test("the 15 second change check answered that the session ended opens sign-in once", async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { useReceiptInboxRefresh } = await import("@/components/business-app/useReceiptInboxRefresh");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { liveBusinessDataSource } = await import("@/components/business-app/business-data");
  const source: BusinessDataSource = { ...createFixtureBusinessDataSource(), mode: "live", receiptChanges: liveBusinessDataSource.receiptChanges };
  const screen = keptScreen();
  let due: (() => void) | null = null;
  let wait = 0;
  let refreshed = 0;
  function Workspace() {
    useReceiptInboxRefresh({ source, active: true, reading: false, businessKey: "own", known: "list-1", onRefresh: () => { refreshed++; },
      clock: (fn, ms) => { due = fn; wait = ms; return () => { if (due === fn) due = null; }; } });
    return null;
  }
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<Workspace />));
    assert.equal(wait, 15000);
    assert.deepEqual(navigations, []);
    await act(async () => { due?.(); await turn(); });
    assert.deepEqual(navigations, [SIGN_IN]);
    assert.equal(refreshed, 0);
    assert.equal(screen.shows(), null);
  } finally {
    await act(async () => root.unmount());
  }
});

function sources(dir: string): string[] {
  return readdirSync(`${WEB}/${dir}`, { withFileTypes: true }).flatMap(entry => {
    const path = `${dir}/${entry.name}`;
    if (entry.isDirectory()) return sources(path);
    return /\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

test("only the request layer and the three senders that are not Business requests reach the API on their own", () => {
  const direct = ["lib", "components", "app"].flatMap(sources)
    .filter(path => /fetch\(\s*`\$\{CUADRAO_API_BASE_URL\}/.test(readFileSync(`${WEB}/${path}`, "utf8")))
    .sort();
  assert.deepEqual(direct, [
    "lib/argus-api-transport.ts",
    "lib/argus-api.ts",
    "lib/business-invite-landing.ts",
    "lib/whatsapp-link-api.ts",
  ]);
});
