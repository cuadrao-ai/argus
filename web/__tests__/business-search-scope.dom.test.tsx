import { searchRow } from "./fixtures/grouped-business-search";
import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { Plus } from "lucide-react";
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import i18next from "i18next";
import { I18nextProvider } from "react-i18next";
import { ChatWorkspaceProvider, type ChatWorkspace } from "@/components/chat/ChatWorkspace";
import BusinessSearchPalette from "@/components/sidebar/BusinessSearchPalette";
import { createFixtureBusinessDataSource } from "@/components/business-app/fixture-data";
import { useVisibleBusinessSettings } from "@/components/business-app/useVisibleBusinessSettings";
import { useBusinessSearch } from "@/components/business-app/useBusinessSearch";
import type { SearchableList, SearchResultList } from "@/components/business-app/foundation/list-search";
import type { BusinessActions } from "@/components/business-app/business-actions";
import type { BusinessActivityPage } from "@/lib/business-activity-api";
import type { BusinessSearchResult } from "@/lib/business-search-api";
import spanish from "@/public/locales/es-419/common.json";

// The search window asks the server only for the kinds of results its scope keeps. A Facturación section keeps none,
// so its window offers "Filtrar <lista> por …" and never claims the whole Business has nothing.
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/business" });
  Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", { configurable: true, writable: true, value: true });
});
afterEach(async () => {
  (await import("@/components/layout/overlayStack")).resetOverlayStack();
  document.body.innerHTML = "";
  localStorage.clear();
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

const actions: BusinessActions = { create: [{ id: "upload_receipt", label: "Agregar", icon: Plus, run: () => undefined }], composer: [], starterEntries: [] };
const NONE: BusinessSearchResult = { groups: [] };

type ActivityServer = (query: string, cursor?: string) => Promise<BusinessActivityPage>;

async function mount(list: SearchableList | null, search: (query: string, signal?: AbortSignal) => Promise<BusinessSearchResult>, activity: ActivityServer = async () => ({ items: [], next_cursor: null })) {
  const queries: string[] = [];
  const serverScopes: (string | undefined)[] = [];
  const applied: string[] = [];
  const groupFilters: [SearchResultList, string, ...string[]][] = [];
  const activityReads: [string, string | undefined][] = [];
  const source = {
    ...createFixtureBusinessDataSource(),
    search: async (query: string, signal?: AbortSignal, scope?: "bandeja") => { queries.push(query); serverScopes.push(scope); return search(query, signal); },
    searchActivity: async (query: string, cursor?: string) => { activityReads.push([query, cursor]); return activity(query, cursor); },
  };
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  function Harness() {
    const visibleSettings = useVisibleBusinessSettings(null, { live: false, invitations: false, emailAvailable: true });
    const workspaceSearch = useBusinessSearch({ visibleSettings,
      source, openPanel: () => undefined, actions, canAdd: true, scope: "own", canExport: true, openExport: () => undefined,
      filterList: (target, query, kind) => groupFilters.push([target, query, ...(kind ? [kind] : [])]),
      listScope: list ? { list, apply: list === "activity" ? undefined : (query) => applied.push(query) } : null,
    });
    const [open, setOpen] = useState(false);
    const workspace = { id: "business", conversationSurface: "business", chatAvailable: false, search: workspaceSearch } as unknown as ChatWorkspace;
    return (
      <ChatWorkspaceProvider value={workspace}>
        <button type="button" data-testid="opener" onClick={() => setOpen(true)}>Buscar</button>
        {open ? <BusinessSearchPalette onClose={() => setOpen(false)} initialQuery="" search={workspace.search!} /> : null}
      </ChatWorkspaceProvider>
    );
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}><Harness /></I18nextProvider>));
  await act(async () => document.querySelector<HTMLButtonElement>('[data-testid="opener"]')!.click());
  return { queries, serverScopes, applied, groupFilters, activityReads, unmount: () => act(async () => root.unmount()) };
}

const wait = (ms: number) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });
async function type(value: string) {
  const input = document.querySelector<HTMLInputElement>("input")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
const window_ = () => ({
  searching: document.querySelector('[data-testid="workspace-search-results"] [role="status"]') !== null,
  failed: document.querySelector('[data-testid="workspace-search-results"] [role="alert"]') !== null,
  noMatch: document.querySelector('[data-testid="workspace-search-no-match"] p')?.textContent ?? null,
  filterRow: document.querySelector('[data-testid="workspace-search-filter-list"]')?.textContent ?? null,
  chip: document.querySelector('[data-testid="workspace-search-scope"]')?.textContent ?? null,
});

test("a Facturación section's window sends no Business search and shows no searching, failure or no-match", async () => {
  for (const list of ["invoices", "customers", "schedules"] as const) {
    const view = await mount(list, async () => { throw new Error("search must not run"); });
    try {
      await type("Brisa");
      const seen: ReturnType<typeof window_>[] = [];
      for (let i = 0; i < 12; i++) { seen.push(window_()); await wait(50); }
      seen.push(window_());
      assert.deepEqual(view.queries, [], `${list}: no request`);
      assert.ok(seen.every((state) => !state.searching), `${list}: never "Buscando"`);
      assert.ok(seen.every((state) => !state.failed), `${list}: no failure alert`);
      assert.ok(seen.every((state) => state.noMatch === null), `${list}: no "No encontramos nada"`);
      assert.ok(window_().filterRow?.includes("Brisa"), `${list}: the filter row stays`);
      assert.ok(window_().chip?.startsWith("En "), `${list}: the scope chip stays`);
    } finally { await view.unmount(); }
  }
});

test("removing a Facturación scope searches the whole Business", async () => {
  const view = await mount("invoices", async () => NONE);
  try {
    await type("Brisa");
    await wait(400);
    assert.deepEqual(view.queries, []);
    await act(async () => document.querySelector<HTMLButtonElement>('[data-testid="workspace-search-scope"] button')!.click());
    await wait(500);
    assert.deepEqual(view.queries, ["Brisa"], "the unscoped window asks the server");
    assert.equal(window_().chip, null);
    assert.ok(window_().noMatch?.includes("Brisa"));
  } finally { await view.unmount(); }
});

test("a scope that keeps results (Bandeja, Registros) and chat search still search and say when nothing matched", async () => {
  for (const list of ["inbox", "transactions", null] as const) {
    const view = await mount(list, async () => NONE);
    try {
      await type("Brisa");
      await wait(500);
      assert.deepEqual(view.queries, ["Brisa"], `${list}: one request`);
      assert.ok(window_().noMatch?.includes("Brisa"), `${list}: no-match copy`);
      assert.equal(window_().chip !== null, list !== null, `${list}: chip`);
    } finally { await view.unmount(); }
  }
});

test("a Bandeja window whose search fails shows the failure alert", async () => {
  const view = await mount("inbox", async () => { throw Object.assign(new Error("unavailable"), { status: 500 }); });
  try {
    await type("Brisa");
    await wait(500);
    assert.deepEqual(view.queries, ["Brisa"]);
    assert.equal(window_().failed, true);
  } finally { await view.unmount(); }
});

const panel = () => document.querySelector('[data-testid="workspace-search-panel"]');
const headerButton = (name: string) => [...document.querySelectorAll<HTMLButtonElement>(`button[aria-label="${name}"]`)].find((button) => button.tabIndex !== -1);

test("the X clears the search without closing", async () => {
  const view = await mount("inbox", async () => NONE);
  try {
    await type("Brisa");
    await act(async () => headerButton(spanish.business.transactions.layout.clear_search)!.click());
    assert.ok(panel());
    assert.equal(document.querySelector("input")?.value, "");
  } finally { await view.unmount(); }
});

test("Esc still closes the Business search window", async () => {
  const view = await mount("inbox", async () => NONE);
  try {
    await type("Brisa");
    await act(async () => { document.querySelector("input")!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })); });
    assert.ok(panel() === null);
  } finally { await view.unmount(); }
});

const change = (id: string, who: string, action: string, label?: string) => ({ id, occurred_at: "2026-11-10T14:00:00Z", actor: { display_name: who, shown_as: "name" as const, kind: "member" as const }, action, object: label ? { kind: "draft" as const, id: `draft-${id}`, label } : null });
const ACCOUNT: BusinessSearchResult = { groups: [{ kind: "accounts", total: 1, rows: [searchRow("accounts", "account-1", { title: "Cuenta de Lucía" })] }] };
const rows = () => [...document.querySelectorAll('[data-testid="workspace-search-results"] [data-workspace-group] :is([data-testid="workspace-hit-static"], [data-workspace-hit]:not([data-group-reveal], [data-group-load]))')].map((row) => row.textContent ?? "");
const removeChip = () => act(async () => document.querySelector<HTMLButtonElement>('[data-testid="workspace-search-scope"] button')!.click());

test("Actividad's window opens with its chip and lists the rows the server matched, with no list to filter", async () => {
  const view = await mount("activity", async () => ACCOUNT, async () => ({ items: [change("a1", "Lucía Peña", "approve_expense", "Ferretería La Esquina")], next_cursor: null }));
  try {
    assert.equal(window_().chip?.trim(), "En Actividad");
    await type("Lucía");
    await wait(500);
    assert.deepEqual(view.activityReads, [["Lucía", undefined]], "the server matches the query");
    assert.equal(rows().length, 1, "only Actividad's rows");
    assert.ok(rows()[0].includes("Lucía Peña aceptó un gasto"), rows()[0]);
    assert.ok(rows()[0].includes("Ferretería La Esquina"), rows()[0]);
    assert.equal(window_().filterRow, null, "Actividad has no filter to hand the query to");
  } finally { await view.unmount(); }
});

test("removing the Actividad chip searches the whole Business, as removing a list's chip does", async () => {
  for (const list of ["activity", "inbox"] as const) {
    const view = await mount(list, async () => ACCOUNT, async () => ({ items: [change("a1", "Lucía Peña", "receipt_upload")], next_cursor: null }));
    try {
      await type("Lucía");
      await wait(500);
      assert.ok(rows().every((row) => !row.includes("Cuenta de Lucía")), `${list}: the account is outside the scope`);
      await removeChip();
      await wait(500);
      assert.equal(window_().chip, null, list);
      assert.deepEqual(view.serverScopes, list === "inbox" ? ["bandeja", undefined] : [undefined]);
      assert.ok(rows().some((row) => row.includes("Cuenta de Lucía")), `${list}: the whole Business is searched`);
      assert.equal(rows().some((row) => row.includes("Lucía Peña subió un documento")), false, `${list}: unscoped search does not include Actividad`);
    } finally { await view.unmount(); }
  }
});

test("an Actividad search with no match says so in the search's own empty state", async () => {
  const view = await mount("activity", async () => ACCOUNT);
  try {
    await type("Brisa");
    await wait(500);
    assert.deepEqual(view.activityReads, [["Brisa", undefined]]);
    assert.ok(window_().noMatch?.includes("Brisa"));
    assert.equal(window_().chip?.trim(), "En Actividad");
  } finally { await view.unmount(); }
});

test("an Actividad search the server fails says the activity did not load", async () => {
  const view = await mount("activity", async () => NONE, async () => { throw Object.assign(new Error("unavailable"), { status: 503 }); });
  try {
    await type("Brisa");
    await wait(500);
    assert.equal(document.querySelector('[data-testid="workspace-search-results"] [role="alert"]')?.textContent, "No pudimos cargar la actividad");
    assert.equal(window_().noMatch, null);
  } finally { await view.unmount(); }
});

test("Cargar más reads Actividad's next rows by the server's cursor", async () => {
  const view = await mount("activity", async () => NONE, async (_query, cursor) => cursor
    ? { items: [change("a2", "Lucía Peña", "review_draft")], next_cursor: null }
    : { items: [change("a1", "Lucía Peña", "receipt_upload")], next_cursor: "next" });
  try {
    await type("Lucía");
    await wait(500);
    await act(async () => [...document.querySelectorAll<HTMLButtonElement>('[data-testid="workspace-search-results"] button')].find((button) => button.textContent?.trim() === "Cargar más")!.click());
    await wait(50);
    assert.deepEqual(view.activityReads, [["Lucía", undefined], ["Lucía", "next"]]);
    assert.deepEqual(rows().map((row) => row.includes("revisó un registro")), [false, true]);
  } finally { await view.unmount(); }
});

test("only visible shortcut titles match one or two letters, without a grouped request", async () => {
  const view = await mount(null, async () => NONE);
  try {
    await type("in");
    await wait(220);
    assert.equal(view.queries.length, 0);
    assert.ok(document.querySelector('[data-workspace-group="screens"]')?.textContent?.includes(spanish.business.nav.overview));
    await type("ta");
    await wait(220);
    assert.equal(view.queries.length, 0);
    assert.equal(document.querySelector('[data-workspace-group="screens"]')?.textContent?.includes(spanish.business.nav.business) ?? false, false);
  } finally { await view.unmount(); }
});

test("loading keeps the previous five grouped rows while a new answer is pending", async () => {
  const items = Array.from({ length: 5 }, (_, i) => searchRow("documents", `file-${i}`, { title: `Brisa ${i}`, note_snippet: { text: "🏠 café", highlights: [{ start: 2, end: 6 }] } }));
  let release: (answer: BusinessSearchResult) => void = () => undefined;
  let calls = 0;
  const view = await mount("inbox", async () => {
    if (++calls === 1) return { groups: [{ kind: "documents", total: 23, rows: items }] };
    return new Promise((resolve) => { release = resolve; });
  });
  try {
    await type("Brisa");
    await wait(230);
    const group = () => document.querySelector('[data-workspace-group="documents"]');
    assert.equal(group()?.querySelectorAll("[data-workspace-hit]").length, 5);
    assert.ok(group()?.textContent?.includes("23"));
    assert.ok([...group()!.querySelectorAll("strong")].some((mark) => mark.textContent === "café"));
    assert.equal(document.querySelector('[data-testid="workspace-search-filter-list"]')?.getAttribute("aria-pressed"), "true");
    await type("Café");
    await wait(230);
    assert.equal(group()?.querySelectorAll("[data-workspace-hit]").length, 5);
    assert.equal(document.querySelector('[role="status"] svg') === null, true);
    await act(async () => release(NONE));
    assert.equal(group() === null, true);
  } finally { await view.unmount(); }
});


test("a superseded query is aborted; a late response cannot overwrite the new rows", async () => {
  const pending = new Map<string, { signal?: AbortSignal; finish: (result: BusinessSearchResult) => void }>();
  const view = await mount(null, (query, signal) => new Promise((finish) => pending.set(query, { signal, finish })));
  const found = (title: string): BusinessSearchResult => ({ groups: [{ kind: "documents", total: 1, rows: [searchRow("documents", title, { title })] }] });
  try {
    await type("Viejo");
    await wait(220);
    await type("Nuevo");
    await wait(220);
    assert.equal(pending.get("Viejo")?.signal?.aborted, true);
    await act(async () => pending.get("Nuevo")?.finish(found("Nuevo")));
    await act(async () => pending.get("Viejo")?.finish(found("Viejo")));
    assert.deepEqual(view.queries, ["Viejo", "Nuevo"]);
    const results = document.querySelector('[data-workspace-group="documents"]');
    assert.equal(results?.textContent?.includes("Nuevo"), true);
    assert.equal(results?.textContent?.includes("Viejo"), false);
  } finally { await view.unmount(); }
});

test("a sender-only search has no group filter and stays visible in scoped Bandeja", async () => {
  const result: BusinessSearchResult = { groups: [{
    kind: "email_senders", total: 1, rows: [searchRow("email_senders", "sender", { title: "proveedor@example.test" })],
  }] };
  for (const scope of [null, "inbox"] as const) {
    const view = await mount(scope, async () => result);
    try {
      await type("proveedor");
      await wait(350);
      const group = document.querySelector('[data-workspace-group="email_senders"]');
      assert.equal(group?.textContent?.includes("proveedor@example.test"), true);
      assert.equal(group?.querySelector("[data-group-filter]") === null, true);
      assert.deepEqual(view.serverScopes, [scope ? "bandeja" : undefined]);
    } finally { await view.unmount(); }
  }
});

test("unscoped group filters are last and close search when they apply to the destination list", async () => {
  const filters = { documents: "inbox", email_deliveries: "inbox", expenses: "transactions", ventas: "transactions" } as const;
  const kinds = [...Object.keys(filters) as (keyof typeof filters)[], "accounts" as const];
  const result: BusinessSearchResult = { groups: kinds.map((kind) => ({ kind, total: 1, rows: [searchRow(kind, kind, { title: "Brisa" })] })) };
  const view = await mount(null, async () => result);
  try {
    for (const [kind, destination] of Object.entries(filters)) {
      await type("Brisa");
      await wait(350);
      const group = document.querySelector(`[data-workspace-group="${kind}"]`);
      const filter = group?.querySelector<HTMLButtonElement>("[data-group-filter]");
      const name = spanish.business.nav[destination];
      assert.equal(filter?.textContent, spanish.business.search.filter_list.replace("{{place}}", name).replace("{{query}}", "Brisa"));
      assert.equal(group?.lastElementChild === filter, true);
      assert.equal(document.querySelector('[data-workspace-group="accounts"] [data-group-filter]') === null, true);
      await act(async () => filter!.click());
      assert.equal(panel() === null, true);
      const recordKind = kind === "ventas" ? ["venta"] : kind === "expenses" ? ["gasto"] : [];
      assert.deepEqual(view.groupFilters.at(-1), [destination, "Brisa", ...recordKind]);
      await act(async () => document.querySelector<HTMLButtonElement>('[data-testid="opener"]')!.click());
    }
  } finally { await view.unmount(); }
});

test("an empty scoped search offers only that scope's filter and actions, never screens", async () => {
  for (const [list, allowed] of [["inbox", ["add", "copy_forward"]], ["transactions", ["add", "export"]]] as const) {
    const view = await mount(list, async () => NONE);
    try {
      await type("Brisa");
      await wait(350);
      assert.ok(window_().noMatch?.includes("Brisa"));
      assert.ok(window_().filterRow?.includes("Brisa"));
      assert.equal(document.querySelector('[data-workspace-group="screens"]') === null, true);
      const actions = [...document.querySelectorAll<HTMLElement>('[data-testid="workspace-search-no-match"] [data-search-key]')].map((row) => row.dataset.searchKey);
      assert.deepEqual(actions, allowed.map((id) => `actions:${id}`));
    } finally { await view.unmount(); }
  }
});
