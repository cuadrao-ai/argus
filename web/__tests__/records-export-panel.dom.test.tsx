import assert from "node:assert/strict";
import { afterAll, afterEach, beforeEach, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { I18nextProvider } from "react-i18next";
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import DgiiRegistryTag from "@/components/business-app/DgiiRegistryTag";
import { dgiiFileFormSchema, reportFiltersSchema, reportRequestSchema, type ReportRecord, type ReportRequest } from "@/lib/business-reports-api";
import { openRecordsExport, useRecordsExportRequested } from "@/components/business-app/transacciones/records-export-request";
import { mountConnectedReport as mount, unmountConnectedReport as cleanup } from "./support/business-reports-connected";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { translate } from "./support/i18n-instance";

await keepOwnListSearch();

const originalMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
// Each case owns its document and history: a closing export can traverse back
// after unmount, restoring the previous case's report even after setURL.
beforeEach(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await cleanup(); (await import("@/components/layout/overlayStack")).resetOverlayStack(); (await import("@/components/business-app/foundation/toasts")).clearToasts(); await GlobalRegistrator.unregister(); });
afterAll(() => { if (originalMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMock; });

type Page = Awaited<ReturnType<typeof mount>>;
type ExportBody = { report: ReportRequest; mode: string; columns?: string[]; currencies?: string; format: string };
const panel = () => document.querySelector<HTMLElement>('[data-testid="records-export-panel"]');
const downloadButton = () => document.querySelector<HTMLButtonElement>('[data-testid="records-export-download"]');
const previews = (page: Page) => page.fixture.calls.filter((call) => call.path.endsWith("/reports/export/preview"));
const exports = (page: Page) => page.fixture.calls.filter((call) => call.path.endsWith("/reports/export")).map((call) => call.body as ExportBody);
const dialogText = () => document.querySelector('[role="dialog"]')?.textContent ?? "";
const noticeSentence = (notice: Element | null) => {
  const paragraph = notice?.querySelector("p")?.cloneNode(true);
  if (!(paragraph instanceof HTMLElement)) return undefined;
  paragraph.querySelector("button")?.remove();
  return paragraph.textContent?.trim();
};
const summary = () => document.querySelector('[data-testid="records-export-summary"]')?.textContent;

async function open(page: Page) {
  await page.click(document.querySelector('[data-testid="records-export"]'));
  await page.settle(() => /^Exportar \d+ registros?$/.test(downloadButton()?.textContent?.trim() ?? "") || dialogText().includes("No hay registros"));
}

/** Purchases with a fiscal verdict: four complete pesos lines, three pending, and two in other currencies. */
function fiscalBooks(rows: ReportRecord[]) {
  const purchases = rows.filter((row) => row.family === "purchase");
  purchases.slice(0, 4).forEach((row) => { row.stage = "ready_for_export"; row.fiscal_data = "complete"; row.ready = true; row.missing = []; });
  purchases.slice(4, 7).forEach((row) => { row.stage = "needs_fiscal_data"; row.fiscal_data = "missing"; row.ready = false; row.missing = ["missing_ncf"]; });
  purchases.slice(7, 9).forEach((row, index) => { row.stage = "needs_fiscal_data"; row.fiscal_data = "missing"; row.ready = false; row.missing = ["missing_ncf"]; row.currency = index ? "EUR" : "USD"; });
}

test("Lo que ves exports the table's request, its columns and every currency, with the server's count", async () => {
  const page = await mount({ edit: fiscalBooks });
  await page.type(document.querySelector('input[type="search"]')!, "proveedor");
  // The prior answer has the same count. Export becomes available when the new report lands.
  await page.settle(() => (document.querySelector('[data-testid="records-count"]')?.textContent?.includes("de 61") ?? false)
    && document.querySelector('[data-testid="records-export"]:not([aria-disabled="true"])') !== null);
  await open(page);
  assert.match(dialogText(), /Exportar compras/);
  assert.match(dialogText(), /1 filtro · 63 registros · 3 monedas/);
  assert.equal(downloadButton()!.textContent!.trim(), "Exportar 63 registros");
  assert.match(dialogText(), /Columnas de tu tabla \(9\)/);
  const [sent] = previews(page).map((call) => call.body as { report: ReportRequest }).slice(-1);
  assert.equal(sent.report.filters.q, "proveedor");
  assert.deepEqual(sent.report.filters.currencies, ["DOP"]);
  await page.click(page.button("Solo DOP"));
  await page.settle(() => downloadButton()!.textContent!.trim() === "Exportar 61 registros");
  await page.click(page.button("Todas las monedas"));
  await page.click(page.button("CSV"));
  await page.click(downloadButton());
  await page.settle(() => page.downloads.length === 1);
  const [body] = exports(page);
  assert.deepEqual({ mode: body.mode, columns: body.columns, currencies: body.currencies, format: body.format }, { mode: "table", columns: ["counterparty_id", "counterparty", "date", "expense_type", "net_amount", "itbis_amount", "gross_amount", "currency", "stage", "payment_form"], currencies: "all", format: "csv" });
  assert.equal(body.report.filters.q, "proveedor");
  assert.ok(panel() === null, "the panel closes once the file is saved");
});

test("on desktop Exportar is a centered dialog with only the agreed pieces, never the side drawer", async () => {
  // The one-time save tip has its own tests in records-export-save-as.
  const page = await mount({ dismissedGuides: ["exportar-guardar"] });
  await open(page);
  const dialog = document.querySelector('[data-testid="records-export-dialog"]')!;
  assert.equal(dialog.getAttribute("role"), "dialog");
  assert.equal(dialog.getAttribute("aria-modal"), "true");
  assert.ok(document.querySelector('[data-testid="side-drawer"]') === null);
  const text = dialog.textContent!;
  for (const gone of ["Qué exportar", "Monedas", "Revisando"]) assert.equal(text.includes(gone), false, gone);
  assert.equal(dialog.querySelectorAll("h3").length, 0, "no section labels");
  assert.equal(document.querySelectorAll('[data-testid="records-export-summary"]').length, 1);
  await page.click(document.querySelector('[data-testid="records-export-edit-columns"]'));
  assert.equal(document.querySelectorAll('[role="dialog"]').length, 1, "the column choice stays in the same dialog");
  assert.match(document.querySelector('[data-testid="records-export-back"]')!.textContent!, /Exportar compras/);
  await page.click(document.querySelector('[data-testid="records-export-back"]'));
  assert.ok(document.querySelector('[data-testid="records-export-mode-table"]'));
});

test("on a phone Exportar is the shared bottom sheet", async () => {
  const page = await mount({ width: 390 });
  await open(page);
  assert.ok(document.querySelector('[data-testid="records-export-dialog"]') === null);
  assert.ok(document.querySelector('[data-testid="side-drawer"]') === null);
  assert.ok(document.querySelector('[role="dialog"][data-snap]')?.querySelector('[data-testid="records-export-panel"]'));
});

test("Exportar registros from search opens Registros and its export dialog, not the period ZIP", async () => {
  const opened: unknown[] = [];
  let requested = false;
  const { createRoot } = await import("react-dom/client");
  const probe = createRoot(document.body.appendChild(document.createElement("div")));
  function Probe() { requested = useRecordsExportRequested(); return null; }
  await act(async () => probe.render(<Probe />));
  const page = await mount();
  await act(async () => openRecordsExport((panel) => opened.push(panel)));
  assert.deepEqual(opened, [{ kind: "transactions" }]);
  await page.settle(() => /^Exportar \d+ registros?$/.test(downloadButton()?.textContent?.trim() ?? ""));
  assert.ok(document.querySelector('[data-testid="records-export-dialog"]'));
  assert.equal(requested, false, "the request is used once");
  await act(async () => probe.unmount());
  // The workspace hands search this action, never the period ZIP panel.
  const workspace = readFileSync(new URL("../components/business-app/BusinessWorkspace.tsx", import.meta.url), "utf8");
  assert.match(workspace, /useBusinessSearch\(\{[\s\S]*?openExport: exportRegistros,/);
  assert.match(workspace, /const exportRegistros = useCallback\(\(\) => openRecordsExport\(openPanel\)/);
});

test("Editar chooses columns in the table's order inside the same panel, with Emisor and Moneda locked and Forma de pago last and checked", async () => {
  const page = await mount();
  await open(page);
  await page.click(document.querySelector('[data-testid="records-export-edit-columns"]'));
  await page.settle(() => document.querySelector('[data-testid="records-export-columns"]') !== null);
  assert.equal(document.querySelectorAll('[role="dialog"]').length, 1, "a sub-view, not a second modal");
  const boxes = () => [...document.querySelectorAll<HTMLInputElement>('[data-testid="records-export-columns"] input[type="checkbox"]')];
  const labels = () => [...document.querySelectorAll('[data-testid="records-export-columns"] label')].map((label) => label.textContent);
  assert.deepEqual(labels(), ["RNC o Cédula", "Emisor", "Fecha", "Tipo de gasto", "Monto sin ITBIS", "ITBIS", "Total", "Moneda", "Estado", "NCF", "Notas", "Adjunto", "Forma de pago"]);
  assert.equal(boxes()[1].checked && boxes()[1].disabled, true, "the name stays in the file though the table hides it");
  assert.equal(boxes()[7].checked && boxes()[7].disabled, true, "Moneda is locked on with every currency");
  assert.equal(boxes()[12].checked && !boxes()[12].disabled, true, "Forma de pago is offered checked");
  assert.deepEqual(boxes().map((box) => box.checked), [true, true, true, true, true, true, true, true, true, false, false, false, true]);
  await act(async () => boxes()[9].click());
  await act(async () => boxes()[8].click());
  await page.click(page.button("Listo"));
  await page.settle(() => /Columnas personalizadas \(9\)/.test(dialogText()));
  await page.click(document.querySelector('[data-testid="records-export-edit-columns"]'));
  await page.click(page.button("Usar las de mi tabla"));
  await page.click(page.button("Exportar compras"));
  await page.settle(() => /Columnas de tu tabla \(9\)/.test(dialogText()));
  await page.click(document.querySelector('[data-testid="records-export-edit-columns"]'));
  await act(async () => boxes()[9].click());
  await page.click(page.button("Listo"));
  await page.click(downloadButton());
  await page.settle(() => page.downloads.length === 1);
  assert.deepEqual(exports(page)[0].columns, ["counterparty_id", "counterparty", "date", "expense_type", "net_amount", "itbis_amount", "gross_amount", "currency", "stage", "fiscal_number", "payment_form"]);
});

test("Formato DGII uses the server pending count and Revisar restores its fiscal scope", async () => {
  const page = await mount({ edit: fiscalBooks });
  await open(page);
  await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
  await page.settle(() => downloadButton()!.textContent!.trim() === "Exportar 4 registros");
  assert.match(dialogText(), /La DGII define las columnas\. Solo en pesos\./);
  assert.match(summary()!, /^Octubre de 2026 · 4 listas · 5 pendientes$/, "the summary counts what the notices hold back");
  assert.match(dialogText(), /3 compras tienen datos fiscales pendientes y no se incluyen\./);
  assert.match(dialogText(), /2 compras en EUR y USD necesitan tasa y no se incluyen\./);
  const notices = document.querySelector('[data-testid="records-export-notices"]')!;
  assert.ok(document.querySelector('[data-testid="records-export-mode-dgii"]')!.contains(notices));
  assert.equal(notices.children.length, 2);
  assert.equal(notices.querySelectorAll(".lucide-circle-minus").length, 2);
  assert.ok(page.button("Revisar")!.closest("label") === null);
  assert.equal(document.querySelector('[data-testid="records-export-dgii"]')!.textContent, "La DGII define las columnas. Solo en pesos.");
  assert.ok(document.querySelector('[data-testid="records-export-currencies"]') === null);
  assert.ok(document.querySelector('[data-testid="records-export-edit-columns"]') === null);
  await page.click(downloadButton());
  await page.settle(() => page.downloads.length === 1);
  assert.deepEqual(Object.keys(exports(page)[0]).sort(), ["format", "mode", "report"]);
  assert.equal(exports(page)[0].mode, "dgii");
  await open(page);
  await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
  await page.settle(() => page.button("Revisar") !== undefined);
  const queries = page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).length;
  await page.click(page.button("Revisar"));
  await page.settle(() => page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).length > queries);
  assert.ok(panel() === null);
  const last = page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).at(-1)!.body as ReportRequest;
  assert.equal(last.filters.fiscal_data, "missing");
  assert.equal(last.filters.ready, null);
});

test("Formato DGII says every record is ready only when the server holds none back", async () => {
  const page = await mount({ edit: (rows) => rows.filter((row) => row.family === "purchase").forEach((row) => { row.stage = "ready_for_export"; row.fiscal_data = "complete"; row.ready = true; row.missing = []; row.currency = "DOP"; }) });
  await open(page);
  await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
  await page.settle(() => downloadButton()!.textContent!.trim() === "Exportar 63 registros");
  assert.match(summary()!, /^Octubre de 2026 · todas las compras listas · 63 registros$/);
  assert.doesNotMatch(dialogText(), /no se incluyen?\./);
  assert.ok(document.querySelector('[data-testid="records-export-notices"]') === null);
  assert.equal(noticeSlot()?.querySelectorAll("li").length, 0);
});

test("before the server counts, the button names no number and cannot start", async () => {
  const page = await mount();
  const live = globalThis.fetch;
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => { release = resolve; });
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/reports/export/preview")) await held;
    return live(input, init);
  }) as typeof fetch;
  await page.click(document.querySelector('[data-testid="records-export"]'));
  await page.settle(() => downloadButton() !== null);
  assert.deepEqual([downloadButton()!.textContent!.trim(), downloadButton()!.disabled], ["Exportar", true]);
  release();
  await page.settle(() => downloadButton()!.textContent!.trim() === "Exportar 63 registros");
});

function holdPreview() {
  const live = globalThis.fetch;
  let release!: () => void;
  const held = new Promise<void>((resolve) => { release = resolve; });
  let requests = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/reports/export/preview")) { requests += 1; await held; }
    return live(input, init);
  }) as typeof fetch;
  return { release, requests: () => requests };
}

const exportButton = () => document.querySelector<HTMLButtonElement>('[data-testid="records-export"]')!;
const exportMode = (mode: string) => document.querySelector<HTMLInputElement>(`[data-testid="records-export-mode-${mode}"] input`);
const barSlots = () => [...document.querySelectorAll("[data-export-loading]")].map((node) => node.getAttribute("data-export-loading")).sort();
const noticeSlot = () => document.querySelector('[data-testid="records-export-notice-slot"]');
const enter = () => act(async () => { exportButton().dispatchEvent(new MouseEvent("mouseover", { bubbles: true })); });

test("a phone press warms the preview; both modes and CSV work while only server facts wait", async () => {
  const page = await mount({ width: 390, edit: fiscalBooks });
  const held = holdPreview();
  await act(async () => { exportButton().dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerType: "touch" })); });
  assert.equal(held.requests(), 1, "the press starts the preview before the click");
  await page.click(exportButton());
  assert.equal(panel()?.getAttribute("aria-busy"), "true");
  assert.match(summary()!, /Octubre de 2026/);
  assert.deepEqual(barSlots(), ["columns", "count", "download", "notice"]);
  assert.ok(exportMode("dgii") !== null && exportMode("table")?.checked === true);
  await page.click(page.button("CSV"));
  await page.click(exportMode("dgii"));
  assert.ok(exportMode("dgii")?.checked === true);
  assert.equal(downloadButton()?.disabled, true);
  assert.deepEqual(barSlots(), ["count", "download", "notice"]);
  held.release();
  await page.settle(() => downloadButton()?.textContent?.trim() === "Exportar 4 registros");
  assert.equal(held.requests(), 1);
  assert.deepEqual(barSlots(), []);
  assert.equal(downloadButton()?.disabled, false);
  await page.click(downloadButton());
  await page.settle(() => page.downloads.length === 1);
  assert.equal(exports(page)[0].format, "csv");
});

test("no preview on table load; hover, focus, click, and unchanged reopen use one answer", async () => {
  const page = await mount();
  assert.equal(previews(page).length, 0);
  const held = holdPreview();
  await enter();
  await page.settle(() => held.requests() === 1);
  await act(async () => exportButton().focus());
  await page.click(exportButton());
  await page.settle(() => held.requests() > 0);
  assert.equal(held.requests(), 1);
  held.release();
  await page.settle(() => downloadButton()?.textContent?.trim() === "Exportar 63 registros");
  await page.click(page.button("Cerrar"));
  await page.settle(() => panel() === null);
  await page.listChecked();
  await enter();
  await page.click(exportButton());
  assert.equal(downloadButton()?.textContent?.trim(), "Exportar 63 registros");
  assert.equal(held.requests(), 1);
});

test("a new list version brings bars back without briefly showing kept numbers", async () => {
  const page = await mount();
  await open(page);
  await page.click(page.button("Cerrar"));
  await page.settle(() => panel() === null);
  const held = holdPreview();
  page.context.records.listVersion = "next-synthetic-version";
  await page.listChanged();
  await page.settle(() => exportButton().getAttribute("aria-disabled") !== "true");
  assert.equal(held.requests(), 0, "a change check alone does not warm a closed dialog");
  await page.click(exportButton());
  assert.equal(downloadButton()?.disabled, true);
  assert.deepEqual(barSlots(), ["columns", "count", "download", "notice"]);
  assert.doesNotMatch(dialogText(), /63 registros/);
  held.release();
  await page.settle(() => downloadButton()?.disabled === false);
  assert.equal(held.requests(), 1);
});

test("keyboard focus warms the preview with the dialog still closed", async () => {
  const page = await mount();
  await act(async () => exportButton().focus());
  await page.settle(() => previews(page).length === 1);
  assert.ok(panel() === null);
});

test("an old in-flight preview cannot replace the current version's answer", async () => {
  const page = await mount();
  const live = globalThis.fetch;
  let firstReply!: () => void;
  const held = new Promise<void>((resolve) => { firstReply = resolve; });
  let requests = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (!String(input).endsWith("/reports/export/preview")) return live(input, init);
    const which = ++requests;
    const response = await live(input, init);
    const data = await response.json();
    if (which === 1) await held;
    return Response.json({ ...data, table: { ...data.table, all: { ...data.table.all, record_count: which } } });
  }) as typeof fetch;
  await page.click(exportButton());
  await page.settle(() => requests === 1);
  page.context.records.listVersion = "next-synthetic-version";
  await page.listChanged();
  await page.settle(() => downloadButton()?.textContent?.trim() === "Exportar 2 registros");
  await act(async () => { firstReply(); });
  assert.equal(downloadButton()?.textContent?.trim(), "Exportar 2 registros");
  assert.equal(requests, 2);
});

test("the report's no-606 answer hides that option before and after the preview", async () => {
  const page = await mount({ queryAnswer: (_, answer) => ({ ...answer, dgii_file_form: null }) });
  const held = holdPreview();
  await page.click(exportButton());
  assert.ok(exportMode("dgii") === null);
  held.release();
  await page.settle(() => downloadButton()?.disabled === false);
  assert.ok(exportMode("dgii") === null, "the preview is not an alternative source for the offer");
});

test("an unknown fiscal form does not break the report and hides its card", async () => {
  assert.equal(dgiiFileFormSchema.parse("608"), null);
  const page = await mount({ queryAnswer: (_, answer) => ({ ...answer, dgii_file_form: dgiiFileFormSchema.parse("608") }) });
  await open(page);
  assert.ok(exportMode("dgii") === null);
  assert.ok(Boolean(exportMode("table")));
});

test("the canonical purchase offer shows 606 before preview", async () => {
  const page = await mount();
  const held = holdPreview();
  await page.click(exportButton());
  assert.ok(exportMode("dgii") !== null);
  held.release();
  await page.settle(() => downloadButton()?.disabled === false);
});

test("the new client ignores a legacy-only 606 offer", async () => {
  assert.equal(dgiiFileFormSchema.parse(undefined), null);
  const page = await mount({ queryAnswer: (_, answer) => ({ ...answer, dgii_file_form: null, dgii_export_form: "606" }) });
  const held = holdPreview();
  await page.click(exportButton());
  assert.ok(exportMode("dgii") === null);
  held.release();
  await page.settle(() => downloadButton()?.disabled === false);
  assert.ok(exportMode("dgii") === null);
});

test("a failed preview keeps options and the existing retry, without enabling download", async () => {
  const page = await mount();
  const live = globalThis.fetch;
  let fails = true;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) =>
    String(input).endsWith("/reports/export/preview") && fails ? Response.json({ code: "business_report_unavailable" }, { status: 503 }) : live(input, init)
  ) as typeof fetch;
  await page.click(exportButton());
  await page.settle(() => page.button("Reintentar") !== undefined);
  assert.ok(exportMode("dgii") !== null);
  assert.equal(page.button("CSV")?.disabled, false);
  assert.equal(downloadButton()?.disabled, true);
  fails = false;
  await page.click(page.button("Reintentar"));
  await page.settle(() => downloadButton()?.disabled === false);
});

test("the zero-row result stays inside the scrollable body, not the download footer", async () => {
  const initial = reportRequestSchema.parse({ schema_version: 2, filters: { record_families: ["sale"], q: "synthetic-no-match", currencies: ["DOP"] } });
  const page = await mount({ initial });
  const held = holdPreview();
  await page.click(exportButton());
  const slot = noticeSlot();
  assert.ok(slot !== null);
  const reserved = slot?.className;
  held.release();
  await page.settle(() => dialogText().includes("No hay registros para exportar"));
  assert.equal(noticeSlot()?.className, reserved, "the space does not collapse when zero notices arrive");
  assert.equal(noticeSlot()?.querySelectorAll("li").length, 0);
  assert.ok(panel()?.textContent?.includes("No hay registros para exportar"), "the explanation stays in the body");
  assert.ok(panel()?.contains(downloadButton()) === false, "the disabled action stays pinned outside the scrolling body");
});

test("one notice replaces the reserved bar and zero or extra notices use that same spot", async () => {
  const page = await mount({ edit: fiscalBooks });
  page.fixture.controls.bandejaCount = 1;
  const held = holdPreview();
  await page.click(exportButton());
  assert.ok(noticeSlot() !== null && barSlots().includes("notice"));
  held.release();
  await page.settle(() => downloadButton()?.disabled === false);
  assert.equal(noticeSlot()?.querySelectorAll("li").length, 1);
  await page.click(exportMode("dgii"));
  assert.equal(noticeSlot()?.querySelectorAll("li").length, 3);
});


test("DGII notice ignores table filters and Revisar clears them for the form currency", async () => {
  const initial = reportRequestSchema.parse({ schema_version: 2, filters: { record_families: ["purchase"], currencies: ["DOP"], q: "Proveedor 9", has_document: false, ready: false } });
  const page = await mount({ edit: fiscalBooks, initial });
  page.fixture.controls.dgiiCurrency = "EUR";
  await open(page);
  await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
  await page.settle(() => page.button("Revisar") !== undefined);
  assert.match(dialogText(), /1 compra tiene datos fiscales pendientes y no se incluye\./, "the notice uses DGII pending_fiscal_count, independent of table filters and the fiscal-plus-rate summary");
  assert.match(summary()!, /9 pendientes$/);
  const queries = page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).length;
  await page.click(page.button("Revisar"));
  await page.settle(() => panel() === null && page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).length > queries);
  const last = page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).at(-1)!.body as ReportRequest;
  assert.deepEqual(last.filters, reportFiltersSchema.parse({ period: initial.filters.period, record_families: initial.filters.record_families, currencies: ["EUR"], fiscal_data: "missing" }));
  assert.ok(document.querySelector('button[aria-label="Moneda: EUR"]'), "the screen uses the form currency");
});

for (const clearWith of ["chip", "clear"]) test(`Revisar exposes its fiscal scope, keeps it through filter changes, and clears it with ${clearWith}`, async () => {
  const page = await mount({ edit: fiscalBooks });
  await open(page);
  await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
  await page.settle(() => page.button("Revisar") !== undefined);
  await page.click(page.button("Revisar"));
  const queries = () => page.fixture.calls.filter((call) => call.path.endsWith("/reports/query"));
  await page.settle(() => panel() === null && (queries().at(-1)!.body as ReportRequest).filters.fiscal_data === "missing");
  const chips = () => document.querySelector('[data-testid="records-preview-filter-chips"]')!;
  assert.equal(chips().querySelector('button[aria-label="Quitar filtro Datos fiscales"]')?.textContent, "Datos fiscales: Faltan");
  assert.equal(document.querySelectorAll("tbody tr").length, 3, "the three visible fiscal-pending records match the notice");
  assert.match(document.querySelector('[data-testid="records-count"]')!.textContent!, /3/);
  await page.click(page.button("Filtros"));
  assert.ok(document.querySelector('[data-group="fiscal_data"]') === null, "the DGII-only scope is not offered in the picker");
  await page.click(document.querySelector('[data-group="expense_type"]'));
  const missingType = [...document.querySelectorAll("label")].find((label) => label.textContent?.trim() === "Falta");
  await page.click(missingType);
  await page.click(page.button("Aplicar"));
  await page.settle(() => (queries().at(-1)!.body as ReportRequest).filters.expense_types.includes("missing"));
  assert.equal((queries().at(-1)!.body as ReportRequest).filters.fiscal_data, "missing");
  assert.ok(chips().querySelector('button[aria-label="Quitar filtro Datos fiscales"]'));
  await page.click(document.querySelector('[data-overview-card="fiscal"] button') ?? document.querySelector('[data-overview-card="fiscal"]'));
  await page.settle(() => (queries().at(-1)!.body as ReportRequest).filters.ready === false);
  assert.equal((queries().at(-1)!.body as ReportRequest).filters.fiscal_data, "missing", "the readiness card also keeps the explicit fiscal scope");
  await page.click(clearWith === "chip" ? chips().querySelector('button[aria-label="Quitar filtro Datos fiscales"]') : page.button("Limpiar filtros"));
  await page.settle(() => (queries().at(-1)!.body as ReportRequest).filters.fiscal_data === null);
  assert.ok(chips().querySelector('button[aria-label="Quitar filtro Datos fiscales"]') === null);
  assert.deepEqual((queries().at(-1)!.body as ReportRequest).filters.expense_types, clearWith === "chip" ? ["missing"] : []);
  assert.equal((queries().at(-1)!.body as ReportRequest).filters.ready, clearWith === "chip" ? false : null);
  if (clearWith === "chip") {
    await page.click(chips().querySelector('button[aria-label="Quitar filtro Estado"]'));
    await page.settle(() => (queries().at(-1)!.body as ReportRequest).filters.ready === null);
  }
  assert.ok(queries().every((call) => [false, null].includes((call.body as ReportRequest).filters.ready)));
});

test("a restored DGII fiscal scope survives sorting", async () => {
  const initial = reportRequestSchema.parse({ schema_version: 2, filters: { period: { kind: "this_month" }, record_families: ["purchase"], currencies: ["DOP"], fiscal_data: "missing" } });
  const page = await mount({ edit: fiscalBooks, initial });
  const queries = () => page.fixture.calls.filter((call) => call.path.endsWith("/reports/query"));
  assert.equal((queries().at(-1)!.body as ReportRequest).filters.fiscal_data, "missing");
  const before = queries().length;
  await page.click(document.querySelector('th[data-col="date"] button'));
  await page.settle(() => queries().length > before);
  const sorted = queries().at(-1)!.body as ReportRequest;
  assert.equal(sorted.sort, "date_asc");
  assert.deepEqual(sorted.filters, initial.filters);
});

test("no records disables the export and sends no request", async () => {
  const page = await mount({ edit: (rows) => rows.forEach((row) => { row.family = "sale"; }) });
  await open(page);
  assert.match(dialogText(), /No hay registros para exportar en esta selección\./);
  assert.equal(downloadButton()!.disabled, true);
  await page.click(downloadButton());
  assert.equal(exports(page).length, 0);
});

test("Descargar de nuevo saves the same file without another request", async () => {
  const page = await mount();
  const { createRoot } = await import("react-dom/client");
  const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
  const host = document.body.appendChild(document.createElement("div"));
  const toasts = createRoot(host);
  const i18n = await translate("es-419");
  await act(async () => toasts.render(<I18nextProvider i18n={i18n}><ToastViewport /></I18nextProvider>));
  await open(page);
  await page.click(downloadButton());
  await page.settle(() => page.downloads.length === 1);
  assert.match(document.body.textContent!, /Listo\. Revisa tus descargas\./);
  await page.click(page.button("Descargar de nuevo"));
  assert.equal(page.downloads.length, 2);
  assert.equal(page.downloads[1], page.downloads[0]);
  assert.equal(exports(page).length, 1);
  await act(async () => toasts.unmount());
});

test("a failed file keeps the choices and offers Reintentar with the server's reference", async () => {
  const page = await mount();
  page.fixture.controls.exportFails = true;
  await open(page);
  await page.click(page.button("CSV"));
  await page.click(downloadButton());
  await page.settle(() => page.exportJob.snapshot().state.kind === "failed");
  assert.ok(panel() === null, "the island carries the failure once the panel has closed");
  await open(page);
  assert.equal(page.button("CSV")!.getAttribute("aria-checked"), "true", "the reopened panel keeps the failed file's choices");
  assert.match(document.querySelector('[role="dialog"] [role="alert"]')!.textContent!, /No pudimos preparar el archivo\. Inténtalo de nuevo\./);
  page.fixture.controls.exportFails = false;
  await page.click(page.button("Reintentar"));
  await page.settle(() => page.downloads.length === 1);
  assert.deepEqual(exports(page).map((body) => body.format), ["csv", "csv"]);
});


for (const language of ["es-419", "en"] as const) {
  test(`606 keeps server RNC warnings inside the option with a bounded supplier toggle in ${language}`, async () => {
    const page = await mount({ edit: fiscalBooks, language, width: language === "en" ? 390 : 1440 });
    page.fixture.controls.rncSuppliers = [
      { name: "Suplidor registrado", rnc: "101001577", estado: "SUSPENDIDO", status: "rnc_inactive", record_count: 2 },
      { name: "Proveedor sin registro", rnc: "101010632", estado: "SUSPENDIDO", status: "rnc_unverified", record_count: 1 },
      { name: "Proveedor cancelado", rnc: "101010633", estado: "DADO DE BAJA", status: "rnc_inactive", record_count: 1 },
      ...Array.from({ length: 24 }, (_, index) => ({ name: `Proveedor ${index}`, rnc: `1310000${String(index).padStart(2, "0")}`, estado: "ANULADO", status: "rnc_inactive" as const, record_count: 1 })),
    ];
    await page.click(document.querySelector('[data-testid="records-export"]'));
    await page.settle(() => downloadButton() !== null && !downloadButton()!.disabled);
    assert.ok(document.querySelector('[data-testid="records-export-notices"]') === null);
    await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
    const option = document.querySelector('[data-testid="records-export-mode-dgii"]')!;
    const notice = option.querySelector('[data-testid="records-export-rnc-notice"]')!;
    assert.ok(notice, "the RNC notice is inside the 606 option");
    const notices = option.querySelector('[data-testid="records-export-notices"]')!;
    const toggle = notice.querySelector<HTMLButtonElement>("button")!;
    assert.equal(notices.children.length, 3, "RNC, pending fiscal data, and pending rates share one list");
    assert.equal(notices.querySelectorAll("h3").length, 0);
    assert.ok(notice.querySelector(".lucide-triangle-alert"));
    assert.ok(toggle.closest("label") === null);
    assert.ok(toggle.closest("p") === null, "the action has its own column beside the sentence");
    for (const link of [toggle, page.button(language === "es-419" ? "Revisar" : "Review")!]) {
      assert.ok(link.classList.contains("inline"));
      assert.ok(link.classList.contains("text-[14px]"));
      assert.equal(link.classList.contains("min-h-11"), false);
    }
    assert.equal(notice.querySelector(".lucide-triangle-alert")?.classList.contains("mt-3.5"), false);
    assert.equal(toggle.textContent, language === "es-419" ? "Ver proveedores" : "View suppliers");
    assert.equal(toggle.getAttribute("aria-expanded"), "false");
    const list = document.getElementById(toggle.getAttribute("aria-controls")!)!;
    assert.ok(list, "the toggle points to its supplier list");
    assert.equal(list.tabIndex, 0);
    assert.equal(list.getAttribute("aria-label"), language === "es-419" ? "Ver proveedores" : "View suppliers");
    assert.equal(list.hidden, true);
    assert.equal(noticeSentence(notice), language === "es-419"
      ? "27 proveedores con RNC no activo o sin verificar"
      : "27 suppliers with an inactive or unverified RNC");
    assert.ok(notice.textContent?.includes(language === "es-419" ? "La DGII puede rechazar sus líneas." : "The DGII may reject their lines."));
    await page.click(toggle);
    assert.equal(toggle.getAttribute("aria-expanded"), "true");
    assert.equal(toggle.textContent, language === "es-419" ? "Ocultar" : "Hide");
    assert.equal(list.hidden, false);
    assert.ok(list.classList.contains("max-h-[132px]"));
    assert.ok(list.classList.contains("overflow-y-auto"));
    assert.ok(list.classList.contains("border"));
    assert.equal(list.children.length, 27);
    assert.deepEqual([...list.children].slice(0, 3).map((item) => ({
      name: item.firstElementChild?.firstElementChild?.textContent,
      status: item.firstElementChild?.lastElementChild?.textContent,
      rnc: item.lastElementChild?.textContent,
    })), [
      { name: "Suplidor registrado", status: language === "es-419" ? "No activo" : "Not active", rnc: "101001577" },
      { name: "Proveedor sin registro", status: language === "es-419" ? "Sin verificar" : "Not verified", rnc: "101010632" },
      { name: "Proveedor cancelado", status: language === "es-419" ? "No activo" : "Not active", rnc: "101010633" },
    ]);
    for (const item of list.children) {
      assert.ok(item.firstElementChild?.classList.contains("justify-between"));
      assert.ok(item.firstElementChild?.lastElementChild?.firstElementChild?.classList.contains("rounded-full"));
      assert.ok(item.firstElementChild?.lastElementChild?.firstElementChild?.classList.contains("text-[12px]"));
      assert.ok(item.lastElementChild?.classList.contains("font-mono"));
    }
    assert.doesNotMatch(list.textContent!, /SUSPENDIDO|DADO DE BAJA|ANULADO/);
    const i18n = await translate(language);
    for (const [index, status] of (["inactive", "unverified", "inactive"] as const).entries()) {
      const tag = renderToStaticMarkup(<I18nextProvider i18n={i18n}><DgiiRegistryTag status={status} /></I18nextProvider>);
      assert.equal(list.children[index].firstElementChild?.lastElementChild?.innerHTML, tag);
    }
    assert.ok(list.children[0].firstElementChild?.lastElementChild?.firstElementChild?.classList.contains("bg-[#F6EBD4]"));
    assert.ok(list.children[1].firstElementChild?.lastElementChild?.firstElementChild?.classList.contains("bg-[#EDECE6]"));
    assert.equal(downloadButton()!.disabled, false);
    await page.click(toggle);
    assert.equal(list.hidden, true);
    await page.click(downloadButton());
    await page.settle(() => page.downloads.length === 1);
  });

  test(`one RNC supplier uses the singular notice in ${language}`, async () => {
    const page = await mount({ language, edit: (rows) => rows.filter((row) => row.family === "purchase").forEach((row) => { row.stage = "ready_for_export"; row.fiscal_data = "complete"; row.ready = true; row.missing = []; row.currency = "DOP"; }) });
    page.fixture.controls.rncSuppliers = [
      { name: "Suplidor registrado", rnc: "101001577", estado: "SUSPENDIDO", status: "rnc_inactive", record_count: 2 },
    ];
    await page.click(document.querySelector('[data-testid="records-export"]'));
    await page.settle(() => downloadButton() !== null && !downloadButton()!.disabled);
    await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
    const notice = document.querySelector('[data-testid="records-export-rnc-notice"]');
    assert.equal(document.querySelector('[data-testid="records-export-notices"]')?.children.length, 1);
    assert.equal(noticeSentence(notice), language === "es-419"
      ? "1 proveedor con RNC no activo o sin verificar"
      : "1 supplier with an inactive or unverified RNC");
    assert.equal(downloadButton()!.disabled, false);
  });
}

test("zero RNC warnings hide the notice in DGII mode", async () => {
  const page = await mount({ edit: fiscalBooks });
  await open(page);
  await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
  assert.ok(document.querySelector('[data-testid="records-export-rnc-notice"]') === null);
});

test("sales offer Formato DGII 607 and Lo que ves and keep the table selected", async () => {
  const initial = reportRequestSchema.parse({ schema_version: 2, filters: { record_families: ["sale"], currencies: ["DOP"] } });
  const page = await mount({ initial });
  await open(page);
  assert.match(dialogText(), /Exportar ventas/);
  assert.match(dialogText(), /Lo que ves/);
  assert.match(dialogText(), /Formato DGII 607/);
  assert.ok(document.querySelector('[data-testid="records-export-dgii"]') === null);
  assert.equal(document.querySelector<HTMLInputElement>('[data-testid="records-export-mode-table"] input')!.checked, true);
  await page.click(downloadButton());
  await page.settle(() => page.downloads.length === 1);
  assert.equal(exports(page)[0].mode, "table");
});

test("Registros renders distinct server net, ITBIS and Total columns and its card uses only the net total", async () => {
  const page = await mount({ queryAnswer: (_, answer) => ({
    ...answer,
    items: answer.items.map((row) => ({ ...row, net_amount: "80.00", net_amount_source: "read", itbis_amount: "18.00", gross_amount: "100.00" })),
    totals: [
      { currency: "DOP", kind: "expense", basis: "document_family_amount", matching_count: 1, known_amount_minor: 10000, unknown_count: 0, unsupported_count: 0, complete: true, amount_minor: 10000, known_amount: "100.00", amount: "100.00" },
      { currency: "DOP", kind: "expense", basis: "document_net_family_amount", matching_count: 1, known_amount_minor: 8000, unknown_count: 0, unsupported_count: 0, complete: true, amount_minor: 8000, known_amount: "80.00", amount: "80.00" },
    ],
  }) });
  const headings = [...document.querySelectorAll('thead th[data-col]')].map((cell) => cell.getAttribute("data-col"));
  const index = headings.indexOf("net_amount");
  assert.deepEqual(headings.slice(index, index + 3), ["net_amount", "itbis_amount", "gross_amount"]);
  assert.equal(document.querySelector('th[data-col="net_amount"]')?.textContent, "Monto sin ITBIS");
  assert.equal(document.querySelector('th[data-col="gross_amount"]')?.textContent, "Total");
  const row = document.querySelector("tbody tr")!;
  for (const [key, value] of [["net_amount", "80.00"], ["itbis_amount", "18.00"], ["gross_amount", "100.00"]]) {
    const cell = row.querySelector(`[data-col="${key}"]`)!;
    assert.equal(cell.textContent, value);
    assert.ok(cell.classList.contains("text-right"));
    assert.ok(cell.classList.contains("tabular-nums"));
    assert.ok(cell.querySelector(".cuadrao-amount"));
  }
  const card = document.querySelector('[data-overview-card="total"]')!;
  assert.match(card.textContent!, /Compras sin ITBIS/);
  assert.equal(card.querySelector(".cuadrao-amount")?.getAttribute("aria-label"), "DOP 80.00");
  assert.ok(card.querySelector("button") === null);
  await open(page);
  assert.match(dialogText(), /Columnas de tu tabla \(9\)/);
});
