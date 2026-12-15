import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { reportRequestSchema } from "@/lib/business-reports-api";
import { restoreReportLocation } from "@/lib/business-reporting-wire";
import { recordedReportAnswer } from "./fixtures/recorded-report-answer";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { mountConnectedReport as mount, unmountConnectedReport as cleanup } from "./support/business-reports-connected";

await keepOwnListSearch();

const originalMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
beforeAll(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await cleanup(); (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; (window as unknown as { happyDOM: { setURL: (url: string) => void } }).happyDOM.setURL("http://localhost/biz"); });
afterAll(async () => { await GlobalRegistrator.unregister(); if (originalMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMock; });

const renderedColumnKeys = () => [...document.querySelectorAll("thead th")].map((node) => node.getAttribute("data-col"));
test("an old saved URL loses retired columns, gains the net amount, and keeps later edits", async () => {
  // A link from before RNC o Cédula, NCF, the net amount and ITBIS were columns.
  const presentation = { order: ["counterparty", "funding", "payment_form", "expense_type", "attachment", "note", "stage", "missing", "gross_amount", "date"], hidden: ["date", "funding"], density: 40 as const };
  const request = reportRequestSchema.parse({ schema_version: 2, presentation });
  window.history.replaceState(null, "", `/biz?report=${encodeURIComponent(JSON.stringify(request))}`);
  const page = await mount();
  const expectedColumns = ["counterparty", "payment_form", "expense_type", "attachment", "note", "stage", "net_amount", "gross_amount"];
  assert.deepEqual(renderedColumnKeys(), expectedColumns);
  assert.equal(document.querySelector("table")?.getAttribute("data-density"), "compacto");
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  for (const key of ["counterparty_id", "fiscal_number", "itbis_amount"]) {
    const checkbox = document.querySelector<HTMLInputElement>(`[data-column-setting="${key}"] input[type="checkbox"]`);
    assert.equal(checkbox?.checked, false, `${key} must be available and hidden`);
  }
  await page.click(document.querySelector('[data-column-setting="fiscal_number"] input'));
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  assert.deepEqual(renderedColumnKeys(), [...expectedColumns, "fiscal_number"]);
  await page.reloaded();
  await page.settle(() => document.querySelector('[data-testid="records-count"]') !== null);
  assert.deepEqual(renderedColumnKeys(), [...expectedColumns, "fiscal_number"]);
  const restored = restoreReportLocation(new URLSearchParams(window.location.search)).request;
  assert.deepEqual(restored.schema_version === 2 && restored.presentation, { ...presentation, order: [...expectedColumns, "date", "counterparty_id", "itbis_amount", "fiscal_number"], hidden: ["date", "counterparty_id", "itbis_amount"] });
});

for (const language of ["es-419", "en"] as const) test(`server defaults start with RNC o Cédula and every other column stays in the menu in ${language}`, async () => {
  const page = await mount({ language });
  assert.deepEqual(renderedColumnKeys(), ["counterparty_id", "date", "expense_type", "net_amount", "itbis_amount", "gross_amount", "stage"]);
  assert.equal(document.querySelector("thead th")?.textContent, language === "en" ? "RNC or ID" : "RNC o Cédula");
  assert.ok(page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).every((call) => !Object.hasOwn(call.body as object, "presentation")), "fresh V1 and V2 requests leave defaults to the server");
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  assert.ok(document.querySelector('[data-column-setting="missing"], [data-column-setting="funding"]') === null);
  const shown = ["counterparty_id", "expense_type", "stage"];
  for (const [key, label] of language === "en" ? [["stage", "Status"], ["counterparty_id", "RNC or ID"], ["expense_type", "Expense type"], ["counterparty", "Supplier"], ["fiscal_number", "NCF"], ["note", "Notes"], ["attachment", "Attachment"], ["payment_form", "Payment method"]] : [["stage", "Estado"], ["counterparty_id", "RNC o Cédula"], ["expense_type", "Tipo de gasto"], ["counterparty", "Emisor"], ["fiscal_number", "NCF"], ["note", "Notas"], ["attachment", "Adjunto"], ["payment_form", "Forma de pago"]]) {
    const row = document.querySelector(`[data-column-setting="${key}"]`);
    assert.ok(row?.textContent?.includes(label));
    const checkbox = row?.querySelector<HTMLInputElement>('input[type="checkbox"]');
    assert.equal(checkbox?.checked, shown.includes(key));
    assert.equal(checkbox?.disabled, false, "no column is locked by name");
  }
});

for (const [language, family, name] of [["es-419", "purchase", "Emisor"], ["es-419", "sale", "Cliente"], ["en", "purchase", "Supplier"], ["en", "sale", "Customer"]] as const) test(`the name column reads ${name} on the ${family} tab in ${language}: header, column menu, filter and export columns`, async () => {
  const presentation = { ...recordedReportAnswer.presentation, hidden: recordedReportAnswer.presentation.hidden.filter((key) => key !== "counterparty") };
  const page = await mount({ language, presentation, initial: reportRequestSchema.parse({ schema_version: 2, filters: { record_families: [family] } }) });
  assert.equal(document.querySelector('thead th[data-col="counterparty"]')?.textContent, name);
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  assert.equal(document.querySelector('[data-column-setting="counterparty"]')?.textContent?.trim(), name);
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  const filters = [...document.querySelectorAll('button[aria-haspopup="dialog"]')].find((button) => button.textContent?.startsWith(language === "en" ? "Filters" : "Filtros"));
  await page.click(filters);
  assert.equal(document.querySelector('[data-group="counterparty"]')?.textContent?.trim(), name);
  await page.click(document.querySelector('[data-group="counterparty"]'));
  assert.equal(document.querySelector('[role="dialog"] h3')?.textContent, name);
  await page.click(filters);
  await page.click(document.querySelector('[data-testid="records-export"]'));
  await page.settle(() => document.querySelector('[data-testid="records-export-edit-columns"]') !== null);
  await page.click(document.querySelector('[data-testid="records-export-edit-columns"]'));
  await page.settle(() => document.querySelector('[data-testid="records-export-columns"]') !== null);
  assert.ok([...document.querySelectorAll('[data-testid="records-export-columns"] label')].some((label) => label.textContent === name));
});

test("server layout changes render, saved views retain the effective layout, and Restore asks for fresh defaults", async () => {
  const chosen: typeof recordedReportAnswer.presentation = { ...recordedReportAnswer.presentation, order: [...recordedReportAnswer.presentation.order].reverse(), hidden: [], density: 40 as const };
  const page = await mount({ presentation: chosen });
  assert.deepEqual(renderedColumnKeys(), ["payment_form", "attachment", "note", "fiscal_number", "stage", "gross_amount", "itbis_amount", "net_amount", "expense_type", "date", "counterparty", "counterparty_id"]);
  assert.equal(document.querySelector("table")?.getAttribute("data-density"), "compacto");
  assert.ok(page.button("Guardar vista actual") === undefined);
  await page.click(page.button("Vistas"));
  assert.ok(page.button("Guardar vista actual") === undefined, "the default table, in the server's layout, is never a view");
  await page.click(page.button("Vistas"));
  await page.click(document.querySelector('th[data-col="gross_amount"] button'));
  await page.settle(() => (page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).at(-1)!.body as { sort: string }).sort === "amount_desc");
  await page.click(page.button("Vistas")); await page.click(page.button("Guardar vista actual"));
  await page.type(document.querySelector('input[maxlength="120"]')!, "Mi diseño"); await page.click(page.button("Guardar"));
  await page.settle(() => page.fixture.views.length === 1 && !document.querySelector('input[maxlength="120"]'));
  assert.deepEqual((page.fixture.views[0].recipe as { presentation: unknown }).presentation, chosen);
  const fresh = { ...recordedReportAnswer.presentation, hidden: ["attachment", "note"], density: 56 as const };
  page.fixture.controls.presentation = fresh;
  await page.reloaded();
  await page.settle(() => !renderedColumnKeys().includes("attachment"));
  assert.ok(page.button("Vistas: Mi diseño") === undefined, "a table with the new default layout no longer equals the view");
  await page.click(page.button("Vistas")); await page.click([...document.querySelectorAll('[role="dialog"] button')].find((node) => node.textContent === "Mi diseño"));
  await page.settle(() => renderedColumnKeys()[0] === "payment_form");
  assert.deepEqual((page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).at(-1)!.body as { presentation: unknown }).presentation, chosen);
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  await page.click(page.button("Restaurar valores iniciales"));
  await page.settle(() => !renderedColumnKeys().includes("attachment") && document.querySelector("table")?.getAttribute("data-density") === "amplio");
  const restored = page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).at(-1)!.body as object;
  assert.equal(Object.hasOwn(restored, "presentation"), false);
  assert.ok(renderedColumnKeys().includes("expense_type") && renderedColumnKeys().includes("payment_form"), "Restore uses the new server layout, not the preview fixture");
});

for (const outcome of ["ready", "failed"] as const) test(`Restore cannot save a stale custom layout while pending or ${outcome}`, async () => {
  const page = await mount({ initial: reportRequestSchema.parse({ schema_version: 2, presentation: { ...recordedReportAnswer.presentation, hidden: [], density: 40 } }) });
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  globalThis.fetch = (async (input, init) => {
    if (String(input).endsWith("/reports/query")) {
      await gate;
      if (outcome === "failed") return new Response("{}", { status: 503 });
    }
    return page.fixture.request(input, init);
  }) as typeof fetch;
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  await page.click(page.button("Restaurar valores iniciales"));
  await page.click(page.button("Vistas"));
  try {
    assert.equal(page.button("Guardar vista actual")?.disabled ?? true, true, "saving must await the server's restored layout");
  } finally { await act(async () => release()); }
  if (outcome === "failed") {
    await page.settle(() => document.querySelector('[role="alert"]') !== null);
    assert.equal(page.button("Guardar vista actual")?.disabled ?? true, true, "failed Restore has no new layout to save");
  } else {
    await page.settle(() => page.fixture.calls.length > 0 && document.querySelector("table")?.getAttribute("data-density") !== "compacto");
    assert.ok(page.button("Guardar vista actual") === undefined, "the restored table is the default one, which is never a view");
  }
  assert.equal(page.fixture.views.length, 0);
});


const skeletonHeaders = () => [...document.querySelectorAll('[data-testid="transacciones-loading"] thead th')];

test("a fresh connected table names no column and offers no layout controls before the server answer", async () => {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  const page = await mount({ queryGate: gate, waitForAnswer: false });
  try {
    await page.settle(() => skeletonHeaders().length > 0);
    assert.ok(skeletonHeaders().every((header) => header.textContent === "" && header.querySelector(".shimmer")), "each pending header is a placeholder bar");
    assert.ok(document.querySelector("thead th[data-col]") === null, "no column is named before the server answers");
    assert.ok(document.querySelector('[data-testid="transacciones-view-options"]') === null);
    assert.ok(document.querySelector("[data-column-setting]") === null);
    assert.ok(document.querySelector('[data-testid="records-count"]') === null);
  } finally { await act(async () => release()); }
  await page.settle(() => document.querySelector('[data-testid="records-count"]') !== null);
  assert.ok(document.querySelector('[data-testid="transacciones-loading"]') === null);
  assert.deepEqual(renderedColumnKeys(), recordedReportAnswer.presentation.order.filter((key) => !recordedReportAnswer.presentation.hidden.includes(key)));
});

test("once the server's columns are known, the pending table heads them in the server's order", async () => {
  let hold: Promise<void> | null = null;
  let release = () => {};
  const page = await mount({ queryAnswer: async (_request, answer) => { await hold; return answer; } });
  const loaded = renderedColumnKeys();
  hold = new Promise<void>((resolve) => { release = resolve; });
  try {
    await page.click(page.button("Ventas"));
    await page.settle(() => skeletonHeaders().length > 0);
    assert.deepEqual(skeletonHeaders().map((header) => header.getAttribute("data-col")), loaded);
    assert.ok(skeletonHeaders().every((header) => header.textContent !== ""));
  } finally { release(); }
  await page.settle(() => document.querySelector('[data-testid="records-count"]') !== null);
});

for (const family of ["purchase", "sale"] as const) {
  for (const currency of ["DOP", "USD", "EUR"] as const) {
    test(`optional fiscal columns show exact row values for ${family} in ${currency}`, async () => {
      const page = await mount({ defaultCurrency: currency, initial: reportRequestSchema.parse({ schema_version: 2, filters: { record_families: [family], currencies: [currency] } }), edit: (rows) => {
        rows.forEach((row, index) => { row.family = family; if (family === "sale") row.dgii_606 = null; row.currency = currency; row.fiscal_number = index < 2 ? "B0100000001" : index === 2 ? "E310000000001" : null; row.itbis_amount = index === 0 ? "18.25" : index === 1 ? "0.00" : index === 3 ? "9007199254740993.01" : null; });
      } });
      assert.ok(document.querySelector('th[data-col="fiscal_number"]') === null);
      assert.ok(document.querySelector('th[data-col="itbis_amount"]'));
      await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
      for (const label of ["NCF"]) await page.click([...document.querySelectorAll('label')].find((item) => item.textContent?.trim() === label)?.querySelector('input'));
      await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
      const rows = [...document.querySelectorAll("tbody tr")];
      assert.equal(rows.length, 25);
      const visibleDuplicate = rows.filter((row) => row.querySelector('[data-col="fiscal_number"]')?.textContent === "B0100000001");
      assert.equal(visibleDuplicate.length, 2);
      assert.equal(new Set(visibleDuplicate.map((row) => row.getAttribute("data-record-key"))).size, 2);
      for (const row of rows) {
        const source = page.fixture.records.find((record) => record.row_id === row.getAttribute("data-record-key"))!;
        assert.ok(source);
        assert.equal(row.querySelector('[data-col="fiscal_number"]')?.textContent, source.fiscal_number ?? "-Sin dato");
        const itbis = row.querySelector('[data-col="itbis_amount"]')!;
        if (source.itbis_amount === null) assert.equal(itbis.textContent, "-Sin dato");
        else {
          const value = source.itbis_amount === "0.00" ? "0.00" : source.itbis_amount === "18.25" ? "18.25" : "9,007,199,254,740,993.01";
          assert.equal(itbis.textContent, value);
        }
        assert.ok(itbis.classList.contains("font-normal"));
        assert.ok(row.querySelector('[data-col="gross_amount"]')?.classList.contains("font-medium"));
      }
    });
  }
}


test("selected ITBIS stays unknown when row currency is missing", async () => {
  await mount({ presentation: { ...recordedReportAnswer.presentation, hidden: recordedReportAnswer.presentation.hidden.filter((key) => key !== "itbis_amount") }, queryAnswer: (_request, answer) => ({ ...answer, items: answer.items.map((row) => ({ ...row, currency: null, itbis_amount: "18.25" })) }) });
  const amounts = [...document.querySelectorAll('tbody [data-col="itbis_amount"]')];
  assert.equal(amounts.length, 25);
  assert.ok(amounts.every((cell) => cell.textContent === "-Sin dato"));
});

test("column up and down buttons move any column to the first place, where it freezes, and the last shown column cannot hide", async () => {
  const page = await mount();
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  assert.equal(document.querySelectorAll("[data-column-setting]").length, document.querySelectorAll('[data-column-setting] [aria-label^="Mover "]').length, "every column moves");
  const row = () => document.querySelector('[data-column-setting="date"]')!;
  await page.click(row().querySelector('[aria-label="Subir Fecha"]'));
  await page.click(row().querySelector('[aria-label="Subir Fecha"]'));
  const restored = restoreReportLocation(new URLSearchParams(window.location.search)).request;
  assert.equal(restored.schema_version === 2 && restored.presentation?.order[0], "date");
  assert.equal(row().querySelector<HTMLButtonElement>('[aria-label="Subir Fecha"]')?.disabled, true);
  assert.deepEqual(renderedColumnKeys().slice(0, 2), ["date", "counterparty_id"]);
  assert.equal(document.querySelector('thead th[data-col="date"]')?.getAttribute("data-pinned"), "top left");
  assert.equal(document.querySelector('tbody td[data-col="counterparty_id"]')?.getAttribute("data-pinned"), null);
  const box = (key: string) => document.querySelector<HTMLInputElement>(`[data-column-setting="${key}"] input[type="checkbox"]`)!;
  for (const key of renderedColumnKeys().slice(1)) await page.click(box(key!));
  assert.deepEqual(renderedColumnKeys(), ["date"]);
  assert.equal(box("date").disabled, true);
  await page.click(box("note"));
  assert.equal(box("date").disabled, false);
});
