import { searchRow } from "./fixtures/grouped-business-search";
import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import type { ChatShellBridge, WorkspaceSearch } from "@/components/chat/ChatWorkspace";
import type { ClosedGrantedSpace, GrantedSpace } from "@/lib/business-api";
import spanish from "@/public/locales/es-419/common.json";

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
afterEach(async () => { await close(); globalThis.fetch = original.fetch; });
afterAll(async () => {
  if (original.mockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = original.mockAuth;
  await GlobalRegistrator.unregister();
});

const A = { space_id: "9b0c3d2e-5a41-4f6e-8d7c-1a2b3c4d5e6f", grant_id: "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f", name: "Colmado Uno", role: "owner", capabilities: ["read"], permissions: ["read"], access_seen: true } satisfies GrantedSpace;
const B: GrantedSpace = { ...A, space_id: "39d12d09-bebe-4992-b6dc-cb1a84d52438", grant_id: "af2d018e-6e6c-4fc7-9602-9b0b31ff9bc0", name: "Taller Dos" };
const line = spanish.business.lifecycle.errors.business_unavailable;
const shell = { currentView: "workspace", memberId: "actor", isBelowTablet: false, showWorkspace() {}, newChat() {}, prepareQuestion() {} } as unknown as ChatShellBridge;

const setWidth = (width: number) => (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });

async function mount(start = "/biz?view=inbox", width = 1440, refused: { matches: string; answer: () => Response | Promise<Response> } | null = null, startsWithError = false) {
  setWidth(width);
  window.history.replaceState(null, "", start);
  const { act, useEffect } = await import("react");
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
  const [receipts, workspace, notes, emails] = await Promise.all([
    fixture.receiptPage!("inbox"), fixture.workspace(), fixture.captures(), fixture.emailDeliveries(),
  ]);
  const landed = new URLSearchParams(start.split("?")[1]).get("receipt");
  const noneReading = receipts.activity && { ...receipts.activity, reading_count: 0 };
  let spaces = [A, B];
  let directoryRefused = false;
  let closedSpaces: ClosedGrantedSpace[] = [];
  const source = {
    ...fixture, mode: "live" as const,
    spaceDirectory: async () => {
      if (directoryRefused) throw Object.assign(new Error("Access refused"), { status: 403 });
      return { spaces, closed_spaces: closedSpaces };
    },
    workspace: liveBusinessDataSource.workspace,
    receiptPage: liveBusinessDataSource.receiptPage, receiptChanges: liveBusinessDataSource.receiptChanges,
    captures: liveBusinessDataSource.captures, emailDeliveries: liveBusinessDataSource.emailDeliveries,
    search: liveBusinessDataSource.search,
    dossier: liveBusinessDataSource.dossier, receipt: liveBusinessDataSource.receipt, receiptSource: liveBusinessDataSource.receiptSource,
    expense: liveBusinessDataSource.expense,
  };
  const requests: string[] = [];
  let pending = refused;
  globalThis.fetch = (async (url, options) => {
    const endpoint = new URL(String(url));
    const path = endpoint.pathname.split("/business/")[1] ?? "";
    const query = endpoint.searchParams;
    const view = query.get("view");
    const route = [path, view, query.has("cursor") ? "next" : null].filter(Boolean).join("/");
    const grant = new Headers(options?.headers).get("X-Business-Grant");
    if (pending?.matches === route) {
      requests.push(grant ?? "");
      return pending.answer();
    }
    if (path === "receipts") return Response.json({
      ...receipts, activity: noneReading,
      items: receipts.items.map(row => ({ ...row, title: grant === B.grant_id ? B.name : A.name })),
    }, { headers: { ETag: "synthetic-list" } });
    if (path === "search") return Response.json({ groups: [{ kind: "documents", total: receipts.items.length, rows: receipts.items.map(({ id, title }) => searchRow("documents", id, { title })) }] });
    if (path === "activity") return Response.json({ items: [{ id: "change", occurred_at: new Date().toISOString(), actor: null, object: null, action: "receipt_upload" }], next_cursor: "next" });
    if (path === `spaces/${A.space_id}/profile`) return Response.json({
      space_id: A.space_id, name: A.name, country: "DO", currency: "DOP", revision: 1,
      details: {}, appearance: { kind: "avatar", token: "teal", mark: "initials" }, image: null,
    });
    if (path === "workspace") return Response.json({ ...workspace, settlement_available: true });
    if (path === "captures") return Response.json(notes);
    if (landed && path === `receipts/${landed}`) return Response.json(await fixture.receipt(landed));
    if (landed && path.startsWith(`receipts/${landed}/`)) return new Response(await fixture.receiptSource(landed));
    const draft = landed && /^drafts\/([^/]+)\/dossier$/.exec(path)?.[1];
    if (draft) return Response.json(await fixture.dossier(draft));
    if (path === "email/deliveries") return Response.json({ items: emails });
    return Response.json({});
  }) as typeof fetch;
  let context: BusinessContextValue | null = null;
  let search: WorkspaceSearch | undefined;
  function Screen() {
    context = useBusiness();
    const workspace = useChatWorkspace();
    search = workspace?.search;
    useEffect(() => () => { context = null; }, []);
    return <main>{workspace?.panel(shell)}</main>;
  }
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  close = async () => { await act(async () => root.unmount()); host.remove(); setChosenGrant(null); };
  await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessConsentTestProvider accepted><BusinessWorkspaceProvider source={source}><Screen /></BusinessWorkspaceProvider></BusinessConsentTestProvider></I18nextProvider>));
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 50 && !done(); i++) await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)); });
    assert.ok(done(), host.textContent?.slice(0, 240));
  };
  await settle(() => startsWithError ? !!host.querySelector('[data-testid="server-error-screen"]') : landed ? !!document.querySelector('[data-testid="business-record-review"]') : !!context?.records.inbox?.length);
  return {
    host, act, settle, context: () => context, requests,
    search: () => search!.find("recibo"),
    refuseDirectory: () => { directoryRefused = true; },
    removeA: () => { spaces = [B]; },
    closeA: () => {
      spaces = [B];
      closedSpaces = [{ ...A, closed_at: new Date().toISOString(), reopen_until: new Date(Date.now() + 86400000).toISOString() }];
    },
    respond: (matches: string, answer: () => Response | Promise<Response>) => { pending = { matches, answer }; },
  };
}

type Page = Awaited<ReturnType<typeof mount>>;
const reload = (page: Page) => page.context()!.reload();
const open = (panel: BusinessContextValue["panel"]) => (page: Page) => page.context()!.openPanel(panel);
const focus = () => { window.dispatchEvent(new Event("focus")); };
const find = async (page: Page) => { await page.search().catch(() => {}); };

// Each failure is returned on only one route. All other reads keep answering.
const loaders: Record<string, (page: Page) => void | Promise<void>> = {
  "workspace": reload,
  "receipts/all": reload,
  "receipts/inbox": focus,
  "captures/inbox": reload,
  "email/deliveries": reload,
  "captures/eliminados": open({ kind: "inbox", view: "eliminados" }),
  "month-close": open({ kind: "overview" }),
  "open-items": open({ kind: "overview" }),
  "activity": open({ kind: "activity" }),
  "reports/query": open({ kind: "transactions" }),
  "report-views": open({ kind: "transactions" }),
  "search": find,
  "receipts/receipt-fixture": open({ kind: "receipt", receiptId: "receipt-fixture", list: "inbox" }),
  "drafts/draft-fixture/dossier": open({ kind: "draft", draftId: "draft-fixture", list: "inbox" }),
  "expenses/expense-fixture": open({ kind: "expense", expenseId: "expense-fixture" }),
};

for (const [route, trigger] of Object.entries(loaders)) {
  for (const [status, code] of [[403, "business_grant_not_live"], [403, "business_unavailable"], [404, "business_unavailable"]] as const) {
    test(`${route} returns ${status} ${code} and the workspace discards its mounted data`, async () => {
      const page = await mount();
      page.respond(route, () => Response.json({ code }, { status }));
      await page.act(async () => { await trigger(page); });
      await page.settle(() => page.requests.includes(A.grant_id));
      await page.settle(() => page.host.textContent?.includes(line) === true);
      assert.ok(page.host.querySelector('[data-testid="reception-row"]') === null);
      assert.equal(page.context()?.records.inbox?.length ?? 0, 0, "the revoked projection is dropped");
      assert.equal(page.host.textContent?.includes(spanish.common.retry), false);
    });
  }
}

const idleScreens = {
  "Inicio": "/biz",
  "Actividad": "/biz?view=activity",
  "Negocio": "/biz?view=business",
  "an email": "/biz?email=email-ferreteria",
};

for (const [screen, start] of Object.entries(idleScreens)) {
  test(`${screen} left open drops the Business once its access is removed`, async () => {
    const page = await mount(start);
    page.removeA();
    page.respond("receipts/inbox", () => Response.json({ code: "business_grant_not_live" }, { status: 403 }));
    await page.act(async () => { focus(); });
    await page.settle(() => page.requests.includes(A.grant_id));
    await page.settle(() => !!page.host.querySelector('[data-testid="removed-member-screen"]'));
    assert.equal(page.context(), null);
  });
}

test("a refusal in flight from the previous Business leaves the new rows intact", async () => {
  const page = await mount();
  let release!: (response: Response) => void;
  page.respond("receipts/inbox", () => new Promise(resolve => { release = resolve; }));
  await page.act(async () => { focus(); });
  await page.settle(() => page.requests.includes(A.grant_id));
  // Capture the response for A before B's fresh inbox read starts.
  const finishA = release;
  page.respond("unused", () => Response.json({}));
  await page.act(async () => page.context()!.chooseBusiness(B.grant_id));
  await page.settle(() => page.context()?.records.inbox?.[0]?.title === B.name);
  await page.act(async () => { finishA(Response.json({ code: "business_unavailable" }, { status: 404 })); });
  assert.equal(page.context()?.records.inbox?.[0]?.title, B.name);
  assert.equal(page.host.textContent?.includes(line), false);
});

test("Actividad discards the first page when the next page is refused", async () => {
  const originalObserver = window.IntersectionObserver;
  let observer: IntersectionObserverCallback | undefined;
  window.IntersectionObserver = class {
    constructor(callback: IntersectionObserverCallback) { observer = callback; }
    observe() {}
    disconnect() { observer = undefined; }
  } as unknown as typeof IntersectionObserver;
  try {
    const page = await mount();
    await page.act(async () => open({ kind: "activity" })(page));
    await page.settle(() => Boolean(observer));
    page.respond("activity/next", () => Response.json({ code: "business_unavailable" }, { status: 403 }));
    await page.act(async () => { observer?.([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver); });
    await page.settle(() => page.host.querySelector('[role="alert"]')?.textContent === line);
    assert.equal(page.context(), null);
    assert.equal(Boolean(observer), false);
  } finally {
    window.IntersectionObserver = originalObserver;
  }
});

test("after returning to the directory, only the new Business supplies rows", async () => {
  const page = await mount();
  page.removeA();
  page.respond("search", () => Response.json({ code: "business_unavailable" }, { status: 403 }));
  await page.act(async () => find(page));
  await page.settle(() => page.host.querySelector('[role="alert"]')?.textContent === line);
  assert.equal(page.context(), null, "the revoked Business's workspace was retired");
  const button = [...page.host.querySelectorAll("button")].find(node => node.textContent === spanish.auth.screen.go_to_businesses);
  assert.ok(button);
  await page.act(async () => button.click());
  await page.settle(() => page.context()?.records.inbox?.[0]?.title === B.name);
  assert.equal(page.context()?.chosen?.grant_id, B.grant_id);
  assert.equal(page.host.textContent?.includes(A.name), false);
});

for (const [status, code] of [[503, "unavailable"], [403, "business_permission_denied"], [404, "business_record_not_found"]] as const) {
  test(`a ${status} ${code} on an individual read leaves access and loaded rows intact`, async () => {
    const page = await mount();
    page.respond("search", () => Response.json({ code }, { status }));
    await page.act(async () => find(page));
    assert.ok(page.requests.includes(A.grant_id));
    assert.ok(page.host.querySelector('[data-testid="reception-row"]'));
    assert.ok(page.context()?.records.inbox?.length);
    assert.equal(page.host.textContent?.includes(line), false);
  });
}

for (const first of ["removed", "closed"] as const) {
  test(`a late answer from the retired screen preserves the first ${first} state`, async () => {
    const page = await mount();
    let release!: (response: Response) => void;
    page.respond("search", () => new Promise(resolve => { release = resolve; }));
    let searching!: Promise<void>;
    await page.act(async () => { searching = find(page); });
    await page.settle(() => page.requests.includes(A.grant_id));

    if (first === "closed") page.closeA();
    else page.removeA();
    const firstCode = first === "closed" ? "business_closed" : "business_grant_not_live";
    page.respond("receipts/inbox", () => Response.json({ code: firstCode }, { status: 403 }));
    await page.act(async () => { focus(); });
    const screen = () => first === "closed" ? page.host.querySelector('[data-testid="business-closed"]') : page.host.querySelector('[data-testid="removed-member-screen"]');
    await page.settle(() => !!screen());
    const lateCode = first === "closed" ? "business_grant_not_live" : "business_closed";
    await page.act(async () => {
      release(Response.json({ code: lateCode }, { status: 403 }));
      await searching;
    });
    assert.ok(screen(), "the earlier request cannot replace the current access screen");
    assert.equal(page.context()?.records.inbox?.length ?? 0, 0);
  });
}

test("denial of a workspace read does not say the entire account is unavailable", async () => {
  const page = await mount();
  page.respond("workspace", () => Response.json({ code: "business_permission_denied" }, { status: 403 }));
  await page.act(async () => reload(page));
  assert.ok(page.requests.includes(A.grant_id));
  assert.equal(page.host.textContent?.includes(spanish.auth.business_unavailable.title), false);
  assert.ok(page.context()?.records.error);
});

test("a refused account directory retires the workspace with the account message", async () => {
  const page = await mount();
  page.refuseDirectory();
  await page.act(async () => reload(page));
  const notice = page.host.querySelector('[data-testid="business-home-closed"]');
  assert.ok(notice);
  assert.ok(notice.textContent?.includes(spanish.auth.business_unavailable.title));
  assert.equal(notice.querySelector("button")?.textContent, spanish.account_security.sessions.this_action);
  assert.equal(page.context(), null);
});

test("losing access releases the selected Business appearance", async () => {
  const { businessAppearanceSnapshot } = await import("@/lib/business-profile-api");
  const page = await mount();
  await page.settle(() => businessAppearanceSnapshot(A.space_id)?.kind === "avatar");
  page.respond("search", () => Response.json({ code: "business_unavailable" }, { status: 404 }));
  await page.act(async () => find(page));
  assert.equal(page.context(), null);
  assert.equal(businessAppearanceSnapshot(A.space_id), null);
});

const LINKED = "rcpt-ferreteria";
const linkedRecord = `/biz?receipt=${LINKED}`;
const record = () => document.querySelector('[data-testid="business-record-review"]');
const preview = () => document.querySelector('[data-testid="receipt-viewer"] img');
const fullScreen = () => document.querySelector('[role="dialog"]');

async function openLinkedRecord(width: number) {
  const page = await mount(linkedRecord, width);
  await page.settle(() => !!preview());
  return page;
}

async function openFullScreen(page: Page) {
  const button = document.querySelector<HTMLButtonElement>('[data-viewer-focus="fullscreen"]');
  await page.act(async () => button?.click());
  await page.settle(() => !!fullScreen());
}

const refusals = {
  "removed": { status: 403, code: "business_grant_not_live", screen: '[data-testid="removed-member-screen"]' },
  "unavailable": { status: 404, code: "business_unavailable", screen: '[data-testid="removed-member-screen"]' },
  "closed": { status: 403, code: "business_closed", screen: '[data-testid="business-closed"]' },
};

for (const width of [390, 1440]) {
  for (const [state, { status, code, screen }] of Object.entries(refusals)) {
    test(`a record opened by its link at ${width}px leaves with its preview and full screen view once the Business is ${state}`, async () => {
      const page = await openLinkedRecord(width);
      await openFullScreen(page);
      if (state === "closed") page.closeA(); else page.removeA();
      page.respond("receipts/inbox", () => Response.json({ code }, { status }));
      await page.act(async () => { focus(); });
      await page.settle(() => !!page.host.querySelector(screen));
      assert.ok(record() === null);
      assert.ok(preview() === null);
      assert.ok(fullScreen() === null);
      assert.equal(document.body.textContent?.includes("Ferretería La Esquina"), false);
    });
  }
}

test("a phone left on a linked record asks again by itself, and a refusal takes the record away", async () => {
  const { RECEIPT_DISCOVERY_MS } = await import("@/components/business-app/useReceiptInboxRefresh");
  const { setTimeout: realTimeout } = globalThis;
  let scheduled: (() => void) | undefined;
  globalThis.setTimeout = ((run: () => void, ms?: number, ...rest: unknown[]) => {
    if (ms === RECEIPT_DISCOVERY_MS) scheduled = run;
    return realTimeout(run, ms, ...rest);
  }) as typeof setTimeout;
  try {
    const page = await openLinkedRecord(390);
    page.removeA();
    page.respond("receipts/inbox", () => Response.json({ code: "business_grant_not_live" }, { status: 403 }));
    assert.ok(scheduled, "the change check is scheduled while the record is open");
    await page.act(async () => scheduled!());
    await page.settle(() => !!page.host.querySelector('[data-testid="removed-member-screen"]'));
    assert.deepEqual(page.requests, [A.grant_id], "one check found it");
    assert.ok(record() === null);
  } finally {
    globalThis.setTimeout = realTimeout;
  }
});

test("a person removed while on a linked record goes on to the Business they still have", async () => {
  const page = await openLinkedRecord(390);
  page.removeA();
  page.respond("receipts/inbox", () => Response.json({ code: "business_grant_not_live" }, { status: 403 }));
  await page.act(async () => { focus(); });
  await page.settle(() => !!page.host.querySelector('[data-testid="removed-member-screen"]'));
  page.respond("unused", () => Response.json({}));
  const button = [...page.host.querySelectorAll("button")].find(node => node.textContent === spanish.auth.screen.go_to_businesses);
  assert.ok(button);
  await page.act(async () => button.click());
  await page.settle(() => page.context()?.records.inbox?.[0]?.title === B.name);
  assert.equal(page.context()?.chosen?.grant_id, B.grant_id);
  assert.ok(record() === null, "the old link does not open again");
});

const passingFailures: Record<string, () => Response | Promise<Response>> = {
  "a lost connection": () => Promise.reject(new TypeError("Failed to fetch")),
  "a server error": () => Response.json({ code: "internal_error" }, { status: 500 }),
};
for (const [failure, answer] of Object.entries(passingFailures)) {
  test(`${failure} on the change check keeps a linked record on a phone`, async () => {
    const page = await openLinkedRecord(390);
    page.respond("receipts/inbox", answer);
    await page.act(async () => { focus(); });
    await page.settle(() => page.requests.length > 0);
    await page.act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
    assert.ok(record());
    assert.ok(preview());
    assert.equal(page.host.textContent?.includes(line), false);
  });
}

test("a refusal of one file keeps the rest of a linked record on a phone", async () => {
  const page = await mount(linkedRecord, 390, { matches: `receipts/${LINKED}/preview`, answer: () => Response.json({ code: "business_permission_denied" }, { status: 403 }) });
  await page.settle(() => page.requests.length > 0);
  await page.act(async () => { focus(); await new Promise(resolve => setTimeout(resolve, 20)); });
  assert.ok(record());
  assert.ok(preview() === null);
  assert.equal(page.host.textContent?.includes(line), false);
});

test("a first workspace load that fails still shows the error and Reintentar", async () => {
  const page = await mount("/biz?view=inbox", 1440, { matches: "workspace", answer: () => Response.json({ code: "internal_error" }, { status: 500 }) }, true);
  assert.ok(page.host.querySelector('[data-testid="server-error-screen"]'));
  assert.ok(page.host.querySelector('[data-testid="reception-row"]') === null);
  assert.ok(page.host.textContent?.includes(spanish.auth.screen.try_again));
});

test("a new Business whose first workspace load fails never shows the former Business's data", async () => {
  const page = await mount();
  await page.settle(() => !!page.host.querySelector('[data-testid="reception-row"]'));
  assert.ok(page.host.textContent?.includes(A.name));
  page.respond("workspace", () => Response.json({ code: "internal_error" }, { status: 500 }));
  await page.act(async () => page.context()!.chooseBusiness(B.grant_id));
  await page.settle(() => !!page.host.querySelector('[data-testid="server-error-screen"]'));
  assert.ok(page.host.querySelector('[data-testid="reception-row"]') === null);
  assert.equal(page.context()?.records.workspace ?? null, null);
});
