import assert from "node:assert/strict";
import { afterAll, beforeAll, test } from "bun:test";
import type { ReactNode } from "react";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import type { InvoiceWorkspaceTransport } from "@/components/business-app/invoicing/ConnectedInvoicingWorkspace";
import type { InvoiceQuery } from "@/lib/business-invoices-api";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { removeSessionStored } from "@/lib/browser-storage";
import { invoiceScope, savedInvoice } from "./fixtures/business-invoice-fixture";
import { translate } from "./support/i18n-instance";

// Facturación owns no document viewer, currency pill or pagination: it renders the purchase viewer and the Registros pieces.

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing&invoicePreview=seeded" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

async function mount(screen: () => Promise<ReactNode>) {
  (window as unknown as { happyDOM: { setWindowSize: (size: { width: number; height: number }) => void } }).happyDOM.setWindowSize({ width: 1440, height: 900 });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const i18n = await translate("es-419");
  const context = { chosen: { space_id: crypto.randomUUID(), name: "Negocio de muestra" }, openPanel: () => undefined } as unknown as BusinessContextValue;
  const content = await screen();
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => { window.dispatchEvent(new PopStateEvent("popstate")); root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}>{content}</BusinessContext.Provider></I18nextProvider>); });
  const press = async (button: HTMLButtonElement | null | undefined, name: string) => { assert.ok(button !== null && button !== undefined, `missing button: ${name}`); await act(async () => button.click()); };
  const named = (text: string, within: ParentNode = document) => [...within.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent?.trim() === text);
  return { act, press, named, click: (text: string, within?: ParentNode) => press(named(text, within), text), unmount: async () => { await act(async () => root.unmount()); host.remove(); } };
}

const sample = async () => (await import("@/components/business-app/invoicing/InvoicingPreview")).default;

test("an invoice shows in the purchase document viewer, in the editor and in the customer view", async () => {
  const page = await mount(async () => {
    const InvoicingPreview = await sample();
    const { default: DossierDocument } = await import("@/components/business-app/dossier/DossierDocument");
    return <><InvoicingPreview /><div id="purchase-viewer"><DossierDocument /></div></>;
  });
  try {
    const purchase = document.querySelector("#purchase-viewer > section")?.className;
    assert.equal(purchase, "scope doc", "the purchase viewer draws the dot grid");
    const shown = () => {
      const viewer = document.querySelector('[data-testid="side-drawer"] [data-testid="receipt-review-source"]');
      return { surface: viewer?.className, invoices: viewer?.querySelectorAll('[data-testid="invoice-customer-document"]').length, outside: document.querySelectorAll('[data-testid="invoice-customer-document"]').length };
    };
    await page.click("Crear factura");
    assert.deepEqual(shown(), { surface: purchase, invoices: 1, outside: 1 }, "the editor's live document");
    await page.press(document.querySelector<HTMLButtonElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]'), "Cerrar");
    await page.click("M-002");
    await page.click("Vista del cliente");
    assert.deepEqual(shown(), { surface: purchase, invoices: 1, outside: 1 }, "the customer view");
  } finally { await page.unmount(); }
});

test("the invoice list filters currency with the Registros pill, not inside Filtros", async () => {
  const { recordsCurrencySchema } = await import("@/lib/business-reports-api");
  const page = await mount(async () => {
    const InvoicingPreview = await sample();
    const { RecordsCurrencyPicker } = await import("@/components/business-app/transacciones/RecordsToolbar");
    return <><InvoicingPreview /><div id="registros-pill"><RecordsCurrencyPicker value="DOP" onChange={() => undefined} /></div></>;
  });
  try {
    const workspace = document.querySelector('[data-testid="invoicing-preview"]')!;
    const registros = document.querySelector<HTMLButtonElement>("#registros-pill button")!;
    const pill = () => workspace.querySelector<HTMLButtonElement>('button[aria-label^="Moneda:"]');
    const rows = () => workspace.querySelectorAll("tbody tr").length;
    assert.equal(pill()?.getAttribute("aria-label"), "Moneda: Todas las monedas");
    assert.equal(pill()?.className, registros.className, "the same pill as Registros");
    assert.ok(page.named("Filtros", workspace) === undefined, "currency is not an entry of Filtros");
    assert.equal(rows(), 4);

    await page.press(pill(), "Moneda");
    const choices = [...workspace.querySelectorAll<HTMLButtonElement>('[role="dialog"][aria-label="Moneda"] button')];
    assert.deepEqual(choices.map(choice => choice.textContent), ["Todas las monedas", ...recordsCurrencySchema.options], "the currencies Registros offers");
    await page.press(registros, "Moneda de Registros");
    assert.equal(choices[1].className, document.querySelector("#registros-pill [role=\"dialog\"] button")?.className, "the same choice rows as Registros");

    await page.press(choices.find(choice => choice.textContent === "USD"), "USD");
    assert.equal(pill()?.getAttribute("aria-label"), "Moneda: USD");
    assert.equal(rows(), 0, "the sample invoices are in DOP");
    await page.press(pill(), "Moneda");
    await page.click("Todas las monedas", workspace);
    assert.equal(rows(), 4);
  } finally { await page.unmount(); }
});

test("the invoice list pages with the Registros footer: its count, its page sizes and its page links", async () => {
  const asked: InvoiceQuery[] = [];
  const previousGrant = getChosenGrant();
  setChosenGrant(invoiceScope.grantId); removeSessionStored("cuadrao:invoice_commands:v1");
  const page = await mount(async () => {
    const InvoicingPreview = await sample();
    const api = await import("@/lib/business-invoices-api");
    const { default: ConnectedInvoicingWorkspace } = await import("@/components/business-app/invoicing/ConnectedInvoicingWorkspace");
    const transport: InvoiceWorkspaceTransport = {
      ...api,
      listInvoices: async (_scope, query) => { asked.push(query); return { items: [savedInvoice()], total: 60, page: query.page, page_size: query.page_size, stage_counts: {}, summaries: [], query_version: "synthetic-version", issuance_available: false }; },
      listCustomers: async () => ({ items: [], total: 0, page: 1, page_size: 25 }),
    };
    return <><InvoicingPreview /><ConnectedInvoicingWorkspace scope={invoiceScope} business="Negocio de muestra" capabilities={{ prepare: true, issue: false, download: false }} transport={transport} /></>;
  });
  try {
    const footer = (workspace: string) => document.querySelector<HTMLElement>(`[data-testid="${workspace}"] [data-testid="records-pagination"]`);
    const state = (workspace: string) => ({
      count: footer(workspace)?.querySelector('[data-testid="records-count"]')?.textContent,
      page: footer(workspace)?.getAttribute("data-page"),
      sizes: footer(workspace)?.querySelectorAll('button[aria-haspopup="dialog"]').length,
      pages: footer(workspace)?.querySelector("nav")?.getAttribute("aria-label") ?? null,
    });
    assert.deepEqual(state("invoicing-preview"), { count: "1–4 de 4 facturas", page: "1", sizes: 0, pages: null }, "four sample invoices fit the smallest page");
    assert.equal(document.querySelectorAll("footer").length, 2, "each workspace has one footer, the shared one");

    await page.act(async () => {});
    const connected = "connected-invoicing-workspace";
    assert.deepEqual(state(connected), { count: "1–25 de 60 facturas", page: "1", sizes: 1, pages: "Páginas" });
    await page.press(footer(connected)?.querySelector<HTMLButtonElement>('button[aria-label="Página 2"]'), "Página 2");
    await page.act(async () => {});
    assert.deepEqual([asked.at(-1)?.page, asked.at(-1)?.page_size], [2, 25]);
    assert.deepEqual(state(connected), { count: "26–50 de 60 facturas", page: "2", sizes: 1, pages: "Páginas" });
    await page.press(footer(connected)?.querySelector<HTMLButtonElement>('button[aria-label="Facturas por página: 25 por página"]'), "Facturas por página");
    await page.click("50 por página", footer(connected)!);
    await page.act(async () => {});
    assert.deepEqual([asked.at(-1)?.page, asked.at(-1)?.page_size], [1, 50]);
    assert.deepEqual(state(connected), { count: "1–50 de 60 facturas", page: "1", sizes: 1, pages: "Páginas" });
  } finally { await page.unmount(); setChosenGrant(previousGrant); removeSessionStored("cuadrao:invoice_commands:v1"); }
});
