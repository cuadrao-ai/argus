import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReactNode } from "react";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import type { BusinessDataSource } from "@/components/business-app/business-data";
import type { ChatShellBridge } from "@/components/chat/ChatWorkspace";
import type { GrantedSpace } from "@/lib/business-api";
import spanish from "@/public/locales/es-419/common.json";
import reportAnswer from "@/test-fixtures/records-default-report-answer.json";

mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
  useRouter: () => ({ push() {}, replace() {} }),
  usePathname: () => "/biz",
}));

const original = { fetch: globalThis.fetch, mockAuth: process.env.NEXT_PUBLIC_MOCK_AUTH };
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
});
let close = async () => {};
afterEach(async () => { await close(); close = async () => {}; globalThis.fetch = original.fetch; });
afterAll(async () => {
  if (original.mockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = original.mockAuth;
  await GlobalRegistrator.unregister();
});

const A = { space_id: "9b0c3d2e-5a41-4f6e-8d7c-1a2b3c4d5e6f", grant_id: "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f", name: "Colmado Uno", role: "owner", capabilities: ["read"], permissions: ["read"], access_seen: true } satisfies GrantedSpace;
const B = { ...A, space_id: "39d12d09-bebe-4992-b6dc-cb1a84d52438", grant_id: "af2d018e-6e6c-4fc7-9602-9b0b31ff9bc0", name: "Taller Dos" } satisfies GrantedSpace;
const UPLOADED = spanish.business.activity_feed.actions.receipt_upload;
const ACCEPTED = spanish.business.activity_feed.actions.approve_expense;
const shell = { currentView: "workspace", memberId: "actor", isBelowTablet: false, showWorkspace() {}, newChat() {}, prepareQuestion() {} } as unknown as ChatShellBridge;
const settleTurn = () => new Promise(resolve => setTimeout(resolve, 10));

type Frame = { activityLoading: boolean; activityRows: number; receptionTitles: string[]; recordsLoading: boolean; recordsAnswered: boolean };

/** The live workspace over a synthetic server. */
async function mount(start: string) {
  window.history.replaceState(null, "", start);
  const { act, Profiler } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18n = (await import("i18next")).default.createInstance();
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { liveBusinessDataSource } = await import("@/components/business-app/business-data");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(A.grant_id);
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  const fixture = createFixtureBusinessDataSource();
  const [receipts, workspace, overview, notes, emails] = await Promise.all([
    fixture.receiptPage!("inbox"), fixture.workspace(), fixture.overview("", null), fixture.captures(), fixture.emailDeliveries(),
  ]);
  const noneReading = receipts.activity && { ...receipts.activity, reading_count: 0 };
  const server = { spaces: [A, B], version: "list-1", action: "receipt_upload", refused: null as string | null, sessionEnded: false };
  const source: BusinessDataSource = {
    ...fixture, mode: "live",
    spaceDirectory: async () => ({ spaces: server.spaces, closed_spaces: [] }),
    workspace: liveBusinessDataSource.workspace, overview: liveBusinessDataSource.overview,
    receiptPage: liveBusinessDataSource.receiptPage, receiptChanges: liveBusinessDataSource.receiptChanges,
    captures: liveBusinessDataSource.captures, emailDeliveries: liveBusinessDataSource.emailDeliveries,
  };
  const asked = new Map<string, number>();
  const held = new Map<string, () => void>();
  const answer = (path: string, grant: string | null, body: string | null): Response => {
    if (server.sessionEnded) return Response.json({ code: "unauthorized" }, { status: 401 });
    if (server.refused === path) return Response.json({ code: "business_grant_not_live" }, { status: 403 });
    if (path === "reports/query") {
      const asked = JSON.parse(body ?? "{}") as { page: number; page_size: number };
      return Response.json({ ...reportAnswer, page: asked.page, page_size: asked.page_size });
    }
    if (path === "report-views") return Response.json([]);
    if (path === "receipts") return Response.json({
      ...receipts, activity: noneReading, version: server.version,
      items: receipts.items.map(row => ({ ...row, title: grant === B.grant_id ? B.name : A.name })),
    }, { headers: { ETag: server.version } });
    if (path === "activity") return Response.json({ items: [{ id: `${server.action}-${grant}`, occurred_at: new Date().toISOString(), actor: null, object: null, action: server.action }], next_cursor: null });
    if (path === "workspace") return Response.json(workspace);
    if (path === "overview") return Response.json(overview);
    if (path === "captures") return Response.json(notes);
    if (path === "email/deliveries") return Response.json({ items: emails });
    return Response.json({});
  };
  globalThis.fetch = (async (url, options) => {
    const endpoint = new URL(String(url));
    const path = endpoint.pathname.split("/business/")[1] ?? "";
    const route = [path, endpoint.searchParams.get("view")].filter(Boolean).join("/");
    const grant = new Headers(options?.headers).get("X-Business-Grant");
    asked.set(route, (asked.get(route) ?? 0) + 1);
    const body = typeof options?.body === "string" ? options.body : null;
    const wait = held.get(route);
    if (!wait) return answer(path, grant, body);
    held.delete(route);
    return new Promise<Response>(resolve => { wait(); held.set(`${route}:release`, () => resolve(answer(path, grant, body))); });
  }) as typeof fetch;
  let context: BusinessContextValue | null = null;
  const frames: Frame[] = [];
  const host = document.createElement("div");
  document.body.append(host);
  const draw = (): Frame => ({
    activityLoading: !!host.querySelector('[data-testid="activity-loading"]'),
    activityRows: (host.textContent?.split(UPLOADED).length ?? 1) - 1 + (host.textContent?.split(ACCEPTED).length ?? 1) - 1,
    receptionTitles: [...host.querySelectorAll('[data-testid="reception-row"]')].map(row => row.textContent ?? ""),
    recordsLoading: !!host.querySelector('[data-testid="transacciones-loading"]'),
    recordsAnswered: !!host.querySelector('[data-testid="records-overview-preview"]') && !host.querySelector('[data-testid="transacciones-loading"]'),
  });
  function Screen() {
    context = useBusiness();
    return <main>{useChatWorkspace()?.panel(shell)}</main>;
  }
  const root = createRoot(host);
  close = async () => { await act(async () => root.unmount()); host.remove(); setChosenGrant(null); };
  const tree = (children: ReactNode) => <I18nextProvider i18n={i18n}><BusinessConsentTestProvider accepted><BusinessWorkspaceProvider source={source}>{children}</BusinessWorkspaceProvider></BusinessConsentTestProvider></I18nextProvider>;
  await act(async () => root.render(tree(<Profiler id="screen" onRender={() => frames.push(draw())}><Screen /></Profiler>)));
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 200 && !done(); i++) await act(settleTurn);
    assert.ok(done(), host.textContent?.slice(0, 240));
  };
  await settle(() => !!context?.records.workspace);
  return {
    host, server, frames, settle, draw,
    context: () => context!,
    asked: (route: string) => asked.get(route) ?? 0,
    /** The next request to `route` waits; the returned function answers it as the server stands then. */
    hold: (route: string) => {
      let sent = false;
      held.set(route, () => { sent = true; });
      return async () => {
        await settle(() => sent);
        await act(async () => { held.get(`${route}:release`)?.(); held.delete(`${route}:release`); await settleTurn(); });
      };
    },
    open: async (panel: BusinessContextValue["panel"]) => { await act(async () => { context!.openPanel(panel); await settleTurn(); }); },
    run: async (work: () => void) => { await act(async () => { work(); await settleTurn(); }); },
  };
}

test("Actividad shown again draws its last rows with no loading frame and asks the server once, quietly", async () => {
  const page = await mount("/biz?view=activity");
  await page.settle(() => page.draw().activityRows === 1);
  await page.open({ kind: "overview" });
  const before = page.asked("activity");
  const release = page.hold("activity");
  page.server.action = "approve_expense";
  page.frames.length = 0;
  await page.open({ kind: "activity" });

  assert.equal(page.frames.filter(frame => frame.activityLoading).length, 0, "no loading frame on the way back");
  assert.equal(page.draw().activityRows, 1);
  assert.equal(page.host.textContent?.includes(UPLOADED), true, "the rows it last showed");
  assert.equal(page.asked("activity") - before, 1);

  await release();
  await page.settle(() => page.host.textContent?.includes(ACCEPTED) === true);
  assert.equal(page.host.textContent?.includes(UPLOADED), false, "the quiet answer replaces the kept rows");
  assert.equal(page.asked("activity") - before, 1);
});

test("Registros shown again draws its last answer with no loading frame and asks the server once, quietly", async () => {
  const page = await mount("/biz?view=transactions");
  await page.settle(() => page.draw().recordsAnswered);
  await page.open({ kind: "overview" });
  const before = page.asked("reports/query");
  const release = page.hold("reports/query");
  page.frames.length = 0;
  await page.open({ kind: "transactions" });
  assert.equal(page.frames.filter(frame => frame.recordsLoading).length, 0, "no loading frame on the way back");
  assert.equal(page.draw().recordsAnswered, true);
  assert.equal(page.asked("reports/query") - before, 1);
  await release();
  await page.settle(() => page.draw().recordsAnswered);
});

test("the Bandeja shown again keeps its rows after an unchanged check, and reads once, quietly, after the version moved", async () => {
  const page = await mount("/biz?view=inbox");
  await page.settle(() => page.draw().receptionTitles.length > 0);
  const first = page.asked("receipts/all");
  await page.open({ kind: "activity" });
  const checks = page.context().records.listChecks ?? 0;
  await page.run(() => window.dispatchEvent(new Event("focus")));
  await page.settle(() => (page.context().records.listChecks ?? 0) > checks);
  page.frames.length = 0;
  await page.open({ kind: "inbox" });
  assert.equal(page.frames.filter(frame => frame.receptionTitles.length === 0 && !frame.activityRows).length, 0, "no empty frame on the way back");
  assert.equal(page.draw().receptionTitles.length > 0, true);
  assert.equal(page.asked("receipts/all"), first, "an unchanged check keeps the kept rows");

  await page.open({ kind: "activity" });
  page.server.version = "list-2";
  await page.run(() => window.dispatchEvent(new Event("focus")));
  await page.settle(() => page.context().records.listVersion === "list-2");
  const release = page.hold("receipts/all");
  page.frames.length = 0;
  await page.open({ kind: "inbox" });
  assert.equal(page.frames.filter(frame => frame.receptionTitles.length === 0 && !frame.activityRows).length, 0);
  assert.equal(page.draw().receptionTitles.length > 0, true);
  assert.equal(page.asked("receipts/all"), first + 1, "a moved version reads the list once");
  await release();
});

test("switching Business never draws the other Business's rows, and coming back draws the kept ones", async () => {
  const page = await mount("/biz?view=inbox");
  await page.settle(() => page.draw().receptionTitles.some(title => title.includes(A.name)));
  page.frames.length = 0;
  await page.run(() => page.context().chooseBusiness(B.grant_id));
  await page.open({ kind: "inbox" });
  await page.settle(() => page.draw().receptionTitles.some(title => title.includes(B.name)));
  assert.equal(page.frames.filter(frame => frame.receptionTitles.some(title => title.includes(A.name))).length, 0, "no frame of A under B");

  page.frames.length = 0;
  await page.run(() => page.context().chooseBusiness(A.grant_id));
  const release = page.hold("receipts/all");
  await page.open({ kind: "inbox" });
  await page.settle(() => page.draw().receptionTitles.length > 0);
  assert.equal(page.frames.filter(frame => frame.receptionTitles.some(title => title.includes(B.name))).length, 0, "no frame of B under A");
  assert.equal(page.draw().receptionTitles.some(title => title.includes(A.name)), true, "A's kept rows draw before A's answer");
  await release();
});

test("a session that ended elsewhere opens sign-in once on the change check, and no screen draws what it kept", async () => {
  const page = await mount("/biz?view=activity");
  await page.settle(() => page.draw().activityRows === 1);
  await page.open({ kind: "overview" });
  const navigations: string[] = [];
  const replace = window.location.replace;
  window.location.replace = (url: string | URL) => void navigations.push(String(url));
  try {
    page.server.sessionEnded = true;
    await page.run(() => window.dispatchEvent(new Event("focus")));
    await page.settle(() => navigations.length > 0);
    assert.equal(navigations.length, 1);
    assert.equal(new URL(navigations[0]!, "http://localhost").searchParams.get("notice"), "session_ended");
    await page.open({ kind: "activity" });
    assert.equal(page.draw().activityRows, 0, "the rows of the ended session do not come back");
  } finally {
    window.location.replace = replace;
  }
});

test("a write empties what the Business kept: the next visit waits for the server", async () => {
  const page = await mount("/biz?view=activity");
  await page.settle(() => page.draw().activityRows === 1);
  await page.open({ kind: "overview" });
  await page.run(() => page.context().reload());
  const release = page.hold("activity");
  await page.open({ kind: "activity" });
  assert.equal(page.draw().activityLoading, true);
  assert.equal(page.draw().activityRows, 0, "nothing from before the write");
  await release();
  await page.settle(() => page.draw().activityRows === 1);
});

test("a write that finishes after a switch still empties what the other Business kept", async () => {
  const page = await mount("/biz?view=activity");
  await page.settle(() => page.draw().activityRows === 1);
  await page.run(() => page.context().chooseBusiness(B.grant_id));
  await page.run(() => page.context().reload());
  await page.run(() => page.context().chooseBusiness(A.grant_id));
  await page.settle(() => page.context().records.workspaceGrant === A.grant_id);
  const release = page.hold("activity");
  await page.open({ kind: "activity" });
  assert.equal(page.draw().activityRows, 0, "A draws nothing from before the write");
  await release();
  await page.settle(() => page.draw().activityRows === 1);
});

test("lost access empties what the workspace kept", async () => {
  const page = await mount("/biz?view=activity");
  await page.settle(() => page.draw().activityRows === 1);
  await page.open({ kind: "overview" });
  page.server.refused = "receipts";
  await page.run(() => window.dispatchEvent(new Event("focus")));
  await page.settle(() => !!page.host.querySelector('[data-testid="removed-member-screen"]'));
  page.server.refused = null;
  await page.run(() => page.host.querySelector<HTMLButtonElement>('[data-testid="removed-member-screen"] button')?.click());
  await page.settle(() => page.context()?.records.workspace != null);
  const release = page.hold("activity");
  await page.open({ kind: "activity" });
  assert.equal(page.draw().activityRows, 0, "the rows kept before the removal are gone");
  await release();
});

/** One hook inside a workspace cache, over a server the test answers. `reload` empties every Business's keeping, as the workspace's does. */
async function probe<T>(use: (reload: () => void) => T, wrap: (children: ReactNode) => ReactNode = children => children) {
  const { act, useState } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { ReadCacheContext } = await import("@/components/business-app/read-cache-context");
  const { BUSINESSES, createReadCache } = await import("@/lib/read-cache");
  const cache = createReadCache();
  const reload = () => cache.invalidate(BUSINESSES);
  const seen: T[] = [];
  let show: (shown: boolean) => void = () => {};
  function Probe() { seen.push(use(reload)); return null; }
  function Host() {
    const [shown, setShown] = useState(true);
    show = setShown;
    return <ReadCacheContext.Provider value={cache}>{wrap(shown ? <Probe /> : null)}</ReadCacheContext.Provider>;
  }
  const root = createRoot(document.createElement("div"));
  close = async () => { await act(async () => root.unmount()); };
  await act(async () => { root.render(<Host />); await settleTurn(); });
  return {
    seen, cache,
    latest: () => seen[seen.length - 1],
    leave: () => act(async () => { show(false); await settleTurn(); }),
    back: () => act(async () => { show(true); await settleTurn(); }),
    run: (work: () => Promise<unknown>) => act(async () => { await work(); await settleTurn(); }),
  };
}

test("a saved profile is what Perfil draws next time, before the server answers again", async () => {
  const { useBusinessProfile } = await import("@/components/business-app/useBusinessProfile");
  const profile = (name: string, revision: number) => ({ space_id: A.space_id, name, country: "DO", currency: "DOP", revision, details: {}, appearance: { kind: "avatar", token: "teal", mark: "initials" }, image: null });
  let stored = profile("Colmado Uno", 1);
  let gets = 0;
  let hold: Promise<void> | null = null;
  globalThis.fetch = (async (_url, options) => {
    if (options?.method === "PATCH") { stored = profile(JSON.parse(String(options.body)).name, stored.revision + 1); return Response.json(stored); }
    gets += 1;
    if (hold) await hold;
    return Response.json(stored);
  }) as typeof fetch;
  const page = await probe(reload => useBusinessProfile(A.space_id, true, reload));
  assert.equal(page.latest().profile?.name, "Colmado Uno");
  await page.run(() => page.latest().save({ name: "Colmado Nuevo" }));
  await page.leave();
  let release = () => {};
  hold = new Promise(resolve => { release = resolve; });
  page.seen.length = 0;
  await page.back();
  assert.equal(page.seen[0]?.profile?.name, "Colmado Nuevo", "the first frame back is the saved profile");
  assert.equal(gets, 2, "one quiet read on the way back");
  await page.run(async () => release());
});

test("a save made on a kept profile is not undone by the quiet read that was already out", async () => {
  const { useBusinessProfile } = await import("@/components/business-app/useBusinessProfile");
  const profile = (name: string, revision: number) => ({ space_id: A.space_id, name, country: "DO", currency: "DOP", revision, details: {}, appearance: { kind: "avatar", token: "teal", mark: "initials" }, image: null });
  let stored = profile("Colmado Uno", 1);
  let hold: Promise<void> | null = null;
  globalThis.fetch = (async (_url, options) => {
    if (options?.method === "PATCH") { stored = profile(JSON.parse(String(options.body)).name, stored.revision + 1); return Response.json(stored); }
    const answer = stored;
    if (hold) await hold;
    return Response.json(answer);
  }) as typeof fetch;
  const page = await probe(reload => useBusinessProfile(A.space_id, true, reload));
  await page.leave();
  let release = () => {};
  hold = new Promise(resolve => { release = resolve; });
  await page.back();
  await page.run(() => page.latest().save({ name: "Colmado Nuevo" }));
  await page.run(async () => release());
  assert.equal(page.latest().profile?.name, "Colmado Nuevo", "the older answer does not replace the save");
  await page.leave();
  hold = new Promise(() => {});
  await page.back();
  assert.equal(page.seen[page.seen.length - 1]?.profile?.name, "Colmado Nuevo", "nor what the next visit draws");
});

test("a switched-off feature sends no request and draws nothing it kept", async () => {
  const { useBusinessSetup } = await import("@/components/business-app/inicio/useBusinessSetup");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(A.grant_id);
  let reads = 0;
  const steps = [{ key: "invite", done: false, required: true }];
  const source = { mode: "live", setup: async () => { reads += 1; return { steps }; } } as unknown as BusinessDataSource;
  let manages = true;
  const context = () => ({ source, revision: 0, chosen: { ...A, permissions: manages ? ["read", "manage"] : ["read"] } }) as unknown as BusinessContextValue;
  const page = await probe(() => useBusinessSetup(), children => <BusinessContext.Provider value={context()}>{children}</BusinessContext.Provider>);
  assert.equal(page.latest()?.length, 1);
  await page.leave();
  manages = false;
  page.seen.length = 0;
  await page.back();
  assert.equal(page.seen.every(shown => shown === null), true, "the kept steps never show to someone who may not manage");
  assert.equal(reads, 1, "and nothing is asked");
  setChosenGrant(null);
});

test("a forgotten record is not refilled by a read that was already out", async () => {
  const { createReadCache, readKey, businessScope } = await import("@/lib/read-cache");
  const cache = createReadCache();
  const key = readKey(businessScope(A.grant_id), null, ["dossier", "draft-1"]);
  const land = cache.begin<string>(key);
  cache.forget(key);
  land("before the refusal");
  assert.equal(cache.peek(key), undefined);
  cache.put(key, "after");
  assert.equal(cache.peek(key), "after");
});

test("of two reads out at once, the one that began later is kept, whichever answers first", async () => {
  const { createReadCache, readKey, businessScope } = await import("@/lib/read-cache");
  const cache = createReadCache();
  const key = readKey(businessScope(A.grant_id), null, ["email-intake"]);
  const older = cache.begin<string>(key);
  const newer = cache.begin<string>(key);
  older("old@recibos.test");
  newer("new@recibos.test");
  assert.equal(cache.peek(key), "new@recibos.test", "answers in request order keep the newer one");

  const first = cache.begin<string>(key);
  const second = cache.begin<string>(key);
  second("second@recibos.test");
  first("first@recibos.test");
  assert.equal(cache.peek(key), "second@recibos.test", "answers out of order keep the one that began later");
});

test("a write's answer outranks a read that began before it, and not one that began after it", async () => {
  const { createReadCache, readKey, businessScope } = await import("@/lib/read-cache");
  const cache = createReadCache();
  const key = readKey(businessScope(A.grant_id), null, ["profile", "business-1"]);
  const before = cache.begin<string>(key);
  cache.put(key, "saved");
  before("read before the save");
  assert.equal(cache.peek(key), "saved");
  const after = cache.begin<string>(key);
  after("read after the save");
  assert.equal(cache.peek(key), "read after the save");
});

test("sign-out empties the cache", async () => {
  const { createReadCache, readKey, businessScope } = await import("@/lib/read-cache");
  const { invalidateBrowserAuth } = await import("@/lib/browser-auth-generation");
  const cache = createReadCache();
  const key = readKey(businessScope(A.grant_id), null, ["activity"]);
  cache.put(key, ["row"]);
  assert.deepEqual(cache.peek(key), ["row"]);
  invalidateBrowserAuth();
  assert.equal(cache.peek(key), undefined);
  cache.put(key, ["after"]);
  assert.equal(cache.peek(key), undefined, "a session that ended keeps nothing new");
});
