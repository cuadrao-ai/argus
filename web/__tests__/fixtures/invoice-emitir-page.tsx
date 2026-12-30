import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue, PanelGuard } from "@/components/business-app/BusinessWorkspace";
import type { BusinessPermission } from "@/lib/business-api";
import type { InvoiceScope, SavedCustomer, SavedInvoice } from "@/lib/business-invoices-api";
import type { Clock } from "@/components/business-app/invoicing/use-invoice-reads";
import { invoicePage, invoiceScope, reviewDigest, savedCustomer, sentInvoice, serverCopy, shown } from "./business-invoice-fixture";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { removeSessionStored } from "@/lib/browser-storage";
import { supportEmail } from "@/lib/support-email";
import { keepOwnListSearch } from "./own-list-search";

let teardown = async () => {};
export const unmount = async () => { await teardown(); teardown = async () => {}; };
export const teardownWith = (down: () => Promise<void>) => { teardown = down; };

export async function registerEmitirPage() {
  await keepOwnListSearch();
  beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
  afterAll(async () => { await GlobalRegistrator.unregister(); });
  afterEach(async () => { await unmount(); (await import("@/components/business-app/foundation/toasts")).clearToasts(); (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; localStorage.clear(); });
}

/** A field of the open line of Detalles, by the name that the server gives to it. */
export const LINE_INPUT = (field: string) => `[data-testid="invoice-editor"] input[id^="invoice-"][id$="-${field}"]`;

/** No screen of these tests asks this many times, so a test that reaches it has a screen that asks in a loop. */
const CALLS_OF_A_LOOP = 200;
export const OWNER: BusinessPermission[] = ["read", "prepare", "approve", "manage", "download", "export"], EDITOR: BusinessPermission[] = ["read", "prepare", "download", "export"], READER: BusinessPermission[] = ["read"];
export type Route = "list" | "customers" | "customer" | "setup" | "read" | "save" | "review" | "issue" | "reconcile" | "amounts" | "file";
type Handler = (body: Record<string, never>, count: number, path: string) => unknown;
export const refusal = (status: number, code: string, context?: Record<string, unknown>) => Response.json({ type: `https://api.argus.app/problems/${code}`, title: "Refused", status, detail: "Synthetic refusal.", code, request_id: "synthetic-request-0001", context }, { status });
export const lost = () => { throw new TypeError("synthetic lost connection"); };
/** A request that stays open until the test answers it. */
export function held() { let release: (answer: unknown) => void = () => {}; const answer = new Promise<unknown>(resolve => { release = resolve; }); return { answer, release }; }
function routeOf(method: string, path: string): Route | null {
  const [, rest = ""] = path.split("/business/");
  if (rest === "customers" || rest.startsWith("customers/")) return method === "GET" ? "customers" : "customer";
  if (rest === "invoices") return method === "GET" ? "list" : "save";
  if (rest === "invoices/amounts") return "amounts";
  if (rest === "invoices/setup") return "setup";
  if (/^invoices\/[^/]+$/.test(rest)) return method === "GET" ? "read" : "save";
  const action = /^invoices\/[^/]+\/(review|issue|reconcile|artifacts\/(?:pdf|xml))$/.exec(rest)?.[1];
  return action ? action.startsWith("artifacts") ? "file" : action as Route : null;
}
export function movedClock() {
  let now = 0, next = 0; const timers = new Map<number, { at: number; run: () => void }>();
  const clock: Clock = { now: () => now, setTimeout: (run, ms) => { timers.set(++next, { at: now + ms, run }); return next; }, clearTimeout: id => { timers.delete(id as number); } };
  const pass = (seconds: number) => { now += seconds * 1000; for (const [id, timer] of [...timers]) if (timer.at <= now) { timers.delete(id); timer.run(); } };
  return { clock, pass };
}

export async function mount(options: { record?: SavedInvoice | null; others?: SavedInvoice[]; permissions?: BusinessPermission[]; entry?: boolean; language?: "es-419" | "en"; width?: number; billed?: [currency: string, sum: string][] } = {}) {
  const resize = (width: number) => (window as unknown as { happyDOM: { setWindowSize: (size: { width: number; height: number }) => void } }).happyDOM.setWindowSize({ width, height: 900 });
  resize(options.width ?? 1440);
  const { act, StrictMode } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { translate } = await import("../support/i18n-instance");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { periodRange } = await import("@/components/business-app/business-format");
  const { default: BusinessPanel } = await import("@/components/business-app/BusinessPanel");
  const { ToastBoundary } = await import("@/components/business-app/foundation/ToastViewport");
  const { primaryButtonClass } = await import("@/components/business-app/business-ui");
  const { default: ConnectedInvoicingWorkspace } = await import("@/components/business-app/invoicing/ConnectedInvoicingWorkspace");
  const i18n = await translate(options.language ?? "es-419");
  const previousFetch = globalThis.fetch, previousMock = process.env.NEXT_PUBLIC_MOCK_AUTH, previousGrant = getChosenGrant();
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; setChosenGrant(invoiceScope.grantId); removeSessionStored("cuadrao:invoice_commands:v2");
  const server = { record: options.record === undefined ? sentInvoice() : options.record };
  const saved = () => [...(server.record ? [server.record] : []), ...options.others ?? []];
  const calls: { route: Route; method: string; query: Record<string, string>; body: Record<string, unknown>; cut: () => boolean }[] = [], script: Partial<Record<Route, Handler>> = {};
  const own: Record<Route, (body: Record<string, never>, path: string, query: Record<string, string>) => unknown> = {
    list: (_, __, query) => ({ ...invoicePage(saved(), query.stage), summaries: (options.billed ?? []).map(([currency, billed]) => ({ currency, billed, collected: null, outstanding: null })) }),
    customers: () => ({ items: [savedCustomer()], total: 1, page: 1, page_size: 25 }),
    customer: body => ({ ...savedCustomer(), id: "60000000-0000-4000-8000-000000000006", data: (body as unknown as { data: SavedCustomer["data"] }).data }),
    setup: () => ({ profile: serverCopy().seller }),
    read: (_, path) => saved().find(record => path.endsWith(record.id)) ?? refusal(404, "business_record_not_found"),
    reconcile: () => server.record ?? refusal(404, "business_record_not_found"),
    save: body => (server.record = { ...sentInvoice(), data: (body as unknown as { data: SavedInvoice["data"] }).data, version: (server.record?.version ?? 0) + 1 }),
    review: () => ({ digest: reviewDigest, representation: serverCopy() }),
    issue: () => (server.record = sentInvoice("accepted")),
    amounts: () => ({ amounts: { subtotal: "3000.00", discount: "0.00", tax: "540.00", total: "3540.00" }, line_amounts: [{ id: "line-1", net: "3000.00", total: "3540.00" }] }),
    file: (_, path) => new Response("synthetic", { headers: { "Content-Type": path.endsWith("/pdf") ? "application/pdf" : "application/xml" } }),
  };
  globalThis.fetch = async (input, init) => {
    const url = new URL(String(input)), method = init?.method ?? "GET", route = routeOf(method, url.pathname), query = Object.fromEntries(url.searchParams), body = init?.body ? JSON.parse(String(init.body)) : {};
    if (!route) return new Response(null, { status: 404 });
    if (calls.length >= CALLS_OF_A_LOOP) throw new Error("the stand-in stopped answering");
    const count = calls.filter(call => call.route === route).length; calls.push({ route, method, query, body, cut: () => init?.signal?.aborted === true });
    const scripted = await script[route]?.(body, count, url.pathname), answer = scripted === undefined ? own[route](body, url.pathname, query) : scripted;
    if (answer instanceof Response) return answer;
    // Each invoice that the stand-in answers has the row of its own facts.
    const served = typeof answer === "object" && answer !== null && "revision_id" in answer ? shown(answer as SavedInvoice) : answer;
    return Response.json(served, { status: route === "issue" ? 202 : 200, headers: { "X-Request-Id": "synthetic-answer-0001" } });
  };
  const source = createFixtureBusinessDataSource(), reloads = { count: 0 }, opened: unknown[] = [];
  let guard: PanelGuard | null = null;
  // The screen's own entry takes no clock, so its time is real.
  const time = options.entry ? null : movedClock();
  const files: string[] = [], anchorClick = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function click() { files.push(this.download); };
  const context: BusinessContextValue = { invoicing: "available", userId: invoiceScope.userId, source, records: { workspace: await source.workspace(), inbox: [], notes: [], notesTruncated: false, emails: [], error: false }, spaces: [], chosen: { space_id: invoiceScope.businessId, grant_id: invoiceScope.grantId!, name: "Negocio sintético", role: "owner", capabilities: ["read"], permissions: options.permissions ?? OWNER, access_seen: true }, chooseBusiness: () => undefined, markAccessSeen: async () => undefined, revision: 0, reload: () => { reloads.count += 1; }, refresh: async () => "updated", period: periodRange("all"), setPeriod: () => undefined, panel: { kind: "invoicing" }, panelNow: () => ({ kind: "invoicing" }), openPanel: panel => { opened.push(panel); }, followReceiptList: () => undefined, guardPanel: next => { guard = next; return () => { guard = null; }; }, actions: { create: [] }, bridge: null, attachedReceipt: null, clearAttachedReceipt: () => undefined, emailRefresh: { refresh: () => undefined, refreshing: false, stalled: false }, retrySources: () => undefined };
  const may = (permission: BusinessPermission) => context.chosen!.permissions!.includes(permission);
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  /** Lets every answer that is already on its way reach the screen. */
  const settle = async () => { for (let turn = 0; turn < 4; turn += 1) await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); }); };
  const screen = (scope: InvoiceScope) => <StrictMode><I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><ToastBoundary>{options.entry ? <BusinessPanel /> : <ConnectedInvoicingWorkspace scope={scope} business="Negocio sintético" capabilities={{ prepare: may("prepare"), download: may("download") }} currency="DOP" clock={time?.clock} />}</ToastBoundary></BusinessContext.Provider></I18nextProvider></StrictMode>;
  await act(async () => { root.render(screen(invoiceScope)); });
  await settle();
  teardownWith(async () => {
    await act(async () => root.unmount()); host.remove(); globalThis.fetch = previousFetch; HTMLAnchorElement.prototype.click = anchorClick; setChosenGrant(previousGrant); if (previousMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousMock; removeSessionStored("cuadrao:invoice_commands:v2");
    assert.ok(calls.length < CALLS_OF_A_LOOP, `the screen asks in a loop: ${calls.length} requests, the last ones for ${calls.slice(-4).map(call => call.route).join(", ")}`);
  });
  const buttons = (name: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].filter(node => node.textContent?.trim() === name || node.getAttribute("aria-label") === name);
  const click = async (text: string) => { const [found] = buttons(text); assert.ok(found, `missing button ${text}`); await act(async () => found.click()); await settle(); };
  const openRow = async () => { const link = document.querySelector<HTMLButtonElement>("tbody tr td:first-child button, button[data-row]"); assert.ok(link, "missing invoice row"); await act(async () => link.click()); await settle(); };
  const press = async (text: string) => { const [found] = buttons(text); assert.ok(found, `missing button ${text}`); await act(async () => { found.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true })); }); };
  const release = async (text: string) => { const [found] = buttons(text); assert.ok(found, `missing button ${text}`); await act(async () => { found.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, detail: 1 })); }); await settle(); };
  const fill = async (selector: string, value: string) => { const input = document.querySelector<HTMLInputElement>(selector); assert.ok(input, `missing field ${selector}`); await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); }); };
  const panel = () => document.querySelector('[data-testid="side-drawer"], [role="dialog"][data-snap]');
  const pass = async (seconds: number) => { await act(async () => { if (time) time.pass(seconds); else await new Promise(resolve => setTimeout(resolve, seconds * 1000)); }); await settle(); };
  return {
    act, settle, click, press, release, fill, buttons, server, calls, reloads, opened, files, pass, resize,
    leave: () => act(async () => root.unmount()),
    /** The same person chooses another Business, and the screen gets its scope. */
    chooseBusiness: async (scope: InvoiceScope) => { setChosenGrant(scope.grantId); await act(async () => { root.render(screen(scope)); }); await settle(); },
    /** Another screen of the workspace is chosen: the open form answers first. */
    goElsewhere: async (proceed: () => void) => { await act(async () => { if (guard) guard({ kind: "overview" }, proceed); else proceed(); }); await settle(); },
    off: (text: string) => buttons(text).map(button => button.disabled || button.getAttribute("aria-disabled") === "true"),
    emitir: async (text = "Emitir factura") => { await pass(0.6); await click(text); },
    on: (route: Route, handler: Handler) => { script[route] = handler; },
    routes: (from = 0) => calls.slice(from).map(call => call.route),
    has: (text: string) => document.body.textContent?.includes(text) === true,
    openRow,
    /** Crear factura for the first saved customer, which goes on to Detalles by itself. */
    startInvoice: async () => {
      const search = "#invoice-customer-search", option = () => document.querySelector<HTMLButtonElement>('[role="option"]');
      await click(options.language === "en" ? "Create invoice" : "Crear factura");
      if (!option()) { await act(async () => document.querySelector<HTMLInputElement>(search)?.click()); await settle(); }
      await act(async () => option()?.click()); await settle();
    },
    /** Writes the open line of Detalles, and answers what it is when the form asks. */
    writeLine: async ({ description = "Servicio mensual", quantity = "1", price = "1500", kind = "Servicio" }: { description?: string; quantity?: string; price?: string; kind?: string | null } = {}) => {
      for (const [field, value] of Object.entries({ description, quantity, price })) await fill(LINE_INPUT(field), value);
      if (kind && document.querySelector('[data-testid="invoice-editor"] [role="group"][id$="-classification"]')) await click(kind);
    },
    /** A saved draft opens on Revisar. This walks back to its first step. */
    editDraft: async () => { await openRow(); for (let step = 0; step < 3; step += 1) await click(options.language === "en" ? "Back" : "Volver"); },
    /** The number of the open invoice, or what the panel is called. */
    title: () => { const name = panel()?.querySelector("h2")?.textContent ?? null; return name?.match(/E\d{12}/)?.[0] ?? name; },
    /** The buttons at the foot of the panel, from left to right. */
    foot: () => [...panel()?.querySelectorAll("[data-footer-slot] button") ?? []].filter(button => !button.closest('[role="menu"]')).map(button => button.textContent?.trim()),
    /** The status of the open invoice: its word and its tone. */
    badge: () => { const pill = panel()?.querySelector("[data-stage]"); return pill ? [pill.textContent, pill.classList.item(pill.classList.length - 1)] : null; },
    green: () => [...(panel()?.querySelectorAll("button, a") ?? [])].filter(button => button.className.includes(primaryButtonClass)).map(button => button.textContent?.trim()),
    /** What step 4 says: its heading, then each line under it. */
    says: () => { const heading = document.querySelector('[data-testid="invoice-editor"] h3'); return [heading, ...heading?.parentElement?.querySelectorAll(":scope > p") ?? []].map(node => node?.textContent ?? null); },
    rowBadge: () => document.querySelector("tbody tr td:last-child [data-stage]")?.textContent ?? null,
    tabs: () => [...document.querySelectorAll('[role="tab"]')].map(tab => tab.textContent),
    chosenTab: () => document.querySelector('[role="tab"][aria-selected="true"]')?.textContent ?? null,
    tab: async (name: string) => { const tab = [...document.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(node => node.textContent?.startsWith(name)); assert.ok(tab, `missing tab ${name}`); await act(async () => { tab.focus(); tab.click(); }); await settle(); },
    /** The text of every cell, row by row. */
    table: () => [...document.querySelectorAll("tbody tr")].map(row => [...row.children].map(cell => cell.textContent)),
    /** The text of every line of a phone's cards, card by card. */
    cards: () => [...document.querySelectorAll("button[data-row]")].map(card => [...card.children].map(part => part.textContent)),
    heading: () => document.querySelector('[data-testid="invoice-editor"] h3')?.textContent ?? null,
    editorOpen: () => document.querySelector('[data-testid="invoice-editor"]') !== null,
    documentText: () => document.querySelector('[data-testid="invoice-paper"], [data-testid="invoice-customer-document"]')?.textContent ?? "",
    notices: () => [...document.querySelectorAll<HTMLElement>('[data-testid="toast"]')].map(node => node.querySelector("p")?.textContent),
    focused: () => document.activeElement?.textContent ?? "",
  };
}
export type Page = Awaited<ReturnType<typeof mount>>;
export const LINE = {
  sent: "Esta factura ya se envió a la DGII. No se puede cambiar.",
  certificate: "Falta un certificado digital vigente para emitir.", support: `Escríbenos y te ayudamos. Escribir a ${supportEmail}`,
  waiting: "Enviada a la DGII. Esperando su respuesta.", files: "Todavía no tenemos el archivo de la factura.", rejected: "La DGII rechazó esta factura. Edítala y emítela de nuevo. Llevará otro número.",
  notIssued: "No pudimos emitir esta factura. Sigue como borrador.", moment: "Inténtalo de nuevo en un momento.", number: "Otro sistema ya usó ese número. Emítela de nuevo y usaremos el siguiente.",
  unknown: "Todavía no sabemos si la DGII recibió esta factura. No hagas otra por la misma venta.",
};
/** What step 4 says: its heading, then its lines. */
export const SAYS = {
  checking: ["Comprobando…", "Dale una última mirada. Al emitirla, la enviamos a la DGII y ya no podrás cambiarla."],
  ready: ["Tu factura está lista", "Dale una última mirada. Al emitirla, la enviamos a la DGII y ya no podrás cambiarla."],
  changed: ["Los datos cambiaron", "Revisa la factura otra vez antes de emitirla."],
  unknown: ["Todavía no sabemos si la DGII recibió esta factura", "No hagas otra por la misma venta."],
  failed: ["No pudimos cargar estos datos", "Tu borrador se conserva."],
  /** `why`: the reason and what to do. An invoice that stays rejected is no draft. */
  notIssued: (why: string, stays = "Sigue como borrador. ") => ["No pudimos emitir esta factura", `${stays}${why}`.trim()],
};
export async function onRevisar(options: Parameters<typeof mount>[0] = {}, before?: (page: Awaited<ReturnType<typeof mount>>) => void) {
  const page = await mount(options); before?.(page);
  await page.openRow();
  return page;
}

/** How a screen reader hears a line by itself: as an alert, as a status, or not at all. */
export function heardAs(text: string): string | null {
  const holders = [...document.querySelectorAll<HTMLElement>("p, div, span, strong")].filter(node => node.textContent?.includes(text));
  return holders.at(-1)?.closest('[role="alert"], [role="status"]')?.getAttribute("role") ?? null;
}

/** Text that reads as money outside the mark that «Ocultar montos» blurs. */
export function readableAmounts(): string[] {
  const found: string[] = [];
  const visit = (node: Node): void => {
    if (node.nodeType !== 3) return node.childNodes.forEach(visit);
    const text = node.textContent ?? "";
    if (/\d[.,]\d{2}(?!\d)/.test(text) && !node.parentElement?.closest(".cuadrao-amount")) found.push(text.trim());
  };
  visit(document.body);
  return found;
}
