import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import { invoicePiecesBack, type InvoicePiece } from "./fixtures/invoice-pieces";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { translate } from "./support/i18n-instance";

// The example with sample data shows a piece of Facturación only when the list of hidden pieces does not name it.
// Each piece is proved twice: gone as the list stands, and back when its name is taken out.

await keepOwnListSearch();
const back = invoicePiecesBack();
let cleanup = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing&invoicePreview=seeded" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
afterEach(async () => {
  await cleanup(); cleanup = async () => {}; back.clear();
  (await import("@/components/layout/overlayStack")).resetOverlayStack();
  (await import("@/components/business-app/foundation/toasts")).clearToasts();
  document.body.innerHTML = "";
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

async function example(shown: readonly InvoicePiece[] = [], width = 1440) {
  back.clear();
  for (const piece of shown) back.add(piece);
  (window as unknown as { happyDOM: { setWindowSize: (size: { width: number; height: number }) => void } }).happyDOM.setWindowSize({ width, height: 900 });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: InvoicingPreview } = await import("@/components/business-app/invoicing/InvoicingPreview");
  const i18n = await translate("es-419");
  const context = { chosen: { space_id: crypto.randomUUID(), name: "Negocio de muestra" }, panel: { kind: "invoicing" }, openPanel: () => undefined, guardPanel: () => () => undefined } as unknown as BusinessContextValue;
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => { window.dispatchEvent(new PopStateEvent("popstate")); root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><InvoicingPreview currency="DOP" /></BusinessContext.Provider></I18nextProvider>); });
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  const texts = (selector: string, within: ParentNode | null = document) => [...within?.querySelectorAll<HTMLElement>(selector) ?? []].filter(node => !node.closest("[hidden]")).map(node => node.textContent?.trim() ?? "");
  const press = (node: HTMLElement | null | undefined, name: string) => { assert.ok(node, `missing ${name}`); return act(async () => node.click()); };
  const named = (text: string, selector = "button") => [...document.querySelectorAll<HTMLElement>(selector)].filter(node => !node.closest("[hidden]")).findLast(node => node.textContent?.trim() === text);
  const panel = () => document.querySelector<HTMLElement>('[data-testid="side-drawer"], [role="dialog"]');
  const list = () => document.querySelector<HTMLElement>('[data-testid="invoicing-preview"]');
  return {
    act, texts, panel,
    has: (text: string, selector = "button") => named(text, selector) !== undefined,
    click: (text: string, selector?: string) => press(named(text, selector), text),
    sections: () => texts('[role="radiogroup"] [role="radio"]', list()),
    tabs: () => texts('[role="tablist"] [role="tab"]', list()),
    headings: () => texts("thead th", list()),
    /** The state that each row of the invoice list shows. */
    states: () => Object.fromEntries([...list()?.querySelectorAll("tbody tr") ?? []].map(row => [row.querySelector("td")?.textContent, row.querySelector("td:last-child")?.textContent])),
    cards: () => texts('[data-testid="invoice-results-summary"] h3, [data-testid="invoice-results-summary"] dt', list()),
    /** The amount of each card, with its currency. */
    sums: () => [...list()?.querySelectorAll('[data-testid="invoice-results-summary"] [data-currency]') ?? []].map(row => `${row.getAttribute("data-currency")} ${row.textContent}`),
    /** The open invoice: its title as a screen reader says it, and the buttons at its foot. */
    title: () => panel()?.querySelector("h2")?.textContent ?? null,
    foot: () => texts("[data-footer-slot] button", panel()),
    says: (text: string) => Boolean(panel()?.textContent?.includes(text)),
    wait: (ms: number) => act(async () => { await new Promise(resolve => setTimeout(resolve, ms)); }),
  };
}

test("the switch has Facturas and Clientes, and Programadas with its piece", async () => {
  assert.deepEqual((await example()).sections(), ["Facturas", "Clientes"]);
  await cleanup();
  assert.deepEqual((await example(["schedules"])).sections(), ["Facturas", "Clientes", "Programadas"]);
});

test("the list has the tabs of the connected list, and «Por resolver» only while it holds an invoice", async () => {
  const page = await example();
  assert.deepEqual(page.tabs(), ["Todas", "Por resolver 1", "Borradores 1", "Emitidas 2"]);
  await page.click("Emitidas 2", '[role="tab"]');
  assert.deepEqual(Object.keys(page.states()), ["M-002", "M-003"], "Emitidas holds the issued invoices");
  await page.click("Por resolver 1", '[role="tab"]');
  assert.deepEqual(Object.keys(page.states()), ["M-004"], "Por resolver holds the invoice with no answer");
  await page.click("Todas", '[role="tab"]');
  await page.click("DOP"); await page.click("USD");
  assert.deepEqual(page.tabs(), ["Todas", "Borradores 0", "Emitidas 0"], "no invoice in USD waits for anything");
});

test.each([
  ["payments", ["Por cobrar 2", "Cobradas 0"]],
  ["corrections", ["Anuladas 0"]],
] as const)("the tabs of %s come back with their piece", async (piece, tabs) => {
  assert.deepEqual((await example([piece])).tabs(), ["Todas", "Por resolver 1", "Borradores 1", "Emitidas 2", ...tabs]);
});

test("the list has no cards and no «Por cobrar» column, and each comes back with its piece", async () => {
  const columns = ["Factura", "Cliente", "Fecha de emisión", "Vencimiento", "Moneda", "Total", "Estado"];
  const hidden = await example();
  assert.deepEqual([hidden.cards(), hidden.headings()], [[], columns]);
  await cleanup();
  const paid = await example(["payments"]);
  assert.deepEqual([paid.cards().length, paid.headings()], [3, columns], "payments bring the three cards");
  assert.deepEqual(paid.sums(), ["DOP RD$3,200.00", "DOP RD$0.00", "DOP RD$3,200.00"], "Facturado, Cobrado and Por cobrar in the currency of the list");
  await paid.click("DOP"); await paid.click("EUR");
  assert.deepEqual(paid.sums(), ["EUR €0.00", "EUR €0.00", "EUR €0.00"], "and never in two");
  await cleanup();
  const owed = await example(["balance"]);
  assert.deepEqual([owed.cards(), owed.headings()], [[], [...columns.slice(0, 6), "Por cobrar", "Estado"]], "the balance brings its column");
});

test("a row says the stage of its invoice as the connected list does, until payments say more", async () => {
  assert.deepEqual((await example()).states(), { "M-001": "Borrador", "M-002": "Emitida", "M-003": "Emitida", "M-004": "Sin respuesta" });
  await cleanup();
  assert.deepEqual((await example(["payments"])).states(), { "M-001": "Borrador", "M-002": "Vencida", "M-003": "Por cobrar", "M-004": "Sin respuesta" });
});

test("an issued invoice opens with its state, its document and the one button of the connected screen", async () => {
  const page = await example();
  await page.click("M-002");
  assert.deepEqual([page.title(), page.foot()], ["Factura M-002Emitida", ["Descargar factura"]]);
  assert.equal(page.panel()?.querySelectorAll('[data-testid="receipt-review-source"] [data-testid="invoice-customer-document"]').length, 1, "the document is in the viewer");
  for (const gone of ["Por cobrar", "Cobrado", "Registrar pago", "Corregir factura", "Preparar entrega", "Vista del cliente", "Entrega", "Pagos", "Historial de la factura"]) assert.equal(page.says(gone), false, `«${gone}» is hidden`);
});

test.each([
  ["balance", ["Por cobrar", "Total original"]],
  ["payments", ["Cobrado", "Registrar pago", "Pagos", "Historial de la factura"]],
  ["corrections", ["Corregir factura"]],
  ["delivery", ["Entrega", "Preparar entrega", "Vista del cliente"]],
] as const)("the open invoice gets what %s adds back with its piece", async (piece, words) => {
  const page = await example([piece]);
  await page.click("M-002");
  assert.deepEqual(page.foot(), ["Descargar factura"], "the button of the connected screen stays");
  for (const word of words) assert.equal(page.says(word), true, `«${word}» is back`);
});

test("the customer's view of an invoice comes back with delivery, in the document viewer", async () => {
  const page = await example(["delivery"]);
  await page.click("M-002"); await page.click("Vista del cliente");
  assert.deepEqual([page.title(), page.foot()], ["Vista del cliente", []]);
  assert.equal(page.panel()?.querySelectorAll('[data-testid="receipt-review-source"] [data-testid="invoice-customer-document"]').length, 1);
  assert.equal(page.has("Imprimir / guardar PDF"), true);
});

test("a draft opens with «Revisar» alone, and an invoice with no answer with no button", async () => {
  const page = await example();
  await page.click("M-001");
  assert.deepEqual([page.title(), page.foot()], ["Factura M-001Borrador", ["Revisar"]]);
  await page.click("M-004");
  assert.deepEqual([page.title(), page.foot()], ["Factura M-004Sin respuesta", []]);
});

const editor = () => document.querySelector<HTMLElement>('[data-testid="invoice-editor"]');
const EMAIL = "#invoice-email-to, #invoice-email-cc, #invoice-email-message";

test.each([1440, 390])("at %d px Revisar has the invoice and «Emitir factura», which issues the sample invoice", async width => {
  const page = await example([], width);
  await page.click(width < 768 ? "Taller Brisa" : "M-001", width < 768 ? '[class*="phoneList"] > button strong' : "button");
  await page.click("Revisar");
  assert.equal(editor()?.querySelector("h3")?.textContent, "Tu factura está lista");
  assert.ok(document.querySelector(EMAIL) === null, "Para, Cc and Mensaje are hidden");
  assert.deepEqual([page.has("Correo", '[role="tab"]'), page.has("Guardar preparación")], [false, false]);
  assert.equal(document.querySelectorAll('[data-testid="invoice-customer-document"]').length, 1, "the invoice shows");
  // Emitir takes the place of «Siguiente», so the second tap of a double tap on that one sends nothing.
  await page.click("Emitir factura");
  assert.ok(editor() !== null, "a tap on a button that just came issues nothing");
  await page.wait(650);
  await page.click("Emitir factura");
  assert.ok(editor() === null, "the editor closes");
  assert.equal(page.title(), "Factura M-001Emitida", "the issued invoice opens");
});

test("Revisar lists what a draft still needs, and «Completar» goes to the first of them", async () => {
  const page = await example();
  await page.click("Crear factura");
  await page.act(async () => document.querySelector<HTMLInputElement>("#invoice-customer-search")!.click());
  await page.act(async () => document.querySelector<HTMLButtonElement>('[role="option"]')!.click());
  await page.click("Guardar borrador");
  assert.deepEqual([page.title(), page.foot()], ["Factura M-005Borrador", ["Revisar"]], "the saved draft opens");
  await page.click("Revisar");
  assert.equal(editor()?.querySelector("h3")?.textContent, "Revisa estos datos");
  assert.deepEqual(page.texts('[class*="missing"] b', editor()), ["Producto 1 · Descripción", "Producto 1 · Precio", "Producto 1 · ¿Es un producto o un servicio?"]);
  assert.equal(page.has("Emitir factura"), false, "nothing offers to issue it");
  await page.click("Completar");
  assert.equal(editor()?.querySelector("h3")?.textContent, "Detalles");
  const at = document.activeElement;
  assert.deepEqual([at?.id.endsWith("-description"), at?.getAttribute("aria-invalid")], [true, "true"], "the first of them has the focus and its mark");
});

test("Para, Cc, Mensaje, the tab Correo and the button that prepares the email come back with their piece", async () => {
  const page = await example(["email"]);
  await page.click("M-001"); await page.click("Revisar");
  assert.equal(document.querySelectorAll(EMAIL).length, 3);
  assert.deepEqual([page.has("Correo", '[role="tab"]'), page.has("Guardar preparación"), page.has("Emitir factura")], [true, true, false]);
});

const customers = () => document.querySelector<HTMLElement>('[data-testid="customers-view"]');
const customer = () => document.querySelector<HTMLElement>('[data-testid="customer-dossier"]');

test("Clientes has the columns of the connected list, and an open customer only its invoices", async () => {
  const page = await example();
  await page.click("Clientes", '[role="radio"]');
  assert.deepEqual(page.texts("thead th", customers()), ["Cliente", "Última factura"]);
  await page.click("Colmado Aurora", "tbody strong");
  assert.deepEqual(page.texts("h3", customer()), ["Datos del cliente", "Facturas vinculadas"]);
  assert.deepEqual(page.texts("button [data-stage]", customer()), ["Emitida"], "the invoice says its stage");
});

test.each([
  ["payments", ["Cliente", "Última actividad", "Última factura", "Último pago"], ["Facturas vinculadas", "Historial de pagos"]],
  ["balance", ["Cliente", "Última factura"], ["Balance por moneda", "Facturas vinculadas"]],
  ["schedules", ["Cliente", "Última factura", "Próximo borrador previsto"], ["Facturas vinculadas", "Próximo borrador previsto"]],
] as const)("Clientes gets what %s adds back with its piece", async (piece, columns, sections) => {
  const page = await example([piece]);
  await page.click("Clientes", '[role="radio"]');
  assert.deepEqual(page.texts("thead th", customers()), columns);
  await page.click("Colmado Aurora", "tbody strong");
  assert.deepEqual(page.texts("h3", customer()), ["Datos del cliente", ...sections]);
});
