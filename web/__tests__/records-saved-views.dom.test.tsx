import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { I18nextProvider } from "react-i18next";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { createBusinessReportHttpFixture, fixtureId } from "./fixtures/business-report-http-fixture";
import { mountConnectedReport as mount, unmountConnectedReport as cleanup } from "./support/business-reports-connected";
import { translate } from "./support/i18n-instance";
import { reportRequestSchema, type ReportRequest } from "@/lib/business-reports-api";

await keepOwnListSearch();

type Page = Awaited<ReturnType<typeof mount>>;
type Recipe = { filters: { q: string } & Record<string, unknown> } & Record<string, unknown>;

const originalMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
let unmountToasts = async () => {};
beforeAll(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await unmountToasts(); (await import("@/components/business-app/foundation/toasts")).clearToasts(); await cleanup(); (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; (window as unknown as { happyDOM: { setURL: (url: string) => void } }).happyDOM.setURL("http://localhost/biz"); });
afterAll(async () => { await GlobalRegistrator.unregister(); if (originalMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMock; });

const menu = () => document.querySelector<HTMLElement>('[role="dialog"][aria-label="Vistas"]');
const trigger = () => [...document.querySelectorAll<HTMLButtonElement>('button[aria-haspopup="dialog"]')].find((button) => button.textContent === "Vistas" || button.getAttribute("aria-label")?.startsWith("Vistas: "));
const inMenu = (label: string) => [...(menu()?.querySelectorAll("button") ?? [])].find((button) => button.textContent?.trim() === label || button.getAttribute("aria-label") === label);
const row = (name: string) => inMenu(name)?.closest("li") ?? null;
const nameField = () => menu()?.querySelector<HTMLInputElement>('input[aria-label="Nombre de la vista"]') ?? null;

async function openMenu(page: Page) {
  if (!menu()) await page.click(trigger());
  assert.ok(menu(), "the views menu is open");
}
async function closeMenu(page: Page) {
  if (menu()) await page.click(trigger());
}
/** Enter in a one-field form submits it; happy-dom has no implicit submission, so the test asks the form directly. */
async function pressEnter(field: HTMLInputElement) {
  await act(async () => field.form!.requestSubmit());
}
async function pressEscape(field: HTMLElement) {
  await act(async () => { field.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
}
async function saveView(page: Page, name: string) {
  await openMenu(page);
  await page.click(inMenu("Guardar vista actual"));
  const field = nameField()!;
  await page.type(field, name);
  await pressEnter(field);
  await page.settle(() => page.fixture.views.some((view) => view.name === name) && !menu());
  return page.fixture.views.find((view) => view.name === name)!;
}
const pause = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 200)); });
async function search(page: Page, query: string) {
  await page.type(document.querySelector<HTMLInputElement>('input[type="search"]')!, query);
  await page.settle(() => page.fixture.calls.some((call) => call.path.endsWith("/reports/query") && (call.body as { filters: { q: string } }).filters.q === query));
}
async function mountToasts() {
  const { createRoot } = await import("react-dom/client");
  const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
  const host = document.createElement("div"); document.body.appendChild(host);
  const root = createRoot(host);
  const i18n = await translate("es-419");
  await act(async () => root.render(<I18nextProvider i18n={i18n}><ToastViewport /></I18nextProvider>));
  unmountToasts = async () => { await act(async () => root.unmount()); unmountToasts = async () => {}; };
}
const viewWrites = (page: Page, method: string) => page.fixture.calls.filter((call) => call.method === method && call.path.includes("/report-views"));
const queries = (page: Page) => page.fixture.calls.filter((call) => call.path.endsWith("/reports/query")).map((call) => call.body as ReportRequest);
const lastQuery = (page: Page) => queries(page).at(-1)!;
const chipsClear = () => [...document.querySelectorAll<HTMLButtonElement>('[data-testid="records-preview-filter-chips"] button')].find((button) => button.textContent === "Limpiar filtros");
const undoButton = () => [...document.querySelectorAll('[data-testid="toast-viewport"] button')].find((button) => button.textContent === "Deshacer");
const retryUndoButton = () => [...document.querySelectorAll('[data-testid="toast-viewport"] [role="alert"] button')].find(button => button.textContent === "Reintentar");

/** The view the menu marks as the table's, or none: then the button is plain Vistas, and Guardar vista actual is offered unless the table is the default one. */
async function activeIs(page: Page, name: string | null, others: string[] = [], onDefault = false) {
  assert.equal(trigger()!.textContent, name ?? "Vistas");
  assert.equal(trigger()!.getAttribute("aria-label"), name ? `Vistas: ${name}` : null);
  await openMenu(page);
  if (name) assert.equal(inMenu(name)!.getAttribute("aria-current"), "true");
  for (const other of others) assert.equal(inMenu(other)!.getAttribute("aria-current"), null, `${other} is not active`);
  assert.equal(inMenu("Guardar vista actual") === undefined, name !== null || onDefault, name ? "a table equal to a view offers no save" : onDefault ? "the default table offers no save" : "a table no view matches offers the save");
  await closeMenu(page);
}
async function withoutDocument(page: Page) {
  await page.click(page.button("Filtros"));
  await page.click(page.button("Adjunto"));
  await page.click([...document.querySelectorAll("label")].find((label) => label.textContent === "Sin documento"));
  await page.click(page.button("Aplicar"));
  await page.settle(() => lastQuery(page).filters.has_document === false && Boolean(chipsClear()));
}
async function chooseMonth(page: Page, preset: string) {
  await page.click([...document.querySelectorAll('[data-testid="records-toolbar"] button[aria-haspopup="dialog"]')].find((button) => button.querySelector(".lucide-calendar-days")));
  await page.click(page.button(preset));
  await page.click(page.button("Confirmar período") ?? page.button("Aplicar"));
}
async function choose(page: Page, name: string) {
  await openMenu(page);
  await page.click(inMenu(name));
}
async function deleteView(page: Page, name: string, left: number) {
  await openMenu(page);
  await page.click(inMenu(`Eliminar ${name}`));
  await page.settle(() => page.fixture.views.length === left);
  await closeMenu(page);
}
async function rename(page: Page, from: string, to: string) {
  await openMenu(page);
  await page.click(inMenu(`Renombrar ${from}`));
  const field = nameField()!;
  await page.type(field, to);
  await pressEnter(field);
}

test("the default table is plain Vistas and offers no save; a changed table no view matches offers it", async () => {
  const page = await mount();
  await activeIs(page, null, [], true);
  await withoutDocument(page);
  await activeIs(page, null);
});

test.each([
  ["current", (presentation: unknown) => ({ schema_version: 2, filters: { currencies: ["DOP"] }, sort: "date_desc", presentation, page_size: 25 })],
  ["first-version", () => ({ schema_version: 1, filters: {}, sort: "date_desc" })],
])("a stored %s view equal to the default table is never the active one", async (_version, recipe) => {
  const fixture = createBusinessReportHttpFixture();
  fixture.views.push({ id: fixtureId(4500), name: "Todo el mes", version: 1, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
    recipe: recipe(fixture.controls.presentation) });
  const page = await mount({ reportFixture: fixture });
  await activeIs(page, null, ["Todo el mes"], true);
  await withoutDocument(page);
  await activeIs(page, null, ["Todo el mes"]);
  await page.click(chipsClear());
  await page.settle(() => lastQuery(page).filters.has_document === null);
  await activeIs(page, null, ["Todo el mes"], true);
});

test("a first-version view is active once applied, a second click turns it off, and its table offers no save", async () => {
  const fixture = createBusinessReportHttpFixture();
  fixture.views.push({ id: fixtureId(4501), name: "Sin documento", version: 1, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
    recipe: { schema_version: 1, filters: { has_document: false }, sort: "date_desc" } as never });
  const page = await mount({ reportFixture: fixture });
  await activeIs(page, null, ["Sin documento"], true);
  const before = queries(page).length;
  await choose(page, "Sin documento");
  await page.settle(() => queries(page).length > before);
  await pause();
  assert.equal(queries(page).length, before + 1, "applying a first-version view is one list read");
  assert.equal(lastQuery(page).schema_version, 2);
  assert.equal(lastQuery(page).filters.has_document, false);
  await activeIs(page, "Sin documento");
  await choose(page, "Sin documento");
  await page.settle(() => lastQuery(page).filters.has_document === null);
  await activeIs(page, null, ["Sin documento"], true);
  await withoutDocument(page);
  await activeIs(page, "Sin documento");
});

test("a saved view holds no period, and the table it was saved from is that view", async () => {
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Sin documento");
  const sent = viewWrites(page, "POST")[0].body as { recipe: { filters: Record<string, unknown> } };
  assert.equal(Object.hasOwn(sent.recipe.filters, "period"), false, "the browser sends no period");
  assert.equal(sent.recipe.filters.has_document, false);
  await activeIs(page, "Sin documento");
});

test("clicking a view applies its filters, columns and order to the month on screen in one read", async () => {
  const page = await mount();
  await withoutDocument(page);
  await page.click(document.querySelector('th[data-col="gross_amount"] button'));
  await page.settle(() => lastQuery(page).sort === "amount_desc");
  await saveView(page, "Grandes sin documento");
  await page.click(chipsClear());
  await page.settle(() => lastQuery(page).filters.has_document === null);
  await chooseMonth(page, "Mes pasado");
  await page.settle(() => lastQuery(page).filters.period.kind === "last_month");
  await activeIs(page, null);
  const before = queries(page).length;
  await choose(page, "Grandes sin documento");
  await page.settle(() => queries(page).length > before);
  await pause();
  assert.equal(queries(page).length, before + 1, "applying a view is one list read");
  const applied = lastQuery(page);
  assert.deepEqual(applied.filters.period, { kind: "last_month" }, "the month on screen stays");
  assert.equal(applied.filters.has_document, false);
  assert.equal(applied.sort, "amount_desc");
  assert.equal(applied.page, 1);
  await activeIs(page, "Grandes sin documento");
});

test("new or changed rows keep the view on", async () => {
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Sin documento");
  const before = queries(page).length;
  const [first] = page.fixture.records;
  page.fixture.records.unshift({ ...first, row_id: `${first.row_id}-nuevo`, has_document: false, attachment_count: 0 });
  page.fixture.records[1].note = "Cambiada";
  await page.listChanged();
  await page.settle(() => queries(page).length > before);
  await activeIs(page, "Sin documento");
});

test("a new month keeps the view on", async () => {
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Sin documento");
  await chooseMonth(page, "Mes pasado");
  await page.settle(() => lastQuery(page).filters.period.kind === "last_month");
  await activeIs(page, "Sin documento");
});

for (const change of ["filter", "search", "column", "order"] as const) test(`a ${change} change turns the view off and offers the save`, async () => {
  const page = await mount();
  await page.click(document.querySelector('th[data-col="gross_amount"] button'));
  await page.settle(() => lastQuery(page).sort === "amount_desc");
  await saveView(page, "Mi vista");
  await activeIs(page, "Mi vista");
  if (change === "filter") await withoutDocument(page);
  if (change === "search") await search(page, "pena");
  if (change === "column") {
    await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
    await page.click(document.querySelector('[data-column-setting="fiscal_number"] input'));
    await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  }
  if (change === "order") {
    await page.click(document.querySelector('th[data-col="gross_amount"] button'));
    await page.settle(() => lastQuery(page).sort !== "amount_desc");
  }
  await activeIs(page, null, ["Mi vista"]);
});

async function showThenHide(page: Page, column: string) {
  const setting = () => document.querySelector<HTMLInputElement>(`[data-column-setting="${column}"] input`)!;
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  const shownBefore = setting().checked;
  await page.click(setting());
  await page.settle(() => setting().checked !== shownBefore);
  await page.click(setting());
  await page.settle(() => setting().checked === shownBefore);
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
}

test("showing a hidden column and hiding it again keeps the default table and the active view", async () => {
  const page = await mount();
  await showThenHide(page, "fiscal_number");
  await activeIs(page, null, [], true);
  await withoutDocument(page);
  await saveView(page, "Sin documento");
  await showThenHide(page, "note");
  await activeIs(page, "Sin documento");
});

const counterpartyKeys = ["101001577", "130000001"], expenseCodes = ["01", "02"];
test.each([
  ["counterparties", { counterparties: counterpartyKeys }, { counterparties: counterpartyKeys.toReversed() }, false],
  ["expense types", { expense_types: expenseCodes }, { expense_types: expenseCodes.toReversed() }, false],
  ["hidden columns", {}, {}, true],
] as const)("a table that holds a view's %s in another order is that view", async (_field, saved, shown, reverseHidden) => {
  const fixture = createBusinessReportHttpFixture();
  const layout = fixture.controls.presentation;
  fixture.views.push({ id: fixtureId(4510), name: "En otro orden", version: 1, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
    recipe: { schema_version: 2, filters: { currencies: ["DOP"], has_document: false, ...saved }, sort: "date_desc", presentation: layout, page_size: 25 } as never });
  const initial = reportRequestSchema.parse({ schema_version: 2, filters: { currencies: ["DOP"], has_document: false, ...shown }, presentation: { ...layout, hidden: reverseHidden ? layout.hidden.toReversed() : layout.hidden } });
  const page = await mount({ reportFixture: fixture, initial });
  await page.settle(() => trigger()!.textContent === "En otro orden");
  await activeIs(page, "En otro orden");
});

const listed = () => [...(menu()?.querySelectorAll("li > button[type=button]") ?? [])].map((button) => button.textContent!.trim()).join(",");
async function onTab(page: Page, tab: "Compras" | "Ventas") {
  await page.click(page.button(tab));
  await page.settle(() => page.button(tab)?.getAttribute("aria-selected") === "true" && lastQuery(page).filters.record_families[0] === (tab === "Ventas" ? "sale" : "purchase"));
}
function tabViews() {
  const fixture = createBusinessReportHttpFixture();
  for (const [index, family, name] of [[4520, "purchase", "Compras sin documento"], [4521, "sale", "Ventas sin documento"]] as const) fixture.views.push({ id: fixtureId(index), name, version: 1, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
    recipe: { schema_version: 2, filters: { currencies: ["DOP"], record_families: [family], has_document: false }, sort: "date_desc", presentation: fixture.controls.presentation, page_size: 25 } as never });
  return fixture;
}

test("Vistas lists only the views of the tab on screen", async () => {
  const page = await mount({ reportFixture: tabViews() });
  await openMenu(page);
  assert.equal(listed(), "Compras sin documento", "Compras lists its own view only");
  await closeMenu(page);
  await onTab(page, "Ventas");
  await openMenu(page);
  assert.equal(listed(), "Ventas sin documento", "Ventas lists its own view only");
  await closeMenu(page);
});

test("a click on the active Ventas view returns the default Ventas table and stays on Ventas", async () => {
  const page = await mount({ reportFixture: tabViews() });
  await onTab(page, "Ventas");
  await choose(page, "Ventas sin documento");
  await page.settle(() => lastQuery(page).filters.has_document === false);
  await activeIs(page, "Ventas sin documento");
  await choose(page, "Ventas sin documento");
  await page.settle(() => lastQuery(page).filters.has_document === null);
  assert.equal(lastQuery(page).filters.record_families.join(","), "sale", "the default table is read on Ventas");
  assert.equal(page.button("Ventas")?.getAttribute("aria-selected"), "true", "the tab stays Ventas");
  await activeIs(page, null, [], true);
});

test("filters set by hand that equal a saved view make it the active one", async () => {
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Sin documento");
  await page.click(chipsClear());
  await page.settle(() => lastQuery(page).filters.has_document === null);
  await activeIs(page, null, ["Sin documento"], true);
  await withoutDocument(page);
  await activeIs(page, "Sin documento");
});

test("Limpiar filtros turns the view off", async () => {
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Sin documento");
  await page.click(chipsClear());
  await page.settle(() => lastQuery(page).filters.has_document === null);
  await activeIs(page, null, ["Sin documento"], true);
});

const headers = () => [...document.querySelectorAll<HTMLElement>("thead th")].map((cell) => cell.dataset.col).join(",");
test("a click on the active view returns the default table: no filters, search, columns or order of the view", async () => {
  const page = await mount();
  const defaultFilters = JSON.stringify(lastQuery(page).filters), defaultColumns = headers();
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  await page.click(document.querySelector('[data-column-setting="fiscal_number"] input'));
  await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
  await page.click(document.querySelector('th[data-col="gross_amount"] button'));
  await page.settle(() => lastQuery(page).sort === "amount_desc");
  assert.ok(headers() !== defaultColumns, "the view shows other columns");
  await withoutDocument(page);
  await search(page, "pena");
  await saveView(page, "Todo cambiado");
  await activeIs(page, "Todo cambiado");
  const before = queries(page).length;
  await choose(page, "Todo cambiado");
  await page.settle(() => queries(page).length > before && lastQuery(page).filters.q === "");
  await pause();
  assert.equal(queries(page).length, before + 1, "turning a view off is one list read");
  assert.equal(JSON.stringify(lastQuery(page).filters), defaultFilters, "the filters, search and currency of the default table, in the month on screen");
  assert.equal(lastQuery(page).sort, "date_desc");
  assert.equal(JSON.stringify(lastQuery(page).presentation), JSON.stringify(page.fixture.controls.presentation), "the server's layout");
  await page.settle(() => headers() === defaultColumns);
  assert.equal(document.querySelector<HTMLInputElement>('input[type="search"]')!.value, "");
  await activeIs(page, null, ["Todo cambiado"], true);
});

test("a reload keeps the view active through the filters in the address alone", async () => {
  const page = await mount();
  await search(page, "pena");
  await saveView(page, "Vista Peña");
  assert.equal(new URL(window.location.href).searchParams.has("report_view"), false, "the address holds no view");
  await cleanup();
  const reloaded = await mount({ reportFixture: page.fixture });
  assert.equal(document.querySelector<HTMLInputElement>('input[type="search"]')!.value, "pena");
  await reloaded.settle(() => trigger()!.textContent === "Vista Peña");
  await activeIs(reloaded, "Vista Peña");
});

test("browser history shows the view that equals that table", async () => {
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Primera");
  const first = window.location.href;
  await search(page, "pena");
  await saveView(page, "Segunda");
  await act(async () => {
    window.history.replaceState(null, "", first);
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  await page.settle(() => lastQuery(page).filters.q === "");
  assert.equal(document.querySelector<HTMLInputElement>('input[type="search"]')!.value, "");
  await activeIs(page, "Primera", ["Segunda"]);
});

test("deleting the active view keeps the filters, and Deshacer makes it active again", async () => {
  await mountToasts();
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Sin documento");
  const before = queries(page).length;
  await deleteView(page, "Sin documento", 0);
  assert.equal(queries(page).length, before, "the table is not read again");
  assert.equal(lastQuery(page).filters.has_document, false);
  assert.ok(chipsClear(), "the filter chips stay");
  await activeIs(page, null);
  await page.click(undoButton());
  await page.settle(() => page.fixture.views.length === 1);
  await activeIs(page, "Sin documento");
});

test("each row keeps rename and delete reachable: shown on hover, keyboard focus, or a device without hover", async () => {
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Mi vista");
  await search(page, "pena");
  await saveView(page, "Otra vista");
  await openMenu(page);
  for (const name of ["Mi vista", "Otra vista"]) {
    const renameButton = inMenu(`Renombrar ${name}`)!, remove = inMenu(`Eliminar ${name}`)!;
    assert.ok(renameButton && remove, `${name} has both actions, named for the view`);
    assert.ok(renameButton.closest("li") === row(name)); assert.ok(remove.closest("li") === row(name));
    assert.ok(renameButton.parentElement!.closest("[inert], [hidden], [aria-hidden='true']") === null, "assistive tech always reaches them");
    assert.ok(renameButton.parentElement!.classList.contains("rowActions"));
    await act(async () => renameButton.focus());
    assert.ok(document.activeElement === renameButton);
  }
  const rules = readFileSync(join(import.meta.dir, "../components/sidebar/pointerAffordances.module.css"), "utf8").replace(/\s+/g, " ");
  const fine = rules.slice(rules.indexOf("(hover: hover) and (pointer: fine)"), rules.indexOf("(any-pointer: coarse)"));
  const coarse = rules.slice(rules.indexOf("(any-pointer: coarse)"));
  assert.match(rules, /^[^@]*\.rowActions \{ opacity: 1; \}/, "shown by default, as on a device without hover");
  assert.match(fine, /\.rowActions \{ opacity: 0; \}/, "a mouse hides them by opacity only, so focus still lands");
  assert.match(fine, /:global\(\.group:hover\) \.rowActions, :global\(\.group:has\(:focus-visible\)\) \.rowActions \{ opacity: 1; \}/, "hover or keyboard focus in the row shows them, never focus a mouse click leaves behind");
  assert.match(coarse, /\.rowActions \{ opacity: 1; \}/, "any touch input keeps them shown");
});

test("rename happens in the row: Enter saves the name only, Escape cancels to the row, a duplicate says so under it", async () => {
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Mi vista");
  const original = (viewWrites(page, "POST")[0].body as { recipe: Recipe }).recipe;
  await search(page, "otra");
  await saveView(page, "Otra vista");
  await search(page, "pena");
  await openMenu(page);
  await page.click(inMenu("Renombrar Mi vista"));
  let field = nameField()!;
  assert.equal(field.value, "Mi vista");
  assert.ok(field.closest("li") === row("Guardar nombre"), "the field replaces the row");
  assert.equal(inMenu("Guardar vista actual")!.disabled, true, "the footer waits while a row is renamed");

  await page.type(field, "otra VISTA");
  const alert = menu()!.querySelector('[role="alert"]');
  assert.equal(alert?.textContent, "Ya tienes una vista con este nombre.");
  assert.ok(alert!.closest("li") === field.closest("li"), "the error sits under the row being renamed");
  assert.equal(inMenu("Guardar nombre")!.disabled, true);
  await pressEnter(field);
  assert.equal(viewWrites(page, "PATCH").length, 0);

  await pressEscape(field);
  assert.ok(menu(), "Escape cancels the rename, not the menu");
  assert.ok(nameField() === null);
  assert.ok(document.activeElement === inMenu("Mi vista"));
  assert.equal(viewWrites(page, "PATCH").length, 0);

  await page.click(inMenu("Renombrar Mi vista"));
  field = nameField()!;
  await page.type(field, "Mi vista nueva");
  await pressEnter(field);
  await page.settle(() => page.fixture.views.some((view) => view.name === "Mi vista nueva"));
  const [write] = viewWrites(page, "PATCH");
  assert.deepEqual(write.body, { name: "Mi vista nueva", recipe: original, expected_version: 1 }, "rename keeps the saved recipe, not the search typed since");
  assert.ok(menu());
  assert.ok(nameField() === null);
  assert.ok(document.activeElement === inMenu("Mi vista nueva"));
});

test("delete asks nothing, and Deshacer recreates the view with its name and recipe", async () => {
  await mountToasts();
  const page = await mount();
  await withoutDocument(page);
  const saved = await saveView(page, "Mi vista");
  await search(page, "pena");
  await openMenu(page);
  await page.click(inMenu("Eliminar Mi vista"));
  await page.settle(() => page.fixture.views.length === 0);
  assert.equal(viewWrites(page, "DELETE").length, 1);
  assert.ok(row("Mi vista") === null);
  const toast = document.querySelector('[data-testid="toast-viewport"] [role="status"]');
  assert.match(toast?.textContent ?? "", /Se eliminó «Mi vista»\./);
  const undo = [...toast!.querySelectorAll("button")].find((button) => button.textContent === "Deshacer");
  await page.click(undo);
  await page.settle(() => page.fixture.views.length === 1);
  const [restored] = page.fixture.views;
  assert.equal(restored.name, "Mi vista");
  assert.deepEqual(restored.recipe, saved.recipe, "the recipe it had, not the search typed since");
  assert.equal((saved.recipe as Recipe).filters.q, "");
  await activeIs(page, null, ["Mi vista"]);
});

test("Deshacer restores a view that is not the table's without making it active", async () => {
  await mountToasts();
  const page = await mount();
  await withoutDocument(page);
  await saveView(page, "Otra vista");
  await search(page, "pena");
  await saveView(page, "Mi vista");
  await deleteView(page, "Mi vista", 1);
  await choose(page, "Otra vista");
  await page.settle(() => lastQuery(page).filters.q === "");
  await page.click(undoButton());
  await page.settle(() => page.fixture.views.length === 2);
  await activeIs(page, "Otra vista", ["Mi vista"]);
});

test("a view chosen while Deshacer or a save is still writing stays active", async () => {
  await mountToasts();
  let release = () => {};
  let held = false;
  const page = await mount({ viewWriteGate: () => held ? new Promise<void>((resolve) => { release = resolve; }) : undefined });
  await withoutDocument(page);
  await saveView(page, "Otra vista");
  await search(page, "pena");
  await saveView(page, "Mi vista");
  await deleteView(page, "Mi vista", 1);

  held = true;
  await page.click(undoButton());
  await choose(page, "Otra vista");
  release();
  await page.settle(() => page.fixture.views.length === 2);
  await activeIs(page, "Otra vista", ["Mi vista"]);

  await search(page, "otra");
  await openMenu(page);
  await page.click(inMenu("Guardar vista actual"));
  const field = nameField()!;
  await page.type(field, "Con otra");
  await pressEnter(field);
  await page.click(inMenu("Mi vista"));
  release();
  await page.settle(() => page.fixture.views.length === 3);
  await activeIs(page, "Mi vista", ["Otra vista", "Con otra"]);
});

test("Deshacer pressed while a rename is still writing waits for it, then restores the view", async () => {
  await mountToasts();
  let release = () => {};
  let held = false;
  const page = await mount({ viewWriteGate: () => held ? new Promise<void>((resolve) => { release = resolve; }) : undefined });
  await withoutDocument(page);
  await saveView(page, "Otra vista");
  await search(page, "pena");
  await saveView(page, "Mi vista");
  await deleteView(page, "Mi vista", 1);

  held = true;
  await rename(page, "Otra vista", "Renombrada");
  await page.click(undoButton());
  held = false;
  release();
  await page.settle(() => page.fixture.views.length === 2 && page.fixture.views.some((view) => view.name === "Renombrada"));
  assert.deepEqual(page.fixture.views.map((view) => view.name).sort(), ["Mi vista", "Renombrada"]);
  await closeMenu(page);
  await activeIs(page, "Mi vista", ["Renombrada"]);
});

test("a restored view that equals the table is the active one, not another view that took its name", async () => {
  await mountToasts();
  const page = await mount();
  await withoutDocument(page);
  const other = await saveView(page, "Otra vista");
  await search(page, "pena");
  await saveView(page, "Mi vista");
  await deleteView(page, "Mi vista", 1);
  await rename(page, "Otra vista", "Mi vista");
  await page.settle(() => page.fixture.views[0].name === "Mi vista");
  await closeMenu(page);
  await page.click(undoButton());
  await page.settle(() => page.fixture.views.length === 2);
  const restored = page.fixture.views.find((view) => view.id !== other.id)!;
  await openMenu(page);
  const named = [...menu()!.querySelectorAll<HTMLButtonElement>("li button")].filter((button) => button.textContent === "Mi vista");
  assert.equal(named.length, 2, "two views share the name");
  assert.deepEqual(named.map((button) => button.getAttribute("aria-current")), [null, "true"], "the restored view, last in the list, is the active one");
  assert.equal(restored.name, "Mi vista");
});

test("a failed Deshacer offers one error with Reintentar, never the success again", async () => {
  await mountToasts();
  let fail = false;
  const page = await mount({ viewWriteGate: () => { if (!fail) return undefined; fail = false; return Promise.reject(new TypeError("connection lost")); } });
  await withoutDocument(page);
  await saveView(page, "Otra vista");
  await search(page, "pena");
  await saveView(page, "Mi vista");
  await deleteView(page, "Mi vista", 1);

  fail = true;
  await page.click(undoButton());
  await page.settle(() => Boolean(retryUndoButton()));
  assert.equal(page.fixture.views.length, 1, "nothing was restored");
  assert.match(document.querySelector('[data-testid="toast-viewport"]')!.textContent!, /No pudimos deshacerlo\./);
  assert.equal(document.querySelectorAll('[data-testid="toast-viewport"] [role="alert"]').length, 1);
  assert.equal(Boolean(undoButton()), false);
  await openMenu(page);
  assert.match(menu()!.textContent!, /No pudimos confirmar si se guardó/, "the menu shows the failed write");
  await closeMenu(page);

  await page.click(retryUndoButton());
  await page.settle(() => page.fixture.views.length === 2);
  assert.equal(viewWrites(page, "POST").filter((call) => (call.body as { name: string }).name === "Mi vista").length, 2, "the save, then one restore");
  await activeIs(page, "Mi vista", ["Otra vista"]);
});

/** The next view write is lost before the server answers, so the menu offers Reintentar. */
async function mountLosingNextWrite() {
  let lose = false;
  const page = await mount({ viewWriteGate: () => { if (!lose) return undefined; lose = false; return Promise.reject(new TypeError("connection lost")); } });
  return { page, loseNextWrite: () => { lose = true; } };
}
async function retryUnconfirmed(page: Page) {
  await openMenu(page);
  await page.settle(() => Boolean(inMenu("Reintentar")));
  await page.click(inMenu("Reintentar"));
}

test("a delete confirmed by Reintentar still offers Deshacer, which restores the view", async () => {
  await mountToasts();
  const { page, loseNextWrite } = await mountLosingNextWrite();
  await withoutDocument(page);
  const saved = await saveView(page, "Mi vista");
  await openMenu(page);
  loseNextWrite();
  await page.click(inMenu("Eliminar Mi vista"));
  await page.settle(() => Boolean(inMenu("Reintentar")));
  assert.equal(page.fixture.views.length, 1, "the unconfirmed delete has not landed");
  await retryUnconfirmed(page);
  await page.settle(() => page.fixture.views.length === 0 && Boolean(undoButton()));
  assert.match(document.querySelector('[data-testid="toast-viewport"]')!.textContent!, /Se eliminó «Mi vista»\./);
  await closeMenu(page);
  await page.click(undoButton());
  await page.settle(() => page.fixture.views.length === 1);
  assert.deepEqual(page.fixture.views[0].recipe, saved.recipe);
  await activeIs(page, "Mi vista");
});

test("a Deshacer confirmed by Reintentar restores the view and withdraws Deshacer", async () => {
  await mountToasts();
  const { page, loseNextWrite } = await mountLosingNextWrite();
  await withoutDocument(page);
  await saveView(page, "Otra vista");
  await search(page, "pena");
  await saveView(page, "Mi vista");
  await deleteView(page, "Mi vista", 1);
  loseNextWrite();
  await page.click(undoButton());
  await page.settle(() => Boolean(retryUndoButton()));
  await retryUnconfirmed(page);
  await page.settle(() => page.fixture.views.length === 2);
  await page.settle(() => !retryUndoButton());
  assert.equal(viewWrites(page, "POST").filter((call) => (call.body as { name: string }).name === "Mi vista").length, 2, "the save, then one restore");
  await activeIs(page, "Mi vista", ["Otra vista"]);
});

test("a save confirmed by Reintentar closes the menu, and the new view is the active one", async () => {
  const { page, loseNextWrite } = await mountLosingNextWrite();
  await withoutDocument(page);
  await openMenu(page);
  await page.click(inMenu("Guardar vista actual"));
  const field = nameField()!;
  await page.type(field, "Mi vista");
  loseNextWrite();
  await pressEnter(field);
  await retryUnconfirmed(page);
  await page.settle(() => page.fixture.views.length === 1 && !menu());
  assert.equal(trigger()!.textContent, "Mi vista");
});

test("a rename confirmed by Reintentar closes the name field and returns focus to the row", async () => {
  const { page, loseNextWrite } = await mountLosingNextWrite();
  await withoutDocument(page);
  await saveView(page, "Mi vista");
  loseNextWrite();
  await rename(page, "Mi vista", "Nuevo nombre");
  await retryUnconfirmed(page);
  await page.settle(() => page.fixture.views[0].name === "Nuevo nombre" && nameField() === null);
  assert.ok(document.activeElement === inMenu("Nuevo nombre"));
});

test("a stored view that still names a period, a retired filter and a retired stage applies what still exists", async () => {
  const fixture = createBusinessReportHttpFixture();
  fixture.views.push({ id: fixtureId(4400), name: "Antigua", version: 1, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
    recipe: { schema_version: 2, filters: { period: { kind: "this_year", from_date: null, to_date: null }, categories: ["office"], review_stages: ["exported"], has_document: false, currencies: ["DOP"] }, sort: "date_desc", presentation: fixture.controls.presentation, page_size: 25 } });
  const page = await mount({ reportFixture: fixture });
  const before = queries(page).length;
  await choose(page, "Antigua");
  await page.settle(() => queries(page).length > before && document.querySelector('[data-testid="records-count"]') !== null);
  const applied = lastQuery(page);
  assert.equal(applied.filters.has_document, false);
  assert.deepEqual(applied.filters.categories, []);
  assert.deepEqual(applied.filters.review_stages, []);
  assert.equal(applied.filters.period.kind, "latest_month", "the month on screen stays");
  assert.ok(document.querySelector('[role="alert"]') === null, "nothing fails");
  await activeIs(page, "Antigua");
});

test("an empty menu says how views work", async () => {
  const page = await mount();
  await openMenu(page);
  assert.match(menu()!.textContent!, /Todavía no tienes vistas guardadas\. Ajusta filtros y columnas, y guárdalos para volver con un clic\./);
});
