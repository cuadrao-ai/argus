import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { GrantedSpace } from "@/lib/business-api";
import type { BusinessDataSource } from "@/components/business-app/business-data";
import spanish from "@/public/locales/es-419/common.json";

// Inicio and Actividad on a live Business: only what the server sends, never the local preview's samples.
let search = "";
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

// The Actividad feed answers from here; nothing else on these screens is served, so every other live read fails
// and must leave its element out rather than fall back to samples. No environment is changed.
const requested: (string | null)[] = [];
let feed: (cursor: string | null, filters?: import("@/lib/business-activity-api").BusinessActivityQuery) => Promise<unknown> = async () => ({ items: [], next_cursor: null });
mock.module("@/lib/business-activity-api", () => ({
  getBusinessActivity: (cursor: string | null, _signal?: AbortSignal, filters?: import("@/lib/business-activity-api").BusinessActivityQuery) => { requested.push(cursor); return feed(cursor, filters); },
}));

let registeredFetch: typeof globalThis.fetch;
let observer: IntersectionObserverCallback | undefined;
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  registeredFetch = globalThis.fetch;
  window.IntersectionObserver = class {
    constructor(callback: IntersectionObserverCallback) { observer = callback; }
    observe() {}
    disconnect() { observer = undefined; }
  } as unknown as typeof IntersectionObserver;
  globalThis.fetch = async () => { throw new Error("Unavailable"); };
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(() => {
  document.body.innerHTML = "";
  requested.length = 0;
});
afterAll(async () => {
  globalThis.fetch = registeredFetch;
  await GlobalRegistrator.unregister();
});

const OWN: GrantedSpace = { space_id: "s-own", name: "Ferretería Luna", grant_id: "g-own", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve", "manage", "assign_owner", "download", "export"], capabilities: ["read", "prepare", "approve"] } as GrantedSpace;

async function mount(query: string, overrides: Partial<BusinessDataSource> = {}, userId: string | null = null) {
  search = query;
  window.history.replaceState(null, "", `/biz?${query}`);
  const { act, useEffect } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessWorkspaceProvider } = await import("@/components/business-app/BusinessWorkspace");
  const { ToastBoundary } = await import("@/components/business-app/foundation/ToastViewport");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(null);
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const source = { ...createFixtureBusinessDataSource(), mode: "live", spaces: async () => [OWN], spaceDirectory: async () => ({ spaces: [OWN], closed_spaces: [] }), ...overrides };
  const shell = { currentView: "workspace", conversationId: null, isBelowTablet: false, sidebarCollapsed: false, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined };
  function Shell() {
    const workspace = useChatWorkspace();
    const connect = workspace?.onShellChange;
    useEffect(() => { connect?.(shell as never); }, [connect]);
    return <main>{workspace?.panel(shell as never)}</main>;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <ToastBoundary><BusinessWorkspaceProvider source={source as never} userId={userId}>
            <Shell />
          </BusinessWorkspaceProvider></ToastBoundary>
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    );
  });
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 120 && !done(); i += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
  };
  const wait = (ms: number) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });
  const click = (element: Element) => act(async () => { (element as HTMLElement).click(); });
  return { host, settle, wait, click, close: () => act(async () => root.unmount()) };
}

async function reachEnd() {
  const { act } = await import("react");
  await act(async () => { observer?.([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver); });
}

const item = (id: string, name: string, action: string, minutesAgo: number) => ({
  id, occurred_at: new Date(Date.now() - minutesAgo * 60_000).toISOString(), actor: { display_name: name, shown_as: "name", kind: "member" }, action, object: { kind: "draft", id: `d-${id}` },
});

describe("Actividad on a live Business", () => {
  test("lists the feed as it is: keeps the existing columns and loads the next cursor near the bottom", async () => {
    feed = async (cursor) => cursor
      ? { items: [item("a3", "Carlos Méndez", "receipt_upload", 300)], next_cursor: null }
      : { items: [item("a1", "Lucía Peña", "approve_expense", 5), item("a2", "Lucía Peña", "a_new_action", 40)], next_cursor: "c-2" };
    const page = await mount("view=activity");
    try {
      await page.settle(() => page.host.textContent?.includes("Lucía Peña") === true);
      const text = page.host.textContent ?? "";
      assert.ok(text.includes("Lucía Peña"));
      assert.ok(text.includes("hizo un cambio"), "an action the screen does not know yet reads as other");
      const headers = [...(page.host.querySelector('[data-testid="business-activity-draft"] [class*="h-12"]')?.children ?? [])].map((cell) => cell.textContent);
      assert.deepEqual(headers, ["Quién", "Qué pasó", "Área", "Hora"], "no Registro column until the feed names records");
      assert.equal([...page.host.querySelectorAll("button")].some((button) => button.textContent?.includes("Filtros")), true);
      assert.equal(page.host.querySelectorAll('[data-testid="business-activity-draft"] li button').length, 2, "each row opens the record it names");
      assert.equal(Boolean(observer), true);
      assert.equal(page.host.textContent?.includes("Cargar más"), false);
      await reachEnd();
      await page.settle(() => page.host.textContent?.includes("Carlos Méndez") === true);
      assert.deepEqual(requested, [null, "c-2"]);
      assert.equal([...page.host.querySelectorAll("button")].some((button) => button.textContent?.trim() === "Cargar más"), false);
    } finally { await page.close(); }
  });

  test("a server facet finds a person past the loaded page and restarts from the first cursor", async () => {
    const old = item("old", "Lucía Peña", "receipt_upload", 5);
    const match = item("match", "Carlos Méndez", "receipt_upload", 500);
    // Deliberately differ from the row labels: live facets and membership come from the response, never the loaded rows.
    const actors = [{ id: "actor-hidden", ...match.actor, display_name: "Cecilia Lugo" }];
    const facets = { actors, areas: ["documents"], action_groups: ["reviews"] };
    feed = async (_cursor, filters) => filters?.actor?.includes("actor-hidden")
      ? { items: [match], next_cursor: null, ...facets, actors: [] }
      : { items: [old], next_cursor: "unfiltered-2", ...facets };
    const page = await mount("view=activity");
    try {
      await page.settle(() => page.host.textContent?.includes("Lucía Peña") === true);
      assert.equal(page.host.textContent?.includes("Carlos Méndez"), false);
      const button = (label: string) => [...document.querySelectorAll("button")].find(row => row.textContent?.trim() === label)!;
      await page.click(button("Filtros"));
      const labels = () => [...document.querySelectorAll('[role="tabpanel"] label')].map(label => label.textContent?.trim());
      await page.click(button("Área"));
      assert.deepEqual(labels(), ["Seleccionar todo", "Documentos"]);
      await page.click(button("Acción"));
      assert.deepEqual(labels(), ["Seleccionar todo", spanish.business.activity_feed.groups.reviews]);
      await page.click(button("Persona"));
      assert.deepEqual(labels(), ["Seleccionar todo", "Cecilia Lugo"]);
      const choice = [...document.querySelectorAll("label")].find(label => label.textContent?.includes("Cecilia Lugo"));
      assert.equal(Boolean(choice), true);
      await page.click(choice!.querySelector("input")!);
      await page.click(button("Aplicar filtros") ?? button("Aplicar"));
      await page.settle(() => page.host.querySelector("li")?.textContent?.includes("Carlos Méndez") === true);
      assert.equal(page.host.textContent?.includes("Lucía Peña"), false);
      assert.match(page.host.querySelector("li")?.textContent ?? "", /Carlos Méndez/);
      assert.match(page.host.querySelector('[data-testid="activity-filter-chips"]')?.textContent ?? "", /Cecilia Lugo/);
      await page.click([...page.host.querySelectorAll("button")].find(control => control.textContent?.trim().startsWith("Filtros"))!);
      await page.click([...document.querySelectorAll('[role="tab"]')].find(control => control.textContent?.trim().startsWith("Persona"))!);
      assert.deepEqual(labels(), ["Seleccionar todo"]);
      assert.deepEqual(requested, [null, null]);
    } finally { await page.close(); }
  });

  test("filter changes discard a next page still in flight", async () => {
    const recent = item("first", "Lucía Peña", "receipt_upload", 5);
    const stale = item("stale", "Carlos Méndez", "receipt_upload", 50);
    let finish: (page: unknown) => void = () => { throw new Error("Next page not requested"); };
    feed = (cursor, filters) => cursor
      ? new Promise((resolve) => { finish = resolve; })
      : Promise.resolve(filters?.area?.length
        ? { items: [], next_cursor: null, actors: [] }
        : { items: [recent], next_cursor: "unfiltered-2", actors: [], areas: ["documents"] });
    const page = await mount("view=activity");
    try {
      await page.settle(() => Boolean(observer));
      await reachEnd();
      const button = (label: string) => [...document.querySelectorAll("button")].find(row => row.textContent?.trim() === label)!;
      await page.click(button("Filtros"));
      await page.click(button("Área"));
      const choice = [...document.querySelectorAll("label")].find(label => label.textContent?.trim() === "Documentos");
      assert.equal(Boolean(choice), true);
      await page.click(choice!.querySelector("input")!);
      await page.click(button("Aplicar filtros") ?? button("Aplicar"));
      await page.settle(() => requested.length === 3);
      const { act } = await import("react");
      await act(async () => { finish({ items: [stale], next_cursor: null }); });
      assert.deepEqual(requested, [null, "unfiltered-2", null]);
      assert.equal(page.host.textContent?.includes("Carlos Méndez"), false);
      assert.equal(page.host.textContent?.includes("Lucía Peña"), false);
      assert.equal(page.host.textContent?.includes(spanish.business.activity_feed.filtered_title), true);
    } finally { await page.close(); }
  });

  test("a failed first page names the server's reference and offers a way back", async () => {
    feed = async () => { throw Object.assign(new Error("Unavailable"), { status: 503, requestId: "req-7f3a" }); };
    const page = await mount("view=activity");
    try {
      await page.settle(() => page.host.textContent?.includes("No pudimos cargar la actividad") === true);
      const text = page.host.textContent ?? "";
      assert.ok(text.includes("req-7f3a"));
      assert.ok(text.includes("Reintentar"));
      assert.ok(text.includes("Ir a Inicio"));
    } finally { await page.close(); }
  });
});

for (const action of ["delete_document", "restore_document"] as const) {
  test(`Actividad links ${action} to the document's current surface`, async () => {
    feed = async () => ({ items: [{ ...item("document-event", "Lucía Peña", action, 5), object: { kind: "receipt", id: "rcpt-blurry", label: "Documento equivocado" } }], next_cursor: null });
    const page = await mount("view=activity");
    try {
      const label = action === "delete_document" ? "Ver en Eliminados" : "Abrir";
      await page.settle(() => page.host.textContent?.includes(label) === true);
      const row = [...page.host.querySelectorAll<HTMLButtonElement>('[data-testid="business-activity-draft"] button')].find(button => button.textContent?.includes(label));
      assert.ok(row);
      assert.match(row.textContent ?? "", action === "delete_document" ? /eliminó Documento equivocado/ : /restauró Documento equivocado/);
      await page.click(row);
      if (action === "delete_document") {
        await page.settle(() => !!page.host.querySelector('#reception-tab-eliminados[aria-selected="true"]'));
        assert.ok(page.host.querySelector('#reception-tab-eliminados[aria-selected="true"]'));
      } else {
        await page.settle(() => !!document.querySelector('[data-testid="receipt-original-source"]'));
        assert.ok(document.querySelector('[data-testid="receipt-original-source"]'));
      }
    } finally { await page.close(); }
  });
}

const activityRow = (page: { host: HTMLElement }, words: string) => [...page.host.querySelectorAll<HTMLButtonElement>('[data-testid="business-activity-draft"] li button')].find((button) => button.textContent?.includes(words));

describe("an Actividad row opens what it is about", () => {
  test("an upload opens its receipt", async () => {
    feed = async () => ({ items: [{ ...item("upload", "Lucía Peña", "receipt_upload", 5), object: { kind: "receipt", id: "rcpt-blurry", label: "IMG_2209.jpg" } }], next_cursor: null });
    const page = await mount("view=activity");
    try {
      await page.settle(() => Boolean(activityRow(page, "subió un documento")));
      const row = activityRow(page, "subió un documento");
      assert.ok(row, "the upload row is a button");
      await page.click(row);
      await page.settle(() => !!document.querySelector('[data-testid="receipt-original-source"]'));
      assert.ok(document.querySelector('[data-testid="receipt-original-source"]'), "the receipt opened");
    } finally { await page.close(); }
  });

  test("an approval opens its record", async () => {
    const { dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
    const asked: string[] = [];
    const fixture = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource();
    feed = async () => ({ items: [{ ...item("approval", "Lucía Peña", "approve_expense", 5), object: { kind: "draft", id: dossierFixtureIds.ready, label: "Ferretería La Esquina" } }], next_cursor: null });
    const page = await mount("view=activity", { dossier: (id: string) => { asked.push(id); return fixture.dossier(id); } });
    try {
      await page.settle(() => Boolean(activityRow(page, "aceptó un gasto")));
      const row = activityRow(page, "aceptó un gasto");
      assert.ok(row, "the approval row is a button");
      await page.click(row);
      await page.settle(() => asked.length > 0 && !!document.querySelector('[data-testid="business-record-review"]'));
      assert.deepEqual([...new Set(asked)], [dossierFixtureIds.ready], "the record the row names is the one read");
      assert.ok(document.querySelector('[data-testid="business-record-review"]'), "the record opened");
    } finally { await page.close(); }
  });

  test("a row that names no document or record stays plain", async () => {
    feed = async () => ({ items: [
      { ...item("role", "Lucía Peña", "change_role", 5), object: { kind: "grant", id: "grant-1", label: "Ana Editora" } },
      { ...item("invite", "Lucía Peña", "invite_access", 6), object: { kind: "invite", id: "invite-1" } },
      { ...item("rnc", "Lucía Peña", "set_business_rnc", 7), object: null },
      { ...item("upload", "Lucía Peña", "receipt_upload", 8), object: null },
    ], next_cursor: null });
    const page = await mount("view=activity");
    try {
      await page.settle(() => page.host.textContent?.includes("cambió un rol") === true);
      assert.equal(page.host.querySelectorAll('[data-testid="business-activity-draft"] li').length, 4);
      assert.equal(page.host.querySelectorAll('[data-testid="business-activity-draft"] li button').length, 0);
    } finally { await page.close(); }
  });

  test("a row whose receipt the server no longer has closes it with the receipt's own notice", async () => {
    const { clearToasts } = await import("@/components/business-app/foundation/toasts");
    clearToasts();
    feed = async () => ({ items: [{ ...item("upload", "Lucía Peña", "receipt_upload", 5), object: { kind: "receipt", id: "rcpt-gone", label: "factura.pdf" } }], next_cursor: null });
    const page = await mount("view=activity", { receipt: async () => { throw Object.assign(new Error("receipt_not_found"), { status: 404, code: "receipt_not_found" }); } });
    try {
      await page.settle(() => Boolean(activityRow(page, "subió un documento")));
      await page.click(activityRow(page, "subió un documento")!);
      const notices = () => [...document.querySelectorAll('[data-testid="toast-viewport"] [data-testid="toast"]')].map((toast) => toast.textContent ?? "");
      await page.settle(() => notices().length > 0);
      assert.equal(notices().length, 1, "one notice");
      assert.ok(notices()[0].includes("Ese documento ya no está."), notices()[0]);
      assert.ok(document.querySelector('[data-testid="receipt-load-error"]') === null, "no dead panel");
      assert.ok(document.querySelector('[data-testid="side-drawer"]') === null, "no record tray");
    } finally { clearToasts(); await page.close(); }
  });
});

for (const [action, words] of [["purge_document", "borró definitivamente un documento."], ["expire_document", "borró definitivamente un documento de Eliminados."]] as const) {
  test(`Actividad shows ${action} with no name and no link`, async () => {
    const actor = action === "expire_document" ? { display_name: null, shown_as: null, kind: "extractor" } : { display_name: "Lucía Peña", shown_as: "name", kind: "member" };
    feed = async () => ({ items: [{ ...item("purge-event", "Lucía Peña", action, 5), actor, object: null }], next_cursor: null });
    const page = await mount("view=activity");
    try {
      await page.settle(() => page.host.textContent?.includes(words) === true);
      const surface = page.host.querySelector('[data-testid="business-activity-draft"]');
      assert.ok(surface);
      assert.ok(surface.textContent?.includes(action === "expire_document" ? "Cuadrao" : "Lucía Peña"));
      assert.equal([...surface.querySelectorAll("button")].filter(button => button.textContent?.includes("borró definitivamente")).length, 0);
    } finally { await page.close(); }
  });
}

test("Actividad names a purged document as un documento, with no link, on every entry", async () => {
  const gone = { kind: "receipt", id: "rcpt-gone", label: null, purged: true };
  feed = async () => ({ items: [
    { ...item("gone-restore", "Lucía Peña", "restore_document", 5), object: gone },
    { ...item("gone-delete", "Lucía Peña", "delete_document", 6), object: gone },
    { ...item("gone-upload", "Lucía Peña", "receipt_upload", 7), object: null },
  ], next_cursor: null });
  const page = await mount("view=activity");
  try {
    await page.settle(() => page.host.textContent?.includes("eliminó un documento.") === true);
    const surface = page.host.querySelector('[data-testid="business-activity-draft"]');
    assert.ok(surface);
    const text = surface.textContent ?? "";
    for (const words of ["Restauró un documento.", "restauró un documento.", "Eliminó un documento.", "eliminó un documento.", "Subió un documento", "subió un documento"]) assert.ok(text.includes(words), words);
    assert.doesNotMatch(text, /Documento\.|Ver en Eliminados|Abrir/);
    assert.equal(surface.querySelectorAll("li button").length, 0, "no entry opens the purged document");
  } finally { await page.close(); }
});

describe("Actividad failures carry a reference", () => {
  const failWith = (requestId?: string) => async () => { throw Object.assign(new Error("Unavailable"), { status: 503, ...(requestId ? { requestId } : {}) }); };

  test("a failed first page without a request id still shows a Ref. and Reintentar", async () => {
    feed = failWith();
    const page = await mount("view=activity");
    try {
      await page.settle(() => page.host.textContent?.includes("No pudimos cargar la actividad") === true);
      const text = page.host.textContent ?? "";
      assert.match(text, /Ref\. c[0-9a-f]{7}/);
      assert.ok(text.includes("Reintentar"));
      assert.ok(text.includes("Ir a Inicio"));
    } finally { await page.close(); }
  });

  for (const [label, requestId, expected] of [["the server's request id", "req-5b21c9de", /Ref\. req-5b21/], ["a generated reference when the server sent none", undefined, /Ref\. c[0-9a-f]{7}/]] as const) {
    test(`a failed next page keeps the rows and shows ${label}`, async () => {
      feed = async (cursor) => {
        if (cursor) return failWith(requestId)();
        return { items: [item("a1", "Lucía Peña", "approve_expense", 5)], next_cursor: "c-2" };
      };
      const page = await mount("view=activity");
      try {
        await page.settle(() => page.host.textContent?.includes("Lucía Peña") === true);
        await reachEnd();
        await page.settle(() => page.host.textContent?.includes("No pudimos cargar más actividad") === true);
        const text = page.host.textContent ?? "";
        assert.match(text, expected);
        assert.ok(text.includes("Lucía Peña"), "the rows already shown stay");
        assert.ok([...page.host.querySelectorAll("button")].some((button) => button.textContent?.trim() === "Reintentar"), "and so does the way to try again");
      } finally { await page.close(); }
    });
  }
});

describe("Inicio on a live Business", () => {
  for (const status of [403, 404]) test(`a ${status} refusal replaces Inicio with the chosen Business access line`, async () => {
    const { getBusinessWorkspace } = await import("@/lib/business-api");
    const priorFetch = globalThis.fetch;
    const priorAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
    process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
    globalThis.fetch = async (url, init) => {
      if (new URL(String(url)).pathname.endsWith("/business/workspace")) return Response.json({ code: "business_unavailable" }, { status });
      return priorFetch(url, init);
    };
    try {
      const page = await mount("view=overview", { workspace: getBusinessWorkspace });
      try {
        const line = spanish.business.lifecycle.errors.business_unavailable;
        await page.settle(() => page.host.textContent?.includes(line) === true);
        assert.equal(page.host.querySelector('[role="alert"]')?.textContent, line);
        assert.ok(page.host.querySelector('[data-testid="home-overview"]') === null);
        assert.doesNotMatch(page.host.textContent ?? "", /Reintentar/);
      } finally { await page.close(); }
    } finally {
      globalThis.fetch = priorFetch;
      if (priorAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = priorAuth;
    }
  });

  const failedCard = (page: { host: HTMLElement }) => page.host.querySelector('[data-testid="home-attention"] [role="status"]') === null && page.host.textContent?.includes("No pudimos cargar lo pendiente.") === true;
  const cardReference = (page: { host: HTMLElement }) => page.host.querySelector('[data-testid="home-attention"] [data-testid="error-reference"]')?.getAttribute("title") ?? "";

  test("a failed card with no request id shows a generated Ref. beside Reintentar", async () => {
    const page = await mount("view=overview", { receiptPage: async () => { throw Object.assign(new Error("Conflict"), { status: 409, code: "conflict" }); } });
    try {
      await page.settle(() => failedCard(page));
      assert.match(cardReference(page), /^c[0-9a-f]{8}$/);
      assert.ok(page.host.querySelector('[data-testid="home-attention"]')?.textContent?.includes("Reintentar"));
    } finally { await page.close(); }
  });

  const emptyBandeja = async (count = 0): Promise<Partial<BusinessDataSource>> => {
    const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
    const base = createFixtureBusinessDataSource();
    return { receipts: async () => [], receiptPage: async (...args: Parameters<NonNullable<typeof base.receiptPage>>) => {
      const page = await base.receiptPage!(...args);
      return { items: [], activity: { ...page.activity, pending_review_count: count, bandeja_attention_count: 0, bandeja_listo_count: count } };
    } };
  };
  const card = (page: { host: HTMLElement }) => page.host.querySelector('[data-testid="home-attention"]');

  test("shows a skeleton while the review count loads, never Todo al día", async () => {
    const page = await mount("view=overview", { receiptPage: () => new Promise(() => undefined) }, "u-1");
    try {
      await page.settle(() => card(page) !== null);
      await page.wait(600);
      assert.ok(card(page)?.querySelector('[aria-busy="true"]'), "a skeleton stands where the count will");
      assert.equal(page.host.textContent?.includes("Todo al día"), false);
    } finally { await page.close(); }
  });

  test("a failed shared receipt load shows its reference and retry, then recovers", async () => {
    const recovered = await emptyBandeja(3);
    let failedRead = true;
    const page = await mount("view=overview", { receiptPage: async (...args) => {
      if (failedRead) throw Object.assign(new Error("Unavailable"), { status: 500, requestId: "req-9c2d41ab" });
      return recovered.receiptPage!(...args);
    } }, "u-1");
    try {
      await page.settle(() => page.host.querySelector('[data-testid="server-error-screen"]') !== null);
      const failed = page.host.querySelector('[data-testid="server-error-screen"]');
      assert.ok(failed, "the count's failure is shown");
      assert.ok(failed.textContent?.includes("req-9c2d"), "the server's reference");
      assert.equal(page.host.textContent?.includes("Todo al día"), false, "a failed count is not zero");
      failedRead = false;
      const retry = [...failed.querySelectorAll("button")].find((button) => button.textContent?.trim() === "Intentar de nuevo");
      assert.ok(retry);
      await page.click(retry);
      await page.settle(() => page.host.querySelector('[data-testid="home-attention-count"]') !== null);
      assert.equal(page.host.querySelector('[data-testid="home-attention-count"]')?.textContent, page.host.querySelector('[data-testid="business-inbox-count"]')?.textContent ?? "3", "the sidebar's one count");
      assert.ok(page.host.querySelector('[data-testid="server-error-screen"]') === null);
    } finally { await page.close(); }
  });

  test("an unknown review count keeps the Bandeja rows the server did send", async () => {
    const page = await mount("view=overview", { receiptPage: undefined }, "u-1");
    try {
      await page.settle(() => (card(page)?.querySelectorAll("li[data-kind]").length ?? 0) > 0);
      assert.ok((card(page)?.querySelectorAll("li[data-kind]").length ?? 0) > 0, "the rows the server sent");
      assert.ok(card(page)?.querySelector('[data-testid="home-attention-count"]') === null, "no count it could not read");
    } finally { await page.close(); }
  });

  test("a failed shared receipt load without a request id still shows a reference", async () => {
    const page = await mount("view=overview", { receiptPage: async () => { throw Object.assign(new Error("Unavailable"), { status: 500 }); } }, "u-1");
    try {
      await page.settle(() => page.host.querySelector('[data-testid="server-error-screen"]') !== null);
      assert.match(page.host.querySelector('[data-testid="server-error-screen"]')?.textContent ?? "", /Ref\. c[0-9a-f]{7}/);
      assert.equal(page.host.textContent?.includes("Todo al día"), false);
    } finally { await page.close(); }
  });

  test("says Todo al día only when the server counted zero", async () => {
    const page = await mount("view=overview", await emptyBandeja(), "u-1");
    try {
      await page.settle(() => card(page)?.textContent?.includes("Todo al día") === true);
      assert.ok(card(page)?.textContent?.includes("Todo al día"));
      assert.ok(page.host.querySelector('[data-testid="home-attention-count"]') === null);
    } finally { await page.close(); }
  });

  test("shows no sample recents or setup, and no count it could not read", async () => {
    const page = await mount("view=overview", { receiptPage: undefined, setup: undefined });
    try {
      await page.settle(() => (card(page)?.querySelectorAll("li[data-kind]").length ?? 0) > 0);
      const text = page.host.textContent ?? "";
      for (const sample of ["Factura a Taller Brisa", "Configurar negocio", "Continuar trabajando", "facturas en borrador"]) {
        assert.ok(!text.includes(sample), `no "${sample}" on a live Business without its data`);
      }
    } finally { await page.close(); }
  });
});
