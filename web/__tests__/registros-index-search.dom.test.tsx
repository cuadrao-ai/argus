import assert from "node:assert/strict";
import { test } from "bun:test";
import { sampleRecordsPreferences } from "@/components/business-app/transacciones/sample-records-preferences";
import { transaccionesScreenFixture } from "./fixtures/transacciones-screen";

const { mount, chooseRecordKind, profile, recordsOf } = await transaccionesScreenFixture();

test("local preview paginates 65 real supplied rows and resets page without resetting density", async () => {
  const env = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
  try {
    const items = Array.from({ length: 65 }, (_, index) => ({ id: `page-${index}`, merchant: `Sample ${index}`, amount: "24.00", currency: "USD", category_id: null, account_id: null, occurred_on: `2026-10-${String(index % 20 + 1).padStart(2, "0")}`, receipt_id: null }));
    const indexReads: string[] = [];
    const page = await mount({
      enabled: false, recordsDefaultCurrency: "USD", transacciones: await recordsOf(items),
      searchListMatches: async (_list, q) => {
        indexReads.push(q);
        return { expenses: q === "Sample 6" ? ["page-6", "page-60", "page-61", "page-62", "page-63", "page-64"] : [] };
      },
    });
    await page.settle(() => page.records().length === 25, "first local page");
    const footer = () => document.querySelector<HTMLElement>('[data-testid="records-pagination"]')!;
    assert.match(footer().textContent ?? "", /1–25 de 65/);
    const resultSummary = () => document.querySelector('[data-testid="records-results-summary"]')?.textContent ?? null;
    const allResults = resultSummary();
    assert.equal(allResults, null, "Total has no subcard");
    assert.doesNotMatch(allResults ?? "", /0 por revisar/);
    assert.ok(document.querySelector('th[data-col="funding"]') === null);
    assert.ok(document.querySelector('th[data-col="detail"]') === null);
    assert.equal(document.querySelector('th[data-col="gross_amount"]')?.textContent, "Total");
    assert.match(page.records()[0].querySelector('[data-col="stage"]')!.textContent ?? "", /Estado no disponible/);
    await page.click(document.querySelector('button[aria-label="Página siguiente"]'));
    assert.match(footer().textContent ?? "", /26–50 de 65/);
    assert.equal(resultSummary(), allResults, "summary covers all results, not the selected page");
    await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
    await page.click([...document.querySelectorAll('button[role="radio"]')].find((node) => node.textContent === "Altura de filas")!);
    await page.click([...document.querySelectorAll("label")].find((node) => node.textContent === "Compacto")!);
    assert.equal(document.querySelector<HTMLElement>('[data-testid="transacciones-records"]')!.dataset.density, "compacto");
    assert.deepEqual(profile.writes, [], "local preview density never writes the profile");
    await page.click([...document.querySelectorAll('button[role="radio"]')].find((node) => node.textContent === "Columnas")!);
    assert.ok(document.querySelector('[role="dialog"] [role="radiogroup"]'));
    assert.ok(document.querySelector('[role="dialog"] section[aria-label="Columnas"]'));
    assert.ok(document.querySelector('[role="dialog"] [role="tabpanel"]') === null);
    assert.ok(document.querySelector('th[data-col="payment_form"]') === null, "Forma de pago starts hidden");
    await page.click(document.querySelector('[data-column-setting="payment_form"] label'));
    assert.equal(document.querySelector('th[data-col="payment_form"]')?.textContent, "Forma de pago");
    assert.ok(page.records()[0].querySelector('[data-col="payment_form"]'), "every row gets the Forma de pago cell");
    await page.click(document.querySelector('[data-column-setting="payment_form"] label'));
    const category = document.querySelector('[data-column-setting="expense_type"] label')!;
    assert.equal(document.querySelector('th[data-col="expense_type"]')?.textContent, "Tipo de gasto", "Tipo de gasto starts shown");
    assert.ok(page.records()[0].querySelector('[data-col="expense_type"]'));
    await page.click(category);
    assert.ok(document.querySelector('th[data-col="expense_type"]') === null);
    assert.ok(page.records()[0].querySelector('[data-col="expense_type"]') === null);
    assert.equal(document.querySelectorAll('colgroup col').length, 6);
    await page.click(category); assert.equal(document.querySelectorAll('colgroup col').length, 7);
    for (const setting of document.querySelectorAll("[data-column-setting]")) assert.ok(setting.querySelector<HTMLInputElement>('input[type="checkbox"]')?.disabled === false && setting.querySelector("button[draggable]") && !/Siempre visible/.test(setting.textContent ?? ""), "no column is locked by name");
    const categoryGrip = document.querySelector('[data-column-setting="expense_type"] button[draggable]')!;
    assert.ok(categoryGrip.closest("label") === null, "reorder grip is separate from the checkbox label");
    await page.click(categoryGrip);
    assert.equal((category.querySelector("input") as HTMLInputElement).checked, true, "grip click does not toggle visibility");
    const drag = async (target: string, name = "Adjunto") => {
      const handle = document.querySelector(`button[aria-label="Mover ${name}"]`)!;
      const destination = document.querySelector(`[data-column-setting="${target}"]`)!;
      const transfer = { setData: () => {}, effectAllowed: "" };
      await page.act(async () => { const event = new Event("dragstart", { bubbles: true }); Object.defineProperty(event, "dataTransfer", { value: transfer }); handle.dispatchEvent(event); });
      await page.act(async () => destination.dispatchEvent(new Event("dragover", { bubbles: true, cancelable: true })));
      await page.act(async () => destination.dispatchEvent(new Event("drop", { bubbles: true, cancelable: true })));
    };
    const settingOrder = () => [...document.querySelectorAll("[data-column-setting]")].map((node) => node.getAttribute("data-column-setting"));
    const amountIndex = settingOrder().indexOf("gross_amount");
    await drag("payment_form", "Notas");
    assert.equal(settingOrder().indexOf("gross_amount"), amountIndex, "dragging notes leaves amount in place");
    assert.ok(settingOrder().indexOf("note") > settingOrder().indexOf("payment_form"));
    assert.deepEqual([...document.querySelectorAll("thead th")].map((node) => node.getAttribute("data-col")), settingOrder().filter((key) => !sampleRecordsPreferences().hidden.some((hidden) => hidden === key)));
    await drag("attachment", "Notas");
    await page.click(document.querySelector('[data-column-setting="attachment"] label'));
    await drag("date");
    assert.equal(document.querySelectorAll('thead th')[1].getAttribute("data-col"), "attachment");
    assert.equal(document.querySelector('th[data-col="attachment"]')?.getAttribute("data-pinned"), "top");
    assert.equal(page.records()[0].querySelector('[data-col="attachment"]')?.getAttribute("data-pinned"), null);
    await drag("payment_form");
    assert.equal(document.querySelector('th[data-col="attachment"]')?.getAttribute("data-pinned"), "top right");
    const grip = document.querySelector<HTMLButtonElement>('button[aria-label="Mover Total"]')!;
    await page.act(async () => { grip.dispatchEvent(new Event("pointerdown", { bubbles: true })); });
    assert.ok(document.activeElement === grip, "pointer press focuses the handle for keyboard pickup");
    const key = (key: string, repeat = false) => page.act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key, repeat, bubbles: true })); });
    await key(" ");
    assert.equal(grip.getAttribute("aria-pressed"), "true");
    assert.equal(grip.closest("[data-column-setting]")?.getAttribute("data-picked-up"), "true");
    await key(" ", true);
    assert.equal(grip.getAttribute("aria-pressed"), "true", "holding Space must not release the column");
    await key("ArrowUp");
    assert.deepEqual([...document.querySelectorAll('thead th')].map((node) => node.getAttribute("data-col")).slice(0, 5), ["counterparty_id", "date", "expense_type", "net_amount", "gross_amount"]);
    await key("Escape");
    assert.ok(document.querySelector('[role="dialog"]'), "Escape restores grabbed order before dismissing");
    assert.ok(document.querySelector('[data-picked-up="true"]') === null);
    assert.deepEqual([...document.querySelectorAll('thead th')].map((node) => node.getAttribute("data-col")).slice(0, 5), ["counterparty_id", "date", "expense_type", "net_amount", "itbis_amount"]);
    await key(" "); await key("ArrowUp"); await key(" "); await key("Escape");
    assert.ok(document.querySelector('[role="dialog"]') === null);
    assert.deepEqual([...page.records()[0].querySelectorAll('td')].map((node) => node.getAttribute("data-col")).slice(0, 5), ["counterparty_id", "date", "expense_type", "net_amount", "gross_amount"]);
    const clickText = (text: string) => page.click([...document.querySelectorAll("button")].find((node) => node.textContent === text)!);
    assert.ok(document.querySelector('[data-testid="records-results-summary"]') === null);
    await clickText("Vistas"); await clickText("Guardar vista actual");
    const name = document.querySelector<HTMLInputElement>('[role="dialog"] input')!;
    await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(name, "Mi tabla"); name.dispatchEvent(new Event("input", { bubbles: true })); });
    await page.click(document.querySelector('[role="dialog"] button[type="submit"]'));
    await page.click(document.querySelector('[data-testid="transacciones-view-options"]')); await clickText("Restaurar valores iniciales");
    await page.act(async () => document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    assert.ok(document.querySelector('button[aria-label="Vistas: Mi tabla"]') === null, "Restore turns the view off");
    await clickText("Vistas"); await page.click([...document.querySelectorAll('[role="dialog"] button')].find((node) => node.textContent === "Mi tabla")!);
    assert.equal(document.querySelector<HTMLElement>('[data-testid="transacciones-records"]')!.dataset.density, "compacto"); assert.ok(document.querySelector('th[data-col="attachment"]'), "the saved view shows Adjunto again after Restore hid it");
    assert.equal(document.querySelectorAll('thead th')[4].getAttribute("data-col"), "gross_amount");
    assert.ok(document.querySelector('[data-testid="records-results-summary"]') === null);
    await page.click(document.querySelector('button[aria-label="Página siguiente"]'));
    assert.equal(footer().dataset.page, "2");
    await page.click(document.querySelector('th[data-col="date"] button'));
    assert.equal(footer().dataset.page, "1");
    const firstDate = page.records()[0].querySelector('[data-col="date"]')?.textContent;
    await page.click(document.querySelector('button[aria-label="Página siguiente"]'));
    assert.notEqual(page.records()[0].querySelector('[data-col="date"]')?.textContent, firstDate);
    const input = document.querySelector<HTMLInputElement>('[data-testid="records-toolbar"] input')!;
    await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "Sample 6"); input.dispatchEvent(new Event("input", { bubbles: true })); });
    await page.settle(() => page.records().length === 6, "indexed preview rows");
    assert.equal(footer().dataset.page, "1"); assert.equal(page.records().length, 6);
    assert.match(footer().textContent ?? "", /1–6 de 6/);
    assert.deepEqual(indexReads, ["Sample 6"], "a preview render does not repeat the same index read");
    assert.equal(resultSummary(), null);
    await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, ""); input.dispatchEvent(new Event("input", { bubbles: true })); });
    await page.click(document.querySelector('button[aria-label="Última página"]'));
    assert.equal(page.records().length, 15); assert.match(footer().textContent ?? "", /51–65 de 65/);
    await page.click(document.querySelector('button[aria-label^="Registros por página:"]'));
    await page.click([...document.querySelectorAll('[role="dialog"] button')].find((button) => button.textContent === "50 por página")!);
    assert.equal(footer().dataset.page, "1"); assert.equal(page.records().length, 50);
    await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "no-match"); input.dispatchEvent(new Event("input", { bubbles: true })); });
    await page.settle(() => document.querySelector('[data-empty-kind="no_results"]') !== null, "no index matches");
    assert.match(footer().textContent ?? "", /0–0 de 0/);
    await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, ""); input.dispatchEvent(new Event("input", { bubbles: true })); });
    assert.equal(page.records().length, 50, "no-result recovery keeps page size");
    assert.equal(document.querySelector('th[data-col="date"]')?.getAttribute("aria-sort"), "ascending", "no-result recovery keeps sort");
    await page.unmount();
  } finally { for (const [key, value] of Object.entries(env)) { if (value === undefined) delete process.env[key]; else process.env[key] = value; } }
});

test("fixture filters keep Total static and sample purchases exclude personal rows", async () => {
  const env = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
  try {
    const items = [
      { id: "exp-gas", merchant: "Estación Ruta 3", amount: "2100.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-25", receipt_id: null },
      { id: "exp-hosting", merchant: "Nube Hosting", amount: "24.00", currency: "USD", category_id: null, account_id: null, occurred_on: "2026-10-24", receipt_id: null },
      { id: "exp-lunch", merchant: "Comedor Doña Ana", amount: "1250.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-23", receipt_id: null },
    ];
    const page = await mount({
      enabled: false, transacciones: await recordsOf(items, {}, items),
      searchListMatches: async () => ({ expenses: ["exp-gas"], ventas: ["exp-gas"] }),
    });
    const summary = () => document.querySelector('[data-testid="records-results-summary"]');
    await page.settle(() => page.records().length === 2, "purchase scope summary");
    assert.ok(summary() === null, "Total has no subcard");
    assert.deepEqual([...document.querySelectorAll('th')].map((node) => node.getAttribute("data-col")), ["counterparty_id", "date", "expense_type", "net_amount", "itbis_amount", "gross_amount", "stage"]);
    const amount = page.records().find((row) => row.dataset.kind === "gasto")!.querySelector('[data-col="gross_amount"]')!;
    assert.equal(amount.textContent, "2,100.00");
    assert.ok(amount.parentElement!.querySelector('[data-col="moneda"]') === null);
    assert.ok(amount.querySelector(".cuadrao-amount"), "document amount respects privacy masking");
    assert.ok(page.records()[0].querySelector('[data-col="detail"]') === null);
    await chooseRecordKind(page, "gasto");
    assert.equal(page.records().length, 2);
    assert.ok(summary() === null, "family filter reveals no subcards");
    const total = document.querySelector('[data-overview-card="total"]')!;
    assert.equal(total.tagName, "DIV");
    assert.ok(total.querySelector("button, [aria-expanded], [aria-controls]") === null);
    assert.deepEqual([...total.querySelectorAll(".cuadrao-amount")].map((node) => node.getAttribute("aria-label")), ["DOP 1,779.66"]);
    assert.doesNotMatch(total.textContent!, /3,350|1,250|Pagado|Por pagar|Cobrado|Por cobrar/);
    await page.click(total);
    assert.ok(summary() === null);
    const input = document.querySelector<HTMLInputElement>('[data-testid="records-toolbar"] input')!;
    await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "Estación"); input.dispatchEvent(new Event("input", { bubbles: true })); });
    await page.settle(() => page.records().length === 1, "indexed expense");
    assert.equal(page.records().length, 1);
    assert.deepEqual([...total.querySelectorAll(".cuadrao-amount")].map((node) => node.getAttribute("aria-label")), ["DOP 1,779.66"]);
    await chooseRecordKind(page, "venta");
    assert.equal(page.records().length, 1);
    assert.ok(page.records().every((row) => row.dataset.kind === "venta"));
    assert.ok(summary() === null, "changing type keeps Total static");
    assert.ok(total.querySelector("button") === null);
    await page.unmount();
  } finally { for (const [key, value] of Object.entries(env)) { if (value === undefined) delete process.env[key]; else process.env[key] = value; } }
});

test("search keeps same-id purchases and sales distinct on desktop and phone", async () => {
  const item = { id: "shared-id", merchant: "Nube Hosting", amount: "24.00", currency: "USD", category_id: null, account_id: null, occurred_on: "2026-10-04", receipt_id: null };
  for (const width of [1440, 390]) {
    const source = await recordsOf([item, { ...item, id: "other-id", merchant: "Comedor" }], {}, [item]);
    const page = await mount({
      enabled: false, width, transacciones: source,
      searchListMatches: async () => ({ expenses: ["shared-id"], ventas: ["shared-id"] }),
    });
    await page.settle(() => page.records().length === 2, "two saved purchases");
    assert.equal(new Set(page.records().map((row) => row.dataset.recordKey)).size, 2);
    const input = document.querySelector<HTMLInputElement>('[data-testid="records-toolbar"] input')!;
    await page.act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "Nube");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await page.settle(() => page.records().length === 1, "indexed shared ID");
    assert.equal(page.records().length, 1);
    assert.equal(page.records()[0].dataset.kind, "gasto");
    const purchaseKey = page.records()[0].dataset.recordKey;
    await chooseRecordKind(page, "venta");
    assert.equal(page.records().length, 1);
    assert.equal(page.records()[0].dataset.kind, "venta");
    assert.notEqual(page.records()[0].dataset.recordKey, purchaseKey);
    assert.equal(document.querySelector('[data-testid="records-count"]')?.textContent, "1 registro");
    await page.unmount();
  }
});

for (const language of ["es-419", "en"] as const) test(`shared currency filter updates rows, cards, footer and permanent chip in ${language}`, async () => {
  const env = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
  try {
    const items = [
      { id: "exp-gas", merchant: "Estación Ruta 3", amount: "2100.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-25", receipt_id: null },
      { id: "exp-hosting", merchant: "Nube Hosting", amount: "24.00", currency: "USD", category_id: null, account_id: null, occurred_on: "2026-10-24", receipt_id: null },
      { id: "exp-lunch", merchant: "Comedor Doña Ana", amount: "1250.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-23", receipt_id: null },
    ];
    const page = await mount({
      enabled: false, language, transacciones: await recordsOf(items, {}, items),
      searchListMatches: async (_list, q) => {
        const ids = q === "Nube" ? ["exp-hosting"] : [];
        return { expenses: ids, ventas: ids };
      },
    });
    await page.settle(() => page.records().length === 2, "loaded purchase default-currency records");
    const es = language === "es-419";
    const clickText = (text: string) => page.click([...document.querySelectorAll("button")].find((node) => node.textContent === text)!);
    const chooseCurrency = async (currency: string) => {
      await page.click(document.querySelector(`button[aria-label^="${es ? "Moneda" : "Currency"}:"]`));
      await clickText(currency);
    };
    await chooseCurrency("USD");
    assert.equal(page.records().length, 1);
    const footer = () => document.querySelector<HTMLElement>('[data-testid="records-pagination"]')!;
    assert.match(footer().textContent ?? "", es ? /1–1 de 1/ : /1–1 of 1/);
    assert.equal(footer().dataset.page, "1");
    assert.ok(document.querySelector('[data-testid="records-results-summary"]') === null, "currency alone does not create a mixed summary");
    const removeCurrency = es ? "Quitar filtro Moneda" : "Remove filter Currency";
    assert.ok(document.querySelector(`button[aria-label="${removeCurrency}"]`) === null);
    assert.ok(document.querySelector(`button[aria-label="${es ? "Moneda" : "Currency"}: USD"]`));
    const query = document.querySelector<HTMLInputElement>('[data-testid="records-toolbar"] input[type="search"]')!;
    const typeSearch = async (value: string) => {
      await page.act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(query, value);
        query.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await page.settle(
        () => value === "Nube" ? page.records().length === 1 : document.querySelector('[data-empty-kind="no_results"], [data-testid="transacciones-records-empty"]') !== null,
        "indexed currency-filtered results",
      );
    };
    const clearSearch = es ? "Borrar búsqueda" : "Clear search";
    const clearFilters = es ? "Limpiar filtros" : "Clear filters";
    const minimumAmount = async (value: string) => {
      await page.click([...document.querySelectorAll('[data-testid="records-toolbar"] button')].find((node) => node.textContent?.startsWith(es ? "Filtros" : "Filters"))!);
      await page.click(document.querySelector('[data-group="amount"]'));
      const minimum = document.querySelector<HTMLInputElement>('input[inputmode="decimal"]')!;
      await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(minimum, value); minimum.dispatchEvent(new Event("input", { bubbles: true })); });
      await clickText(es ? "Aplicar" : "Apply");
    };
    const periodButton = (label: string) => [...document.querySelectorAll('[data-testid="records-toolbar"] button')].find((button) => button.textContent === label) ?? null;
    const periodLabel = es ? "Todas las fechas" : "All dates";
    await page.click(periodButton(es ? "Este mes" : "This month"));
    await clickText(periodLabel);
    await clickText(es ? "Confirmar período" : "Confirm period");
    assert.ok(periodButton(periodLabel));
    for (const kind of ["gasto", "venta"] as const) {
      await chooseRecordKind(page, kind);
      await typeSearch("comercio inexistente");
      const noResults = document.querySelector('[data-empty-kind="no_results"]');
      assert.equal(noResults?.querySelector("h3")?.textContent, es ? "No hay resultados para esta búsqueda" : "No results for this search");
      assert.deepEqual([...noResults!.querySelectorAll("button")].map((button) => button.textContent), [clearSearch]);
      await page.click(noResults!.querySelector("button"));
      assert.equal(query.value, "");
      assert.equal(page.records().length, 1);

      await typeSearch("Nube");
      await minimumAmount("25");
      assert.equal(page.records().length, 0);
      assert.match(footer().textContent ?? "", es ? /0–0 de 0/ : /0–0 of 0/);
      const empty = document.querySelector('[data-empty-kind="filtered"]')!;
      assert.equal(empty.querySelector("h3")?.textContent, es ? "No hay registros con estos filtros" : "No records match these filters");
      assert.equal(empty.querySelector("img")?.getAttribute("src"), "/brand/records-search.webp");
      assert.deepEqual([...empty.querySelectorAll("button")].map((button) => button.textContent), [clearFilters]);
      await page.click(empty.querySelector("button"));
      assert.equal(query.value, "Nube", "clearing filters keeps search");
      assert.equal(page.records().length, 1, "clearing filters keeps currency and clears amount limits");
      assert.equal(page.records()[0].dataset.kind, kind);
      assert.ok(document.querySelector(`button[aria-label="${es ? "Moneda" : "Currency"}: USD"]`));

      await minimumAmount("20");
      await typeSearch("comercio inexistente");
      const searchEmpty = document.querySelector('[data-empty-kind="no_results"]');
      assert.equal(searchEmpty?.querySelector("button")?.textContent, clearSearch);
      await page.click(searchEmpty!.querySelector("button"));
      assert.equal(query.value, "");
      assert.equal(page.records().length, 1);
      assert.match(document.querySelector('[data-testid="records-preview-filter-chips"]')?.textContent ?? "", /20/);
    }
    assert.ok(periodButton(periodLabel));
    await chooseCurrency("EUR");
    await minimumAmount("25");
    await typeSearch("comercio inexistente");
    for (const [kind, title] of [
      ["gasto", es ? "No hay compras en esta selección" : "No purchases in this selection"],
      ["venta", es ? "No hay ventas en esta selección" : "No sales in this selection"],
    ] as const) {
      await chooseRecordKind(page, kind);
      const empty = document.querySelector('[data-testid="transacciones-records-empty"]');
      assert.equal(empty?.querySelector("h3")?.textContent, title);
      assert.equal(empty?.querySelectorAll("button").length, 0);
    }
    await page.unmount();
  } finally { for (const [key, value] of Object.entries(env)) { if (value === undefined) delete process.env[key]; else process.env[key] = value; } }
});
