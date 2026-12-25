import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import type { BusinessPermission } from "@/lib/business-api";
import type { SavedInvoice, SendState } from "@/lib/business-invoices-api";
import type { Clock } from "@/components/business-app/invoicing/use-invoice-reads";
import { invoiceScope, reviewDigest, savedCustomer, sentInvoice, serverCopy } from "./fixtures/business-invoice-fixture";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { removeSessionStored } from "@/lib/browser-storage";
import { supportEmail } from "@/lib/support-email";
import { keepOwnListSearch } from "./fixtures/own-list-search";

await keepOwnListSearch();

beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
afterAll(async () => { await GlobalRegistrator.unregister(); });
let close = async () => {};
afterEach(async () => { await close(); close = async () => {}; (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; });

const OWNER: BusinessPermission[] = ["read", "prepare", "approve", "manage", "download", "export"], EDITOR: BusinessPermission[] = ["read", "prepare", "download", "export"], READER: BusinessPermission[] = ["read"];
type Route = "list" | "customers" | "read" | "save" | "review" | "issue" | "reconcile" | "amounts" | "file";
/** A handler answers with a Response, or with the body of a 200. Nothing means the stand-in's own answer. */
type Handler = (body: Record<string, never>, count: number) => unknown;
const refusal = (status: number, code: string, context?: Record<string, unknown>) => Response.json({ type: `https://api.argus.app/problems/${code}`, title: "Refused", status, detail: "Synthetic refusal.", code, request_id: "synthetic-request-0001", context }, { status });
const lost = () => { throw new TypeError("synthetic lost connection"); };
/** A request that stays open until the test answers it. */
function held() { let release: (answer: unknown) => void = () => {}; const answer = new Promise<unknown>(resolve => { release = resolve; }); return { answer, release }; }
function routeOf(method: string, path: string): Route | null {
  const [, rest = ""] = path.split("/business/");
  if (rest === "customers" || rest.startsWith("customers/")) return method === "GET" ? "customers" : null;
  if (rest === "invoices") return method === "GET" ? "list" : "save";
  if (rest === "invoices/amounts") return "amounts";
  if (/^invoices\/[^/]+$/.test(rest)) return method === "GET" ? "read" : "save";
  const action = /^invoices\/[^/]+\/(review|issue|reconcile|artifacts\/(?:pdf|xml))$/.exec(rest)?.[1];
  return action ? action.startsWith("artifacts") ? "file" : action as Route : null;
}
/** A clock the test moves. The screen's own timers run on it. */
function movedClock() {
  let now = 0, next = 0; const timers = new Map<number, { at: number; run: () => void }>();
  const clock: Clock = { now: () => now, setTimeout: (run, ms) => { timers.set(++next, { at: now + ms, run }); return next; }, clearTimeout: id => { timers.delete(id as number); } };
  const pass = (seconds: number) => { now += seconds * 1000; for (const [id, timer] of [...timers]) if (timer.at <= now) { timers.delete(id); timer.run(); } };
  return { clock, pass };
}

async function mount(options: { record?: SavedInvoice | null; permissions?: BusinessPermission[]; entry?: boolean; language?: "es-419" | "en"; clock?: Clock; billed?: [currency: string, sum: string][] } = {}) {
  const { act, StrictMode } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const i18next = (await import("i18next")).default;
  const { dgiiChoiceLabel } = await import("@/lib/dgii-labels");
  const english = (await import("@/public/locales/en/common.json")).default, spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { periodRange } = await import("@/components/business-app/business-format");
  const { default: BusinessPanel } = await import("@/components/business-app/BusinessPanel");
  const { primaryButtonClass } = await import("@/components/business-app/business-ui");
  const { default: ConnectedInvoicingWorkspace } = await import("@/components/business-app/invoicing/ConnectedInvoicingWorkspace");
  const i18n = i18next.createInstance().use(dgiiChoiceLabel);
  await i18n.init({ lng: options.language ?? "es-419", resources: { en: { translation: english }, "es-419": { translation: spanish } }, postProcess: dgiiChoiceLabel.name, postProcessPassResolved: true });
  const previousFetch = globalThis.fetch, previousMock = process.env.NEXT_PUBLIC_MOCK_AUTH, previousGrant = getChosenGrant();
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; setChosenGrant(invoiceScope.grantId); removeSessionStored("cuadrao:invoice_commands:v2");
  const server = { record: options.record === undefined ? sentInvoice() : options.record };
  const calls: { route: Route; method: string; body: Record<string, unknown> }[] = [], script: Partial<Record<Route, Handler>> = {};
  const stageCounts = () => server.record ? { [server.record.stage]: 1 } : {};
  const own: Record<Route, (body: Record<string, never>) => unknown> = {
    list: () => ({ items: server.record ? [server.record] : [], total: server.record ? 1 : 0, page: 1, page_size: 25, stage_counts: stageCounts(), summaries: (options.billed ?? []).map(([currency, billed]) => ({ currency, billed, collected: null, outstanding: null })), query_version: "synthetic" }),
    customers: () => ({ items: [savedCustomer()], total: 1, page: 1, page_size: 25 }),
    read: () => server.record ?? refusal(404, "business_record_not_found"),
    reconcile: () => server.record ?? refusal(404, "business_record_not_found"),
    save: body => (server.record = { ...sentInvoice(), data: (body as unknown as { data: SavedInvoice["data"] }).data, version: (server.record?.version ?? 0) + 1 }),
    review: () => ({ digest: reviewDigest, representation: serverCopy() }),
    issue: () => (server.record = sentInvoice("accepted")),
    amounts: () => ({ amounts: { subtotal: "3000.00", discount: "0.00", tax: "540.00", total: "3540.00" }, line_amounts: [{ id: "line-1", net: "3000.00", total: "3540.00" }] }),
    file: () => new Response("synthetic", { headers: { "Content-Type": "application/pdf" } }),
  };
  globalThis.fetch = async (input, init) => {
    const url = new URL(String(input)), method = init?.method ?? "GET", route = routeOf(method, url.pathname), body = init?.body ? JSON.parse(String(init.body)) : {};
    if (!route) return new Response(null, { status: 404 });
    const count = calls.filter(call => call.route === route).length; calls.push({ route, method, body });
    const scripted = await script[route]?.(body, count), answer = scripted === undefined ? own[route](body) : scripted;
    return answer instanceof Response ? answer : Response.json(answer, { status: route === "issue" ? 202 : 200, headers: { "X-Request-Id": "synthetic-answer-0001" } });
  };
  const source = createFixtureBusinessDataSource(), reloads = { count: 0 }, opened: unknown[] = [];
  const context: BusinessContextValue = { invoicing: "available", userId: invoiceScope.userId, source, records: { workspace: await source.workspace(), inbox: [], notes: [], notesTruncated: false, emails: [], error: false }, spaces: [], chosen: { space_id: invoiceScope.businessId, grant_id: invoiceScope.grantId!, name: "Negocio sintético", role: "owner", capabilities: ["read"], permissions: options.permissions ?? OWNER, access_seen: true }, chooseBusiness: () => undefined, markAccessSeen: async () => undefined, revision: 0, reload: () => { reloads.count += 1; }, refresh: async () => "updated", period: periodRange("all"), setPeriod: () => undefined, panel: { kind: "invoicing" }, panelNow: () => ({ kind: "invoicing" }), openPanel: panel => { opened.push(panel); }, followReceiptList: () => undefined, guardPanel: () => () => undefined, actions: { create: [] }, bridge: null, attachedReceipt: null, clearAttachedReceipt: () => undefined, emailRefresh: { refresh: () => undefined, refreshing: false, stalled: false }, retrySources: () => undefined };
  const may = (permission: BusinessPermission) => context.chosen!.permissions!.includes(permission);
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  /** Lets every answer that is already on its way reach the screen. */
  const settle = async () => { for (let turn = 0; turn < 4; turn += 1) await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); }); };
  await act(async () => { root.render(<StrictMode><I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}>{options.entry ? <BusinessPanel /> : <ConnectedInvoicingWorkspace scope={invoiceScope} business="Negocio sintético" capabilities={{ prepare: may("prepare"), download: may("download") }} currency="DOP" clock={options.clock} />}</BusinessContext.Provider></I18nextProvider></StrictMode>); });
  await settle();
  close = async () => { await act(async () => root.unmount()); host.remove(); globalThis.fetch = previousFetch; setChosenGrant(previousGrant); if (previousMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousMock; removeSessionStored("cuadrao:invoice_commands:v2"); };
  const buttons = (text: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].filter(node => node.textContent?.trim() === text);
  const click = async (text: string) => { const [found] = buttons(text); assert.ok(found, `missing button ${text}`); await act(async () => found.click()); await settle(); };
  const fill = async (selector: string, value: string) => { const input = document.querySelector<HTMLInputElement>(selector); assert.ok(input, `missing field ${selector}`); await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); }); };
  const panel = () => document.querySelector('[data-testid="side-drawer"]');
  return {
    act, settle, click, fill, buttons, server, calls, reloads, opened,
    on: (route: Route, handler: Handler) => { script[route] = handler; },
    routes: (from = 0) => calls.slice(from).map(call => call.route),
    has: (text: string) => document.body.textContent?.includes(text) === true,
    openRow: async () => { const link = document.querySelector<HTMLButtonElement>("tbody tr td:first-child button"); assert.ok(link, "missing invoice row"); await act(async () => link.click()); await settle(); },
    title: () => panel()?.querySelector("h2")?.textContent ?? null,
    badge: () => { const badge = panel()?.querySelector("[data-state]"); return badge ? [badge.textContent, badge.getAttribute("data-state")] : null; },
    /** The green buttons of the open panel, by their words. */
    green: () => [...(panel()?.querySelectorAll("button") ?? [])].filter(button => button.className.includes(primaryButtonClass)).map(button => button.textContent?.trim()),
    rowBadge: () => document.querySelector("tbody tr td:last-child [data-state]")?.textContent ?? null,
    heading: () => document.querySelector('[data-testid="invoice-editor"] h3')?.textContent ?? null,
    editorOpen: () => document.querySelector('[data-testid="invoice-editor"]') !== null,
    documentText: () => document.querySelector('[data-testid="invoice-customer-document"]')?.textContent ?? "",
    focused: () => document.activeElement?.textContent ?? "",
  };
}
const LINE = {
  help: "Dale una última mirada. Al emitirla, la enviamos a la DGII y ya no podrás cambiarla.", changed: "Los datos cambiaron. Revisa la factura otra vez antes de emitirla.", sent: "Esta factura ya se envió a la DGII. No se puede cambiar.",
  certificate: "Falta un certificado digital vigente para emitir.", numbers: "No hay comprobantes disponibles para E32 · Consumo.", support: `Escríbenos a ${supportEmail} y te ayudamos.`,
  waiting: "Enviada a la DGII. Esperando su respuesta.", files: "Todavía no tenemos el PDF ni el XML.", rejected: "La DGII rechazó esta factura. Edítala y emítela de nuevo. Llevará otro número.",
  notIssued: "No pudimos emitir esta factura. Sigue como borrador.", moment: "Inténtalo de nuevo en un momento.", number: "Otro sistema ya usó ese número. Emítela de nuevo y usaremos el siguiente.",
  unknown: "Todavía no sabemos si la DGII recibió esta factura. No hagas otra por la misma venta.", conflict: "Este dato cambió. Recarga para revisar la versión actual. Tus cambios se conservan.",
};
/** Opens the saved draft and its Revisar step, which asks the server for the review. */
async function onRevisar(options: Parameters<typeof mount>[0] = {}, before?: (page: Awaited<ReturnType<typeof mount>>) => void) {
  const page = await mount(options); before?.(page);
  await page.openRow(); await page.click(options.language === "en" ? "Review" : "Revisar");
  return page;
}

/** Text that reads as money outside the mark that «Ocultar montos» blurs. */
function readableAmounts(): string[] {
  const found: string[] = [];
  const visit = (node: Node): void => {
    if (node.nodeType !== 3) return node.childNodes.forEach(visit);
    const text = node.textContent ?? "";
    if (/\d[.,]\d{2}(?!\d)/.test(text) && !node.parentElement?.closest(".cuadrao-amount")) found.push(text.trim());
  };
  visit(document.body);
  return found;
}

test("hiding amounts hides every amount of an invoice: in the list, in the open invoice and on Revisar", async () => {
  const page = await mount({ billed: [["DOP", "1770.00"]] });
  assert.deepEqual(readableAmounts(), [], "the list");
  await page.openRow();
  assert.deepEqual(readableAmounts(), [], "the open invoice");
  await page.click("Revisar");
  assert.ok(page.documentText().includes("1 × 1,500.00"));
  assert.deepEqual(readableAmounts(), [], "Revisar");
});

test("an Editor issues with one tap on the screen that shows what goes out, in four requests", async () => {
  const page = await mount({ entry: true, permissions: EDITOR });
  const start = page.calls.length;
  await page.openRow(); await page.click("Revisar");
  assert.equal(page.heading(), "Tu factura está lista");
  for (const text of [LINE.help, "Tipo de comprobante", "E32 · Consumo", "Forma de pago fiscal", "Contado", "Tipo de ingreso", "01 · Ingresos por operaciones (no financieros)"]) assert.ok(page.has(text), `Revisar shows «${text}»`);
  for (const text of ["Comercial Sintética SRL", "RNC: 1-31-00000-1", "1 × 1,500.00", "RD$ 1,500.00", "RD$ 270.00", "RD$ 1,770.00"]) assert.ok(page.documentText().includes(text), `the document shows the server's «${text}»`);
  assert.deepEqual(page.green(), ["Emitir factura"], "one green button");
  assert.deepEqual(["Emitir factura", "Guardar borrador", "Volver"].map(text => page.buttons(text).map(button => button.disabled)), [[false], [false], [false]]);
  assert.ok(document.querySelector("#invoice-email-to, #invoice-email-cc, #invoice-email-message") === null, "Para, Cc and Mensaje are hidden");
  await page.click("Emitir factura");
  assert.deepEqual(page.calls.find(call => call.route === "issue")?.body, { expected_version: 1, digest: reviewDigest });
  assert.deepEqual(page.routes(start), ["read", "review", "issue", "list"]);
  assert.equal(page.editorOpen(), false);
  assert.equal(page.title(), "E320000000001"); assert.deepEqual(page.badge(), ["Emitida", "confirmed"]);
  assert.deepEqual([page.focused(), document.activeElement?.getAttribute("role")], ["Emitida", "status"], "the result has the focus, and a screen reader says it");
  assert.deepEqual(["XML oficial", "PDF oficial", "Emitir factura", "Editar", "Editar borrador", "Consultar estado"].map(text => page.buttons(text).length), [1, 1, 0, 0, 0, 0]);
});

test.each<[SendState | null, string, string]>([[null, "Borrador", "draft"], ["sending", "En proceso", "processing"], ["waiting", "En proceso", "processing"], ["unknown", "Por confirmar", "uncertain"], ["accepted", "Emitida", "confirmed"], ["accepted_conditional", "Emitida", "confirmed"], ["rejected", "Rechazada", "failed"], ["not_sent", "Borrador", "draft"]])("an invoice whose send is %s says %s in the list and when it is open", async (state, word, tone) => {
  const page = await mount({ record: sentInvoice(state), permissions: READER });
  assert.equal(page.rowBadge(), word);
  await page.openRow();
  assert.deepEqual(page.badge(), [word, tone]);
});

test("on a phone Revisar has the invoice, the facts and the button on one page, in that order", async () => {
  const { BELOW_DESKTOP_QUERY, BELOW_TABLET_QUERY } = await import("@/lib/responsive-layout");
  const wide = window.matchMedia;
  window.matchMedia = ((query: string) => ({ matches: query === BELOW_DESKTOP_QUERY || query === BELOW_TABLET_QUERY, media: query, addEventListener: () => {}, removeEventListener: () => {} })) as unknown as typeof window.matchMedia;
  try {
    const page = await onRevisar();
    assert.equal(page.heading(), "Tu factura está lista");
    const paper = document.querySelector('[data-testid="invoice-customer-document"]'), fact = [...document.querySelectorAll("dt")].find(term => term.textContent === "Tipo de comprobante"), [emitir] = page.buttons("Emitir factura");
    const before = (first: Element | null | undefined, second: Element | null | undefined) => !!first && !!second && (first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    assert.deepEqual([before(paper, fact), before(fact, emitir)], [true, true], "the invoice, then the facts, then the button");
    assert.ok(emitir.closest("form") === paper?.closest("form"), "the button is on the page of the invoice");
    assert.equal(paper?.hasAttribute("data-editing"), false, "the corner marks of the preview stay off the invoice on the page");
  } finally { window.matchMedia = wide; }
});

test("the list shows the three tabs that always show, the others only while they hold an invoice, and no column Por cobrar", async () => {
  await mount({ record: sentInvoice("waiting") });
  const tabs = () => [...document.querySelectorAll('[role="tab"]')].map(tab => tab.textContent);
  assert.deepEqual(tabs(), ["Todas", "Borradores0", "Emitidas0", "En proceso1"]);
  assert.deepEqual([...document.querySelectorAll("thead th")].map(cell => cell.textContent), ["Factura", "Cliente", "Fecha de emisión", "Vencimiento", "Moneda", "Total", "Estado"]);
  assert.equal(document.querySelectorAll("tbody tr:first-child td").length, 7);
});

test.each([1, 2, 3])("with %i currencies the list has one card, Facturado, and never Cobrado, Por cobrar or Programadas", async count => {
  const page = await mount({ record: sentInvoice("accepted"), billed: ([["DOP", "1770.00"], ["USD", "250.00"], ["EUR", "90.00"]] as [string, string][]).slice(0, count) });
  const texts = (selector: string) => [...document.querySelectorAll(selector)].map(node => node.textContent);
  assert.deepEqual(texts('[data-testid="invoice-results-summary"] dt'), ["Facturado"]);
  assert.deepEqual(texts('[data-testid="invoice-results-summary"] [data-currency]'), ["RD$1,770.00", "US$250.00"].slice(0, count), "the card has the server's sum of each currency, two at most");
  assert.deepEqual(texts('[data-testid="connected-invoicing-workspace"] [data-segment]'), ["Facturas", "Clientes"]);
  for (const hidden of ["Cobrado", "Por cobrar", "Programadas"]) assert.equal(page.has(hidden), false, `«${hidden}» is hidden`);
  assert.equal(page.buttons("Ver las 3 monedas").length, count === 3 ? 1 : 0);
  if (count < 3) return;
  await page.click("Ver las 3 monedas");
  assert.deepEqual(texts('[data-testid="invoice-currency-breakdown"] dt'), ["Facturado", "Facturado", "Facturado"]);
  assert.deepEqual(texts('[data-testid="invoice-currency-breakdown"] dd'), ["RD$ 1,770.00", "US$ 250.00", "€ 90.00"]);
});

test("while the server checks, Emitir and Guardar borrador are off and the screen says so, and Volver still works", async () => {
  const review = held();
  const page = await onRevisar({}, page => page.on("review", () => review.answer));
  assert.equal(page.heading(), "Revisar");
  assert.ok(page.has("Comprobando…"));
  assert.deepEqual([page.buttons("Emitir factura").map(button => button.disabled), page.buttons("Guardar borrador").map(button => button.disabled)], [[true], [true]]);
  await page.click("Volver");
  assert.equal(page.heading(), "Condiciones");
  review.release({ digest: reviewDigest, representation: serverCopy() }); await page.settle();
  assert.equal(page.buttons("Emitir factura").length, 0, "an answer that comes after the person left does not bring Emitir back");
});

test("missing invoice data shows one row for each field with its reason, takes the focus and opens its step", async () => {
  const page = await onRevisar({}, page => page.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { "customer_input.tax_id": "required", "items.line-1.tax": "unsupported_tax_rate" } })));
  assert.equal(page.heading(), "Revisar");
  for (const text of ["Revisa los datos señalados. Tu borrador se conserva.", "RNC o cédula del cliente", "Completa este dato.", "Concepto 1 · Impuesto %", "Usa 0, 16 o 18%."]) assert.ok(page.has(text), `Revisar shows «${text}»`);
  assert.ok(page.focused().includes("RNC o cédula del cliente"), "the reasons have the focus");
  assert.deepEqual([page.buttons("Emitir factura").length, page.buttons("Guardar borrador").length, page.buttons("Volver").length], [0, 1, 1]);
  await page.click("Concepto 1 · Impuesto %Usa 0, 16 o 18%.");
  assert.equal(page.heading(), "Detalles");
});

test("missing Business data names what is missing, and only a person who may change it gets the green way out", async () => {
  const refuse = (page: Awaited<ReturnType<typeof mount>>) => page.on("review", () => refusal(422, "invoice_issuer_incomplete", { field_errors: { address: "required", email: "required" } }));
  const owner = await onRevisar({ permissions: OWNER }, refuse);
  assert.equal(owner.heading(), "Completa los datos del negocio");
  for (const text of ["Dirección del negocio", "Correo del negocio"]) assert.ok(owner.has(text));
  assert.deepEqual([owner.green(), owner.buttons("Emitir factura").length, owner.buttons("Guardar borrador").length, owner.buttons("Volver").length], [["Revisar datos del negocio"], 0, 1, 1]);
  await owner.click("Revisar datos del negocio");
  assert.deepEqual(owner.opened, [{ kind: "business", tab: "datos" }]);
  await close(); close = async () => {};
  const editor = await onRevisar({ permissions: EDITOR }, refuse);
  assert.ok(editor.has("Solo el dueño o un administrador puede cambiar estos datos."));
  assert.deepEqual([editor.green(), editor.buttons("Revisar datos del negocio").length, editor.buttons("Emitir factura").length, editor.buttons("Guardar borrador").length], [[], 0, 0, 1]);
});

test.each([["invoice_certificate_required", LINE.certificate], ["invoice_range_unavailable", LINE.numbers]])("%s says why and where to write, with no Emitir", async (code, line) => {
  const page = await onRevisar({}, page => page.on("review", () => refusal(422, code)));
  assert.equal(page.heading(), "Revisar");
  assert.ok(page.has(line)); assert.ok(page.has(LINE.support));
  assert.ok(document.querySelector(`a[href="mailto:${supportEmail}"]`));
  assert.deepEqual([page.buttons("Emitir factura").length, page.buttons("Guardar borrador").length, page.buttons("Volver").length], [0, 1, 1]);
});

test("a review that gets no answer says so with no Emitir, and Reintentar asks again", async () => {
  const page = await onRevisar({}, page => page.on("review", (_, count) => count === 0 ? lost() : undefined));
  assert.equal(page.heading(), "Revisar");
  assert.ok(page.has("No pudimos cargar estos datos."));
  assert.deepEqual([page.buttons("Emitir factura").length, page.buttons("Guardar borrador").length, page.buttons("Volver").length], [0, 1, 1]);
  await page.click("Reintentar");
  assert.equal(page.heading(), "Tu factura está lista");
  assert.deepEqual([page.green(), page.routes().filter(route => route === "review").length], [["Emitir factura"], 2]);
});

test("a second tap while the send is open sends once, and everything else is off", async () => {
  const send = held();
  const page = await onRevisar({}, page => page.on("issue", () => send.answer));
  const [emitir] = page.buttons("Emitir factura");
  await page.act(async () => { emitir.click(); emitir.click(); }); await page.settle();
  assert.ok(page.has("Emitiendo…"));
  for (const text of ["Cliente", "Detalles", "Condiciones", "Guardar borrador", "Volver"]) assert.deepEqual(page.buttons(text).map(button => button.disabled), [true], `«${text}» is off`);
  assert.ok(document.querySelector('[data-testid="side-drawer"] button[aria-label="Cerrar"]') === null, "the panel has no X");
  await page.click("Emitiendo…");
  assert.equal(page.routes().filter(route => route === "issue").length, 1);
  page.server.record = sentInvoice("waiting"); send.release(page.server.record); await page.settle();
  assert.deepEqual(page.badge(), ["En proceso", "processing"]);
  assert.ok(page.focused().includes(LINE.waiting), "the result has the focus");
});

test.each(["review", "save"] as const)("an invoice already sent from another tab opens its record with the reason when the %s is refused, and nothing goes out", async route => {
  const page = await mount();
  await page.openRow(); await page.click("Editar borrador"); await page.click("Siguiente");
  if (route === "save") await page.fill("#invoice-line-1-description", "Otra descripción");
  page.on(route, () => { page.server.record = sentInvoice("waiting"); return refusal(409, "invoice_already_prepared"); });
  await page.click("Siguiente"); await page.click("Siguiente");
  assert.equal(page.editorOpen(), false);
  assert.ok(page.has(LINE.sent)); assert.deepEqual(page.badge(), ["En proceso", "processing"]);
  assert.equal(page.routes().includes("issue"), false);
  assert.deepEqual([page.buttons("Emitir factura").length, page.buttons("Editar borrador").length, page.buttons("Revisar").length], [0, 0, 0]);
});

test("a change after the review shows the new copy and asks for a new tap", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => refusal(409, "invoice_review_changed")));
  page.on("review", () => ({ digest: "e".repeat(64), representation: { ...serverCopy(), seller: { ...serverCopy().seller, legal_name: "Comercial Renovada SRL" } } }));
  await page.click("Emitir factura");
  assert.ok(page.has(LINE.changed)); assert.ok(page.documentText().includes("Comercial Renovada SRL"));
  assert.equal(page.routes().filter(route => route === "issue").length, 1, "the screen never sends again by itself");
  page.on("issue", () => undefined);
  await page.click("Emitir factura");
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body.digest), [reviewDigest, "e".repeat(64)]);
  assert.deepEqual(page.badge(), ["Emitida", "confirmed"]);
});

test.each([["number_already_used", [LINE.notIssued, LINE.number]], ["service_unreachable", [LINE.notIssued, LINE.moment]], ["certificate_expired", [LINE.notIssued, LINE.certificate, LINE.support]]])("an invoice that did not go out for %s stays on Revisar with the reason, and Emitir sends the same review again", async (diagnostic, lines) => {
  const page = await onRevisar({}, page => page.on("issue", (_, count) => count === 0 ? (page.server.record = sentInvoice("not_sent", { diagnostic })) : undefined));
  await page.click("Emitir factura");
  assert.equal(page.editorOpen(), true); assert.equal(page.heading(), "Tu factura está lista");
  for (const line of lines) assert.ok(page.has(line), `Revisar shows «${line}»`);
  assert.ok(page.focused().includes(LINE.notIssued), "the result has the focus");
  await page.click("Emitir factura");
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body), [{ expected_version: 1, digest: reviewDigest }, { expected_version: 1, digest: reviewDigest }]);
  assert.deepEqual(page.badge(), ["Emitida", "confirmed"]);
});

test("a reason with no words of its own says where to write and keeps the reference of the answer", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => (page.server.record = sentInvoice("not_sent", { diagnostic: "sequence_expiry" }))));
  await page.click("Emitir factura");
  assert.ok(page.has(LINE.notIssued)); assert.ok(page.has(`Si crees que es un error, escríbenos a ${supportEmail}.`));
  assert.equal(document.querySelector('[data-testid="error-reference"]')?.getAttribute("title"), "synthetic-answer-0001");
  assert.equal(page.buttons("Emitir factura").length, 1);
});

test("a lost answer never offers Emitir while an attempt exists: the screen reads once and opens the record", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => { page.server.record = sentInvoice("sending"); return lost(); }));
  const start = page.calls.length;
  await page.click("Emitir factura");
  assert.deepEqual(page.routes(start).slice(0, 2), ["issue", "read"]);
  assert.equal(page.editorOpen(), false); assert.deepEqual(page.badge(), ["En proceso", "processing"]);
  assert.equal(page.buttons("Emitir factura").length, 0);
});

test("a lost answer with no attempt offers Emitir again, and with a failed read only Consultar estado", async () => {
  const page = await onRevisar({}, page => page.on("issue", lost));
  await page.click("Emitir factura");
  assert.ok(page.has(LINE.notIssued)); assert.ok(page.has(LINE.moment)); assert.equal(page.buttons("Emitir factura").length, 1);
  page.on("read", lost);
  await page.click("Emitir factura");
  assert.ok(page.has(LINE.unknown));
  assert.deepEqual(["Emitir factura", "Consultar estado"].map(text => page.buttons(text).length), [0, 1]);
  for (const text of ["Cliente", "Detalles", "Condiciones", "Guardar borrador", "Volver"]) assert.deepEqual(page.buttons(text).map(button => button.disabled), [true], `«${text}» is off`);
  await page.click("Consultar estado");
  assert.ok(page.has("No pudimos actualizar.")); assert.equal(page.buttons("Emitir factura").length, 0, "a failed read changes nothing");
  page.on("read", () => (page.server.record = sentInvoice("waiting")));
  await page.click("Consultar estado");
  assert.equal(page.editorOpen(), false); assert.deepEqual(page.badge(), ["En proceso", "processing"]);
});

test("a lost answer on an invoice that the DGII rejected before never shows the old rejection as the answer to this tap", async () => {
  const page = await mount({ record: sentInvoice("rejected", { authority_reason: { code: "1385", message: "El RNC del comprador no es válido." } }) });
  await page.openRow(); await page.click("Editar");
  for (let step = 0; step < 3; step += 1) await page.click("Siguiente");
  page.on("issue", lost);
  await page.click("Emitir factura");
  assert.equal(page.editorOpen(), true);
  assert.deepEqual([page.has(LINE.notIssued), page.has(LINE.moment), page.has(LINE.rejected), page.buttons("Emitir factura").length], [true, true, false, 1]);
  page.on("issue", () => { page.server.record = sentInvoice("rejected", { number: "E320000000002" }); return lost(); });
  await page.click("Emitir factura");
  assert.equal(page.editorOpen(), false); assert.equal(page.title(), "E320000000002"); assert.deepEqual(page.badge(), ["Rechazada", "failed"]);
});

test("a lost answer never moves the tap to a version that this screen did not review", async () => {
  const page = await onRevisar({}, page => page.on("issue", (body, count) => {
    if (count === 0) { page.server.record = { ...sentInvoice(), version: 2, data: { ...sentInvoice().data, notes: "Nota de otra pestaña" } }; return lost(); }
    return body.expected_version === 2 ? undefined : refusal(409, "invoice_version_conflict");
  }));
  await page.click("Emitir factura");
  await page.click("Emitir factura");
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body.expected_version), [1, 1]);
  assert.ok(page.has(LINE.conflict)); assert.equal(page.buttons("Emitir factura").length, 0);
  await page.click("Recargar datos");
  assert.ok(page.documentText().includes("Nota de otra pestaña"), "the document shows the version that goes out");
  await page.click("Emitir factura");
  assert.equal(page.calls.findLast(call => call.route === "issue")?.body.expected_version, 2);
});

test("a refusal that can come after the send is read like a lost answer, so Emitir never shows over a live send", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => { page.server.record = sentInvoice("unknown"); return refusal(409, "invoice_observation_conflict"); }));
  const start = page.calls.length;
  await page.click("Emitir factura");
  assert.deepEqual(page.routes(start).slice(0, 2), ["issue", "read"]);
  assert.equal(page.editorOpen(), false); assert.deepEqual(page.badge(), ["Por confirmar", "uncertain"]);
  assert.equal(page.buttons("Emitir factura").length, 0);
});

test("a refusal with no words of its own, and no send behind it, says where to write with the reference of the refusal", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => refusal(409, "invoice_version_invalid")));
  await page.click("Emitir factura");
  assert.ok(page.has(LINE.notIssued)); assert.ok(page.has(`Si crees que es un error, escríbenos a ${supportEmail}.`));
  assert.equal(document.querySelector('[data-testid="error-reference"]')?.getAttribute("title"), "synthetic-request-0001");
  assert.equal(page.buttons("Emitir factura").length, 1);
});

test("totals from an older calculation are saved and reviewed once more without a word, and twice says to reload", async () => {
  const page = await onRevisar({}, page => page.on("review", (_, count) => count === 0 ? refusal(409, "invoice_totals_version_changed") : undefined));
  assert.deepEqual(page.routes().slice(-3), ["review", "save", "review"]);
  assert.equal(page.heading(), "Tu factura está lista"); assert.equal(page.has(LINE.conflict), false);
  await close(); close = async () => {};
  const stuck = await onRevisar({}, page => page.on("review", () => refusal(409, "invoice_totals_version_changed")));
  assert.equal(stuck.routes().filter(route => route === "save").length, 1);
  assert.ok(stuck.has(LINE.conflict)); assert.deepEqual([stuck.buttons("Recargar datos").length, stuck.buttons("Emitir factura").length], [1, 0]);
});

test("a draft that someone else changed says so, and Recargar datos reads the current version, which is the one reviewed and sent", async () => {
  const page = await onRevisar({}, page => page.on("review", (_, count) => count === 0 ? refusal(409, "invoice_version_conflict") : undefined));
  assert.ok(page.has(LINE.conflict)); assert.equal(page.buttons("Emitir factura").length, 0);
  page.server.record = { ...sentInvoice(), version: 4 };
  const start = page.calls.length;
  await page.click("Recargar datos");
  assert.deepEqual(page.routes(start), ["read", "review"]);
  assert.equal(page.heading(), "Tu factura está lista");
  await page.click("Emitir factura");
  assert.deepEqual(page.calls.findLast(call => call.route === "issue")?.body, { expected_version: 4, digest: reviewDigest });
});

test("entering Revisar saves a changed draft first, keeps the editor open, and saves nothing more while nothing changes", async () => {
  const page = await mount();
  await page.openRow(); await page.click("Editar borrador");
  const start = page.calls.length;
  await page.click("Siguiente"); await page.fill("#invoice-line-1-description", "Servicio de diciembre");
  await page.click("Siguiente"); await page.click("Siguiente");
  assert.deepEqual(page.routes(start), ["save", "review"]);
  assert.equal(page.server.record?.data.items[0].description, "Servicio de diciembre");
  assert.equal(page.heading(), "Tu factura está lista"); assert.equal(page.has("Guardado en este negocio."), false);
  await page.click("Volver"); await page.click("Siguiente");
  assert.deepEqual(page.routes(start), ["save", "review", "customers", "review"], "an unchanged draft is reviewed as it is saved");
  assert.equal(page.calls.findLast(call => call.route === "review")?.body.expected_version, 2);
  const [x] = [...document.querySelectorAll<HTMLButtonElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]')];
  await page.act(async () => x.click()); await page.settle();
  assert.equal(page.has("Descartar cambios"), false, "a saved draft closes without a question");
  assert.equal(page.rowBadge(), "Borrador");
});

test("a save that got no answer keeps its request on Condiciones, and the retry goes on to the review", async () => {
  const page = await mount();
  await page.openRow(); await page.click("Editar borrador");
  await page.click("Siguiente"); await page.fill("#invoice-line-1-description", "Servicio de diciembre"); await page.click("Siguiente");
  page.on("save", (_, count) => count === 0 ? lost() : undefined);
  await page.click("Siguiente");
  assert.equal(page.heading(), "Condiciones");
  assert.ok(page.has("No pudimos confirmar si se guardó. Reintenta la misma solicitud."));
  await page.click("Reintentar la misma solicitud");
  assert.equal(page.heading(), "Tu factura está lista");
});

test("an invoice that answers late never takes the place of the editor that the person opened after it", async () => {
  const page = await mount();
  const read = held(); page.on("read", () => read.answer);
  await page.openRow();
  await page.click("Crear factura");
  read.release(page.server.record); await page.settle();
  assert.equal(page.editorOpen(), true, "the new invoice keeps the screen");
});

test("an editor that opens after a record took the screen starts on its first step, never on the earlier review", async () => {
  const page = await onRevisar();
  await page.openRow();
  assert.equal(page.editorOpen(), false);
  await page.click("Editar borrador");
  assert.deepEqual([page.editorOpen(), page.heading() === "Tu factura está lista", page.buttons("Emitir factura").length], [true, false, 0]);
});

test("a new invoice starts with the choices that can go out, and a Lector gets no way to make one", async () => {
  const page = await mount({ record: null });
  await page.click("Crear factura");
  for (const step of ["items", "terms"]) { await page.click("Siguiente"); if (step === "items") { assert.equal(document.querySelectorAll('[data-testid="invoice-editor"] fieldset[data-expanded="true"]').length, 1, "the first line is open"); assert.equal(document.querySelector<HTMLInputElement>('input[aria-label="Cantidad 1"]')?.value, "1"); } }
  for (const text of ["Contado", "01 · Ingresos por operaciones (no financieros)", "ITBIS no incluido"]) assert.equal(page.buttons(text).length, 1, `Condiciones starts with «${text}»`);
  assert.deepEqual([...document.querySelectorAll<HTMLInputElement>("#invoice-issuedOn, #invoice-dueOn")].map(input => input.value), ["31 Oct 2026", "31 Oct 2026"]);
  await close(); close = async () => {};
  const reader = await mount({ record: null, permissions: READER });
  assert.ok(reader.has("Todavía no hay facturas guardadas."));
  assert.deepEqual(["Crear factura", "Añade un cliente", "Prepara tu primera factura"].map(text => [...document.querySelectorAll("button")].filter(button => button.textContent?.includes(text)).length), [0, 0, 0]);
});

test("Gravado fills 18 and Exento 0 on their own row, and the amounts come from the server half a second after the last key", async () => {
  const page = await mount();
  await page.openRow(); await page.click("Editar borrador"); await page.click("Siguiente");
  const tax = () => document.querySelector<HTMLInputElement>('input[aria-label="Impuesto % 1"]')?.value;
  const total = () => document.querySelector('[data-testid="invoice-editor"] fieldset[data-expanded="true"] strong')?.textContent;
  assert.equal(total(), "RD$ 1,770.00", "a saved line shows the saved amount with no request");
  await page.click("Gravado"); await page.click("Exento");
  assert.equal(tax(), "0");
  await page.click("Exento"); await page.click("Gravado");
  assert.equal(tax(), "18");
  await page.fill('input[aria-label="Impuesto % 1"]', "16");
  assert.equal(tax(), "16", "the person can change the rate that Gravado filled in");
  const start = page.calls.length;
  await page.fill('input[aria-label="Cantidad 1"]', "2");
  assert.equal(total(), "RD$ 1,770.00", "the last amounts stay while the server is asked");
  await page.act(async () => { await new Promise(resolve => setTimeout(resolve, 560)); }); await page.settle();
  assert.deepEqual(page.routes(start), ["amounts"]);
  assert.deepEqual([page.calls.at(-1)?.body.tax_inclusion, (page.calls.at(-1)?.body.items as { quantity: string }[])[0].quantity], ["excluded", "2"]);
  assert.equal(total(), "RD$ 3,540.00"); assert.ok(page.documentText().includes("RD$ 3,000.00"), "the document shows the line before ITBIS");
  page.on("amounts", lost);
  await page.fill('input[aria-label="Cantidad 1"]', "3");
  await page.act(async () => { await new Promise(resolve => setTimeout(resolve, 560)); }); await page.settle();
  assert.equal(total(), "-", "a failed answer never leaves an old amount for new data");
});

test("a Lector reads the invoice and its state, has no button, and never asks the service", async () => {
  const { clock, pass } = movedClock();
  const page = await mount({ record: sentInvoice("waiting"), permissions: READER, clock });
  await page.openRow();
  await page.act(async () => pass(120)); await page.settle();
  assert.ok(page.has(LINE.waiting)); assert.ok(page.has("Puedes consultar esta factura. No tienes permiso para cambiarla."));
  assert.equal(document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])').length, 0);
  assert.equal(page.routes().includes("reconcile"), false); assert.equal(page.has("No pudimos actualizar."), false, "nothing was asked, so nothing failed");
});

test("an open invoice in process is read on its schedule, then asked only by the person, and the list refreshes once when it changes", async () => {
  const { clock, pass } = movedClock();
  const page = await mount({ record: sentInvoice("waiting"), clock });
  await page.openRow();
  const reads = () => page.routes().filter(route => route === "reconcile").length;
  assert.equal(reads(), 1, "opened from the list, it asks at once");
  assert.ok(page.has(LINE.waiting)); assert.equal(page.buttons("Consultar estado").length, 0);
  for (const seconds of [5, 5, 10, 20, 45]) { await page.act(async () => pass(seconds)); await page.settle(); }
  assert.equal(reads(), 6); assert.equal(page.buttons("Consultar estado").length, 1);
  await page.act(async () => pass(600)); await page.settle();
  assert.equal(reads(), 6, "after the last read nothing asks by itself");
  const lists = page.routes().filter(route => route === "list").length;
  page.server.record = sentInvoice("accepted");
  await page.click("Consultar estado");
  assert.deepEqual(page.badge(), ["Emitida", "confirmed"]);
  assert.equal(page.routes().filter(route => route === "list").length, lists + 1);
  assert.deepEqual([page.buttons("Consultar estado").length, page.buttons("PDF oficial").length], [0, 1]);
});

test.each<[SendState | null, Partial<NonNullable<SavedInvoice["issuance"]>>, string[], string[], string[]]>([
  [null, {}, [], ["Editar borrador", "Revisar"], ["Revisar"]],
  ["sending", {}, ["Emitiendo…"], [], []],
  ["unknown", {}, [LINE.unknown], [], []],
  ["accepted", { artifacts_ready: false }, [LINE.files], [], []],
  ["accepted_conditional", { authority_reason: { code: "1385", message: "El comprobante tiene una observación." } }, ["Aceptada con observaciones", "Código de la DGII: 1385", "El comprobante tiene una observación."], ["XML oficial", "PDF oficial"], []],
  ["rejected", { authority_reason: { code: "1385", message: "El RNC del comprador no es válido." } }, [LINE.rejected, "Código de la DGII: 1385", "El RNC del comprador no es válido."], ["Editar"], ["Editar"]],
  ["rejected", {}, [LINE.rejected], ["Editar"], ["Editar"]],
  ["not_sent", { diagnostic: "number_in_progress" }, [LINE.notIssued, LINE.number], ["Editar borrador", "Revisar"], ["Revisar"]],
])("an open invoice whose send is %s %j says %j and offers %j, with %j in green", async (state, more, lines, actions, green) => {
  const { clock } = movedClock();
  const page = await mount({ record: sentInvoice(state, more), clock });
  page.on("reconcile", () => new Promise(() => {}));
  await page.openRow();
  for (const line of lines) assert.ok(page.has(line), `the record says «${line}»`);
  assert.equal(page.has("Código de la DGII"), lines.some(line => line.startsWith("Código de la DGII")));
  assert.deepEqual([...document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])')].map(button => button.textContent), actions);
  assert.deepEqual(page.green(), green);
  for (const hidden of ["Cobros", "Correcciones", "Envío"]) assert.equal(page.has(hidden), false, `«${hidden}» is hidden`);
  assert.equal(page.documentText().includes("Comercial Sintética SRL"), state !== null && state !== "not_sent", "only a sent invoice shows the seller that the server printed");
  assert.equal(document.querySelector('[data-testid="invoice-customer-document"] small')?.parentElement?.nextElementSibling?.textContent, "RD$ 1,500.00", "the line has its amount, which for a send that counts is only in the printed copy");
});

test("a rejected invoice that the person corrected shows what is saved now, with the total of the list, and its amounts in the editor", async () => {
  const saved = sentInvoice("rejected"), price = "2000.00";
  const corrected: SavedInvoice = { ...saved, version: 2, data: { ...saved.data, items: [{ ...saved.data.items[0], price }], notes: "Precio corregido" }, amounts: { subtotal: price, discount: "0.00", tax: "360.00", total: "2360.00" }, line_amounts: [{ id: "line-1", net: price, total: "2360.00" }] };
  const page = await mount({ record: corrected });
  await page.openRow();
  assert.deepEqual(page.badge(), ["Rechazada", "failed"]); assert.equal(page.title(), "E320000000001");
  for (const text of ["Comercial Sintética SRL", "1 × 2,000.00", "RD$ 2,360.00", "Precio corregido"]) assert.ok(page.documentText().includes(text), `the document shows «${text}»`);
  assert.equal(page.documentText().includes("1,770.00"), false, "the total of the rejected copy is not beside the corrected lines");
  assert.ok(document.querySelector("tbody tr")?.textContent?.includes("2,360.00"), "the list has the same total");
  const start = page.calls.length;
  await page.click("Editar"); await page.click("Siguiente");
  assert.equal(document.querySelector('[data-testid="invoice-editor"] fieldset[data-expanded="true"] strong')?.textContent, "RD$ 2,360.00");
  assert.equal(page.routes(start).includes("amounts"), false, "the saved amounts need no request");
});

test("an invoice that may be at the DGII never offers Editar or Emitir, and says where to write when the reads end", async () => {
  const { clock, pass } = movedClock();
  const page = await mount({ record: sentInvoice("unknown"), clock });
  await page.openRow();
  assert.equal(page.has(LINE.support), false);
  for (const seconds of [5, 5, 10, 20, 45]) { await page.act(async () => pass(seconds)); await page.settle(); }
  assert.ok(page.has(LINE.unknown)); assert.ok(page.has(LINE.support));
  assert.deepEqual([...document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])')].map(button => button.textContent), ["Consultar estado"]);
  page.on("reconcile", lost);
  await page.click("Consultar estado");
  assert.ok(page.has("No pudimos actualizar.")); assert.deepEqual(page.badge(), ["Por confirmar", "uncertain"]);
});

test("«Consultar estado» is off while it asks, and when nothing changed it comes back and the state is said again", async () => {
  const { clock, pass } = movedClock();
  const page = await mount({ record: sentInvoice("waiting"), clock });
  await page.openRow();
  await page.act(async () => pass(600)); await page.settle();
  const check = held(), said: string[] = [];
  page.on("reconcile", () => check.answer);
  const state = document.querySelector('[data-testid="invoice-record"] [role="status"]');
  assert.ok(state !== null, "the state of the invoice is a status");
  const heard = new MutationObserver(changes => { for (const change of changes) for (const node of change.addedNodes) if (node.textContent) said.push(node.textContent); });
  heard.observe(state, { childList: true, subtree: true });
  await page.click("Consultar estado");
  assert.deepEqual([page.buttons("Consultar estado").map(button => button.disabled), state.querySelectorAll("svg").length, said], [[true], 1, []], "off and turning while it asks, with nothing said yet");
  check.release(sentInvoice("waiting")); await page.settle();
  heard.disconnect();
  assert.deepEqual([page.buttons("Consultar estado").map(button => button.disabled), state.querySelectorAll("svg").length], [[false], 0]);
  assert.deepEqual(said, [LINE.waiting], "a screen reader hears the state again");
  assert.deepEqual(page.badge(), ["En proceso", "processing"]);
});

test("a new state is heard: the badge of the open invoice is a status, and it takes the focus when the lines that held it go", async () => {
  const { clock, pass } = movedClock();
  const page = await mount({ record: sentInvoice("waiting"), clock });
  await page.openRow();
  const badge = () => document.querySelector('[data-testid="side-drawer"] [role="status"] [data-state]')?.textContent ?? null;
  assert.deepEqual([badge(), page.focused()], ["En proceso", LINE.waiting]);
  page.server.record = sentInvoice("accepted");
  await page.act(async () => pass(5)); await page.settle();
  assert.deepEqual([badge(), page.focused(), document.activeElement?.getAttribute("role")], ["Emitida", "Emitida", "status"]);
});

test("an answer that comes while the person is on a button leaves the focus there", async () => {
  const { clock, pass } = movedClock();
  const page = await mount({ record: sentInvoice("waiting"), clock });
  await page.openRow();
  const close = document.querySelector<HTMLElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]');
  close?.focus();
  page.server.record = sentInvoice("accepted");
  await page.act(async () => pass(5)); await page.settle();
  assert.deepEqual([page.badge()[0], document.activeElement?.getAttribute("aria-label")], ["Emitida", "Cerrar"]);
});

test("an issued invoice with no files yet asks by itself, then offers Consultar estado, and the files take its place when they come", async () => {
  const { clock, pass } = movedClock();
  const page = await mount({ record: sentInvoice("accepted", { artifacts_ready: false }), clock });
  await page.openRow();
  assert.deepEqual(page.badge(), ["Emitida", "confirmed"]); assert.ok(page.has(LINE.files));
  assert.deepEqual([page.buttons("Consultar estado").length, page.buttons("PDF oficial").length], [0, 0]);
  for (const seconds of [5, 5, 10, 20, 45]) { await page.act(async () => pass(seconds)); await page.settle(); }
  assert.ok(page.has(LINE.files));
  assert.deepEqual([page.buttons("Consultar estado").length, page.buttons("PDF oficial").length], [1, 0]);
  page.server.record = sentInvoice("accepted");
  await page.click("Consultar estado");
  assert.equal(page.has(LINE.files), false);
  assert.deepEqual([page.buttons("Consultar estado").length, page.buttons("XML oficial").length, page.buttons("PDF oficial").length], [0, 1, 1]);
});

test("a file that is not here yet says so, and an Editor downloads by the invoice", async () => {
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR });
  await page.openRow();
  page.on("file", () => refusal(409, "invoice_artifact_unavailable"));
  await page.click("PDF oficial");
  assert.ok(page.has("No pudimos descargar el archivo. Revisa tu acceso e inténtalo de nuevo."));
  assert.equal(page.routes().at(-1), "file");
});

test("when Facturación is switched off while the page is open, the page reads its offer again once and stops", async () => {
  const { clock, pass } = movedClock();
  const page = await mount({ record: sentInvoice("waiting"), clock });
  const off = () => Response.json({ type: "https://api.argus.app/problems/http-error", title: "Request Failed", status: 404, detail: "business_invoicing_unavailable", code: "http_error", request_id: "synthetic-request-0002" }, { status: 404 });
  page.on("read", off); page.on("reconcile", off); page.on("list", off);
  await page.openRow();
  assert.equal(page.reloads.count, 1);
  const asked = page.calls.length;
  await page.act(async () => pass(600)); await page.settle();
  assert.equal(page.calls.length, asked, "nothing asks again");
  assert.equal(page.reloads.count, 1);
});

test("the words are in English too", async () => {
  const page = await onRevisar({ language: "en" });
  assert.equal(page.heading(), "Your invoice is ready");
  for (const text of ["Take one last look. When you issue it, we send it to the DGII and you can no longer change it.", "01 · Operating income (non-financial)"]) assert.ok(page.has(text), `Review shows "${text}"`);
  await page.click("Issue invoice");
  assert.deepEqual(page.badge(), ["Issued", "confirmed"]);
});
