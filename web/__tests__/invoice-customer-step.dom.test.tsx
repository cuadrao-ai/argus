import assert from "node:assert/strict";
import { test } from "bun:test";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import type { InvoiceDraft, SavedCustomer } from "@/lib/business-invoices-api";
import { readyInvoice, savedCustomer, savedInvoice } from "./fixtures/business-invoice-fixture";
import { held, lost, mount, onRevisar, refusal, registerEmitirPage, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

const CHOOSE = "Elige un cliente guardado o agrega uno.", HINT = "Si el cliente ya está guardado, completaremos sus datos.", OWN = "Estos datos pertenecen a esta factura. Editarlos no cambia el cliente guardado.";
const person = (n: number, name: string, data: Partial<SavedCustomer["data"]> = {}): SavedCustomer => ({ ...savedCustomer(), id: `50000000-0000-4000-8000-00000000010${n}`, data: { ...savedCustomer().data, name, ...data } });
const AURORA = person(1, "Colmado Aurora", { tax_id: "131793891", phone: "+1 809 555 0101", email: "cliente002@example.test" }), BRISA = person(2, "Taller Brisa", { email: "cliente001@example.test" }), PALMA = person(3, "Estudio Palma", { tax_id: "00102345671", address: "Av. Duarte 112" }), CAFE = person(4, "Café Horizonte", { phone: "+1 849 555 0104" }), SOL = person(5, "Librería Sol"), LUNA = person(6, "Ferretería Luna");
const EVERYONE = [AURORA, BRISA, PALMA, CAFE, SOL, LUNA];
const pageOf = (items: SavedCustomer[]) => ({ items, total: items.length, page: 1, page_size: 25 });
const search = () => document.querySelector<HTMLInputElement>("#invoice-customer-search");
const list = () => document.querySelector('[role="listbox"]');
const listOpen = () => list() !== null;
/** What the layer says around its rows. */
const said = (role: "alert" | "status") => list()?.parentElement?.querySelector(`[role="${role}"]`)?.textContent ?? null;
const rows = () => [...list()?.querySelectorAll('[role="option"]') ?? []].map(row => row.textContent);
const active = () => { const id = search()?.getAttribute("aria-activedescendant"); return id ? document.getElementById(id)?.textContent ?? null : null; };
const field = (key: string) => document.querySelector<HTMLInputElement>(`#invoice-${key}`);
const has = (...keys: string[]) => keys.map(key => field(key) !== null);
const noteOf = (node: Element | null) => (node?.getAttribute("aria-describedby") ?? "").split(" ").map(id => document.getElementById(id)?.textContent).filter(Boolean).join(" ");
const asked = (page: Page) => page.calls.filter(call => call.route === "customers").map(call => call.query.search ?? "");
/** The pause of a search is real time. */
const pause = async (page: Page) => { await page.act(async () => { await new Promise(resolve => setTimeout(resolve, 200)); }); await page.settle(); };
const choose = async (page: Page, name: string) => { const row = [...list()?.querySelectorAll<HTMLButtonElement>('[role="option"]') ?? []].find(option => option.textContent?.startsWith(name)); assert.ok(row, `missing row ${name}`); await page.act(async () => row.click()); await page.settle(); };
const key = async (page: Page, name: string, target: Element | null = search()) => { const event = new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }); await page.act(async () => { target?.dispatchEvent(event); }); await page.settle(); return event; };
/** «Siguiente», or Enter inside a field, which leaves no field. */
const submit = async (page: Page) => { await page.act(async () => document.querySelector<HTMLFormElement>('[data-testid="invoice-editor"] form')?.requestSubmit()); await page.settle(); };
async function creating(options: Parameters<typeof mount>[0] = {}, customers = EVERYONE) {
  const page = await mount({ record: null, ...options });
  page.on("customers", () => pageOf(customers));
  await page.click("Crear factura");
  return page;
}
const open = async (page: Page) => { if (!list()) await page.act(async () => search()?.click()); await page.settle(); };

test("on a computer Crear factura waits in the field with the list open, and on a phone it opens nothing by itself", async () => {
  await creating();
  assert.deepEqual([document.activeElement?.id, search()?.getAttribute("aria-expanded"), rows().length, document.body.textContent?.includes(HINT)], ["invoice-customer-search", "true", 6, false]);
});

test("on a phone the first step shows one empty field and what a saved customer gives", async () => {
  const page = await creating({ width: 390 });
  assert.deepEqual([page.focused(), listOpen(), search()?.placeholder, noteOf(search())], ["¿Para quién es esta factura?", false, "Busca o agrega un cliente", HINT]);
  assert.equal(document.querySelector('label[for="invoice-customer-search"]')?.textContent, "Cliente");
  await open(page);
  assert.equal(document.body.textContent?.includes(HINT), false, "the list takes the place of the hint");
});

test("the list names five customers with one line each, and adding one is its last row", async () => {
  await creating();
  assert.deepEqual(rows(), ["CAColmado AuroraRNC 1-31-79389-1", "TBTaller Brisacliente001@example.test", "EPEstudio PalmaCédula 001-0234567-1", "CHCafé Horizonte+1 849 555 0104", "LSLibrería SolSin RNC o cédula", "Agregar cliente"]);
  assert.equal(list()?.getAttribute("aria-label"), "Cliente");
});

test("eight letters ask the server once, and opening the field asked before them", async () => {
  const page = await creating();
  assert.deepEqual(asked(page).at(-1), "");
  const before = asked(page).length;
  for (let end = 1; end <= 8; end += 1) await page.fill("#invoice-customer-search", "Colmados".slice(0, end));
  await pause(page);
  assert.deepEqual(asked(page).slice(before), ["Colmados"]);
});

test("while a search runs the rows that fit the new text stay, and the answer takes their place", async () => {
  const page = await creating(), answer = held();
  page.on("customers", () => answer.answer);
  await page.fill("#invoice-customer-search", "cafe");
  assert.deepEqual(rows(), ["CHCafé Horizonte+1 849 555 0104", "Agregar cliente"], "accents and capitals do not matter");
  await pause(page);
  answer.release(pageOf([CAFE, LUNA])); await page.settle();
  assert.deepEqual(rows().length, 3, "the server says who fits");
});

test("a text that fits nobody yet says that it looks, so nobody adds a customer twice", async () => {
  const page = await creating({}, [AURORA]), answer = held();
  page.on("customers", () => answer.answer);
  await page.fill("#invoice-customer-search", "luna");
  assert.equal(said("status"), "Cargando...");
  assert.equal(active(), null, "Enter would add a customer that may be saved already");
  await key(page, "Enter");
  assert.deepEqual(has("name"), [false]);
  await pause(page); answer.release(pageOf([LUNA])); await page.settle();
  assert.deepEqual([rows()[0], active()], ["FLFerretería LunaSin RNC o cédula", "FLFerretería LunaSin RNC o cédula"]);
});

test("a text that fits nobody says it, and typing again after a failed search shows the new one", async () => {
  const page = await creating();
  page.on("customers", () => pageOf([])); await page.fill("#invoice-customer-search", "Zapatería"); await pause(page);
  assert.deepEqual([said("status"), rows()], ["No hay clientes que coincidan con tu búsqueda.", ["Agregar cliente"]]);
  page.on("customers", lost); await page.fill("#invoice-customer-search", "Zapaterías"); await pause(page);
  assert.equal(said("alert"), "No pudimos cargar estos datos.Reintentar");
  await page.fill("#invoice-customer-search", "Zapa");
  assert.deepEqual([said("alert"), said("status")], [null, "Cargando..."]);
});

test("a saved customer goes on to Detalles in the empty Descripción, and coming back shows its card", async () => {
  const page = await creating();
  await choose(page, "CAColmado Aurora");
  assert.deepEqual([page.heading(), document.activeElement?.id.endsWith("-description")], ["Detalles", true]);
  await page.click("Volver");
  assert.deepEqual([page.heading(), search() === null, page.focused()], ["¿Para quién es esta factura?", true, "¿Para quién es esta factura?"]);
  assert.ok(page.has("Colmado AuroraRNC 1-31-79389-1cliente002@example.test"));
  const before = asked(page).length;
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), asked(page).length], ["Detalles", before], "the card asks for nothing");
});

test("a customer with no number, email or phone still has a second line on its card", async () => {
  const page = await creating({}, [SOL, PALMA]);
  await choose(page, "LSLibrería Sol"); await page.click("Volver");
  assert.ok(page.has("Librería SolSin RNC o cédulaCambiar"));
  await page.click("Cambiar"); await choose(page, "EPEstudio Palma"); await page.click("Volver");
  assert.ok(page.has("Estudio PalmaCédula 001-0234567-1Av. Duarte 112Cambiar"));
});

test("Cambiar empties the field and opens the list, and the invoice forgets the first customer", async () => {
  const page = await creating();
  await page.fill("#invoice-customer-search", "aur"); await pause(page);
  await choose(page, "CAColmado Aurora"); await page.click("Volver");
  assert.ok(page.documentText().includes("Colmado Aurora"));
  await page.click("Cambiar");
  assert.deepEqual([document.activeElement?.id, search()?.value, rows().length], ["invoice-customer-search", "", 6]);
  assert.equal(page.documentText().includes("Colmado Aurora"), false);
});

test("the customer that was chosen reaches the draft with its id, also when the list has moved on", async () => {
  const page = await creating();
  await choose(page, "CAColmado Aurora"); await page.click("Volver");
  page.on("customers", () => pageOf([]));
  await page.click("Editar"); await page.fill("#invoice-name", "Colmado Aurora II");
  await page.click("Guardar borrador");
  const { customer_id, customer_input } = page.calls.find(call => call.route === "save")?.body.data as InvoiceDraft;
  assert.deepEqual([customer_id, customer_input.name, customer_input.tax_id], [AURORA.id, "Colmado Aurora II", "1-31-79389-1"]);
  assert.equal(page.routes().includes("customer"), false, "the saved customer stays as it was");
});

test("Editar changes the customer of this invoice only, and says it", async () => {
  const page = await creating();
  await choose(page, "TBTaller Brisa"); await page.click("Volver"); await page.click("Editar");
  assert.deepEqual([document.activeElement?.id, field("name")?.value, page.has(OWN)], ["invoice-name", "Taller Brisa", true]);
  await page.fill("#invoice-name", "Taller Brisa del Este"); await page.click("Siguiente");
  assert.equal(page.heading(), "Detalles");
  await page.click("Volver");
  assert.deepEqual([...has("name"), page.has("Taller Brisa del EsteSin RNC o cédula")], [false, true], "the form closed");
});

test("with nobody chosen Siguiente says what to do and goes back to the field", async () => {
  const page = await creating({ width: 390 });
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), noteOf(search()), search()?.getAttribute("aria-invalid"), document.activeElement?.id], ["¿Para quién es esta factura?", CHOOSE, "true", "invoice-customer-search"]);
  await page.fill("#invoice-customer-search", "a");
  assert.equal(page.has(CHOOSE), false, "the message leaves when the person answers it");
});

test("Enter with the list closed also asks for a customer, and says nothing while a save runs", async () => {
  const page = await creating(), save = held();
  await key(page, "Escape"); page.on("save", () => save.answer); await page.click("Guardar borrador");
  await submit(page);
  assert.deepEqual([page.has(CHOOSE), search()?.readOnly], [false, true]);
  save.release(undefined); await page.settle();
});

test("leaving the field closes the list", async () => {
  const page = await creating();
  await page.act(async () => page.buttons("Siguiente")[0].focus()); await page.settle();
  assert.equal(listOpen(), false);
});

test("a typed text is a search and never the customer of the invoice", async () => {
  const page = await creating();
  await page.fill("#invoice-customer-search", "aur"); await pause(page);
  assert.equal(page.documentText().includes("aur"), false);
  await page.click("Guardar borrador");
  assert.equal((page.calls.find(call => call.route === "save")?.body.data as InvoiceDraft).customer_input.name, "");
});

test("a new customer keeps the typed name and goes on in the RNC; with no name typed it starts in the name", async () => {
  const page = await creating();
  await page.fill("#invoice-customer-search", " Ferretería El Roble "); page.on("customers", () => pageOf([])); await pause(page);
  assert.deepEqual(rows(), ["Agregar cliente"]);
  await choose(page, "Agregar cliente");
  assert.deepEqual([document.activeElement?.id, field("name")?.value, page.has(OWN)], ["invoice-taxId", "Ferretería El Roble", false], "it is not saved yet, so there is no other copy");
  await page.click("Siguiente"); await page.click("Volver");
  assert.equal(field("name")?.value, "Ferretería El Roble", "coming back to a new customer shows its form");
});

for (const width of [1440, 390]) test(`the way back from the form of a new customer is the search with its text, where a saved one can be chosen (${width})`, async () => {
  const page = await creating({ width });
  await open(page); await page.fill("#invoice-customer-search", "Aurora"); page.on("customers", () => pageOf([AURORA])); await pause(page);
  await choose(page, "Agregar cliente"); await page.fill("#invoice-taxId", "131");
  await page.click("Volver");
  assert.deepEqual([page.heading(), search()?.value, ...has("name"), page.buttons("Volver").length], ["¿Para quién es esta factura?", "Aurora", false, 0]);
  assert.equal(page.focused() || document.activeElement?.id, width === 390 ? "¿Para quién es esta factura?" : "invoice-customer-search", "a phone opens no keyboard before a tap");
  await open(page); await choose(page, "CAColmado Aurora");
  assert.equal(page.heading(), "Detalles");
  await page.click("Volver"); assert.ok(page.has("Colmado AuroraRNC 1-31-79389-1")); await page.click("Siguiente");
  await page.writeLine(); await page.click("Siguiente"); await page.click("Siguiente");
  assert.deepEqual([page.routes().includes("customer"), (page.calls.find(call => call.route === "save")?.body.data as InvoiceDraft).customer_id], [false, AURORA.id], "nobody new is saved");
});

test("on a phone the way back from Detalles shows the new customer, and the next one the search", async () => {
  const page = await creating({ width: 390 });
  await open(page); await page.fill("#invoice-customer-search", "Ferretería El Roble"); page.on("customers", () => pageOf([])); await pause(page);
  await choose(page, "Agregar cliente"); await page.fill("#invoice-taxId", "131793891"); await page.click("Siguiente");
  assert.equal(page.heading(), "Detalles");
  await page.click("Volver");
  assert.deepEqual([field("name")?.value, field("taxId")?.value], ["Ferretería El Roble", "1-31-79389-1"]);
  await page.click("Volver");
  assert.deepEqual([page.heading(), search()?.value, page.buttons("Volver").length], ["¿Para quién es esta factura?", "Ferretería El Roble", 0]);
});

test("Volver after Editar shows the card with what was typed", async () => {
  const page = await creating();
  await choose(page, "TBTaller Brisa"); await page.click("Volver");
  assert.deepEqual(page.foot(), ["Guardar borrador", "Siguiente"], "the card is the start");
  await page.click("Editar"); await page.fill("#invoice-name", "Taller Brisa del Este");
  assert.deepEqual(page.foot(), ["Guardar borrador", "Volver", "Siguiente"]);
  await page.click("Volver");
  assert.deepEqual([...has("name"), page.has("Taller Brisa del EsteSin RNC o cédula"), page.focused(), page.foot()], [false, true, "¿Para quién es esta factura?", ["Guardar borrador", "Siguiente"]]);
});

test("a form that would open again has no way back: one with no name, and one that a refusal opened", async () => {
  const page = await creating();
  await choose(page, "TBTaller Brisa"); await page.click("Volver"); await page.click("Editar"); await page.fill("#invoice-name", " ");
  assert.deepEqual(page.foot(), ["Guardar borrador", "Siguiente"]);
  await page.fill("#invoice-name", "Taller Brisa");
  assert.deepEqual(page.foot(), ["Guardar borrador", "Volver", "Siguiente"]);
  page.on("save", () => refusal(422, "invoice_invalid", { field_errors: { "customer_input.email": "email" } }));
  await page.click("Volver"); await page.click("Guardar borrador");
  assert.deepEqual([noteOf(field("email")), page.foot()], ["Ingresa un correo válido.", ["Guardar borrador", "Siguiente"]]);
  await page.fill("#invoice-email", "ventas@example.test");
  assert.deepEqual(page.foot(), ["Guardar borrador", "Siguiente"], "it stays until Siguiente");
});

for (const way of ["Volver", "Siguiente"]) test(`from Revisar ${way} goes back to it, from the card and from the form`, async () => {
  const page = await onRevisar();
  await page.click("Editar cliente"); await page.click(way);
  assert.deepEqual([page.heading(), page.routes().includes("save")], ["Tu factura está lista", false], "nothing changed, so nothing is saved");
  await page.click("Editar cliente"); await page.click("Editar"); await page.fill("#invoice-name", "Cliente corregido"); await page.click(way);
  assert.deepEqual([page.heading(), (page.calls.findLast(call => call.route === "save")?.body.data as InvoiceDraft).customer_input.name], ["Tu factura está lista", "Cliente corregido"]);
});

test("Volver on Revisar goes to Condiciones, also after a pencil", async () => {
  const page = await onRevisar();
  await page.click("Editar cliente"); await page.click("Siguiente"); await page.click("Volver");
  assert.equal(page.heading(), "Condiciones");
});

test("Agregar cliente with no text asks for the name, and Siguiente says that it is missing", async () => {
  const page = await creating();
  await choose(page, "Agregar cliente");
  assert.equal(document.activeElement?.id, "invoice-name");
  await page.click("Siguiente");
  assert.deepEqual([noteOf(field("name")), document.activeElement?.id], ["Completa este dato.", "invoice-name"]);
});

test("Siguiente goes to the first field that is missing, wherever the person was", async () => {
  const page = await creating();
  await choose(page, "Agregar cliente"); await page.act(async () => field("taxId")?.focus());
  await submit(page);
  assert.deepEqual([document.activeElement?.id, noteOf(field("name"))], ["invoice-name", "Completa este dato."]);
});

test("a new customer's name that an invoice has no room for says so when the person leaves it, and Siguiente waits until it fits", async () => {
  const page = await creating(), name = "N".repeat(limits.customer.name_sent + 1);
  await choose(page, "Agregar cliente"); await page.fill("#invoice-name", name);
  assert.equal(noteOf(field("name")), "", "a field is quiet while the person types");
  await page.act(async () => { field("name")?.focus(); field("name")?.blur(); });
  assert.deepEqual([noteOf(field("name")), field("name")?.value.length], ["Usa 150 caracteres o menos.", name.length]);
  await submit(page);
  assert.deepEqual([page.heading(), document.activeElement?.id], ["¿Para quién es esta factura?", "invoice-name"]);
  await page.fill("#invoice-name", name.slice(1)); await submit(page);
  assert.equal(page.heading(), "Detalles");
});

test("Enter inside a field sends it as leaving the field does", async () => {
  const page = await creating();
  await choose(page, "Agregar cliente"); await page.fill("#invoice-name", "  Ferretería El Roble "); await page.fill("#invoice-taxId", "131793891");
  await submit(page); await page.click("Guardar borrador");
  const { name, tax_id } = (page.calls.find(call => call.route === "customer")?.body as { data: SavedCustomer["data"] }).data;
  assert.deepEqual([name, tax_id], ["Ferretería El Roble", "1-31-79389-1"]);
});

test("the contact details wait behind one button, open in the phone, and reach the saved customer", async () => {
  const page = await creating();
  await page.fill("#invoice-customer-search", "Ferretería El Roble"); page.on("customers", () => pageOf([])); await pause(page); await choose(page, "Agregar cliente");
  assert.deepEqual(has("phone", "email", "address"), [false, false, false]);
  await page.click("Contacto y dirección");
  assert.deepEqual([document.activeElement?.id, ...has("email", "address"), page.buttons("Contacto y dirección").length], ["invoice-phone", true, true, 0]);
  await page.fill("#invoice-phone", "8095550142"); await page.fill("#invoice-taxId", "131793891");
  await page.click("Guardar borrador");
  const saved = page.calls.find(call => call.route === "customer")?.body.data as SavedCustomer["data"], invoice = page.calls.find(call => call.route === "save")?.body.data as InvoiceDraft;
  assert.deepEqual([saved.name, saved.phone, saved.tax_id, invoice.customer_input.phone], ["Ferretería El Roble", "8095550142", "131793891", "8095550142"]);
});

test("a customer that has contact details shows them when its form opens", async () => {
  const page = await creating();
  await choose(page, "CAColmado Aurora"); await page.click("Volver"); await page.click("Editar");
  assert.deepEqual([field("phone")?.value, field("email")?.value, page.buttons("Contacto y dirección").length], ["+1 809 555 0101", "cliente002@example.test", 0]);
});

test("a failed search says it inside the list, asks again there, and adding still works", async () => {
  const page = await mount({ record: null });
  page.on("customers", lost);
  await page.click("Crear factura");
  assert.deepEqual([said("alert"), rows()], ["No pudimos cargar estos datos.Reintentar", ["Agregar cliente"]]);
  page.on("customers", () => pageOf([AURORA]));
  await page.click("Reintentar");
  assert.deepEqual([rows().length, said("alert"), document.activeElement?.id], [2, null, "invoice-customer-search"]);
});

test("the retry by keyboard gives the focus back to the field, so the list stays", async () => {
  const page = await mount({ record: null });
  page.on("customers", lost);
  await page.click("Crear factura");
  page.on("customers", () => pageOf([AURORA]));
  const [retry] = page.buttons("Reintentar");
  await page.act(async () => { retry.focus(); retry.click(); }); await page.settle();
  assert.deepEqual([document.activeElement?.id, rows().length], ["invoice-customer-search", 2]);
});

test("losing access while looking for a customer stops the screen", async () => {
  const page = await mount({ record: null });
  page.on("customers", () => refusal(403, "business_permission_denied"));
  await page.click("Crear factura");
  assert.equal(page.has("No tienes acceso"), true);
});

test("the keyboard goes through the list, chooses with Enter and closes only the list with Escape", async () => {
  const page = await creating();
  assert.equal(active(), null, "nothing is chosen before a key");
  await key(page, "ArrowDown");
  assert.equal(active(), rows()[0]);
  await key(page, "ArrowUp");
  assert.equal(active(), "Agregar cliente", "the list goes round");
  await key(page, "Escape");
  assert.deepEqual([listOpen(), page.editorOpen(), document.activeElement?.id], [false, true, "invoice-customer-search"]);
  await key(page, "ArrowDown"); await key(page, "ArrowDown");
  const enter = await key(page, "Enter");
  assert.deepEqual([enter.defaultPrevented, page.heading()], [true, "Detalles"]);
});

test("the row that a person moved to stays theirs when the answer brings others above it", async () => {
  const page = await creating({}, [BRISA, CAFE]), answer = held();
  page.on("customers", () => answer.answer);
  await page.fill("#invoice-customer-search", "a"); await key(page, "ArrowDown");
  assert.equal(active()?.startsWith("CHCafé"), true);
  await pause(page); answer.release(pageOf([AURORA, BRISA, CAFE])); await page.settle();
  assert.deepEqual([rows().length, active()?.startsWith("CHCafé")], [4, true]);
});

test("Volver of a step that Revisar opened checks it, as Siguiente does", async () => {
  const page = await onRevisar();
  await page.click("Editar cliente"); await page.click("Editar"); await page.fill("#invoice-name", ""); await page.click("Volver");
  assert.deepEqual([page.heading(), noteOf(field("name"))], ["¿Para quién es esta factura?", "Completa este dato."]);
});

test("another letter starts again from the first row", async () => {
  const page = await creating({}, [BRISA, CAFE]);
  await page.fill("#invoice-customer-search", "a"); await key(page, "ArrowDown");
  assert.equal(active()?.startsWith("CHCafé"), true);
  await page.fill("#invoice-customer-search", "r");
  assert.deepEqual([rows().length, active()?.startsWith("TBTaller Brisa")], [3, true]);
});

test("Enter takes the first customer that fits what was typed", async () => {
  const page = await creating();
  page.on("customers", () => pageOf([LUNA]));
  await page.fill("#invoice-customer-search", "luna"); await pause(page);
  assert.equal(active(), "FLFerretería LunaSin RNC o cédula");
  await key(page, "Enter");
  assert.equal(page.heading(), "Detalles"); assert.ok(page.documentText().includes("Ferretería Luna"));
});

test("Completar opens the customer's form in the field that the server refused", async () => {
  const page = await onRevisar({}, given => given.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { "customer_input.name": "provider_max_10", "customer_input.email": "email" } })));
  await page.click("Correo electrónicoIngresa un correo válido.");
  assert.deepEqual([page.heading(), noteOf(field("email")), document.activeElement?.id], ["¿Para quién es esta factura?", "Ingresa un correo válido.", "invoice-email"]);
  await page.fill("#invoice-email", "ventas@example.test");
  assert.equal(page.has("Ingresa un correo válido."), false);
  await page.click("Siguiente");
  assert.equal(document.activeElement?.id, "invoice-name", "the other reason still holds");
  await page.fill("#invoice-name", "Roble"); await page.click("Siguiente");
  assert.equal(page.routes().at(-1), "review", "the correction goes straight back to Revisar");
});

test("the RNC that the server refused takes the focus, not the first field with a message", async () => {
  const page = await onRevisar({}, given => given.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { "customer_input.name": "provider_max_10", "customer_input.tax_id": "tax_id" } })));
  await page.act(async () => [...document.querySelectorAll<HTMLButtonElement>('[data-testid="invoice-editor"] li button')].find(row => row.textContent?.startsWith("RNC o cédula"))?.click()); await page.settle();
  assert.equal(document.activeElement?.id, "invoice-taxId");
});

test("an archived customer keeps its card, with the reason under it and the way to change it at hand", async () => {
  const page = await onRevisar({}, given => given.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { customer_id: "archived" } })));
  const reason = "Este cliente está archivado. Elige un cliente activo para continuar.";
  await page.click(`Cliente${reason}`);
  assert.deepEqual([page.heading(), page.focused(), page.has(reason)], ["¿Para quién es esta factura?", "Cambiar", true]);
});

test("a draft that has nobody opens the search in what is missing", async () => {
  const data = { ...readyInvoice(), customer_id: null, customer_input: { name: "", email: "", tax_id: "", address: "", phone: "", notes: "" } };
  const page = await onRevisar({ record: savedInvoice(data) }, given => given.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { "customer_input.name": "required" } })));
  await page.click("Nombre o razón socialCompleta este dato.");
  assert.deepEqual([page.heading(), document.activeElement?.id, noteOf(search())], ["¿Para quién es esta factura?", "invoice-customer-search", CHOOSE]);
});

test("a draft whose customer has no name opens its form", async () => {
  const data = { ...readyInvoice(), customer_id: null, customer_input: { name: "", email: "ventas@example.test", tax_id: "", address: "", phone: "", notes: "" } };
  const page = await mount({ record: savedInvoice(data) });
  await page.editDraft();
  assert.deepEqual([page.heading(), field("name")?.value, field("email")?.value], ["¿Para quién es esta factura?", "", "ventas@example.test"]);
});

test("a customer that the server refuses on the way to Revisar opens its form in the refused field, and the correction goes on to Revisar", async () => {
  const page = await creating();
  page.on("customer", (_, count) => count === 0 ? refusal(422, "customer_invalid", { field_errors: { phone: "phone_length" } }) : undefined);
  await choose(page, "Agregar cliente"); await page.fill("#invoice-name", "Ferretería El Roble"); await page.click("Contacto y dirección"); await page.fill("#invoice-phone", "809555");
  await page.click("Siguiente"); await page.writeLine(); await page.click("Siguiente"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), document.activeElement?.id, noteOf(field("phone")), page.has("Revisa los datos señalados.")], ["¿Para quién es esta factura?", "invoice-phone", "Escribe los 10 dígitos del número, incluido el código de área.", true]);
  await page.fill("#invoice-phone", "8095550142"); await page.click("Siguiente");
  assert.deepEqual([page.routes().filter(route => route === "customer").length, page.heading()], [2, "Tu factura está lista"]);
});

test("from Revisar another customer goes straight back to Revisar", async () => {
  const page = await onRevisar({}, given => given.on("customers", () => pageOf(EVERYONE)));
  await page.click("Editar cliente"); await page.click("Cambiar"); await choose(page, "CAColmado Aurora");
  const sent = page.calls.findLast(call => call.route === "save")?.body.data as InvoiceDraft;
  assert.deepEqual([sent.customer_id, sent.customer_input.name, page.heading()], [AURORA.id, "Colmado Aurora", "Tu factura está lista"]);
});

test("Detalles that already says what is sold starts at its heading, so a phone opens no keyboard", async () => {
  const page = await mount({ record: savedInvoice(readyInvoice()) });
  await page.editDraft(); await page.click("Siguiente");
  assert.deepEqual([page.heading(), page.focused()], ["Detalles", "Detalles"]);
});

test("while a save runs the fields keep the focus and take no letters", async () => {
  const page = await creating(), save = held();
  await choose(page, "Agregar cliente"); await page.fill("#invoice-name", "Ferretería El Roble");
  page.on("customer", () => save.answer);
  await page.click("Guardar borrador");
  const name = field("name");
  assert.deepEqual([name?.readOnly, name?.disabled, Boolean(name?.closest("fieldset:disabled"))], [true, false, false]);
  save.release(undefined); await page.settle();
});

test("in English the step says the approved words", async () => {
  const page = await mount({ record: null, language: "en" });
  page.on("customers", () => pageOf([SOL]));
  await page.click("Create invoice");
  assert.deepEqual([search()?.placeholder, rows()], ["Search or add a customer", ["LSLibrería SolNo RNC or cédula", "Add customer"]]);
  await page.fill("#invoice-customer-search", "Ana"); page.on("customers", () => pageOf([])); await pause(page);
  assert.deepEqual(rows(), ["Add customer"]);
  await choose(page, "Add customer"); await page.click("Next"); await page.click("Back");
  assert.equal(page.buttons("Contact and address").length, 1);
});
