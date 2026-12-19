import { assertDialogSheetFit } from "./helpers/assert-dialog-sheet-fit";
import assert from "node:assert/strict";
import { describe, test } from "bun:test";
import type { TransaccionesSource } from "@/components/business-app/transacciones/transacciones-model";

import { transaccionesScreenFixture } from "./fixtures/transacciones-screen";

const { mount, chooseRecordKind, profile, recordsOf } = await transaccionesScreenFixture();

/** The sample bank through the real adapter, with every request it was sent. */
async function bank(options: Parameters<typeof import("@/components/business-app/transacciones/transacciones-sample")["createSampleBankServer"]>[0] = {}, intercept?: (path: string, init?: RequestInit) => unknown) {
  const { createSampleBankServer } = await import("@/components/business-app/transacciones/transacciones-sample");
  const { createBankTransaccionesSource } = await import("@/components/business-app/transacciones/transacciones-adapter");
  const server = createSampleBankServer(options);
  const calls: { path: string; method: string; key: string | null }[] = [];
  const fetchJson = async <T,>(path: string, init?: RequestInit): Promise<T> => {
    calls.push({ path, method: init?.method ?? "GET", key: new Headers(init?.headers).get("Idempotency-Key") });
    const answer = intercept?.(path, init);
    if (answer instanceof Error) throw answer;
    return server<T>(path, init);
  };
  return { source: createBankTransaccionesSource(fetchJson, await recordsOf([])), calls };
}

const refusal = (status: number, code: string) => Object.assign(new Error(code), { status, code });

describe("the gate", () => {
  test("with igualar off, the third screen is still Transacciones: the period's saved gastos and ventas, no igualar parts, Entradas unknown", async () => {
    const page = await mount({ enabled: false });
    const rail = page.host.querySelector('[data-testid="business-sidebar-nav"]')!;
    assert.ok([...rail.querySelectorAll("button")].some((button) => button.textContent?.includes("Registros")), "the rail names Registros");
    assert.ok(!rail.textContent?.includes("Gastos"));
    await page.settle(() => page.records().length > 0, "the saved records");
    assert.equal(page.host.querySelector('[data-testid="top-bar"] h1')?.textContent, "Registros");
    assert.ok(page.records().every((node) => node.dataset.kind === "gasto"));
    await chooseRecordKind(page, "venta");
    await page.settle(() => page.records().some((node) => node.dataset.kind === "venta"), "the ventas");
    assert.ok(page.records().every((node) => node.dataset.kind === "venta"), "the ventas come from the expenses read with kind=income");
    for (const absent of ["transacciones-segments", "transacciones-run", "transacciones-grid"]) assert.ok(document.querySelector(`[data-testid="${absent}"]`) === null, `${absent} stays behind the flag`);
    assert.doesNotMatch(page.body(), /Banco al día|Por igualar|Igualadas|¿Este\?|Igualar sugerencias/);
    const summary = document.querySelector<HTMLElement>('[data-testid="transacciones-summary"]')!;
    assert.deepEqual([...summary.querySelectorAll("[data-total]")].map((cell) => cell.getAttribute("data-total")), ["entradas", "salidas"]);
    assert.equal(summary.querySelector('[data-total="entradas"] dd')?.textContent, "-Sin dato");
    assert.match(summary.querySelector('[data-total="salidas"]')?.textContent ?? "", /RD\$\s?\d/);
  });

  test("long money widens its column and full account/detail labels remain available in tooltips", async () => {
    const source = await recordsOf([{ id: "long-money", merchant: "Sample supplier", amount: "123456789012345.67", currency: "USD", category_id: null, account_id: null, occurred_on: "2026-10-04", receipt_id: null, funding: "owner_funds", personal: true, personal_marked_by: { display_name: "Ana", email: null, shown_as: "name" }, fiscal_known: true, fiscal_value: null }]);
    const page = await mount({ enabled: false, transacciones: source });
    await page.settle(() => page.records().length === 1, "the saved record");
    const row = page.records()[0];
    const table = row.closest("table")!;
    assert.match(table.querySelectorAll("col")[2].style.width, /ch/);
    assert.match(table.style.minWidth, /1088px/);
    assert.match(row.querySelector('[data-col="gross_amount"]')!.textContent ?? "", /123,456,789,012,345\.67/);
    const account = row.querySelector('[data-col="funding"] .truncate')!;
    const detail = row.querySelector('[data-col="detail"] > span')!;
    for (const [target, expected] of [[account, /Dinero del dueño/], [detail, /^Compra · Personal · Marcado por Ana$/]] as const) {
      await page.act(async () => { target.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })); await new Promise((resolve) => setTimeout(resolve, 330)); });
      assert.match(document.querySelector('[role="tooltip"]')?.textContent ?? "", expected);
      await page.act(async () => target.dispatchEvent(new MouseEvent("mouseout", { bubbles: true })));
    }
    assert.equal(row.style.height, "48px");
  });

  test("phone preview opens a saved record in the shared sheet and keeps the list mounted", async () => {
    const env = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };
    Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
    try {
      const page = await mount({ enabled: false, width: 390, expenseRead: async (id) => ({ id, merchant: "Estación Ruta 3", amount: "2100.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-09", receipt_id: null, draft_id: null, recorded_at: null, revision: null }) });
      await page.settle(() => page.records().length > 0, "saved records");
      const row = page.records().find((item) => item.dataset.kind === "gasto")!;
      const key = row.dataset.recordKey;
      await page.click(row.matches("tr") ? row : row.querySelector("button"));
      await page.settle(() => Boolean(document.querySelector('[role="dialog"]')), "record sheet");
      assert.ok(document.querySelector('[data-testid="records-page-preview"]'));
      await page.settle(() => Boolean(document.querySelector('[role="dialog"] [data-testid="business-record-review"]')), "the dossier in the sheet");
      assert.ok(document.querySelector('[data-testid="loaded-record-glance"]') === null, "the sheet holds the dossier, not a row glance");
      assert.ok(page.records().some((item) => item.dataset.recordKey === key));
      await page.click(document.querySelector('[role="dialog"] button[aria-label="Cerrar"]'));
      await page.settle(() => !document.querySelector('[role="dialog"]'), "sheet closed");
      assert.ok(page.records().some((item) => item === row), "source row stays mounted");
      await page.unmount();
    } finally { for (const [key, value] of Object.entries(env)) { if (value === undefined) delete process.env[key]; else process.env[key] = value; } }
  });

  test("records filters keep the table contract and period totals while narrowing saved rows", async () => {
    const page = await mount({ enabled: false });
    await page.settle(() => page.records().length > 0, "the saved records");
    const total = page.records().length;
    const summary = document.querySelector('[data-testid="transacciones-summary"]')!.textContent;
    const toolbar = document.querySelector('[data-testid="records-toolbar"]')!;
    assert.ok(toolbar.closest("[data-list-filter-toolbar]") !== null, "Registros uses the shared toolbar");
    await chooseRecordKind(page, "venta");
    assert.ok(page.records().length > 0);
    assert.ok(page.records().every((row) => row.dataset.kind === "venta"));
    assert.equal(document.querySelector('[data-testid="transacciones-summary"]')!.textContent, summary);
    assert.match(page.body(), /Resumen del período/);
    assert.equal(document.querySelector('[data-testid="records-count"]')?.textContent, `${page.records().length} registros`);
    assert.ok([...toolbar.querySelectorAll("button")].find((button) => button.textContent?.includes("Limpiar filtros")) === undefined);
    await chooseRecordKind(page, "gasto");
    assert.equal(page.records().length, total);
    const period = [...toolbar.querySelectorAll("button")].find((button) => button.getAttribute("aria-label")?.startsWith("Período:") || button.getAttribute("aria-label")?.startsWith("Periodo:"))!;
    await page.click(period);
    assert.ok(toolbar.querySelector('[role="dialog"]'));
    await page.key(document.activeElement!, "Escape");
    assert.ok(toolbar.querySelector('[role="dialog"]') === null);
    assert.ok(document.activeElement === period);
  });

  test("the Comprobante column is never an empty cell: a gasto without a receipt reads as a short dash", async () => {
    const page = await mount({ enabled: false });
    await page.settle(() => page.records().length > 0, "the saved records");
    const noReceipt = page.records().find((node) => !node.querySelector('[data-testid="record-proof"]'))?.querySelector<HTMLElement>('[data-col="attachment"]');
    assert.ok(noReceipt, "a gasto without a receipt has a Comprobante cell");
    assert.ok(!page.body().includes("—"), "the records table never shows the long dash");
    assert.equal(noReceipt!.querySelector('[aria-hidden="true"]')?.textContent, "-");
    assert.match(noReceipt!.textContent ?? "", /Sin documento adjunto/);
    for (const cell of page.host.querySelectorAll('td[data-col="attachment"]')) assert.ok(cell.querySelector('[data-testid="record-proof"]') || (cell.textContent ?? "").trim() !== "", "a cell holds the receipt icon or a dash");
  });

  test("a saved record opens beside the list and its receipt icon opens supporting files", async () => {
    const page = await mount({ enabled: false });
    await page.settle(() => page.records().length > 0, "the saved records");
    const row = page.records().find(node => node.querySelector('[data-testid="record-proof"]'));
    assert.ok(row, "a gasto with its receipt shows the icon");
    await page.click(row);
    assert.deepEqual(page.api().panel, { kind: "receipt", receiptId: "rcpt-confirmed", list: "transactions" });
    await page.settle(() => document.querySelector('[data-testid="transacciones-records"]') !== null && document.querySelector('[data-testid="business-record-review"]') !== null, "the record beside the list");
    await page.click(row.querySelector('button[data-record-attachment]')!);
    assert.deepEqual(page.api().panel, { kind: "receipt", receiptId: "rcpt-confirmed", list: "transactions", detailsCard: "support" });
  });

  test("an old Gastos link lands on Transacciones", async () => {
    const page = await mount({ enabled: false, view: "expenses" });
    assert.equal(page.api().panel.kind, "transactions");
    await page.settle(() => page.records().length > 0, "the saved records");
  });

  test("an empty period names the current tab without suggesting an action", async () => {
    const page = await mount({ enabled: false, transacciones: await recordsOf([]) });
    const empty = () => document.querySelector('[data-testid="transacciones-records-empty"]');
    await page.settle(() => empty() !== null, "the purchase empty state");
    assert.equal(empty()?.querySelector("h3")?.textContent, "No hay compras en esta selección");
    assert.equal(empty()?.querySelector("img")?.getAttribute("src"), "/brand/records-document.webp");
    assert.ok(empty()?.querySelector("button") === null);
    await chooseRecordKind(page, "venta");
    assert.equal(empty()?.querySelector("h3")?.textContent, "No hay ventas en esta selección");
    assert.ok(empty()?.querySelector("button") === null);
    assert.equal(document.querySelector('[data-testid="transacciones-summary"] [data-total="salidas"] dd')?.textContent, "-Sin dato", "no row names a currency, so the zero is not shown as pesos");
  });

  test("Salidas is the server's own total; a personal gasto stays listed, with no chip, and out of it", async () => {
    const saved = await recordsOf([
      { id: "exp-1", merchant: "Colmado Don Pepe", amount: "860.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-04", receipt_id: null },
      { id: "exp-2", merchant: "Comedor Doña Ana", amount: "1250.00", currency: "DOP", category_id: "dining", account_id: null, occurred_on: "2026-10-05", receipt_id: null, personal: true },
    ], { totals: [{ currency: "DOP", amount: "860.00", count: 1 }] });
    const page = await mount({ enabled: false, transacciones: saved });
    await page.settle(() => page.records().length === 2, "the saved records");
    assert.match(document.querySelector('[data-testid="transacciones-summary"] [data-total="salidas"]')?.textContent ?? "", /RD\$\s?860\.00/);
    assert.ok(document.querySelector('[data-record-id="exp-2"]'), "the personal gasto stays listed");
    assert.ok(document.querySelector("[data-record-id] [data-mark]") === null, "no row draws a chip");
  });

  test("with igualar on and no statement imported yet, the saved records list in records mode", async () => {
    const { createSampleBankServer } = await import("@/components/business-app/transacciones/transacciones-sample");
    const { createBankTransaccionesSource } = await import("@/components/business-app/transacciones/transacciones-adapter");
    const saved = await recordsOf([{ id: "exp-1", merchant: "Colmado Don Pepe", amount: "860.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-04", receipt_id: null }], { totals: [{ currency: "DOP", amount: "860.00", count: 1 }] });
    const page = await mount({ transacciones: createBankTransaccionesSource(createSampleBankServer({ noStatement: true }), saved) });
    await page.settle(() => page.records().length === 1, "the saved records");
    assert.ok(document.querySelector('[data-testid="transacciones-segments"]') === null);
    assert.equal(document.querySelector('[data-testid="transacciones-summary"]')?.getAttribute("data-mode"), "records");
  });

  test("with the flag on, the rail reads Transacciones and opens the new screen", async () => {
    const page = await mount({ view: null });
    const rail = page.host.querySelector('[data-testid="business-sidebar-nav"]')!;
    const third = [...rail.querySelectorAll("button")].find((button) => button.textContent?.includes("Registros"));
    assert.ok(third, "the rail names Registros");
    await page.click(third!);
    await page.ready();
    assert.equal(page.host.querySelector('[data-testid="top-bar"] h1')?.textContent, "Registros");
  });

  test("the rail shows the server's Por igualar count; null means bank matching is off, not zero", async () => {
    const on = await mount({ view: null, porIgualarCount: 4 });
    await on.settle(() => on.host.querySelector('[data-testid="business-igualar-count"]') !== null, "the count");
    assert.equal(on.host.querySelector('[data-testid="business-igualar-count"]')?.textContent, "4");
    await on.unmount();
    const off = await mount({ view: null, porIgualarCount: null });
    await off.settle(() => off.host.querySelector('[data-testid="business-sidebar-nav"]') !== null, "the rail");
    await off.act(async () => { await new Promise((resolve) => setTimeout(resolve, 150)); });
    assert.ok(off.host.querySelector('[data-testid="business-igualar-count"]') === null);
    await off.unmount();
    const flagOff = await mount({ enabled: false, view: null, porIgualarCount: 4 });
    await flagOff.act(async () => { await new Promise((resolve) => setTimeout(resolve, 150)); });
    assert.ok(flagOff.host.querySelector('[data-testid="business-igualar-count"]') === null, "no count beside a screen with no Por igualar");
  });

  test("a phone's tabs read Transacciones too", async () => {
    const page = await mount({ width: 390 });
    assert.match(page.host.querySelector('[data-testid="business-bottom-tabs"]')?.textContent ?? "", /Registros/);
  });
});

describe("Transacciones table", () => {
  test("each state is a gray icon with its word for screen readers and on hover; red is never a state", async () => {
    const page = await mount();
    await page.ready();
    const check = (expected: Record<string, string>) => {
      for (const [id, word] of Object.entries(expected)) {
        const icon = page.row(id)!.querySelector<HTMLElement>('[data-testid="state-icon"]')!;
        assert.equal(icon.getAttribute("role"), "img", `${id} icon is an image`);
        assert.equal(icon.getAttribute("aria-label"), word, `${id} reads ${word}`);
        assert.doesNotMatch(icon.className, /9e2f39|red/, `${id} icon is not red`);
      }
    };
    check({ "doc-taller": "Sin movimiento" });
    await page.click(page.segment("todas"));
    await page.settle(() => page.row("mv-estacion") !== null, "Todas");
    check({ "mv-ferreteria": "Sugerencia", "mv-colmado": "Falta comprobante", "mv-estacion": "Igualada", "mv-dgii": "No lleva comprobante" });
  });

  test("the header pins on vertical scroll, the name pins left and Comprobante pins right", async () => {
    const page = await mount();
    await page.ready();
    const grid = page.grid()!;
    for (const th of grid.querySelectorAll("thead th")) {
      assert.match(th.className, /\bsticky\b/);
      assert.match(th.className, /\btop-0\b/);
    }
    const first = page.row("mv-ferreteria")!.querySelector<HTMLElement>('[data-col="counterparty"]')!;
    const last = page.row("mv-ferreteria")!.querySelector<HTMLElement>('[data-col="attachment"]')!;
    assert.equal(first.dataset.pinned, "left");
    assert.match(first.className, /\bsticky\b.*\bleft-0\b|\bleft-0\b.*\bsticky\b/);
    assert.equal(last.dataset.pinned, "right");
    assert.match(last.className, /\bright-0\b/);
    assert.equal(grid.querySelector('th[data-col="counterparty"]')?.getAttribute("data-pinned"), "top left");
  });

  test("text sits left and numbers right in tabular figures; only the sorted column has a sort arrow", async () => {
    const page = await mount();
    await page.ready();
    await page.click(page.segment("todas"));
    await page.settle(() => page.row("mv-estacion") !== null, "Todas");
    const grid = page.grid()!;
    const amount = page.row("mv-ferreteria")!.querySelector<HTMLElement>('[data-col="gross_amount"]')!;
    assert.match(amount.className, /text-right/);
    assert.match(amount.className, /tabular-nums/);
    assert.match(page.row("mv-ferreteria")!.querySelector<HTMLElement>('[data-col="counterparty"]')!.className, /text-left/);
    const sorted = [...grid.querySelectorAll("th[aria-sort]")];
    assert.deepEqual(sorted.map((th) => [th.getAttribute("data-col"), th.getAttribute("aria-sort")]), [["date", "descending"]]);
    assert.equal(grid.querySelectorAll('[data-testid="sort-arrow"]').length, 1);
  });

  test("unknown reads as a dash, a known zero as 0.00, each row in its own currency, and a USD row keeps its symbol beside DOP", async () => {
    const page = await mount();
    await page.ready();
    await page.click(page.segment("todas"));
    await page.settle(() => page.row("mv-nube") !== null, "Todas");
    const cell = (id: string, col: string) => page.row(id)!.querySelector<HTMLElement>(`[data-col="${col}"]`)!;
    assert.equal(cell("mv-colmado", "category").querySelector('[aria-hidden="true"]')?.textContent, "-");
    assert.match(cell("mv-colmado", "category").textContent ?? "", /Sin dato/);
    assert.ok(!page.body().includes("—"), "the movements table never shows the long dash");
    assert.match(cell("mv-verificacion", "gross_amount").textContent ?? "", /0\.00/);
    assert.doesNotMatch(cell("mv-verificacion", "gross_amount").querySelector('[aria-hidden="true"]')?.textContent ?? "", /[-−—+]/);
    assert.equal(cell("mv-ferreteria", "gross_amount").querySelector('[aria-hidden="true"]')?.textContent, "−3,450.00");
    assert.equal(cell("mv-caribe", "gross_amount").querySelector('[aria-hidden="true"]')?.textContent, "+42,940.68");
    assert.equal(cell("mv-nube", "gross_amount").querySelector('[aria-hidden="true"]')?.textContent, "−US$ 24.00");
    assert.ok(cell("mv-ferreteria", "gross_amount").querySelector(".cuadrao-amount"));
    const salidas = document.querySelector<HTMLElement>('[data-testid="transacciones-summary"] [data-total="salidas"] dd')!;
    assert.deepEqual([...salidas.querySelectorAll(".cuadrao-amount")].map((node) => node.textContent), ["RD$ 59,361.43", "US$ 24.00"], "one total per currency, the header's first, never added");
  });

  test("a contract answer with no account name and no category reads them as unknown, never invented", async () => {
    const { createBankTransaccionesSource } = await import("@/components/business-app/transacciones/transacciones-adapter");
    const live = createBankTransaccionesSource(async <T,>(): Promise<T> => ({
      period_start: "2026-10-01", period_end: "2026-10-31", segment: "por_igualar", sense: null,
      accounts: [{ account_id: "a", name: null, type: "checking", bank_account_id: "b", currency: "DOP", covered_through: "2026-10-16" }],
      totals: [{ currency: "DOP", entradas_minor: 0, entradas: "0.00", salidas_minor: 86000, salidas: "860.00", por_igualar_minor: 86000, por_igualar: "860.00", counts: { movimientos: 1, igualadas: 0, no_lleva_comprobante: 0, sugerencias: 0, falta_comprobante: 1, sin_movimiento: 0, por_igualar: 1 } }],
      items: [{ kind: "movement", id: "l1", occurred_on: "2026-10-16", description: "COMPRA POS COLMADO", counterparty: "COMPRA POS COLMADO", sense: "charge", currency: "DOP", amount_minor: -86000, amount: "-860.00", state: "falta_comprobante", reason: null, category_id: null, account: { account_id: "a", name: null, type: "checking" }, method: "transferencia", document: null, suggestions: [] }],
      next_cursor: null,
    }) as T);
    const page = await mount({ transacciones: live });
    await page.ready();
    const row = page.row("l1")!;
    assert.match(row.querySelector('[data-col="counterparty"]')?.textContent ?? "", /COMPRA POS COLMADO/);
    assert.match(row.querySelector('[data-col="funding"]')?.textContent ?? "", /Sin dato/);
    assert.match(row.querySelector('[data-col="category"]')?.textContent ?? "", /Sin dato/);
    assert.match(document.querySelector('[data-testid="transacciones-summary"] [data-total="entradas"]')?.textContent ?? "", /RD\$ 0\.00/, "a known zero in the server's block");
    assert.match(page.screen()?.textContent ?? "", /Banco al día hasta el/);
  });

  test("density comes from the profile: Normal by default, the person's Amplio when /me says so, and a choice is written back", async () => {
    const page = await mount();
    await page.ready();
    const height = () => page.row("mv-ferreteria")!.style.height;
    assert.equal(page.grid()!.dataset.density, "normal");
    assert.equal(height(), "48px");
    await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
    assert.deepEqual([...document.querySelectorAll<HTMLElement>("[data-density-option]")].map((option) => option.textContent?.trim()), ["Compacto", "Normal", "Amplio"]);
    assert.match(page.body(), /Se guarda para ti en cada equipo donde entres/);
    await page.click(document.querySelector('[data-density-option="compacto"]'));
    assert.equal(height(), "40px");
    assert.deepEqual(profile.writes, ["compacto"]);
    await page.unmount();
    const { resetTableDensity } = await import("@/components/business-app/transacciones/table-density");
    resetTableDensity({ read: async () => "amplio", write: async () => undefined });
    const again = await mount();
    await again.ready();
    await again.settle(() => again.row("mv-ferreteria")!.style.height === "56px", "the profile's Amplio");
  });

  test("a density the profile refuses goes back to the kept one and says so beside the choice", async () => {
    profile.refuse = true;
    const page = await mount();
    await page.ready();
    await page.click(document.querySelector('[data-testid="transacciones-view-options"]'));
    await page.click(document.querySelector('[data-density-option="amplio"]'));
    await page.settle(() => document.querySelector('[data-testid="density-failed"]') !== null, "the refusal");
    assert.equal(page.row("mv-ferreteria")!.style.height, "48px");
    assert.equal(document.querySelector('[data-testid="density-failed"]')?.getAttribute("role"), "alert");
  });

  test("a phone ignores density: two-line rows of at least 64px with a kebab", async () => {
    profile.stored = "compacto";
    const page = await mount({ width: 390 });
    await page.ready();
    assert.ok(page.grid() === null, "no table on a phone");
    const row = page.row("mv-ferreteria")!;
    assert.match(row.className, /min-h-16/);
    assert.ok(row.querySelector('[data-testid="row-kebab"]'));
    assert.ok(document.querySelector('[data-testid="transacciones-view-options"]') === null);
  });

  test("Cargar más reads the next page and keeps the rows shown; a cursor the server no longer takes says the list changed", async () => {
    const { source, calls } = await bank({ pageSize: 5 }, (path) => (path.includes("cursor=o%3A10") ? refusal(422, "invalid_cursor") : undefined));
    const page = await mount({ transacciones: source });
    await page.ready();
    await page.click(page.segment("todas"));
    await page.settle(() => page.rows().length === 5, "the first page");
    const more = () => [...document.querySelectorAll<HTMLButtonElement>('[data-testid="transacciones-more"] button')][0];
    assert.equal(more()?.textContent, "Cargar más");
    await page.click(more());
    await page.settle(() => page.rows().length === 10, "the second page");
    assert.ok(calls.some((call) => call.path.includes("cursor=o%3A5")));
    await page.click(more());
    await page.settle(() => /La lista cambió/.test(document.querySelector('[data-testid="transacciones-more"]')?.textContent ?? ""), "the changed list");
    assert.equal(page.rows().length, 10, "rows already shown stay");
    assert.equal(more()?.textContent, "Actualizar");
  });
});

describe("Transacciones currency", () => {
  const movementsCalls = (calls: { path: string }[]) => calls.filter((call) => call.path.startsWith("/business/bank/movements?")).map((call) => new URLSearchParams(call.path.split("?")[1]));
  const menu = () => document.querySelector<HTMLButtonElement>('[data-testid="transacciones-currency"] [data-testid="month-close-currency"]');
  const pick = async (page: Awaited<ReturnType<typeof mount>>, currency: string) => {
    await page.click(menu());
    await page.click(document.querySelector(`[data-testid="month-close-currency-picker"] [data-currency="${currency}"]`));
  };

  test("the table follows the Business currency, and choosing another reads it from the top: the cursor resets on every currency and segment change", async () => {
    const { source, calls } = await bank({ pageSize: 5 });
    const page = await mount({ transacciones: source, businessCurrency: "DOP" });
    await page.ready();
    assert.equal(movementsCalls(calls)[0].get("currency"), "DOP", "the first read is already in the Business currency");
    await page.click(page.segment("todas"));
    await page.settle(() => page.rows().length === 5, "the first page");
    assert.ok(page.rows().every((row) => !/US\$/.test(row.textContent ?? "")), "no dollar row in a peso table");
    await page.click(document.querySelector<HTMLButtonElement>('[data-testid="transacciones-more"] button'));
    await page.settle(() => page.rows().length === 10, "the second page");
    assert.equal(movementsCalls(calls).at(-1)?.get("cursor"), "o:5");
    assert.equal(movementsCalls(calls).at(-1)?.get("currency"), "DOP", "a cursor travels with the currency that handed it out");
    await pick(page, "USD");
    await page.settle(() => page.row("mv-nube") !== null && page.rows().length === 1, "the dollar table");
    const switched = movementsCalls(calls).at(-1)!;
    assert.equal(switched.get("currency"), "USD");
    assert.equal(switched.get("cursor"), null, "a new currency starts from the top");
    assert.equal(menu()?.textContent, "USD");
    assert.match(document.querySelector('[data-testid="transacciones-summary"] [data-total="salidas"]')?.textContent ?? "", /US\$\s?24\.00/);
    assert.doesNotMatch(document.querySelector('[data-testid="transacciones-summary"]')?.textContent ?? "", /RD\$/, "the totals follow the table");
    assert.equal(localStorage.getItem("cuadrao:business_currency_view:v1"), null, "the choice lives for the session, never in the browser's storage");
    await page.click(page.segment("igualadas"));
    await page.settle(() => movementsCalls(calls).at(-1)?.get("segment") === "igualadas", "Igualadas");
    assert.equal(movementsCalls(calls).at(-1)?.get("cursor"), null, "a new segment starts from the top");
    assert.equal(movementsCalls(calls).at(-1)?.get("currency"), "USD");
  });

  test("counts are the server's: Igualadas is the period's across currencies, Por igualar the chosen currency's, and nothing is added on the web", async () => {
    const { source, calls } = await bank({}, () => undefined);
    const forged = { ...source, async load(request: Parameters<TransaccionesSource["load"]>[0]) {
      const view = await source.load(request);
      return view.mode === "igualar" ? { ...view, counts: view.counts && { ...view.counts, movimientos: 90, igualadas: 40, noLleva: 2 } } : view;
    } };
    const page = await mount({ transacciones: forged, businessCurrency: "DOP" });
    await page.ready();
    assert.ok(calls.length > 0);
    const cell = (key: string) => document.querySelector<HTMLElement>(`[data-testid="transacciones-summary"] [data-total="${key}"] dd`)?.textContent ?? "";
    assert.equal(cell("igualadas"), "42de 90", "the period's own counts, as sent");
    const dop = (await source.load({ from: "2026-10-01", to: "2026-10-31", segment: "por_igualar", currency: "DOP" }));
    assert.ok(dop.mode === "igualar");
    const dopCount = dop.totals.find((block) => block.currency === "DOP")!.counts.porIgualar;
    assert.match(cell("por_igualar"), new RegExp(`^${dopCount}`), "Por igualar counts the rows the table covers");
    assert.equal(page.segment("por_igualar")?.textContent?.replace(/\D/g, ""), String(dopCount));
  });

  test("an older server without counts shows them as unknown, never a sum", async () => {
    const { source } = await bank();
    const older = { ...source, async load(request: Parameters<TransaccionesSource["load"]>[0]) {
      const view = await source.load(request);
      return view.mode === "igualar" ? { ...view, currency: null, counts: null, otherCurrencies: [] } : view;
    } };
    const page = await mount({ transacciones: older, businessCurrency: "DOP" });
    await page.ready();
    assert.equal(document.querySelector('[data-testid="transacciones-summary"] [data-total="igualadas"] dd')?.textContent, "-Sin dato");
    assert.ok(menu() === null, "a server that does not follow a currency offers no menu");
  });

  test("the other-currencies line names what the table leaves out and switches to it; nothing renders when nothing is left out", async () => {
    const { source, calls } = await bank();
    const page = await mount({ transacciones: source, businessCurrency: "DOP" });
    await page.ready();
    await page.click(page.segment("todas"));
    await page.settle(() => document.querySelector('[data-testid="transacciones-other-currencies"]') !== null, "the line");
    const line = document.querySelector<HTMLElement>('[data-testid="transacciones-other-currencies"]')!;
    assert.match(line.textContent ?? "", /También hay 1 movimiento en US\$\./);
    await page.click([...line.querySelectorAll("button")].find((button) => button.textContent === "Ver en US$")!);
    await page.settle(() => page.row("mv-nube") !== null && page.rows().length === 1, "the dollar table");
    assert.equal(movementsCalls(calls).at(-1)?.get("currency"), "USD");
    assert.match(document.querySelector('[data-testid="transacciones-other-currencies"]')?.textContent ?? "", /movimientos en RD\$/);
    await page.unmount();
    const single = { ...source, async load(request: Parameters<TransaccionesSource["load"]>[0]) {
      const view = await source.load(request);
      return view.mode === "igualar" ? { ...view, otherCurrencies: [], totals: view.totals.filter((block) => block.currency === "DOP") } : view;
    } };
    (await import("@/lib/business-currency-view")).resetCurrencyViews();
    const one = await mount({ transacciones: single, businessCurrency: "DOP" });
    await one.ready();
    assert.ok(document.querySelector('[data-testid="transacciones-other-currencies"]') === null, "an empty list renders nothing");
    assert.ok(menu() === null, "one currency, no menu");
  });

  test("records mode lists the server's ventas beside the gastos, each in its own currency, and Entradas stays unknown: no total is made on the web", async () => {
    const saved = await recordsOf(
      [{ id: "exp-1", merchant: "Colmado Don Pepe", amount: "860.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-04", receipt_id: null }],
      { totals: [{ currency: "DOP", amount: "860.00", count: 1 }] },
      [
        { id: "venta-1", merchant: "Cliente Uno", amount: "5000.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-10", receipt_id: null },
        { id: "venta-2", merchant: "Cliente Dos", amount: "120.00", currency: "USD", category_id: null, account_id: null, occurred_on: "2026-10-12", receipt_id: "rcpt-9" },
      ],
    );
    const page = await mount({ enabled: false, transacciones: saved, businessCurrency: "DOP" });
    await page.settle(() => page.records().length === 1, "the purchase");
    assert.deepEqual(page.records().map((node) => [node.dataset.recordId, node.dataset.kind]), [["exp-1", "gasto"]]);
    const amount = (id: string) => document.querySelector(`[data-record-id="${id}"] [data-col="gross_amount"] [aria-hidden="true"]`)?.textContent;
    assert.equal(amount("exp-1"), "−860.00");
    await chooseRecordKind(page, "venta");
    assert.deepEqual(page.records().map((node) => [node.dataset.recordId, node.dataset.kind]), [["venta-2", "venta"], ["venta-1", "venta"]]);
    assert.equal(amount("venta-1"), "+5,000.00", "a venta is money in");
    assert.equal(amount("venta-2"), "+US$ 120.00", "in its own currency");
    assert.match(document.querySelector('[data-record-id="venta-1"]')?.textContent ?? "", /Venta/);
    assert.equal(document.querySelector('[data-record-id="venta-1"]')?.className.includes("cursor-pointer"), false, "a venta with no receipt or draft has no record to open");
    assert.equal(document.querySelector('[data-record-id="venta-2"]')?.className.includes("cursor-pointer"), true);
    assert.equal(document.querySelector('[data-testid="transacciones-summary"] [data-total="entradas"] dd')?.textContent, "-Sin dato");
  });
});

describe("Transacciones decisions", () => {
  const toastButtons = () => [...(document.querySelector('[data-testid="toast-viewport"]')?.querySelectorAll<HTMLButtonElement>("button") ?? [])];

  test("Igualar from the row confirms, moves the row to Igualadas, and Deshacer desiguala it back to its suggestion", async () => {
    const { source, calls } = await bank();
    const page = await mount({ transacciones: source });
    await page.ready();
    const mark = page.row("mv-ferreteria")!.querySelector<HTMLButtonElement>('[data-row-action="igualar"]')!;
    await page.act(async () => { mark.click(); mark.click(); });
    await page.settle(() => page.body().includes("Igualada: Ferretería La Esquina SRL, RD$ 3,450.00."), "the confirm toast");
    await page.settle(() => page.row("mv-ferreteria") === null, "the row to leave Por igualar");
    const confirms = calls.filter(call => call.method === "POST").length;
    assert.ok(confirms === 1, "two fast presses still send one confirmation");
    await page.click(toastButtons().find((button) => button.textContent === "Deshacer")!);
    await page.settle(() => page.row("mv-ferreteria")?.dataset.state === "sugerencia", "the suggestion back");
    const writes = calls.filter((call) => call.method !== "GET");
    assert.deepEqual(writes.map((call) => [call.method, call.path]), [["POST", "/business/bank/suggestions/sg-ferreteria/confirm"], ["POST", "/business/bank/movements/mv-ferreteria/unmatch"]]);
    assert.ok(writes.every((call) => call.key), "every decision carries an Idempotency-Key");
    assert.notEqual(writes[0].key, writes[1].key, "Deshacer is its own decision");
  });

  test("the suggestion run walks the tray one suggestion at a time; three igualadas share one toast", async () => {
    const page = await mount();
    await page.ready();
    await page.settle(() => page.api().chosen?.space_id === "fixture-space", "the Business scope to finish loading");
    const run = document.querySelector<HTMLButtonElement>('[data-testid="transacciones-run"]')!;
    assert.match(run.textContent ?? "", /Igualar sugerencias\s*3/);
    await page.click(run);
    const tray = () => document.querySelector<HTMLElement>('[data-testid="transacciones-tray"]');
    await page.settle(() => (tray()?.textContent ?? "").includes("Sugerencia 1 de 3"), "the run's first step");
    assert.match(tray()!.textContent ?? "", /Ferretería La Esquina SRL/);
    assert.match(tray()!.textContent ?? "", /El monto es exacto/);
    assert.match(tray()!.textContent ?? "", /El comprobante es de un día antes/);
    for (const step of [1, 2, 3]) {
      await page.click(document.querySelector<HTMLButtonElement>('[data-tray-action="igualar"]')!);
      if (step < 3) await page.settle(() => (tray()?.textContent ?? "").includes(`Sugerencia ${step + 1} de 3`), `step ${step + 1}`);
    }
    await page.settle(() => page.body().includes("3 igualadas."), "the shared toast");
    const viewport = document.querySelector('[data-testid="toast-viewport"]')!;
    const cards = viewport.querySelectorAll('[data-testid="toast"]');
    const words = cards[0]?.querySelector("[data-toast-message]")?.textContent;
    const actions = toastButtons().filter(button => button.textContent === "Deshacer");
    assert.ok(cards.length === 1 && words === "3 igualadas.", words);
    assert.ok(actions.length === 1, "one Deshacer for the entire run");
    await page.settle(() => document.querySelector('[data-testid="transacciones-run"]') === null, "the run button to leave with no suggestions");
    await page.click(actions[0]);
    await page.settle(() => /Igualar sugerencias\s*3/.test(document.querySelector('[data-testid="transacciones-run"]')?.textContent ?? ""), "Deshacer restores the three suggestions");
  });

  test("an older Deshacer waits for the confirmation already in flight", async () => {
    const { source, calls } = await bank();
    const held = Promise.withResolvers<void>();
    let waiting = false;
    const wrapped: TransaccionesSource = {
      ...source,
      async decide(decision, key) {
        if (decision.kind === "igualar" && decision.movementId !== "mv-ferreteria") {
          waiting = true;
          await held.promise;
        }
        return source.decide(decision, key);
      },
    };
    const page = await mount({ transacciones: wrapped });
    await page.ready();
    await page.click(page.row("mv-ferreteria")!.querySelector('[data-row-action="igualar"]'));
    await page.settle(() => page.row("mv-ferreteria") === null, "the first mark lands");
    try {
      await page.click(document.querySelector('[data-row-action="igualar"]'));
      await page.settle(() => waiting, "the different mark is in flight");
      await page.click(toastButtons().find(button => button.textContent === "Deshacer") ?? null);
      const unmatches = () => calls.filter(call => call.path.endsWith("/unmatch")).map(call => call.path).join();
      assert.ok(unmatches() === "", "the older action has not raced the pending write");
      await page.act(async () => held.resolve());
      await page.settle(() => page.row("mv-ferreteria")?.dataset.state === "sugerencia", "the older action lands once the pending mark settles");
      assert.ok(unmatches() === "/business/bank/movements/mv-ferreteria/unmatch", unmatches());
    } finally { held.resolve(); }
  });

  for (const pending of [false, true]) {
    test(`leaving Registros retires only its Undo ${pending ? "even if the write answers afterward" : "while it is still offered"}`, async () => {
      const { showToast } = await import("@/components/business-app/foundation/toasts");
      const { source } = await bank();
      const held = Promise.withResolvers<void>();
      let entered = false;
      let answered = false;
      const wrapped: TransaccionesSource = {
        ...source,
        async decide(decision, key) {
          entered = true;
          if (pending) await held.promise;
          await source.decide(decision, key);
          answered = true;
        },
      };
      const page = await mount({ transacciones: wrapped });
      try {
        await page.ready();
        await page.settle(() => page.api().chosen?.space_id === "fixture-space", "Business scope");
        await page.click(page.row("mv-ferreteria")!.querySelector('[data-row-action="igualar"]'));
        await page.settle(() => entered, "the confirmation started");
        if (!pending) await page.settle(() => toastButtons().some(button => button.textContent === "Deshacer"), "Undo is offered");
        await page.act(async () => { showToast({ kind: "info", text: "Resultado aparte." }); });
        await page.act(async () => page.api().openPanel({ kind: "overview" }));
        await page.settle(() => page.screen() === null, "Registros unmounted");
        await page.act(async () => held.resolve());
        await page.settle(() => answered, "the write answered");
        const active = [...page.host.querySelectorAll('[data-testid="toast"]')].map(card => card.textContent).join("|");
        assert.ok(active === "Resultado aparte.", active);
      } finally { held.resolve(); }
    });
  }

  test("a queued Deshacer closes its run before the in-flight igualada lands", async () => {
    const { source, calls } = await bank();
    const held = Promise.withResolvers<void>();
    let blocked = false;
    let marks = 0;
    const wrapped: TransaccionesSource = {
      ...source,
      async decide(decision, key) {
        if (decision.kind === "igualar" && ++marks === 3) {
          blocked = true;
          await held.promise;
        }
        return source.decide(decision, key);
      },
    };
    const page = await mount({ transacciones: wrapped });
    await page.ready();
    await page.settle(() => page.api().chosen?.space_id === "fixture-space", "the Business scope");
    await page.click(page.row("mv-ferreteria")!.querySelector('[data-row-action="igualar"]'));
    await page.settle(() => /Igualar sugerencias\s*2/.test(document.querySelector('[data-testid="transacciones-run"]')?.textContent ?? "") && !document.querySelector<HTMLButtonElement>('[data-testid="transacciones-run"]')?.disabled, "the two remaining suggestions");
    await page.click(document.querySelector('[data-testid="transacciones-run"]'));
    const tray = () => document.querySelector('[data-testid="transacciones-tray"]');
    const mark = () => document.querySelector<HTMLButtonElement>('[data-tray-action="igualar"]') ?? null;
    await page.settle(() => Boolean(mark()), "first run mark available");
    await page.click(mark());
    await page.settle(() => (tray()?.textContent ?? "").includes("Sugerencia 2 de 2"), "last run mark available");
    try {
      await page.click(mark());
      await page.settle(() => blocked, "last mark is in flight");
      const deck = document.querySelector('[data-toast-deck]')!;
      await page.act(async () => deck.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "mouse", relatedTarget: document.body })));
      const actions = toastButtons().filter(button => button.textContent === "Deshacer");
      assert.ok(actions.length === 2, "standalone and run actions are visible");
      await page.click(actions[1]);
      await page.click(actions[0]);
      const unmatches = () => calls.filter(call => call.path.endsWith("/unmatch")).map(call => call.path);
      assert.ok(unmatches().length === 0, "both inverses are waiting");
      await page.act(async () => held.resolve());
      await page.settle(() => unmatches().length === 2, "both originally queued inverses");
      const active = document.querySelector('[data-testid="toast"] [data-toast-message]')?.textContent ?? "";
      assert.ok(active.startsWith("Igualada:"), active);
      await page.click(toastButtons().find(button => button.textContent === "Deshacer") ?? null);
      await page.settle(() => unmatches().length === 3, "the last mark is undone independently");
      assert.ok(new Set(unmatches()).size === 3, unmatches().join());
    } finally { held.resolve(); }
  });

  test("No es este declines the pair, the row waits for its comprobante, and the toast offers no Deshacer the server cannot do", async () => {
    const page = await mount();
    await page.ready();
    await page.click(page.row("mv-repuestos")!.querySelector('[data-row-action="rechazar"]'));
    await page.settle(() => page.row("mv-repuestos")?.dataset.state === "falta_comprobante", "the declined row");
    assert.match(page.body(), /Quitamos esa sugerencia\./);
    assert.ok(!toastButtons().some((button) => button.textContent === "Deshacer"));
  });

  test("Sin comprobante asks why, the reason says it on the row, and Deshacer takes the reason back", async () => {
    const { source, calls } = await bank();
    const page = await mount({ transacciones: source });
    await page.ready();
    await page.click(page.row("mv-colmado")!.querySelector('[data-row-action="sin_comprobante"]'));
    await page.settle(() => document.querySelector('[data-reason="compra_informal"]') !== null, "the reasons");
    assert.deepEqual([...document.querySelectorAll("[data-reason]")].map((node) => node.textContent?.trim()), ["Cargo del banco", "Entre mis cuentas", "Compra informal", "Personal"]);
    await page.click(document.querySelector('[data-reason="compra_informal"]'));
    await page.settle(() => page.row("mv-colmado") === null, "the row to leave Por igualar");
    await page.click(page.segment("igualadas"));
    await page.settle(() => page.row("mv-colmado")?.dataset.state === "no_lleva", "the row in Igualadas");
    assert.match(page.row("mv-colmado")!.textContent ?? "", /Compra informal/);
    assert.ok(document.querySelector('[data-testid="transacciones-tray"]') === null, "the tray left with its row and does not reopen on another segment");
    assert.match(page.row("mv-colmado")!.querySelector('[data-col="attachment"]')?.textContent ?? "", /No lleva comprobante/, "the proof cell is never empty");
    await page.click(toastButtons().find((button) => button.textContent === "Deshacer")!);
    await page.settle(() => page.row("mv-colmado") === null, "the reason taken back");
    assert.deepEqual(calls.filter((call) => call.method !== "GET").map((call) => [call.method, call.path]), [["PUT", "/business/bank/movements/mv-colmado/disposition"], ["DELETE", "/business/bank/movements/mv-colmado/disposition"]]);
  });

  test("a failed Igualar says so inline with Reintentar and its reference, never in a toast; Reintentar sends the same key", async () => {
    const { source, calls } = await bank({ failDecideOnce: true });
    const page = await mount({ transacciones: source });
    await page.ready();
    await page.click(page.row("mv-ferreteria")!.querySelector('[data-row-action="igualar"]'));
    await page.settle(() => document.querySelector('[data-testid="transacciones-decision-error"]') !== null, "the inline error");
    const error = document.querySelector<HTMLElement>('[data-testid="transacciones-decision-error"]')!;
    assert.equal(error.getAttribute("role"), "alert");
    assert.match(error.textContent ?? "", /No pudimos guardar este cambio/);
    assert.match(error.textContent ?? "", /Ref\./);
    assert.equal(document.querySelector('[data-testid="toast-viewport"]')?.textContent, "");
    await page.click([...error.querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!);
    await page.settle(() => page.body().includes("Igualada: Ferretería La Esquina SRL"), "the retried confirm");
    const confirms = calls.filter((call) => call.path.endsWith("/confirm"));
    assert.equal(confirms.length, 2);
    assert.equal(confirms[0].key, confirms[1].key, "the retry is the same request");
  });

  test("each refusal says what happened in place: a moved-on line offers Actualizar, an impossible pair offers nothing, neither a reference", async () => {
    const cases: [string, number, RegExp, string | null][] = [
      ["document_already_matched", 409, /ya está igualado con otro movimiento/, "Actualizar"],
      ["line_marked_no_receipt", 409, /ya está marcado como que no lleva comprobante/, "Actualizar"],
      ["line_not_found", 404, /ya no está en tu estado de cuenta/, "Actualizar"],
      ["document_not_matchable", 422, /debe ser del mismo monto y la misma moneda/, null],
      ["business_bank_unavailable", 503, /No pudimos guardar este cambio/, "Reintentar"],
    ];
    for (const [code, status, text, action] of cases) {
      const { source } = await bank({}, (path, init) => (init?.method === "POST" ? refusal(status, code) : undefined));
      const page = await mount({ transacciones: source });
      await page.ready();
      await page.click(page.row("mv-ferreteria")!.querySelector('[data-row-action="igualar"]'));
      await page.settle(() => document.querySelector('[data-testid="transacciones-decision-error"]') !== null, `the ${code} error`);
      const error = document.querySelector<HTMLElement>('[data-testid="transacciones-decision-error"]')!;
      assert.match(error.textContent ?? "", text, code);
      assert.deepEqual([...error.querySelectorAll("button:not([data-testid=\"error-reference\"])")].map((button) => button.textContent), action ? [action] : [], code);
      assert.equal(/Ref\./.test(error.textContent ?? ""), action === "Reintentar", `${code} reference`);
      assert.equal(document.querySelector('[data-testid="toast-viewport"]')?.textContent, "", `${code} is never a toast`);
      await page.unmount();
    }
  });

  test("a list that fails to load says so with Reintentar", async () => {
    const { source } = await bank({ failLoad: true });
    const page = await mount({ transacciones: source });
    await page.settle(() => document.querySelector('[data-testid="transacciones-error"]') !== null, "the load error");
    assert.match(page.body(), /No pudimos cargar tus movimientos/);
    assert.ok([...document.querySelectorAll('[data-testid="transacciones-error"] button')].some((button) => button.textContent === "Reintentar"));
  });
});

describe("Transacciones keyboard and buttons", () => {
  test("single keys act only while focus is in the table", async () => {
    const page = await mount();
    await page.ready();
    await page.key(document.body, "i");
    assert.equal(page.row("mv-ferreteria")?.dataset.state, "sugerencia", "a key outside the table does nothing");
    const row = page.row("mv-ferreteria")!;
    await page.act(async () => row.focus());
    await page.key(row, "ArrowDown");
    assert.ok(document.activeElement === page.row("mv-repuestos"), "the arrow moves to the next row");
    await page.key(page.row("mv-repuestos")!, "ArrowUp");
    await page.key(page.row("mv-ferreteria")!, "i");
    await page.settle(() => page.body().includes("Igualada: Ferretería La Esquina SRL"), "the keyed igualar");
  });

  test("each row action names its key", async () => {
    const page = await mount();
    await page.ready();
    const igualar = page.row("mv-ferreteria")!.querySelector<HTMLElement>('[data-row-action="igualar"]')!;
    assert.equal(igualar.querySelector("kbd")?.textContent, "I");
    assert.equal(page.row("mv-ferreteria")!.querySelector('[data-row-action="rechazar"] kbd')?.textContent, "N");
  });

  test("the content heading keeps Igualar sugerencias, and Agregar stays once, in the top bar", async () => {
    const page = await mount();
    await page.ready();
    const primaries = [...page.screen()!.querySelectorAll('[data-primary="true"]')];
    assert.equal(primaries.length, 1);
    assert.equal(primaries[0].getAttribute("data-testid"), "transacciones-run");
    const uploads = [...document.querySelectorAll<HTMLElement>('[data-testid="add-menu-header"] [data-testid="business-primary-upload"]')];
    assert.equal(uploads.length, 1, "one Agregar on the screen");
    const add = uploads[0];
    assert.ok(document.querySelector('[data-testid="top-bar"]')!.contains(add), "Agregar is in the top bar");
    assert.equal(page.screen()!.contains(add), false);
    assert.match(add.className, /bg-\[var\(--cuadrao-green\)\]/);
    assert.equal(add.getAttribute("data-primary"), "true");
  });
});

test("new local business has no sample sales or bank movements", async () => {
  const nodeEnv = process.env.NODE_ENV;
  const mockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
  const { createLocalBusiness, LOCAL_BUSINESS_KEY, LOCAL_BUSINESS_EVENT } = await import("@/app/design-workspace/localBusinessPreview");
  const page = await mount({ enabled: true });
  const local = createLocalBusiness(localStorage, "Taller vacío", "CA", { kind: "default" }, "local-business-no-sales");
  try {
    await page.act(async () => {
      window.dispatchEvent(new Event(LOCAL_BUSINESS_EVENT));
      page.api().chooseBusiness(local.id);
      page.api().openPanel({ kind: "transactions" });
    });
    await page.settle(() => Boolean(page.screen()?.querySelector('[data-testid="transacciones-records-empty"]')) && page.api().records.workspace?.country === "CA", "empty local transactions");
    assert.equal(page.records().length, 0);
    assert.equal(page.rows().length, 0);
    assert.doesNotMatch(page.body(), /Cliente Colmado|Panadería Luna/);
  } finally {
    await page.unmount();
    localStorage.removeItem(LOCAL_BUSINESS_KEY);
    localStorage.removeItem("cuadrao-identity-v1:business:local-business-no-sales");
    Object.assign(process.env, { NODE_ENV: nodeEnv, NEXT_PUBLIC_MOCK_AUTH: mockAuth });
  }
});

for (const width of [1440, 390]) test(`fixture overview shows sample purchases and toggles only not-ready purchases at ${width}px`, async () => {
  const env = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
  try {
    const items = [
      { id: "exp-gas", merchant: "Estación Ruta 3", amount: "2100.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-25", receipt_id: null },
      { id: "exp-hosting", merchant: "Nube Hosting", amount: "24.00", currency: "USD", category_id: null, account_id: null, occurred_on: "2026-10-24", receipt_id: null },
      { id: "exp-lunch", merchant: "Comedor Doña Ana", amount: "1250.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-23", receipt_id: null },
    ];
    const page = await mount({ enabled: false, width, transacciones: await recordsOf(items, {}, items) });
    await page.settle(() => page.records().length === 2, "two default-currency fixture purchases");
    const overview = document.querySelector('[data-testid="records-overview-preview"]')!;
    assert.equal(overview.querySelectorAll("[data-overview-card]").length, 6);
    assert.deepEqual([...overview.querySelectorAll("button[data-overview-card], [data-overview-card] button")].map((button) => button.getAttribute("data-overview-card")), ["fiscal"]);
    const total = overview.querySelector('[data-overview-card="total"]')!;
    assert.deepEqual([...total.querySelectorAll(".cuadrao-amount")].map((node) => node.getAttribute("aria-label")), ["DOP 1,779.66"]);
    assert.doesNotMatch(total.textContent!, /3,350|1,250/, "personal purchases stay outside sample totals");
    assert.equal(overview.querySelectorAll(".cuadrao-amount").length, 3, "sample money retains privacy masking");
    const fiscal = overview.querySelector<HTMLButtonElement>('[data-overview-filter="fiscal"]')!;
    assert.equal(fiscal.disabled, false);
    assert.equal(fiscal.querySelector(".font-display")?.textContent, "1");
    await page.click(fiscal);
    assert.deepEqual(page.records().map((row) => ({ kind: row.dataset.kind, id: row.dataset.recordId })), [{ kind: "gasto", id: "exp-gas" }], "the same-id sale is outside the purchase readiness filter");
    assert.equal(fiscal.getAttribute("aria-pressed"), "true");
    assert.ok(document.querySelector('button[aria-label="Quitar filtro Estado"]'));
    await page.click(fiscal);
    assert.equal(page.records().length, 2);
    assert.equal(fiscal.getAttribute("aria-pressed"), "false");
    assert.ok(document.querySelector('button[aria-label="Quitar filtro Estado"]') === null);
    assert.equal(document.querySelector('[data-testid="records-count"]')?.textContent, "1–2 de 2 registros");
    assert.equal(overview.querySelector('[data-overview-card="quantity"] .font-display')?.textContent, "2");
    await page.unmount();
  } finally { for (const [key, value] of Object.entries(env)) { if (value === undefined) delete process.env[key]; else process.env[key] = value; } }
});

test("local header and phone sorts share preference state, reset pages and restore named views", async () => {
  const env = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
  try {
    const items = Array.from({ length: 30 }, (_, index) => ({ id: `sort-${index}`, merchant: `Sample ${String(index).padStart(2, "0")}`, amount: `${index + 1}.00`, currency: "USD", category_id: null, account_id: null, occurred_on: `2026-10-${String(index % 20 + 1).padStart(2, "0")}`, receipt_id: null }));
    const page = await mount({ enabled: false, recordsDefaultCurrency: "USD", transacciones: await recordsOf(items) });
    await page.settle(() => page.records().length === 25, "sorting rows");
    const footer = () => document.querySelector<HTMLElement>('[data-testid="records-pagination"]')!;
    const count = () => document.querySelector('[data-testid="records-count"]')!.textContent;
    // The name column is hidden by default; its title sorts by name once it is shown.
    for (const control of ['[data-testid="transacciones-view-options"]', '[data-column-setting="counterparty"] label', '[data-testid="transacciones-view-options"]']) await page.click(document.querySelector(control));
    await page.click(document.querySelector('button[aria-label="Página siguiente"]'));
    await page.click(document.querySelector('th[data-col="gross_amount"] button'));
    assert.equal(footer().dataset.page, "1"); assert.equal(page.records()[0].dataset.recordId, "sort-29");
    assert.equal(document.querySelectorAll('th[aria-sort]').length, 1);
    assert.equal(document.querySelector('th[data-col="gross_amount"]')?.getAttribute("aria-sort"), "descending");
    assert.equal(document.querySelectorAll('[data-testid="sort-arrow"]').length, 1);
    const range = count();
    await page.click(document.querySelector('th[data-col="counterparty"] button'));
    assert.equal(page.records()[0].dataset.recordId, "sort-0"); assert.equal(count(), range);
    const clickText = (text: string) => page.click([...document.querySelectorAll("button")].find((node) => node.textContent === text)!);
    await clickText("Vistas"); await clickText("Guardar vista actual");
    const name = document.querySelector<HTMLInputElement>('[role="dialog"] input')!;
    await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(name, "Por nombre"); name.dispatchEvent(new Event("input", { bubbles: true })); });
    await page.click(document.querySelector('[role="dialog"] button[type="submit"]'));
    await page.click(document.querySelector('th[data-col="counterparty"] button'));
    assert.equal(page.records()[0].dataset.recordId, "sort-29");
    const surface = document.querySelector<HTMLElement>('[data-testid="records-page-preview"] > div')!;
    await page.act(async () => { surface.style.setProperty("--records-narrow", "1"); window.dispatchEvent(new Event("resize")); });
    assert.ok(document.querySelector('th[data-col="counterparty"]') === null);
    await clickText("Emisor: Z–A"); await clickText("Monto: menor primero");
    assert.equal(page.records()[0].dataset.recordId, "sort-0");
    await page.act(async () => { surface.style.setProperty("--records-narrow", "0"); window.dispatchEvent(new Event("resize")); });
    assert.equal(document.querySelector('th[data-col="gross_amount"]')?.getAttribute("aria-sort"), "ascending");
    assert.ok(document.querySelector('button[aria-label="Vistas: Por nombre"]') === null, "another sort turns the view off");
    await clickText("Vistas"); await page.click([...document.querySelectorAll('[role="dialog"] button')].find((node) => node.textContent === "Por nombre")!);
    assert.equal(document.querySelector('th[data-col="counterparty"]')?.getAttribute("aria-sort"), "ascending");
    assert.equal(page.records()[0].dataset.recordId, "sort-0"); assert.equal(footer().dataset.page, "1");
    await page.unmount();
  } finally { for (const [key, value] of Object.entries(env)) { if (value === undefined) delete process.env[key]; else process.env[key] = value; } }
});

test("amount sort stays available when changing the single currency", async () => {
  const env = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
  try {
    const items = [
      { id: "usd-small", merchant: "Small", amount: "2.00", currency: "USD", category_id: null, account_id: null, occurred_on: "2026-10-25", receipt_id: null },
      { id: "usd-large", merchant: "Large", amount: "20.00", currency: "USD", category_id: null, account_id: null, occurred_on: "2026-10-23", receipt_id: null },
      { id: "dop", merchant: "Pesos", amount: "2000.00", currency: "DOP", category_id: null, account_id: null, occurred_on: "2026-10-24", receipt_id: null },
    ];
    const page = await mount({ enabled: false, transacciones: await recordsOf(items) });
    await page.settle(() => page.records().length === 1, "default currency sorting rows");
    const amountButton = document.querySelector('th[data-col="gross_amount"] button')!;
    assert.notEqual(amountButton.getAttribute("aria-disabled"), "true");
    await page.click(amountButton);
    await page.click(document.querySelector('button[aria-label^="Moneda:"]'));
    await page.click([...document.querySelectorAll("button")].find((node) => node.textContent === "USD")!);
    assert.equal(page.records().length, 2);
    assert.equal(page.records()[0].dataset.recordId, "usd-large");
    assert.equal(document.querySelector('th[data-col="gross_amount"]')?.getAttribute("aria-sort"), "descending");
    assert.ok(document.querySelector('button[aria-label="Quitar filtro Moneda"]') === null);
    await page.unmount();
  } finally { for (const [key, value] of Object.entries(env)) { if (value === undefined) delete process.env[key]; else process.env[key] = value; } }
});

for (const enabled of [false, true]) for (const width of [1440, 390]) test(`${enabled ? "bank-matching" : "sample"} Registros opens the shared export dialog at ${width}px`, async () => {
  const page = await mount({ enabled, width });
  await page.settle(() => enabled ? page.rows().length > 0 : page.records().length > 0, "records");
  const trigger = document.querySelector('[data-testid="records-export"]'); assert.ok(trigger, "Export is available on Registros");
  const originalFetch = globalThis.fetch, requests: string[] = [];
  globalThis.fetch = (async (input) => { requests.push(String(input)); throw new Error("unexpected network request"); }) as typeof fetch;
  try {
    await page.click(trigger);
    const panel = document.querySelector('[data-testid="records-export-panel"]'); assert.ok(panel, "the production RecordsExportPanel opens");
    if (width === 390) assertDialogSheetFit();
    assert.equal(document.querySelectorAll('[role="dialog"]').length, 1); assert.equal(Boolean(document.querySelector('[data-testid="records-export-dialog"]')), width === 1440);
    assert.equal(document.querySelector<HTMLButtonElement>('[data-testid="records-export-download"]')?.disabled, true); assert.deepEqual(requests, [], "sample data never reaches a live export endpoint");
    await page.key(panel, "Escape"); await page.settle(() => !document.querySelector('[data-testid="records-export-panel"]'), "closed export"); await page.unmount();
  } finally { globalThis.fetch = originalFetch; }
});

test("the legacy records entry recovers a settled invalid workspace default through Retry", async () => {
  const page = await mount({ enabled: false, recordsDefaultCurrency: "CAD" });
  await page.settle(() => document.querySelector('[data-empty-kind="error"]') !== null, "workspace currency error");
  assert.equal(page.records().length, 0);
  page.setRecordsDefaultCurrency("DOP");
  await page.click([...document.querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!);
  await page.settle(() => page.records().length > 0, "records after rereading the workspace");
  assert.ok(document.querySelector('[data-empty-kind="error"]') === null);
  await page.unmount();
});
