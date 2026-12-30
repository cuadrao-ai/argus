import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SavedInvoice, SendState } from "@/lib/business-invoices-api";
import { another, invoicePage, sentInvoice } from "./fixtures/business-invoice-fixture";
import { READER, held, teardownWith, refusal, registerEmitirPage, mount, readableAmounts, unmount, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

test("hiding amounts hides every amount of an invoice: in the list, on Revisar, beside the form and in the open invoice", async () => {
  const page = await mount({ billed: [["DOP", "1770.00"]] });
  assert.deepEqual(readableAmounts(), [], "the list");
  await page.openRow();
  assert.ok(page.documentText().includes("1 × 1,500.00"));
  assert.deepEqual(readableAmounts(), [], "Revisar");
  await page.click("Editar detalles");
  assert.deepEqual(readableAmounts(), [], "beside the form");
  await page.click("Siguiente"); await page.emitir();
  assert.deepEqual([page.badge()?.[0], readableAmounts()], ["Emitida", []], "the open invoice");
});

test.each<[SendState | null, string, string]>([[null, "Borrador", "neutral"], ["sending", "En proceso", "neutral"], ["waiting", "En proceso", "neutral"], ["unknown", "Sin respuesta", "caution"], ["accepted", "Emitida", "approved"], ["accepted_conditional", "Emitida", "approved"], ["rejected", "Rechazada", "attention"], ["not_sent", "Borrador", "neutral"]])("an invoice whose send is %s says %s in the list and when it is open", async (state, word, tone) => {
  const page = await mount({ record: sentInvoice(state), permissions: READER });
  assert.equal(page.rowBadge(), word);
  await page.openRow();
  assert.deepEqual(page.badge(), [word, tone]);
});

const EACH_STATE = () => ({ record: sentInvoice("waiting"), others: [another(sentInvoice("rejected"), 2), another(sentInvoice("unknown"), 3), another(sentInvoice(), 4), another(sentInvoice("accepted"), 5), another(sentInvoice("accepted_conditional"), 6)] });
const words = () => [...document.querySelectorAll("tbody tr td:last-child")].map(cell => cell.textContent);

test("four tabs, and each holds what its name says: «En proceso» is a word on its row and never a tab", async () => {
  const page = await mount(EACH_STATE());
  assert.deepEqual(page.tabs(), ["Todas", "Por resolver 2", "Borradores 1", "Emitidas 2"]);
  assert.deepEqual(words(), ["En proceso", "Rechazada", "Sin respuesta", "Borrador", "Emitida", "Emitida"]);
  for (const [tab, held] of [["Por resolver", ["Rechazada", "Sin respuesta"]], ["Borradores", ["Borrador"]], ["Emitidas", ["Emitida", "Emitida"]]] as const) {
    await page.tab(tab);
    assert.deepEqual([page.chosenTab()?.startsWith(tab), words()], [true, [...held]]);
    assert.deepEqual(page.tabs(), ["Todas", "Por resolver 2", "Borradores 1", "Emitidas 2"], "the counts are for every tab");
  }
});

test("«Por resolver» shows only while it holds an invoice, and «Borradores» and «Emitidas» always", async () => {
  const page = await mount({ record: sentInvoice("waiting") });
  assert.deepEqual(page.tabs(), ["Todas", "Borradores 0", "Emitidas 0"]);
});

test("when the last one to resolve is solved its tab leaves, and the list goes back to «Todas» with the invoice still open", async () => {
  const page = await mount({ record: sentInvoice("unknown"), others: [another(sentInvoice(), 2)] });
  await page.tab("Por resolver");
  assert.deepEqual([page.chosenTab(), words()], ["Por resolver 1", ["Sin respuesta"]]);
  await page.openRow();
  page.server.record = sentInvoice("accepted");
  await page.pass(5);
  assert.deepEqual([page.tabs(), page.chosenTab(), words()], [["Todas", "Borradores 1", "Emitidas 1"], "Todas", ["Emitida", "Borrador"]]);
  assert.equal(page.badge()?.[0], "Emitida");
});

test("a tab that leaves while it has the keyboard gives it to «Todas»", async () => {
  const page = await mount({ record: sentInvoice("unknown") });
  page.server.record = sentInvoice("accepted");
  await page.tab("Por resolver");
  assert.deepEqual([page.chosenTab(), page.focused()], ["Todas", "Todas"]);
});

test("the counts are for the dates: another tab or a search keeps them, and other dates wait for the server", async () => {
  const page = await mount(EACH_STATE()), counted = ["Todas", "Por resolver 2", "Borradores 1", "Emitidas 2"];
  page.on("list", () => held().answer);
  await page.tab("Emitidas"); assert.deepEqual(page.tabs(), counted);
  await page.fill('input[type="search"]', "Taller"); assert.deepEqual(page.tabs(), counted);
  await page.click("Todas las fechas"); await page.click("Este mes"); await page.click("Confirmar período");
  assert.deepEqual(page.tabs(), ["Todas", "Por resolver -", "Borradores -", "Emitidas -"]);
});

test.each([["start", 1, -1], ["end", 0, -2]])("the counts wait for the server when only the %s of the dates moves", async (_, first, last) => {
  const page = await mount(EACH_STATE());
  await page.click("Todas las fechas"); await page.click("Este mes"); await page.click("Confirmar período");
  assert.deepEqual(page.tabs(), ["Todas", "Por resolver 2", "Borradores 1", "Emitidas 2"]);
  page.on("list", () => held().answer);
  await page.click("Este mes");
  const month = [...document.querySelectorAll<HTMLButtonElement>('[data-testid="range-picker"] section:first-of-type [data-day]')];
  for (const day of [first, last]) await page.act(async () => month.at(day)!.click());
  await page.click("Confirmar período");
  assert.deepEqual(page.tabs(), ["Todas", "Por resolver -", "Borradores -", "Emitidas -"]);
});

const pause = (page: Awaited<ReturnType<typeof mount>>) => page.act(async () => { await new Promise(resolve => setTimeout(resolve, 170)); });

test.each([["Facturas", "list"], ["Clientes", "customers"]] as const)("in %s a search asks once, after a pause, and the rows stay while it waits", async (section, route) => {
  const page = await mount();
  if (section === "Clientes") await page.click(section);
  const asked = () => page.calls.filter(call => call.route === route).map(call => call.query.search ?? ""), from = asked().length, rows = page.table();
  assert.equal(rows.length, 1);
  for (const typed of ["T", "Ta", "Tal"]) await page.fill('input[type="search"]', typed);
  assert.deepEqual(asked().slice(from), [], "a letter alone asks for nothing");
  assert.deepEqual(page.table(), rows);
  await pause(page);
  assert.deepEqual(asked().slice(from), ["Tal"]);
});

test("while a search waits, the line under the rows still counts the rows on screen", async () => {
  const page = await mount(), line = () => [...document.querySelectorAll("span, p")].find(node => /^\d+–\d+ de \d+ facturas$/.test(node.textContent ?? ""))?.textContent;
  page.on("list", () => ({ ...invoicePage([sentInvoice()]), total: 30 }));
  await page.tab("Borradores"); await page.tab("Todas");
  await page.act(async () => document.querySelector<HTMLButtonElement>('button[aria-label="Página siguiente"]')!.click()); await page.settle();
  assert.equal(line(), "26–30 de 30 facturas");
  page.on("list", () => invoicePage([]));
  await page.fill('input[type="search"]', "Tal");
  assert.equal(line(), "26–30 de 30 facturas");
  await pause(page);
  assert.equal(line(), undefined);
});

test("only typing waits: a tab asks at once with what is typed, and an empty search asks at once", async () => {
  const page = await mount(EACH_STATE()), from = page.calls.length, asked = () => page.calls.slice(from).map(({ query }) => [query.stage, query.search ?? ""]);
  await page.fill('input[type="search"]', "Tal"); await page.tab("Borradores");
  assert.deepEqual(asked(), [["draft", "Tal"]]);
  await page.fill('input[type="search"]', "");
  assert.deepEqual(asked(), [["draft", "Tal"], ["draft", ""]]);
  await pause(page);
  assert.equal(asked().length, 2, "nothing asks again after the pause");
});

test("where cards take the place of the table, the options hold only the order", async () => {
  const page = await mount(), toggle = () => page.act(async () => document.querySelector<HTMLButtonElement>('button[aria-label="Opciones de vista"]')!.click());
  const choices = () => [...document.querySelectorAll('[role="dialog"][aria-label="Opciones de vista"] :is([role="radio"], label)')].map(node => node.textContent);
  await toggle();
  assert.deepEqual(choices(), ["Altura de filas", "Ordenar", "Compacto", "Normal", "Amplio"]);
  await toggle();
  document.querySelector<HTMLElement>('[role="tabpanel"]')!.style.setProperty("--cards", "1");
  await toggle();
  assert.deepEqual(choices(), ["Recientes", "Antiguas"]);
});

const credit = (data = sentInvoice().data) => ({ ...data, payment_type: "credit" as const, due_on: "2027-01-21" });

test("a row says the number, the customer, its day, when it is due, the total and the status", async () => {
  const page = await mount({ record: sentInvoice("accepted"), others: [another(sentInvoice("accepted", { number: "E310000006000" }), 2, credit()), another(sentInvoice(), 3), another(sentInvoice(), 4, { payment_type: null, customer_input: { ...sentInvoice().data.customer_input, name: "" } })] });
  assert.deepEqual([...document.querySelectorAll("thead th")].map(cell => cell.textContent), ["Factura", "Cliente", "Fecha", "Vence", "Total (RD$)", "Estado"]);
  assert.deepEqual(page.table(), [
    ["E320000000001", "Taller sintético", "25 Dic 2026", "-", "1,770.00", "Emitida"],
    ["E310000006000", "Taller sintético", "25 Dic 2026", "21 Ene 2027", "1,770.00", "Emitida"],
    ["-", "Taller sintético", "25 Dic 2026", "-", "1,770.00", "Borrador"],
    ["-", "-", "25 Dic 2026", "-", "1,770.00", "Borrador"],
  ]);
  assert.deepEqual([...document.querySelectorAll("tbody button")].map(row => row.getAttribute("aria-label")), [null, null, "Borrador · 27 Oct 2026", "Borrador · 27 Oct 2026"], "a draft has no number, so its row has a name");
});

test("a rejected invoice that is being corrected keeps on its row what the DGII rejected, and its form has the correction", async () => {
  const corrected = { ...credit(), currency: "USD" as const, issued_on: "2026-11-02", customer_input: { ...sentInvoice().data.customer_input, name: "Otro cliente" } };
  const record = { ...sentInvoice("rejected"), data: corrected, amounts: { subtotal: "10.00", discount: "0.00", tax: "1.80", total: "11.80" } };
  const page = await mount({ record });
  assert.deepEqual(page.table(), [["E320000000001", "Taller sintético", "25 Dic 2026", "-", "1,770.00", "Rechazada"]]);
  await page.openRow(); await page.click("Editar"); await page.click("Editar detalles");
  assert.equal(page.documentText().includes("Otro cliente"), true, "the form opens the saved draft");
  await unmount();
  const phone = await mount({ width: 390, record });
  assert.deepEqual(phone.cards(), [["Taller sintético", "RD$ 1,770.00", "Rechazada", "25 Dic 2026"]]);
});

test("the list asks for every currency, a new invoice offers none, and a draft in another one keeps its own until the person changes it", async () => {
  const pickers = () => document.querySelectorAll('button[aria-label^="Moneda"]').length;
  const page = await mount({ record: another(sentInvoice(), 1, { currency: "USD" }), others: [another(sentInvoice(), 2, { currency: "EUR" }), another(sentInvoice(), 3)] });
  assert.equal("currency" in page.calls[0].query, false);
  assert.deepEqual(page.table().map(row => row[4]), ["US$ 1,770.00", "€ 1,770.00", "1,770.00"], "a row that is not in pesos writes its currency");
  await page.editDraft(); await page.click("Siguiente");
  assert.equal(page.documentText().includes("US$ 1,770.00"), true);
  assert.equal(pickers(), 1);
  await page.click("Guardar borrador");
  assert.equal((page.calls.find(call => call.method === "PUT")?.body as { data: SavedInvoice["data"] }).data.currency, "USD");
  await page.click("Cerrar"); await page.startInvoice();
  assert.deepEqual([page.heading(), pickers()], ["Detalles", 0]);
});

test("on a phone the button to create is beside the name of the page, and a card says its amount with the currency", async () => {
  const page = await mount({ width: 390, record: sentInvoice("accepted"), others: [another(sentInvoice(), 2, { ...credit(), currency: "USD" })] });
  const create = page.buttons("Crear factura");
  assert.equal(create.length, 1);
  assert.equal(create[0].parentElement?.querySelector("h2")?.textContent, "Facturación");
  assert.deepEqual(page.cards(), [["Taller sintético", "RD$ 1,770.00", "Emitida", "25 Dic 2026"], ["Taller sintético", "US$ 1,770.00", "Borrador", "25 Dic 2026"]]);
});

test("on a computer the button to create is at the end of the toolbar, before the options", async () => {
  const page = await mount();
  const create = page.buttons("Crear factura");
  assert.equal(create.length, 1);
  assert.equal(create[0].nextElementSibling?.getAttribute("aria-label"), "Opciones de vista");
});

test.each([1440, 390])("at %d px a Lector reads the list and has no button to create", async width => {
  const page = await mount({ width, permissions: READER });
  assert.deepEqual([page.buttons("Crear factura").length, document.querySelectorAll("tbody tr").length], [0, 1]);
});

test("a Business with no invoices has one button to create, in the message, and no line that counts nothing", async () => {
  const page = await mount({ record: null });
  assert.deepEqual([page.buttons("Crear factura").length, page.has("Crea tu primera factura"), page.has("0–0 de 0 facturas")], [1, true, false]);
  await page.tab("Borradores");
  assert.deepEqual([page.has("No hay facturas con estos filtros"), page.has("0–0 de 0 facturas")], [true, false], "a tab with nothing says so, once");
});

test("a phone shows the dates only while they filter, so no filter is out of sight", async () => {
  const phone = () => page.act(async () => page.resize(390)), dates = () => document.querySelector("button > svg.lucide-calendar-days")?.parentElement?.textContent ?? null;
  const page = await mount();
  assert.equal(dates(), "Todas las fechas");
  await phone();
  assert.equal(dates(), null);
  await page.act(async () => page.resize(1440));
  await page.click("Todas las fechas"); await page.click("Este mes"); await page.click("Confirmar período");
  await phone();
  assert.equal(dates(), "Este mes");
});

test("closing an invoice gives the keyboard back to its row", async () => {
  const page = await mount({ others: [another(sentInvoice("accepted"), 2)] });
  const row = [...document.querySelectorAll<HTMLButtonElement>("tbody tr td:first-child button")][1];
  await page.act(async () => { row.focus(); row.click(); }); await page.settle();
  assert.equal(page.title(), "E320000000001");
  await page.act(async () => document.querySelector<HTMLButtonElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]')!.click()); await page.settle();
  assert.ok(document.activeElement === row, "the focus is on the row that was open");
});

/** As from the keyboard: the button has the focus when it acts. */
const byKey = async (page: Page, name: string) => { const [button] = page.buttons(name); assert.ok(button, `missing button ${name}`); await page.act(async () => { button.focus(); button.click(); }); await page.settle(); };

test("the first invoice of a Business takes the keyboard to its row, because the button that opened the form left with its message", async () => {
  const page = await mount({ record: null });
  await byKey(page, "Crear factura"); await page.act(async () => document.querySelector<HTMLButtonElement>('[role="option"]')!.click()); await page.settle();
  await byKey(page, "Guardar borrador");
  assert.deepEqual([page.editorOpen(), page.table().length], [false, 1]);
  assert.equal(document.activeElement?.closest("[data-row]")?.getAttribute("data-row"), page.server.record?.id);
});

test("the first invoice of a Business that closes on Revisar gives the keyboard to its row too", async () => {
  const page = await mount({ record: null });
  await byKey(page, "Crear factura"); await page.act(async () => document.querySelector<HTMLButtonElement>('[role="option"]')!.click()); await page.settle();
  await page.writeLine(); await page.click("Siguiente"); await page.click("Siguiente");
  assert.equal(page.buttons("Emitir factura").length, 1);
  await page.act(async () => document.querySelector<HTMLButtonElement>('[role="dialog"] button[aria-label="Cerrar"]:not([tabindex="-1"])')!.click()); await page.settle();
  assert.deepEqual([page.editorOpen(), document.activeElement?.closest("[data-row]")?.getAttribute("data-row")], [false, page.server.record?.id]);
});

test.each<[string, () => unknown]>([["Limpiar filtros", () => invoicePage([])], ["Reintentar", () => refusal(503, "unavailable")]])("«%s» leaves with its message, and the keyboard stays in the list", async (name, answer) => {
  const page = await mount();
  page.on("list", answer);
  await page.click("Todas las fechas"); await page.click("Este mes"); await page.click("Confirmar período");
  page.on("list", () => undefined);
  await byKey(page, name);
  assert.deepEqual([page.buttons(name).length, page.table().length], [0, 1]);
  assert.ok(document.activeElement?.closest('[role="tabpanel"]'), "in the list, and not lost");
});

test("the list never takes the keyboard back from a person who left it while the row is still there", async () => {
  const page = await mount(), row = document.querySelector<HTMLButtonElement>("tbody tr td:first-child button")!;
  await page.act(async () => { row.focus(); row.blur(); });
  await page.act(async () => page.resize(390)); await page.settle();
  assert.ok(document.activeElement === document.body, "the list was drawn again and left the focus where it was");
});

test("a real invoice shows only the amounts of the server, also when its lines add up to something else", async () => {
  const page = await mount({ record: { ...sentInvoice(), amounts: { subtotal: "10.00", discount: "1.00", tax: "2.00", total: "11.00" }, line_amounts: [{ id: "line-1", net: "9.00", total: "11.00" }] } });
  const added = ["1,770.00", "270.00"], shows = (place: string, text: string, amounts: string[]) => {
    for (const amount of amounts) assert.ok(text.includes(amount), `${place} shows ${amount}`);
    for (const sum of added) assert.equal(text.includes(sum), false, `${place} never adds up ${sum}`);
  };
  shows("the list", page.table()[0].join(" "), ["11.00"]);
  await page.openRow(); await page.click("Editar detalles");
  shows("the paper beside the form", page.documentText(), ["9.00", "RD$ 11.00"]);
  shows("Detalles", document.querySelector('[data-testid="invoice-editor"]')?.textContent ?? "", ["RD$ 11.00"]);
});

test.each([1, 2, 3])("with sums in %i currencies the list has no card and no section for one, and never Programadas", async count => {
  const page = await mount({ record: sentInvoice("accepted"), billed: ([["DOP", "1770.00"], ["USD", "250.00"], ["EUR", "90.00"]] as [string, string][]).slice(0, count) });
  assert.ok(document.querySelector('[data-testid="invoice-results-summary"]') === null, "no section for the cards");
  assert.deepEqual([...document.querySelectorAll('[data-testid="connected-invoicing-workspace"] [data-segment]')].map(node => node.textContent), ["Facturas", "Clientes"]);
  for (const hidden of ["Facturado", "Cobrado", "Por cobrar", "Programadas", "Ver las 3 monedas"]) assert.equal(page.has(hidden), false, `«${hidden}» is hidden`);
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
  const { I18nextProvider } = await import("react-i18next"), { translate } = await import("./support/i18n-instance");
  const { loadedLater } = await import("@/components/business-app/invoicing/InvoiceWorkspaceEntry");
  const i18n = await translate("es-419");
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
