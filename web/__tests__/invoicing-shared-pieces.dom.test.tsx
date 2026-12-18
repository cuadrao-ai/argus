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

// Facturación owns no document viewer, date pill, currency pill or pagination: it renders the purchase viewer and the Registros pieces.

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing&invoicePreview=seeded" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

async function mount(screen: () => Promise<ReactNode>, records?: object) {
  (window as unknown as { happyDOM: { setWindowSize: (size: { width: number; height: number }) => void } }).happyDOM.setWindowSize({ width: 1440, height: 900 });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const i18n = await translate("es-419");
  const context = { chosen: { space_id: crypto.randomUUID(), name: "Negocio de muestra" }, openPanel: () => undefined, records } as unknown as BusinessContextValue;
  const content = await screen();
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => { window.dispatchEvent(new PopStateEvent("popstate")); root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}>{content}</BusinessContext.Provider></I18nextProvider>); });
  const press = async (button: HTMLButtonElement | null | undefined, name: string) => { assert.ok(button !== null && button !== undefined, `missing button: ${name}`); await act(async () => button.click()); };
  const named = (text: string, within: ParentNode = document) => [...within.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent?.trim() === text);
  return { act, press, named, click: (text: string, within?: ParentNode) => press(named(text, within), text), unmount: async () => { await act(async () => root.unmount()); host.remove(); } };
}

const sample = async () => (await import("@/components/business-app/invoicing/InvoicingPreview")).default;

/** The toolbar connected Registros shows, on every date and in DOP: the owner of the date pill and the currency pill. */
async function registrosToolbar() {
  const { RecordsToolbar } = await import("@/components/business-app/transacciones/RecordsToolbar");
  const { emptyPreviewFilters } = await import("@/components/business-app/transacciones/records-filter-preview-model");
  const { periodRange } = await import("@/components/business-app/business-format");
  const views = { items: [], active: null, canSave: false, select: () => undefined, reset: () => undefined, save: async () => false, rename: async () => false, remove: async () => null, busy: false, notice: null };
  return <div id="registros"><RecordsToolbar connected={{ reportPeriod: { kind: "all" }, applyFilters: () => undefined, views }} appliedPeriod={periodRange("all")} appliedFilters={emptyPreviewFilters("DOP")} onFiltersChange={() => undefined} filter={{ query: "", kind: "gasto" }} onChange={() => undefined} period={periodRange("all")} setPeriod={() => undefined} options={null} /></div>;
}
const datePill = (within: string) => document.querySelector(`${within} button > svg.lucide-calendar-days`)?.parentElement as HTMLButtonElement | null | undefined;
const currencyPill = (within: string) => document.querySelector<HTMLButtonElement>(`${within} button[aria-label^="Moneda:"]`);
const currencyChoices = (within: string) => [...document.querySelectorAll<HTMLButtonElement>(`${within} [role="dialog"][aria-label="Moneda"] button`)];

test("an invoice shows in the purchase document viewer, in the editor and in the customer view", async () => {
  const page = await mount(async () => {
    const InvoicingPreview = await sample();
    const { default: DossierDocument } = await import("@/components/business-app/dossier/DossierDocument");
    return <><InvoicingPreview currency="DOP" /><div id="purchase-viewer"><DossierDocument /></div></>;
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

test("the invoice list has the Registros date and currency pills and shows one currency at a time", async () => {
  const { recordsCurrencySchema } = await import("@/lib/business-reports-api");
  const page = await mount(async () => {
    const InvoicingPreview = await sample();
    return <><InvoicingPreview currency="DOP" />{await registrosToolbar()}</>;
  });
  try {
    const here = '[data-testid="invoicing-preview"]';
    const workspace = document.querySelector(here)!;
    const pill = () => currencyPill(here);
    const rows = () => [...workspace.querySelectorAll("tbody tr td:first-child")].map(cell => cell.textContent);
    const stages = () => [...workspace.querySelectorAll('[role="tab"]')].map(tab => tab.textContent).join(" ");
    const summary = () => [...workspace.querySelectorAll('[data-testid="invoice-results-summary"] [data-currency]')].map(row => `${row.getAttribute("data-currency")} ${row.textContent}`);
    const choose = async (currency: string) => { await page.press(pill(), "Moneda"); await page.click(currency, workspace.querySelector('[role="dialog"][aria-label="Moneda"]')!); };

    assert.equal(datePill("#registros")?.textContent, "Todas las fechas", "Registros shows its date pill");
    assert.ok(datePill(here)?.outerHTML === datePill("#registros")?.outerHTML, "the same date pill as Registros");
    assert.equal(workspace.querySelectorAll("svg.lucide-calendar-days").length, 1, "one date pill");
    assert.equal(pill()?.getAttribute("aria-label"), "Moneda: DOP", "the list opens in one currency");
    assert.ok(pill()?.outerHTML === currencyPill("#registros")?.outerHTML, "the same currency pill as Registros");
    assert.ok(page.named("Filtros", workspace) === undefined, "currency is not an entry of Filtros");

    await page.press(pill(), "Moneda");
    await page.press(currencyPill("#registros"), "Moneda de Registros");
    assert.deepEqual(currencyChoices("#registros").map(choice => [choice.textContent, choice.querySelectorAll("svg").length]), recordsCurrencySchema.options.map(currency => [currency, currency === "DOP" ? 1 : 0]), "Registros offers only the currencies records keep, the shown one checked");
    assert.ok(currencyChoices(here).map(choice => choice.outerHTML).join() === currencyChoices("#registros").map(choice => choice.outerHTML).join(), "the same choices as Registros");
    assert.ok(!document.body.textContent?.includes("Todas las monedas"), "no choice of every currency");
    await page.click("DOP", workspace.querySelector('[role="dialog"][aria-label="Moneda"]')!);

    assert.deepEqual(rows(), ["M-001", "M-002", "M-003", "M-004"]);
    assert.equal(stages(), "Todas4 Borradores1 Por cobrar2 Cobradas0 Anuladas0");
    assert.deepEqual(summary(), ["DOP RD$3,200.00", "DOP RD$0.00", "DOP RD$3,200.00"], "Facturado, Cobrado and Por cobrar in DOP");
    // The draft M-001 moves to USD.
    const drawer = () => document.querySelector('[data-testid="side-drawer"]')!;
    await page.click("M-001");
    await page.click("Editar borrador", drawer());
    await page.click("Siguiente", drawer());
    await page.press(drawer().querySelector<HTMLButtonElement>('button[aria-label="Moneda: DOP"]'), "Moneda de la factura");
    await page.click("USD", drawer());
    await page.click("Guardar borrador", drawer());
    const shown = () => ({ rows: rows(), stages: stages(), summary: summary(), count: workspace.querySelector('[data-testid="records-count"]')?.textContent });
    assert.deepEqual(shown(), { rows: ["M-002", "M-003", "M-004"], stages: "Todas3 Borradores0 Por cobrar2 Cobradas0 Anuladas0", summary: ["DOP RD$3,200.00", "DOP RD$0.00", "DOP RD$3,200.00"], count: "1–3 de 3 facturas" }, "DOP leaves the USD draft out of the list, the counts and the cards");
    await choose("USD");
    assert.equal(pill()?.getAttribute("aria-label"), "Moneda: USD");
    assert.deepEqual(shown(), { rows: ["M-001"], stages: "Todas1 Borradores1 Por cobrar0 Cobradas0 Anuladas0", summary: [], count: "1–1 de 1 factura" }, "USD shows only its draft, which has no issued amount");
    await choose("EUR");
    assert.deepEqual(shown(), { rows: [], stages: "Todas0 Borradores0 Por cobrar0 Cobradas0 Anuladas0", summary: ["EUR €0.00", "EUR €0.00", "EUR €0.00"], count: "0–0 de 0 facturas" }, "EUR has no invoice");
    await page.click("Limpiar filtros", workspace);
    assert.equal(pill()?.getAttribute("aria-label"), "Moneda: DOP", "clearing returns to the currency the list opened in");
    assert.deepEqual(rows(), ["M-002", "M-003", "M-004"]);
    assert.ok(page.named("Limpiar filtros", workspace) === undefined);
  } finally { await page.unmount(); }
});

test("Facturación opens in the currency Registros opens in, the workspace answer's", async () => {
  const entry = async () => {
    const { default: InvoiceWorkspaceEntry } = await import("@/components/business-app/invoicing/InvoiceWorkspaceEntry");
    return <InvoiceWorkspaceEntry sample scope={null} business="Negocio de muestra" capabilities={{ prepare: true, issue: false, download: false }} />;
  };
  const waiting = await mount(entry, { workspace: null, error: false });
  try {
    assert.ok(document.querySelector('[data-testid="invoicing-preview"]') === null, "no list before the workspace answers");
    assert.equal(document.querySelector('[role="status"]')?.textContent, "Cargando...");
  } finally { await waiting.unmount(); }
  const page = await mount(entry, { workspace: { records_default_currency: "USD" }, error: false });
  try {
    assert.equal(currencyPill('[data-testid="invoicing-preview"]')?.getAttribute("aria-label"), "Moneda: USD");
    assert.equal(document.querySelectorAll('[data-testid="invoicing-preview"] tbody tr').length, 0, "the sample invoices are in DOP");
  } finally { await page.unmount(); }
});

test("the connected invoice list asks the server for one currency and shows only its answer", async () => {
  const asked: InvoiceQuery[] = [];
  const previousGrant = getChosenGrant();
  setChosenGrant(invoiceScope.grantId); removeSessionStored("cuadrao:invoice_commands:v1");
  const page = await mount(async () => {
    const api = await import("@/lib/business-invoices-api");
    const { default: ConnectedInvoicingWorkspace } = await import("@/components/business-app/invoicing/ConnectedInvoicingWorkspace");
    const transport: InvoiceWorkspaceTransport = {
      ...api,
      listInvoices: async (_scope, query) => { asked.push(query); return { items: [savedInvoice()], total: 1, page: query.page, page_size: query.page_size, stage_counts: {}, summaries: query.currency ? [{ currency: query.currency, billed: "100.00", collected: null, outstanding: null }] : [], query_version: "synthetic-version", issuance_available: false }; },
      listCustomers: async () => ({ items: [], total: 0, page: 1, page_size: 25 }),
    };
    return <><ConnectedInvoicingWorkspace scope={invoiceScope} business="Negocio de muestra" capabilities={{ prepare: true, issue: false, download: false }} currency="DOP" transport={transport} />{await registrosToolbar()}</>;
  });
  try {
    await page.act(async () => {});
    const here = '[data-testid="connected-invoicing-workspace"]';
    const workspace = document.querySelector(here)!;
    const pill = () => currencyPill(here);
    const summary = () => [...workspace.querySelectorAll('[data-testid="invoice-results-summary"] [data-tone="total"] [data-currency]')].map(row => row.getAttribute("data-currency"));
    assert.ok(datePill(here)?.outerHTML === datePill("#registros")?.outerHTML, "the same date pill as Registros");
    assert.equal(workspace.querySelectorAll("svg.lucide-calendar-days").length, 1, "one date pill");
    assert.ok(pill()?.outerHTML === currencyPill("#registros")?.outerHTML, "the same currency pill as Registros");
    assert.deepEqual(asked.map(query => query.currency), ["DOP"], "the first list is asked in one currency");
    assert.deepEqual(summary(), ["DOP"]);

    await page.press(pill(), "Moneda");
    assert.deepEqual(currencyChoices(here).map(choice => choice.textContent), ["DOP", "USD", "EUR"], "no choice of every currency");
    await page.click("USD", workspace.querySelector('[role="dialog"][aria-label="Moneda"]')!);
    await page.act(async () => {});
    assert.deepEqual([asked.at(-1)?.currency, asked.at(-1)?.page], ["USD", 1]);
    assert.equal(pill()?.getAttribute("aria-label"), "Moneda: USD");
    assert.deepEqual(summary(), ["USD"], "the cards show the server's sums for the asked currency");
  } finally { await page.unmount(); setChosenGrant(previousGrant); removeSessionStored("cuadrao:invoice_commands:v1"); }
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
    return <><InvoicingPreview currency="DOP" /><ConnectedInvoicingWorkspace scope={invoiceScope} business="Negocio de muestra" capabilities={{ prepare: true, issue: false, download: false }} currency="DOP" transport={transport} /></>;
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

test("the currency pill carries the text size of the other filter pills", async () => {
  const { default: styles } = await import("@/components/business-app/transacciones/records-filter-preview.module.css");
  const page = await mount(async () => {
    const InvoicingPreview = await sample();
    return <><InvoicingPreview currency="DOP" />{await registrosToolbar()}</>;
  });
  try {
    const pill = (icon: string) => document.querySelector(`#registros button > svg.lucide-${icon}`)?.parentElement;
    const sized = (button: Element | null | undefined) => button?.classList.contains(styles.filterText) ?? null;
    const registros = { views: sized(pill("bookmark")), period: sized(datePill("#registros")), currency: sized(currencyPill("#registros")), filters: sized(pill("list-filter")) };
    assert.deepEqual(registros, { views: true, period: true, currency: true, filters: true }, "Vistas, Período, Moneda and Filtros share one text size class");
    assert.equal(sized(currencyPill('[data-testid="invoicing-preview"]')), true, "Facturación's currency pill too");
  } finally { await page.unmount(); }
});

test("Facturación's settings are the Registros settings button and menu, with row height and order", async () => {
  const previousGrant = getChosenGrant();
  setChosenGrant(invoiceScope.grantId); removeSessionStored("cuadrao:invoice_commands:v1");
  const page = await mount(async () => {
    const InvoicingPreview = await sample();
    const api = await import("@/lib/business-invoices-api");
    const { default: ConnectedInvoicingWorkspace } = await import("@/components/business-app/invoicing/ConnectedInvoicingWorkspace");
    const { default: RecordsSettingsPreview } = await import("@/components/business-app/transacciones/RecordsSettingsPreview");
    const { sampleRecordsPreferences } = await import("@/components/business-app/transacciones/sample-records-preferences");
    const transport: InvoiceWorkspaceTransport = {
      ...api,
      listInvoices: async (_scope, query) => ({ items: [savedInvoice()], total: 1, page: query.page, page_size: query.page_size, stage_counts: {}, summaries: [], query_version: "synthetic-version", issuance_available: false }),
      listCustomers: async () => ({ items: [], total: 0, page: 1, page_size: 25 }),
    };
    return <><InvoicingPreview currency="DOP" /><ConnectedInvoicingWorkspace scope={invoiceScope} business="Negocio de muestra" capabilities={{ prepare: true, issue: false, download: false }} currency="DOP" transport={transport} /><div id="registros-settings"><RecordsSettingsPreview value={sampleRecordsPreferences()} onChange={() => undefined} onRestore={() => undefined} /></div></>;
  });
  try {
    await page.act(async () => {});
    const sampleList = '[data-testid="invoicing-preview"]';
    const trigger = (within: string) => document.querySelector<HTMLButtonElement>(`${within} [data-testid="transacciones-view-options"]`);
    const reference = trigger("#registros-settings")?.outerHTML;
    assert.equal(trigger("#registros-settings")?.getAttribute("aria-label"), "Opciones de vista");
    for (const within of [sampleList, '[data-testid="connected-invoicing-workspace"]']) {
      assert.ok(trigger(within)?.outerHTML === reference, `${within}: the same icon-only trigger as Registros`);
      const pills = [...document.querySelectorAll(`${within} button`)].filter(button => button.textContent?.trim() === "Ajustes" || button.getAttribute("aria-label")?.startsWith("Ajustes"));
      assert.equal(pills.length, 0, `${within}: no «Ajustes» pill`);
    }

    const menu = () => document.querySelector('[role="dialog"][aria-label="Opciones de vista"]');
    const heights = () => document.querySelector('[role="dialog"] section[aria-label="Altura de filas"]')?.outerHTML;
    await page.press(trigger("#registros-settings"), "Registros");
    const registrosMenu = { surface: menu()?.className, body: menu()?.firstElementChild?.className };
    await page.click("Altura de filas", menu()!);
    const registrosHeights = heights();
    await page.press(trigger("#registros-settings"), "Registros");
    assert.ok(menu() === null, "the Registros menu closed");

    await page.press(trigger(sampleList), "Opciones de vista");
    assert.deepEqual({ surface: menu()?.className, body: menu()?.firstElementChild?.className }, registrosMenu, "the same popover and spacing as Registros");
    assert.ok(registrosHeights !== undefined && heights() === registrosHeights, "the Registros row heights");
    const choose = async (name: string) => { const input = [...menu()!.querySelectorAll("label")].find(label => label.textContent === name)?.querySelector("input"); assert.ok(input !== null && input !== undefined, `missing choice ${name}`); await page.act(async () => input.click()); };
    await choose("Compacto");
    assert.equal(document.querySelector(`${sampleList} [data-density]`)?.getAttribute("data-density"), "compacto");
    await page.click("Ordenar", menu()!);
    assert.deepEqual([...menu()!.querySelectorAll("label")].map(label => label.textContent), ["Recientes", "Antiguas", "Cliente"]);
    await choose("Cliente");
    assert.deepEqual([...document.querySelectorAll(`${sampleList} tbody tr td:first-child`)].map(cell => cell.textContent), ["M-004", "M-002", "M-003", "M-001"], "ordered by customer");
  } finally { await page.unmount(); setChosenGrant(previousGrant); removeSessionStored("cuadrao:invoice_commands:v1"); }
});

test("a workspace read that failed on the server shows the failure and Reintentar, never Cargando", async () => {
  const retries: string[] = [];
  const previousGrant = getChosenGrant();
  setChosenGrant(invoiceScope.grantId); removeSessionStored("cuadrao:invoice_commands:v1");
  for (const shown of ["sample", "connected"] as const) {
    const page = await mount(async () => {
      const { default: InvoiceWorkspaceEntry } = await import("@/components/business-app/invoicing/InvoiceWorkspaceEntry");
      return <InvoiceWorkspaceEntry sample={shown === "sample"} scope={shown === "sample" ? null : invoiceScope} directoryStatus="ready" onRetry={() => retries.push(shown)} business="Negocio de muestra" capabilities={{ prepare: true, issue: false, download: false }} />;
    }, { workspace: null, error: false, serverReference: "synthetic-server-ref" });
    try {
      assert.ok(document.querySelector('[role="status"]') === null, `${shown}: no Cargando after the read finished`);
      assert.equal(document.querySelector('[role="alert"] p')?.textContent, "No pudimos cargar estos datos.", `${shown}: the failure`);
      await page.click("Reintentar");
      assert.deepEqual(retries.at(-1), shown, `${shown}: Reintentar reloads the workspace`);
    } finally { await page.unmount(); }
  }
  setChosenGrant(previousGrant); removeSessionStored("cuadrao:invoice_commands:v1");
});

test("a connected list whose total shrinks below its page moves to the last page and reads it", async () => {
  const asked: { list: string; page: number }[] = [];
  const total = { invoices: 26, customers: 26 };
  const previousGrant = getChosenGrant();
  setChosenGrant(invoiceScope.grantId); removeSessionStored("cuadrao:invoice_commands:v1");
  const page = await mount(async () => {
    const api = await import("@/lib/business-invoices-api");
    const { savedCustomer } = await import("./fixtures/business-invoice-fixture");
    const { default: ConnectedInvoicingWorkspace } = await import("@/components/business-app/invoicing/ConnectedInvoicingWorkspace");
    // Page 2 holds the 26th row until the total drops to 25, the way an archive or a currency edit leaves it.
    const rows = <T,>(list: "invoices" | "customers", query: { page: number; page_size: number }, row: () => T) => { asked.push({ list, page: query.page }); return { items: (query.page - 1) * query.page_size < total[list] ? [row()] : [], total: total[list], page: query.page, page_size: query.page_size as 25 }; };
    const transport: InvoiceWorkspaceTransport = {
      ...api,
      listInvoices: async (_scope, query) => ({ ...rows("invoices", query, savedInvoice), stage_counts: {}, summaries: [], query_version: "synthetic-version", issuance_available: false }),
      listCustomers: async (_scope, query) => rows("customers", query, savedCustomer),
    };
    return <ConnectedInvoicingWorkspace scope={invoiceScope} business="Negocio de muestra" capabilities={{ prepare: true, issue: false, download: false }} currency="DOP" transport={transport} />;
  });
  try {
    await page.act(async () => {});
    const footer = () => document.querySelector<HTMLElement>('[data-testid="records-pagination"]');
    for (const list of ["invoices", "customers"] as const) {
      if (list === "customers") { await page.click("Clientes"); await page.act(async () => {}); }
      await page.press(footer()?.querySelector<HTMLButtonElement>('button[aria-label="Página 2"]'), "Página 2");
      await page.act(async () => {});
      assert.equal(footer()?.getAttribute("data-page"), "2", `${list}: on page 2`);
      total[list] = 25;
      // Leaving and coming back reads the same page again, now past the end.
      await page.click(list === "invoices" ? "Clientes" : "Facturas"); await page.act(async () => {});
      await page.click(list === "invoices" ? "Facturas" : "Clientes"); await page.act(async () => {});
      await page.act(async () => {});
      const reads = asked.filter(read => read.list === list).map(read => read.page);
      assert.deepEqual(reads.slice(-2), [2, 1], `${list}: the empty page 2 answer is followed by a read of page 1`);
      assert.equal(footer()?.getAttribute("data-page"), "1", `${list}: the footer shows page 1`);
      assert.equal(document.querySelectorAll("tbody tr").length, 1, `${list}: the last page's rows show`);
    }
  } finally { await page.unmount(); setChosenGrant(previousGrant); removeSessionStored("cuadrao:invoice_commands:v1"); }
});
