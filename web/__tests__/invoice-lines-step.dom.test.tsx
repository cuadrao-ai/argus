import assert from "node:assert/strict";
import { test } from "bun:test";
import shared from "@cuadrao/shared/invoice-lines.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import type { InvoiceDraft, SavedInvoice } from "@/lib/business-invoices-api";
import { readyInvoice, savedInvoice, sentInvoice } from "./fixtures/business-invoice-fixture";
import { LINE_INPUT, held, mount, onRevisar, refusal, registerEmitirPage, unmount, type Page } from "./fixtures/invoice-emitir-page";
import { scrolledIntoView } from "./support/scrolled-into-view";

await registerEmitirPage();

const ASK = "¿Es un producto o un servicio?", MISSING = "Completa este dato.", CHOOSE = "Elige una opción.", ADD = "Agregar otro producto o servicio", DISCOUNT = "Descuento", UNIT = "Unidad de medida";
type Item = InvoiceDraft["items"][number];
const item = (n: number, more: Partial<Item> = {}): Item => ({ ...readyInvoice().items[0], id: `line-${n}`, ...more });
const OIL = item(2, { description: "Aceite de motor", quantity: "4", price: "450", classification: "goods", unit: 24 });
const draftWith = (items: Item[], more: Partial<InvoiceDraft> = {}): SavedInvoice => ({ ...sentInvoice(), data: { ...readyInvoice(), items, ...more } });
const form = () => document.querySelector<HTMLFormElement>('[data-testid="invoice-editor"] form');
const input = (field: string) => document.querySelector<HTMLInputElement>(LINE_INPUT(field));
const values = () => ["description", "quantity", "price"].map(field => input(field)?.value);
const label = (field: string) => document.querySelector(`label[for="${input(field)?.id}"]`)?.textContent;
const noteOf = (node: Element | null | undefined) => (node?.getAttribute("aria-describedby") ?? "").split(" ").filter(id => id.endsWith("-note") || !id.endsWith("-prefix")).map(id => document.getElementById(id)?.textContent).filter(Boolean).join(" ");
const notes = (...fields: string[]) => fields.map(field => noteOf(input(field)));
const question = () => form()?.querySelector('[role="group"]') ?? null;
const chip = () => form()?.querySelector<HTMLButtonElement>('button[id$="-chip"]') ?? null;
const folded = () => [...form()?.querySelectorAll('button[aria-expanded="false"]:not([id])') ?? []].map(row => row.textContent);
const lines = () => form()?.querySelectorAll("fieldset").length;
const radios = (name: string) => [...form()?.querySelectorAll(`[role="radiogroup"][aria-label="${name}"] [role="radio"]`) ?? []].map(radio => `${radio.textContent}${radio.getAttribute("aria-checked") === "true" ? " *" : ""}`);
const itbis = () => form()?.querySelector('[role="radiogroup"][aria-label="ITBIS"]') ?? null;
const unitField = () => form()?.querySelector<HTMLElement>('[role="combobox"]') ?? null;
const unitList = () => form()?.querySelector('[role="listbox"]') ?? null;
const focusIn = () => { const node = document.activeElement; return node instanceof HTMLInputElement ? node.id.split("-").at(-1) : node?.textContent; };
const sent = (page: Page) => (page.calls.findLast(call => call.route === "save")?.body.data as InvoiceDraft).items;
const key = async (page: Page, name: string, target: Element | null = document.activeElement) => { const event = new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }); await page.act(async () => { target?.dispatchEvent(event); }); await page.settle(); return event.defaultPrevented; };
const tapUnit = async (page: Page, name: string) => { const option = [...unitList()?.querySelectorAll<HTMLElement>('[role="option"]') ?? []].find(node => node.textContent === name); assert.ok(option, `missing unit ${name}`); await page.act(async () => option.click()); await page.settle(); };
const openUnits = async (page: Page) => { await page.act(async () => { unitField()?.focus(); unitField()?.click(); }); await page.settle(); };
/** Crear factura on Detalles, for a Business that has no invoice. */
async function creating(options: Parameters<typeof mount>[0] = {}) { const page = await mount({ record: null, ...options }); await page.startInvoice(); return page; }
/** A saved draft on Detalles. */
async function editing(items: Item[], more: Partial<InvoiceDraft> = {}, options: Parameters<typeof mount>[0] = {}) { const page = await mount({ record: draftWith(items, more), ...options }); await page.editDraft(); await page.click("Siguiente"); return page; }

test("the first line asks what it is, one tap answers, and the chip says it", async () => {
  const page = await creating();
  assert.deepEqual([page.heading(), focusIn(), page.has(ASK), chip()?.textContent, values()], ["Detalles", "description", true, "ITBIS 18%", ["", "1", ""]]);
  await page.click("Producto");
  assert.deepEqual([page.has(ASK), chip()?.textContent, focusIn()], [false, "Producto · ITBIS 18%", "Producto · ITBIS 18%"]);
});

test("the next invoice of the Business starts with the last answer, also when it changed in the options", async () => {
  const page = await creating();
  await page.click("Producto");
  const again = async () => { await page.click("Cerrar"); await page.click("Descartar cambios"); await page.startInvoice(); return [page.has(ASK), chip()?.textContent]; };
  assert.deepEqual(await again(), [false, "Producto · ITBIS 18%"]);
  await page.click("Producto · ITBIS 18%"); await page.click("Servicio");
  assert.deepEqual(await again(), [false, "Servicio · ITBIS 18%"]);
});

test("without an answer «Siguiente» asks for one, and the answer takes the message away", async () => {
  const page = await creating();
  await page.writeLine({ kind: null }); await page.click("Siguiente");
  assert.deepEqual([page.heading(), noteOf(question()), focusIn()], ["Detalles", CHOOSE, "Producto"]);
  await page.click("Servicio"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), page.has(CHOOSE)], ["Condiciones", false]);
});

test("an empty line says what it needs, and the first of its fields takes the focus", async () => {
  const page = await creating();
  await page.click("ITBIS 18%");
  await page.fill(LINE_INPUT("quantity"), ""); await page.click("Siguiente");
  assert.deepEqual([notes("description", "quantity", "price"), noteOf(question()), focusIn(), chip()?.getAttribute("aria-expanded")], [[MISSING, "Usa de 0.01 a 1,000.", MISSING], CHOOSE, "description", "true"], "what was open stays open");
  await page.fill(LINE_INPUT("description"), "Revisión general"); await page.click("Siguiente");
  assert.deepEqual([notes("description"), focusIn()], [[""], "quantity"]);
});

test.each([["letters", "abc", MISSING], ["zero", "0", "Escribe un monto mayor que 0."]])("a price of %s stops «Siguiente»", async (_, typed, says) => {
  const page = await creating();
  await page.writeLine({ price: typed }); await page.click("Siguiente");
  assert.deepEqual([page.heading(), notes("price"), focusIn()], ["Detalles", [says], "price"]);
});

test("a description that a send has no room for says so when the person leaves it, and keeps every letter", async () => {
  const page = await creating(), long = "x".repeat(limits.line.description_sent + 1);
  await page.writeLine({ description: "" });
  await page.act(async () => { input("description")?.focus(); input("description")?.blur(); });
  await page.fill(LINE_INPUT("description"), long);
  assert.deepEqual(notes("description"), [""], "an empty field says nothing when the person leaves it, and a field is quiet while the person types");
  await page.act(async () => { input("description")?.focus(); input("description")?.blur(); });
  assert.deepEqual([notes("description"), input("description")?.value.length], [["Usa 80 caracteres o menos."], long.length]);
  await page.click("Siguiente");
  assert.equal(page.heading(), "Detalles");
  await page.fill(LINE_INPUT("description"), long.slice(1));
  assert.deepEqual(notes("description"), [""]);
  await page.click("Siguiente");
  assert.equal(page.heading(), "Condiciones");
});

test("a rate from before that no invoice has says so under the ITBIS, and a rate of the buttons goes on", async () => {
  const page = await editing([item(1, { tax: "10" })]);
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), chip()?.getAttribute("aria-expanded"), noteOf(itbis())], ["Detalles", "true", "Usa 0, 16 o 18%."]);
  await page.click("18%"); await page.click("Siguiente");
  assert.equal(page.heading(), "Condiciones");
});

test("the price gets its cents when the person leaves it", async () => {
  const page = await creating();
  await page.writeLine({ price: "2500" });
  await page.act(async () => { input("price")?.focus(); input("price")?.blur(); });
  assert.equal(input("price")?.value, "2,500.00");
});

test("the options say the kind and the ITBIS, a product also has its unit, and the chip names each one that is not the usual", async () => {
  const page = await creating();
  await page.writeLine({ kind: "Producto" }); await page.click("Producto · ITBIS 18%");
  assert.deepEqual([chip()?.getAttribute("aria-expanded"), radios(ASK), unitField()?.textContent, radios("ITBIS")], ["true", ["Producto *", "Servicio"], "Unidad", ["18% *", "16%", "Exento"]]);
  await openUnits(page); await tapUnit(page, "Litro"); await page.click("16%");
  assert.equal(chip()?.textContent, "Producto · Litro · ITBIS 16%");
  await page.click("Exento");
  assert.deepEqual([chip()?.textContent, label("price"), radios("ITBIS")], ["Producto · Litro · Exento", "Precio", ["18%", "16%", "Exento *"]]);
  await page.click("Guardar borrador");
  assert.deepEqual(sent(page).map(({ classification, unit, tax, tax_treatment }) => [classification, unit, tax, tax_treatment]), [["goods", 24, "0", "exempt"]]);
});

test("a product that becomes a service has no unit, and gets it back as a product", async () => {
  const page = await editing([{ ...OIL, id: "line-1" }]);
  await page.click("Producto · Litro · ITBIS 18%"); await page.click("Servicio");
  assert.deepEqual([chip()?.textContent, page.has(UNIT)], ["Servicio · ITBIS 18%", false]);
  await page.click("Producto");
  assert.deepEqual([chip()?.textContent, unitField()?.textContent], ["Producto · Litro · ITBIS 18%", "Litro"]);
  await page.click("Servicio"); await page.click("Guardar borrador");
  assert.deepEqual(sent(page).map(line => [line.classification, line.unit ?? null]), [["services", null]]);
});

test("a finished line folds to one row, and the next one starts with its kind, its ITBIS and the usual unit", async () => {
  const page = await editing([{ ...OIL, id: "line-1", quantity: "3", tax: "16" }]);
  page.on("amounts", () => ({ amounts: { subtotal: "1800.00", discount: "0.00", tax: "288.00", total: "2088.00" }, line_amounts: [{ id: "line-1", net: "1800.00", tax: "288.00", total: "2088.00" }] }));
  await page.fill(LINE_INPUT("quantity"), "4"); await page.pass(0.5);
  await page.click("Producto · Litro · ITBIS 16%"); await page.click(ADD); await page.pass(0.5);
  assert.deepEqual([folded(), values(), chip()?.textContent, chip()?.getAttribute("aria-expanded"), focusIn()], [["Editar Aceite de motor4 litros × 450.001,800.00"], ["", "1", ""], "Producto · ITBIS 16%", "false", "description"]);
  assert.deepEqual(["description", "price"].map(field => noteOf(input(field))), ["", ""], "a new line says nothing before somebody asks");
});

test("an incomplete line stays open, and nothing is added", async () => {
  const page = await creating();
  await page.writeLine({ description: "" }); await page.click(ADD);
  assert.deepEqual([lines(), folded(), notes("description", "price"), focusIn()], [1, [], [MISSING, ""], "description"]);
});

test("a tap opens a folded line and folds the other one, whatever it still needs", async () => {
  const page = await editing([item(1), OIL]);
  assert.deepEqual([values()[0], folded()], ["Servicio mensual", ["Editar Aceite de motor4 litros × 450.00-"]]);
  await page.fill(LINE_INPUT("description"), "");
  await page.act(async () => form()?.querySelector<HTMLButtonElement>('button[aria-expanded="false"]:not([id])')?.click()); await page.settle();
  assert.deepEqual([values(), folded()[0]?.startsWith("Editar Producto 1"), focusIn()], [["Aceite de motor", "4", "450.00"], true, "description"]);
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), values()[0], notes("description"), focusIn()], ["Detalles", "", [MISSING], "description"], "the line that needs something opens by itself");
});

test("the bin shows with two lines, takes its line away and opens the one before", async () => {
  const page = await editing([item(1), OIL, item(3, { description: "Mano de obra" }), item(4, { description: "Filtro" })]);
  await page.act(async () => [...form()?.querySelectorAll<HTMLButtonElement>('button[aria-expanded="false"]:not([id])') ?? []].find(row => row.textContent?.includes("Filtro"))?.click()); await page.settle();
  await page.click("Quitar Filtro");
  assert.deepEqual([values()[0], lines(), folded().length, document.activeElement?.tagName, document.activeElement?.querySelector("legend")?.textContent], ["Mano de obra", 1, 2, "FIELDSET", "Mano de obra"]);
  await page.act(async () => [...form()?.querySelectorAll<HTMLButtonElement>('button[aria-expanded="false"]:not([id])') ?? []].find(row => row.textContent?.includes("Aceite"))?.click()); await page.settle();
  await page.click("Quitar Aceite de motor");
  await page.click("Quitar Servicio mensual");
  assert.deepEqual([values()[0], folded(), page.buttons("Quitar Mano de obra").length], ["Mano de obra", [], 0], "without a line before it, the next one opens; the last line stays");
  await page.click("Guardar borrador");
  assert.deepEqual(sent(page).map(line => line.id), ["line-3"]);
});

test("a discount opens with its field, and its X empties it and gives the focus back", async () => {
  const page = await creating();
  await page.writeLine(); assert.equal(input("discount") === null, true);
  await page.click(DISCOUNT);
  assert.deepEqual([focusIn(), page.buttons(DISCOUNT).length], ["discount", 0]);
  await page.fill(LINE_INPUT("discount"), "2000"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), notes("discount"), focusIn()], ["Detalles", ["El descuento no puede pasar del precio."], "discount"]);
  await page.click("Quitar descuento");
  assert.deepEqual([input("discount") === null, focusIn()], [true, DISCOUNT]);
  await page.click("Guardar borrador");
  assert.equal(sent(page)[0].discount, "");
});

test.each([["250.00", true], ["0.00", false], ["", false]])("a saved discount of «%s» shows its field: %s", async (discount, shown) => {
  await editing([item(1, { discount })]);
  assert.equal(input("discount") !== null, shown);
});

test("a row of Revisar opens its own line on its own field, and the correction goes back to Revisar", async () => {
  const page = await onRevisar({ record: draftWith([item(1), OIL]) }, given => given.on("review", (_, count) => count === 0 ? refusal(422, "invoice_not_ready", { field_errors: { "items.line-1.price": "decimal", "items.line-2.description": "provider_max_10", "items.line-2.tax": "unsupported_tax_rate" } }) : undefined));
  await page.click("Producto 2 · ITBISUsa 0, 16 o 18%.");
  assert.deepEqual([page.heading(), values()[0], notes("description"), noteOf(itbis()), focusIn()], ["Detalles", "Aceite de motor", ["Usa 10 caracteres o menos."], "Usa 0, 16 o 18%.", "18%"]);
  await page.click("16%");
  assert.deepEqual([noteOf(itbis()), itbis()?.getAttribute("aria-invalid") ?? null], ["", null], "the reason leaves with the value that it was about");
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), values()[0], focusIn()], ["Detalles", "Servicio mensual", "price"], "a reason that still holds stops the step, from the first line on");
  await page.fill(LINE_INPUT("price"), "1600"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), values()[0], focusIn()], ["Detalles", "Aceite de motor", "description"]);
  await page.fill(LINE_INPUT("description"), "Aceite"); await page.click("Siguiente");
  assert.equal(page.heading(), "Tu factura está lista");
});

test("a folded line whose ITBIS was refused opens with it on the screen", async () => {
  const page = await onRevisar({ record: draftWith([item(1), OIL]) }, given => given.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { "items.line-1.quantity": "quantity", "items.line-2.tax": "unsupported_tax_rate" } })));
  await page.click("Producto 1 · CantidadUsa de 0.01 a 1,000.");
  await page.act(async () => form()?.querySelector<HTMLButtonElement>('button[aria-expanded="false"]:not([id])')?.click()); await page.settle();
  assert.deepEqual([values()[0], chip()?.getAttribute("aria-expanded"), noteOf(itbis())], ["Aceite de motor", "true", "Usa 0, 16 o 18%."]);
});

test("a total of zero says so under the lines, where it can be corrected", async () => {
  const page = await onRevisar({}, given => given.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { items: "total" } })));
  await page.act(async () => document.querySelector<HTMLButtonElement>('[data-testid="invoice-editor"] li button')?.click()); await page.settle();
  const said = () => [...form()?.querySelectorAll('[role="alert"]') ?? []].map(node => node.textContent);
  assert.deepEqual([page.heading(), said()], ["Detalles", ["El total debe ser mayor que cero."]]);
  await page.fill(LINE_INPUT("price"), "1600");
  assert.deepEqual(said(), []);
});

test("a draft in another currency can change it where Revisar says that it has to, but not while a save runs", async () => {
  const page = await onRevisar({ record: draftWith([item(1)], { currency: "USD" }) }, given => given.on("review", (_, count) => count === 0 ? refusal(422, "invoice_not_ready", { field_errors: { currency: "foreign_currency_pending_rate" } }) : undefined)), save = held();
  const reason = "Puedes guardar este borrador. Por ahora, la emisión solo admite DOP.", picker = () => document.activeElement?.getAttribute("aria-label");
  await page.click(`Moneda${reason}`);
  assert.deepEqual([page.heading(), page.has(reason), picker()], ["Detalles", true, "Moneda: USD"]);
  await page.click("Moneda: USD"); await page.click("DOP");
  assert.deepEqual([page.has(reason), picker()], [false, "Moneda: DOP"]);
  page.on("save", () => save.answer);
  await page.click("Guardar borrador"); await page.click("Moneda: DOP"); await page.click("EUR");
  assert.equal(picker(), "Moneda: DOP");
  save.release(undefined); await page.settle();
});

test("while a save runs nothing of the line changes, nothing turns off, and the focus stays", async () => {
  const page = await editing([item(1, { classification: null }), OIL]), save = held();
  page.on("save", () => save.answer);
  const all = () => [values(), chip()?.textContent, folded(), page.has(ASK), input("discount") !== null, input("price")?.readOnly && itbis()?.getAttribute("aria-readonly") === "true", form()?.querySelector(":disabled") === null];
  await page.click("ITBIS 18%");
  await page.act(async () => input("price")?.focus());
  await page.click("Guardar borrador");
  const before = all();
  for (const name of ["Producto", DISCOUNT, "Quitar Servicio mensual", "16%", ADD]) await page.click(name);
  await page.act(async () => form()?.requestSubmit()); await page.settle();
  assert.deepEqual([all(), focusIn(), before[5], page.heading()], [before, "price", true, "Detalles"]);
  save.release(undefined); await page.settle();
});

test("a save that the server refuses opens the line and the field that it names", async () => {
  const page = await editing([item(1), OIL]);
  page.on("save", () => refusal(422, "invalid_invoice_draft", { field_errors: { "items.line-2.price": "decimal" } }));
  await page.fill(LINE_INPUT("quantity"), "2"); await page.click("Guardar borrador");
  assert.deepEqual([page.heading(), values()[0], notes("price"), focusIn()], ["Detalles", "Aceite de motor", ["Hasta 7 dígitos y 2 decimales."], "price"]);
});

test("a draft that is again what was saved goes to Revisar without another save", async () => {
  const page = await editing([item(1)]);
  await page.click("Servicio · ITBIS 18%"); await page.click("Producto"); await openUnits(page); await tapUnit(page, "Litro"); await page.click("Servicio");
  await page.click("Siguiente"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), page.calls.some(call => call.route === "save")], ["Tu factura está lista", false]);
});

test("while a save runs the list of units stays closed", async () => {
  const page = await editing([{ ...OIL, id: "line-1" }]), save = held();
  page.on("save", () => save.answer);
  await page.click("Producto · Litro · ITBIS 18%"); await page.fill(LINE_INPUT("quantity"), "5"); await page.click("Guardar borrador");
  await openUnits(page);
  assert.equal(unitList() === null, true);
  await key(page, "ArrowDown");
  assert.deepEqual([unitList() === null, unitField()?.textContent], [true, "Litro"]);
  save.release(undefined); await page.settle();
});

test("the list has the twelve units in the shared order, and a tap chooses one without moving the focus", async () => {
  const page = await editing([{ ...OIL, id: "line-1" }]);
  await page.click("Producto · Litro · ITBIS 18%"); await openUnits(page);
  const names = [...unitList()?.querySelectorAll('[role="option"]') ?? []].map(option => `${option.textContent}${option.getAttribute("aria-selected") === "true" ? " *" : ""}`);
  assert.deepEqual(names, ["Unidad", "Docena", "Caja", "Paquete", "Par", "Pieza", "Libra", "Kilogramo", "Litro *", "Galón", "Metro", "Yarda"]);
  assert.equal(names.length, shared.units.codes.length);
  assert.equal(unitList()?.querySelectorAll("[data-at]").length, 0, "a tap marks no place in the list");
  const down = new MouseEvent("mousedown", { bubbles: true, cancelable: true }); unitList()?.querySelector('[role="option"]')?.dispatchEvent(down);
  assert.equal(down.defaultPrevented, true, "a press on the list leaves the focus in the field");
  assert.deepEqual([unitField()?.getAttribute("aria-expanded"), document.getElementById(unitField()?.getAttribute("aria-labelledby") ?? "")?.textContent, unitList()?.getAttribute("aria-labelledby")], ["true", UNIT, unitField()?.getAttribute("aria-labelledby")]);
  await tapUnit(page, "Galón");
  assert.deepEqual([unitList() === null, unitField()?.textContent, document.activeElement === unitField()], [true, "Galón", true]);
});

test("the unit goes by keys: two columns, no way out of the list, and Enter or Space chooses", async () => {
  const page = await editing([{ ...OIL, id: "line-1" }]);
  const at = () => document.getElementById(unitField()?.getAttribute("aria-activedescendant") ?? "")?.textContent ?? null, marked = () => unitList()?.querySelector("[data-at]")?.textContent ?? null;
  await page.click("Producto · Litro · ITBIS 18%"); await page.act(async () => unitField()?.focus());
  assert.equal(await key(page, "ArrowDown"), true, "its own keys never scroll the form");
  assert.deepEqual([unitList() !== null, at(), marked()], [true, "Litro", "Litro"]);
  const path: (string | null)[] = [];
  for (const name of ["ArrowRight", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowUp", "Home", "ArrowLeft", "End"]) { await key(page, name); path.push(at()); }
  assert.deepEqual(path, ["Galón", "Yarda", "Yarda", "Metro", "Litro", "Unidad", "Unidad", "Yarda"]);
  assert.equal(marked(), "Yarda", "what the keys reached is marked");
  await key(page, "Enter");
  assert.deepEqual([unitList() === null, unitField()?.textContent, page.heading()], [true, "Yarda", "Detalles"], "Enter chooses and never submits the step");
  await key(page, " "); await key(page, "Home"); await key(page, " ");
  assert.deepEqual([unitList() === null, unitField()?.textContent, chip()?.textContent], [true, "Unidad", "Producto · ITBIS 18%"]);
  assert.equal(await key(page, "a"), false, "the other keys are not its own");
});

test("Escape, a tap outside and leaving the field close only the list", async () => {
  const page = await editing([{ ...OIL, id: "line-1" }]);
  await page.click("Producto · Litro · ITBIS 18%");
  const closing: [string, () => Promise<unknown>][] = [
    ["Escape", () => key(page, "Escape")],
    ["outside", () => page.act(async () => { document.querySelector('[data-testid="invoice-editor"] h3')?.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true })); })],
    ["leaving", () => page.act(async () => input("price")?.focus())],
    ["its own field", () => page.act(async () => unitField()?.click())],
  ];
  for (const [name, close] of closing) {
    await openUnits(page); assert.equal(unitList() !== null, true, name);
    await close(); await page.settle();
    assert.deepEqual([unitList() === null, unitField()?.textContent, chip()?.getAttribute("aria-expanded"), page.editorOpen()], [true, "Litro", "true", true], name);
  }
});

test("a draft from before opens with what it holds, and says in the form what it still needs", async () => {
  const page = await editing([item(1, { classification: null, tax: "0", tax_treatment: null, price: "" })], { tax_inclusion: "included", payment_type: "free" });
  assert.deepEqual([page.has(ASK), chip()?.textContent, label("price")], [true, "ITBIS", "Precio"]);
  await page.click("Siguiente");
  assert.deepEqual([notes("price"), noteOf(question()), chip()?.getAttribute("aria-expanded"), noteOf(itbis()), radios("ITBIS")], [[MISSING], CHOOSE, "true", CHOOSE, ["18%", "16%", "Exento"]]);
});

test("a taxable line at 0% from before keeps its rate and goes on", async () => {
  const page = await editing([item(1, { tax: "0" })]);
  assert.equal(chip()?.textContent, "Servicio · ITBIS 0%");
  await page.click("Servicio · ITBIS 0%");
  assert.deepEqual([radios("ITBIS"), itbis()?.querySelector('[tabindex="0"]')?.textContent], [["18%", "16%", "Exento"], "18%"], "the keyboard still reaches the choices");
  await page.click(ADD);
  assert.equal(chip()?.textContent, "Servicio · ITBIS 18%", "a new line never takes a rate that nobody can choose");
  await page.click("Quitar producto 2"); await page.click("Siguiente");
  assert.equal(page.heading(), "Condiciones");
});

test("what a tap opens comes into view, and without motion for who asks for none", async () => {
  const media = window.matchMedia, page = await editing([{ ...OIL, id: "line-1" }]);
  const seen = await scrolledIntoView(async () => {
    await page.click("Producto · Litro · ITBIS 18%");
    window.matchMedia = query => ({ ...media.call(window, query), matches: query.includes("reduced-motion") });
    try { await openUnits(page); } finally { window.matchMedia = media; }
  }, (opened, { block, behavior }) => [opened.getAttribute("role") ?? opened.id, block, behavior].join(" "));
  assert.deepEqual(seen, ["invoice-line-1-options nearest smooth", "listbox nearest auto"]);
});

test("the most lines and letters that the server takes, and no more: the button that adds a line says why it is off", async () => {
  const page = await editing(Array.from({ length: limits.invoice.lines }, (_, at) => item(at + 1)));
  const add = () => [...form()?.querySelectorAll("button") ?? []].find(button => button.textContent === ADD);
  assert.deepEqual([folded().length, add()?.disabled, noteOf(add()), input("description")?.maxLength], [limits.invoice.lines - 1, true, "Usa de 1 a 50 conceptos.", limits.line.description]);
  await page.click("Quitar Servicio mensual");
  assert.deepEqual([folded().length, add()?.disabled, noteOf(add()), page.has("Usa de 1 a 50 conceptos.")], [limits.invoice.lines - 2, false, "", false]);
});

test("a draft without lines opens and asks for the first one", async () => {
  const page = await mount({ record: { ...savedInvoice({ ...readyInvoice(), items: [] }), field_errors: {} } });
  await page.editDraft(); await page.click("Siguiente");
  assert.deepEqual([page.heading(), lines()], ["Detalles", 0]);
  await page.click(ADD);
  assert.deepEqual([values(), page.has(ASK), focusIn()], [["", "1", ""], true, "description"]);
});

test("the same step in English", async () => {
  const page = await mount({ language: "en", record: draftWith([{ ...OIL, id: "line-1" }, item(2, { description: "" })]) });
  await page.editDraft(); await page.click("Next");
  assert.deepEqual([chip()?.textContent, label("price"), folded()], ["Product · Liter · ITBIS 18%", "Price before ITBIS", ["Edit Item 21 × 1,500.00-"]]);
  await unmount();
  const first = await mount({ language: "en", record: null }); await first.startInvoice();
  await first.click("Next");
  assert.deepEqual([first.has("Is it a product or a service?"), noteOf(question()), first.buttons("Add another product or service").length], [true, "Choose an option.", 1]);
});
