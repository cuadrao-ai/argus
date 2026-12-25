import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SendState } from "@/lib/business-invoices-api";
import { sentInvoice } from "./fixtures/business-invoice-fixture";
import { READER, teardownWith, registerEmitirPage, mount, readableAmounts } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

test("hiding amounts hides every amount of an invoice: in the list, in the open invoice and on Revisar", async () => {
  const page = await mount({ billed: [["DOP", "1770.00"]] });
  assert.deepEqual(readableAmounts(), [], "the list");
  await page.openRow();
  assert.deepEqual(readableAmounts(), [], "the open invoice");
  await page.click("Revisar");
  assert.ok(page.documentText().includes("1 × 1,500.00"));
  assert.deepEqual(readableAmounts(), [], "Revisar");
});

test.each<[SendState | null, string, string]>([[null, "Borrador", "draft"], ["sending", "En proceso", "processing"], ["waiting", "En proceso", "processing"], ["unknown", "Por confirmar", "uncertain"], ["accepted", "Emitida", "confirmed"], ["accepted_conditional", "Emitida", "confirmed"], ["rejected", "Rechazada", "failed"], ["not_sent", "Borrador", "draft"]])("an invoice whose send is %s says %s in the list and when it is open", async (state, word, tone) => {
  const page = await mount({ record: sentInvoice(state), permissions: READER });
  assert.equal(page.rowBadge(), word);
  await page.openRow();
  assert.deepEqual(page.badge(), [word, tone]);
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

test("when Facturación is switched off while the page is open, the page reads its offer again once and stops", async () => {
  const page = await mount({ record: sentInvoice("waiting") });
  const off = () => Response.json({ type: "https://api.argus.app/problems/http-error", title: "Request Failed", status: 404, detail: "business_invoicing_unavailable", code: "http_error", request_id: "synthetic-request-0002" }, { status: 404 });
  page.on("read", off); page.on("reconcile", off); page.on("list", off);
  await page.openRow();
  assert.equal(page.reloads.count, 1);
  const asked = page.calls.length;
  await page.pass(600);
  assert.equal(page.calls.length, asked, "nothing asks again");
  assert.equal(page.reloads.count, 1);
});

test("when the code of Facturación does not load, the screen says so and Reintentar loads the page again", async () => {
  const { act, Suspense } = await import("react"), { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next"), i18next = (await import("i18next")).default;
  const { loadedLater } = await import("@/components/business-app/invoicing/InvoiceWorkspaceEntry");
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: (await import("@/public/locales/es-419/common.json")).default } } });
  const Part = loadedLater<object>(() => Promise.reject(new Error("synthetic failed chunk")));
  const reload = window.location.reload, log = console.error, logged: unknown[] = []; let reloads = 0;
  window.location.reload = () => { reloads += 1; }; console.error = (...said: unknown[]) => { logged.push(said.at(-1)); };
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  teardownWith(async () => { await act(async () => root.unmount()); host.remove(); window.location.reload = reload; console.error = log; });
  await act(async () => { root.render(<I18nextProvider i18n={i18n}><Suspense fallback={null}><Part /></Suspense></I18nextProvider>); });
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
  assert.equal(host.querySelector('[role="alert"] p')?.textContent, "No pudimos cargar estos datos.");
  assert.deepEqual(logged.map(error => error instanceof Error && error.message), ["synthetic failed chunk"], "the failure is logged, not hidden");
  const retry = host.querySelector("button");
  assert.equal(retry?.textContent, "Reintentar");
  await act(async () => retry?.click());
  assert.equal(reloads, 1);
});
