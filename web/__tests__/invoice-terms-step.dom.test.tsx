import assert from "node:assert/strict";
import { test } from "bun:test";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import type { InvoiceDraft, SavedInvoice } from "@/lib/business-invoices-api";
import { readyInvoice, savedCustomer, sentInvoice } from "./fixtures/business-invoice-fixture";
import { held, mount, onRevisar, refusal, registerEmitirPage, teardownWith, unmount, type Page } from "./fixtures/invoice-emitir-page";
import { translate } from "./support/i18n-instance";
import { scrolledIntoView } from "./support/scrolled-into-view";

await registerEmitirPage();

// The clock of the tests stands on 31 Oct 2026.
const TODAY = "2026-10-31", MISSING = "Completa este dato.", CHOOSE = "Elige una opción.", BAD_ID = "Ingresa un RNC de 9 dígitos o una cédula de 11. Puedes usar guiones.", EARLY = "Usa la fecha de emisión o una posterior.";
const NO_ROOM = "La nota, las condiciones y las instrucciones de pago suman más de 250 caracteres. Acórtalas.", ROOM = limits.invoice.printed_note_sent;
const TYPE = "Tipo de comprobante", PAY = "Pago", DUE = "Vence en", PRICES = "Precios e ITBIS", DATE = "Fecha", INCOME = "Tipo de ingreso", HOW = "Instrucciones de pago", NOTE = "Nota para el cliente", OTHER = "Otra fecha";
const draftWith = (more: Partial<InvoiceDraft> = {}): SavedInvoice => ({ ...sentInvoice(), data: { ...readyInvoice(), issued_on: TODAY, due_on: TODAY, ...more } });
const NUMBERED = { ...savedCustomer(), data: { ...savedCustomer().data, tax_id: "131793891" } };

const form = () => document.querySelector<HTMLFormElement>('[data-testid="invoice-editor"] form');
const noteOf = (node: Element | null | undefined) => (node?.getAttribute("aria-describedby") ?? "").split(" ").map(id => document.getElementById(id)?.textContent).filter(Boolean).join(" ");
const choice = (name: string) => form()?.querySelector(`[role="radiogroup"][aria-label="${name}"]`) ?? null;
const answers = (name: string) => [...choice(name)?.querySelectorAll('[role="radio"]') ?? []].map(radio => `${radio.textContent}${radio.getAttribute("aria-checked") === "true" ? " *" : ""}`);
const incomes = () => [...choice(INCOME)?.querySelectorAll("label") ?? []].map(label => `${label.textContent}${label.querySelector("input")?.checked ? " *" : ""}`);
const taxId = () => document.querySelector<HTMLInputElement>("#invoice-taxId");
const rowButtons = () => [...form()?.querySelectorAll<HTMLButtonElement>("button[aria-expanded]") ?? []];
/** The quiet rows: the name and what the row says. */
const rows = () => rowButtons().map(row => [...row.querySelectorAll("span")].map(part => part.textContent));
const valueOf = (name: string) => rows().find(([label]) => label === name)?.[1];
const opened = () => rowButtons().filter(row => row.getAttribute("aria-expanded") === "true").map(row => row.querySelector("span")?.textContent);
const tapRow = async (page: Page, name: string) => { const row = rowButtons().find(node => node.querySelector("span")?.textContent === name); assert.ok(row, `missing row ${name}`); await page.act(async () => { row.focus(); row.click(); }); await page.settle(); };
const grid = () => form()?.querySelector('[role="grid"]') ?? null;
const month = () => document.getElementById(grid()?.getAttribute("aria-labelledby") ?? "")?.textContent ?? null;
const day = (iso: string) => form()?.querySelector<HTMLButtonElement>(`[data-day="${iso}"]`) ?? null;
const off = (...days: string[]) => days.map(iso => day(iso)?.disabled);
const tapDay = async (page: Page, iso: string) => { const found = day(iso); assert.ok(found, `missing day ${iso}`); await page.act(async () => { found.focus(); found.click(); }); await page.settle(); };
const text = () => form()?.querySelector("textarea") ?? null;
const write = async (page: Page, value: string) => { const area = text(); assert.ok(area, "missing text"); await page.act(async () => { Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(area, value); area.dispatchEvent(new Event("input", { bubbles: true })); }); };
const tapIncome = async (page: Page, name: string) => { const label = [...choice(INCOME)?.querySelectorAll("label") ?? []].find(node => node.textContent === name); assert.ok(label, `missing type of income ${name}`); await page.act(async () => label.click()); await page.settle(); };
const key = async (page: Page, name: string, target: Element | null = document.activeElement) => { const event = new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }); await page.act(async () => { target?.dispatchEvent(event); }); await page.settle(); return event.defaultPrevented; };
/** Where the focus is: the name of a quiet row, the chosen answer, the day, or the field. */
const focus = () => { const node = document.activeElement; return node?.getAttribute("data-day") ?? (node?.hasAttribute("aria-expanded") ? node.querySelector("span")?.textContent : node?.id || node?.textContent); };
const sent = (page: Page) => page.calls.findLast(call => call.route === "save")?.body.data as InvoiceDraft;
/** Crear factura on Condiciones, for a Business that has no invoice. */
async function creating(options: Parameters<typeof mount>[0] = {}, before?: (page: Page) => void) {
  const page = await mount({ record: null, ...options }); before?.(page);
  await page.startInvoice(); await page.writeLine({ kind: options.language === "en" ? "Service" : "Servicio" }); await page.click(options.language === "en" ? "Next" : "Siguiente");
  return page;
}
/** A saved draft on Condiciones, as «Volver» of Revisar shows it. */
async function editing(more: Partial<InvoiceDraft> = {}, options: Parameters<typeof mount>[0] = {}) { const page = await mount({ record: draftWith(more), ...options }); await page.openRow(); await page.click("Volver"); return page; }

test("a new invoice starts with the usual answers and asks for nothing else", async () => {
  const page = await creating();
  assert.deepEqual([page.heading(), answers(TYPE), noteOf(choice(TYPE)), answers(PAY)], ["Condiciones", ["Consumo *", "Crédito fiscal"], "El cliente no la usa para sus impuestos.", ["Al contado *", "A crédito"]]);
  assert.deepEqual(rows(), [[DATE, "Hoy, 31 Oct 2026"], [INCOME, "Ingresos por operaciones"], [HOW, "Agregar"], [NOTE, "Agregar"]]);
  assert.deepEqual([choice(DUE), choice(PRICES), taxId(), grid(), text()].map(Boolean), [false, false, false, false, false]);
  await page.click("Siguiente");
  const { document_type, payment_type, income_type, tax_inclusion, issued_on, due_on } = sent(page);
  assert.deepEqual([page.heading(), document_type, payment_type, income_type, tax_inclusion, issued_on, due_on], ["Tu factura está lista", "E32", "cash", 1, "excluded", TODAY, ""]);
});

test("Crédito fiscal asks for the number that the customer does not have, and goes on with it", async () => {
  const page = await creating();
  await page.click("Crédito fiscal");
  assert.deepEqual([answers(TYPE), noteOf(choice(TYPE)), document.querySelector('label[for="invoice-taxId"]')?.textContent, taxId()?.required], [["Consumo", "Crédito fiscal *"], "El cliente la usa para sus impuestos.", "RNC o cédula del cliente", true]);
  assert.equal(noteOf(taxId()), "", "nothing is wrong before the person had her turn");
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), noteOf(taxId()), focus(), page.routes().includes("save")], ["Condiciones", MISSING, "invoice-taxId", false]);
  await page.fill("#invoice-taxId", "131"); await page.click("Siguiente");
  assert.deepEqual([noteOf(taxId()), page.routes().includes("save")], [BAD_ID, false]);
  await page.fill("#invoice-taxId", "131793891");
  assert.deepEqual([taxId()?.value, noteOf(taxId())], ["131793891", ""], "the question stays when the number is whole");
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).document_type, sent(page).customer_input.tax_id], ["Tu factura está lista", "E31", "1-31-79389-1"]);
});

test("a customer that has its number is not asked for it", async () => {
  const page = await creating({}, given => given.on("customers", () => ({ items: [NUMBERED], total: 1, page: 1, page_size: 25 })));
  await page.click("Crédito fiscal");
  assert.equal(taxId() === null, true);
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).document_type, sent(page).customer_input.tax_id], ["Tu factura está lista", "E31", "1-31-79389-1"]);
});

test.each([["half a number leaves with its question", "131", ""], ["a whole number stays in the invoice", "131793891", "1-31-79389-1"]])("back to Consumo %s", async (_, typed, kept) => {
  const page = await creating();
  await page.click("Crédito fiscal"); await page.click("Siguiente"); await page.fill("#invoice-taxId", typed); await page.click("Consumo");
  assert.equal(taxId() === null, true);
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).document_type, sent(page).customer_input.tax_id], ["Tu factura está lista", "E32", kept]);
});

test("a new question starts without the message of the last one", async () => {
  const page = await creating();
  await page.click("Crédito fiscal"); await page.click("Siguiente");
  assert.equal(noteOf(taxId()), MISSING);
  await page.click("Consumo"); await page.click("Crédito fiscal");
  assert.equal(noteOf(taxId()), "");
});

test("a consumer invoice asks for the number when the server says that it needs it, with the server's own amount", async () => {
  const says = "Las facturas de consumo de RD$ 321,000.00 o más llevan el RNC o la cédula del cliente.";
  const page = await onRevisar({ record: draftWith() }, given => given.on("review", (_, count) => count ? undefined : refusal(422, "invoice_not_ready", { field_errors: { "customer_input.tax_id": "required_from_321000" } })));
  await page.click(`RNC o cédula del cliente${says}`);
  assert.deepEqual([page.heading(), answers(TYPE), noteOf(taxId()), focus()], ["Condiciones", ["Consumo *", "Crédito fiscal"], says, "invoice-taxId"]);
  await page.fill("#invoice-taxId", "00101234567"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).customer_input.tax_id], ["Tu factura está lista", "001-0123456-7"]);
});

test("a credit starts at 15 days, says its date, and keeps the answer when the person looks at the other payment", async () => {
  const page = await creating();
  await page.click("A crédito");
  assert.deepEqual([answers(DUE), noteOf(choice(DUE))], [["7 días", "15 días *", "30 días", OTHER], "Vence el 15 Nov 2026"]);
  await page.click("7 días");
  assert.equal(noteOf(choice(DUE)), "Vence el 7 Nov 2026");
  await page.click("Al contado");
  assert.equal(choice(DUE) === null, true);
  await page.click("A crédito");
  assert.deepEqual([answers(DUE), noteOf(choice(DUE))], [["7 días *", "15 días", "30 días", OTHER], "Vence el 7 Nov 2026"]);
  await page.click("Siguiente");
  assert.deepEqual([sent(page).payment_type, sent(page).due_on], ["credit", "2026-11-07"]);
});

test("the days follow the date of the invoice, and a date of its own stays", async () => {
  const page = await creating();
  await page.click("A crédito"); await tapRow(page, DATE); await tapDay(page, "2026-10-11");
  assert.deepEqual([valueOf(DATE), noteOf(choice(DUE))], ["11 Oct 2026", "Vence el 26 Oct 2026"]);
  await page.click(OTHER); await tapDay(page, "2026-10-26");
  assert.deepEqual([answers(DUE).at(-1), noteOf(choice(DUE))], [`${OTHER} *`, "Vence el 26 Oct 2026"], "it is the person's own date, also when it is 15 days away");
  await tapRow(page, DATE); await tapDay(page, "2026-10-20");
  assert.deepEqual([answers(DUE).at(-1), noteOf(choice(DUE))], [`${OTHER} *`, "Vence el 26 Oct 2026"]);
  await tapRow(page, DATE); await tapDay(page, "2026-10-30");
  assert.equal(noteOf(choice(DUE)), EARLY, "a due date before the invoice says so at once");
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), page.routes().includes("save"), focus()], ["Condiciones", false, OTHER]);
  await page.click(OTHER);
  assert.deepEqual([month(), off("2026-10-29", "2026-10-30")], ["octubre de 2026", [true, false]]);
  await page.click(OTHER); await page.click("30 días"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).issued_on, sent(page).due_on], ["Tu factura está lista", "2026-10-30", "2026-11-29"]);
});

test("Otra fecha opens the month of the due date, with the days before the invoice turned off, and a day closes it", async () => {
  const page = await creating();
  await page.click("A crédito"); await page.click("30 días"); await page.click(OTHER);
  assert.deepEqual([answers(DUE).at(-1), noteOf(choice(DUE)), month(), day("2026-11-30")?.closest("td")?.getAttribute("aria-selected")], [`${OTHER} *`, "Vence el 30 Nov 2026", "noviembre de 2026", "true"], "it starts on the date that was there");
  await page.click("Mes anterior");
  assert.deepEqual([month(), off("2026-10-30", "2026-10-31"), day("2026-10-31")?.tabIndex], ["octubre de 2026", [true, false], 0], "Tab reaches the first day that can be chosen");
  await page.click(OTHER);
  assert.equal(grid() === null, true, "a second tap closes it");
  await page.click(OTHER); await page.click("Mes siguiente"); await tapDay(page, "2026-12-24");
  assert.deepEqual([grid() === null, noteOf(choice(DUE)), focus()], [true, "Vence el 24 Dic 2026", OTHER]);
  await page.click(OTHER); await page.click("7 días");
  assert.deepEqual([grid() === null, noteOf(choice(DUE))], [true, "Vence el 7 Nov 2026"], "some days close it too");
});

test("the date goes up to today by finger and by keyboard, and a day closes its row", async () => {
  const page = await creating();
  await tapRow(page, DATE);
  assert.deepEqual([opened(), month(), focus(), off("2026-10-30", TODAY)], [[DATE], "octubre de 2026", DATE, [false, false]]);
  assert.equal(document.getElementById(grid()?.getAttribute("aria-labelledby") ?? "")?.getAttribute("aria-live"), "polite", "a new month is heard");
  await page.act(async () => day(TODAY)?.focus()); await key(page, "ArrowRight");
  assert.equal(focus(), TODAY);
  await key(page, "ArrowUp");
  assert.equal(focus(), "2026-10-24");
  await page.click("Mes siguiente");
  assert.deepEqual([month(), off("2026-11-01", "2026-11-30")], ["noviembre de 2026", [true, true]]);
  await page.click("Mes anterior"); await tapDay(page, "2026-10-30");
  assert.deepEqual([opened(), valueOf(DATE), focus()], [[], "30 Oct 2026", DATE]);
  await page.click("Siguiente");
  assert.deepEqual([sent(page).issued_on, sent(page).due_on], ["2026-10-30", ""], "an invoice that is paid at once has no due date");
});

test("a tap answers the type of income and closes its row, and the arrow keys only choose", async () => {
  const page = await creating();
  await tapRow(page, INCOME);
  assert.deepEqual(incomes(), ["Ingresos por operaciones *", "Ingresos financieros", "Ingresos extraordinarios", "Ingresos por arrendamientos", "Venta de activo depreciable", "Otros ingresos"]);
  await tapIncome(page, "Ingresos financieros");
  assert.deepEqual([opened(), valueOf(INCOME), focus()], [[], "Ingresos financieros", INCOME]);
  await tapRow(page, INCOME);
  const last = [...choice(INCOME)?.querySelectorAll("input") ?? []].at(-1); assert.ok(last);
  // A browser clicks the radio that an arrow key reaches.
  await page.act(async () => { last.focus(); last.click(); });
  assert.deepEqual([opened(), valueOf(INCOME)], [[INCOME], "Otros ingresos"]);
  assert.equal(await key(page, "Enter"), true, "Enter does not send the form");
  assert.deepEqual([page.heading(), opened(), focus()], ["Condiciones", [], INCOME]);
  await page.click("Siguiente");
  assert.equal(sent(page).income_type, 6);
});

test("the two texts open in place, one at a time, and their rows say what they hold", async () => {
  const page = await creating();
  await tapRow(page, HOW);
  assert.deepEqual([opened(), text()?.getAttribute("aria-label"), text()?.placeholder, text()?.maxLength, focus()], [[HOW], HOW, "Explica cómo pueden pagarte", limits.invoice.instructions, HOW], "the keyboard of a phone waits for the text");
  await write(page, "  Transferencia al banco ");
  assert.equal(valueOf(HOW), "Transferencia al banco");
  await tapRow(page, NOTE);
  assert.deepEqual([opened(), text()?.placeholder, text()?.value], [[NOTE], "Añade un mensaje para tu cliente", ""]);
  await write(page, "Gracias"); await tapRow(page, NOTE);
  assert.deepEqual([opened(), valueOf(NOTE)], [[], "Gracias"]);
  await tapRow(page, NOTE); await write(page, "   ");
  assert.equal(valueOf(NOTE), "Agregar", "spaces are not a note");
  await page.click("Siguiente");
  assert.equal(sent(page).instructions, "  Transferencia al banco ");
});

test("the due date's month and the rows take turns", async () => {
  const page = await creating();
  await page.click("A crédito"); await page.click(OTHER); await tapRow(page, DATE);
  assert.deepEqual([opened(), form()?.querySelectorAll('[role="grid"]').length, month()], [[DATE], 1, "octubre de 2026"]);
  await page.click(OTHER);
  assert.deepEqual([opened(), form()?.querySelectorAll('[role="grid"]').length, month()], [[], 1, "noviembre de 2026"]);
});

test("a row of Revisar opens its own row here with the reason, and the answer goes back to Revisar", async () => {
  const refused = { issued_on: "date", income_type: "required" };
  const page = await onRevisar({ record: draftWith({ issued_on: "", due_on: "", income_type: null }) }, given => given.on("review", (_, count) => count ? undefined : refusal(422, "invoice_not_ready", { field_errors: refused })));
  await page.click(`${INCOME}${CHOOSE}`);
  assert.deepEqual([page.heading(), opened(), valueOf(INCOME), noteOf(choice(INCOME)), choice(INCOME)?.contains(document.activeElement)], ["Condiciones", [INCOME], "Agregar", CHOOSE, true]);
  await tapIncome(page, "Otros ingresos"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), opened(), valueOf(DATE), month(), focus()], ["Condiciones", [DATE], "Agregar", "octubre de 2026", TODAY], "the other reason still holds");
  assert.ok(page.has(MISSING));
  await tapDay(page, "2026-10-30"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).income_type, sent(page).issued_on, sent(page).due_on], ["Tu factura está lista", 6, "2026-10-30", ""]);
});

test("a date that is missing opens its month on the day of today", async () => {
  const page = await onRevisar({ record: draftWith({ issued_on: "", due_on: "", payment_type: null }) }, given => given.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { payment_type: "required", issued_on: "date" } })));
  await page.click(`${DATE}${MISSING}`);
  assert.deepEqual([opened(), month(), focus(), page.has(MISSING), noteOf(choice(PAY))], [[DATE], "octubre de 2026", TODAY, true, CHOOSE], "the row that the person tapped comes first");
});

test("texts that are too long together name both rows, and a shorter one lets the person go on", async () => {
  const says = "La nota, las condiciones y las instrucciones de pago suman más de 250 caracteres. Acórtalas.";
  const page = await onRevisar({ record: draftWith({ instructions: "Transferencia", notes: "Gracias" }) }, given => given.on("review", (_, count) => count ? undefined : refusal(422, "invoice_not_ready", { field_errors: { notes: "provider_combined_max_250", instructions: "provider_combined_max_250" } })));
  await page.click(`${NOTE}${says}`);
  assert.deepEqual([opened(), noteOf(text()), text()?.value, focus()], [[NOTE], says, "Gracias", "invoice-notes"]);
  await write(page, "Ok");
  assert.equal(page.has(says), false);
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).notes], ["Tu factura está lista", "Ok"]);
});

test("a due date that the server refuses is marked at its question, and another answer clears it", async () => {
  const page = await onRevisar({ record: draftWith({ payment_type: "credit", issued_on: "2026-10-20", due_on: "2026-09-10" }) }, given => given.on("review", (_, count) => count ? undefined : refusal(422, "invoice_not_ready", { field_errors: { due_on: "due_date" } })));
  await page.click(`${DUE}${EARLY}`);
  assert.deepEqual([answers(DUE).at(-1), noteOf(choice(DUE)), focus()], [`${OTHER} *`, EARLY, OTHER]);
  await page.click(OTHER);
  assert.deepEqual([month(), off("2026-10-19", "2026-10-20")], ["octubre de 2026", [true, false]], "the month opens where a day can be chosen");
  await page.click("15 días"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).due_on], ["Tu factura está lista", "2026-11-04"]);
});

test("a reason that only the server knows stops «Siguiente» until its answer changes", async () => {
  const says = "Este dato se guardó, pero no se admite para emitir esta factura.";
  const page = await onRevisar({ record: draftWith() }, given => given.on("review", (_, count) => count ? undefined : refusal(422, "invoice_not_ready", { field_errors: { payment_type: "a_reason_from_tomorrow" } })));
  await page.click(`${PAY}${says}`); await page.click("Siguiente");
  assert.deepEqual([page.heading(), noteOf(choice(PAY)), choice(PAY)?.contains(document.activeElement)], ["Condiciones", says, true]);
  await page.click("A crédito"); await page.click("Siguiente");
  assert.equal(page.heading(), "Tu factura está lista");
});

test("a saved credit comes back with its days, or as a date of its own", async () => {
  await editing({ payment_type: "credit", due_on: "2026-11-30" });
  assert.deepEqual([answers(DUE)[2], noteOf(choice(DUE))], ["30 días *", "Vence el 30 Nov 2026"]);
  await unmount();
  await editing({ payment_type: "credit", due_on: "2026-11-29" });
  assert.deepEqual([answers(DUE).at(-1), noteOf(choice(DUE))], [`${OTHER} *`, "Vence el 29 Nov 2026"]);
});

test("a credit from before without dates opens, and its days count from the date that the person chooses", async () => {
  const page = await editing({ payment_type: "credit", issued_on: "", due_on: "" });
  assert.deepEqual([answers(DUE), noteOf(choice(DUE))], [["7 días", "15 días", "30 días", OTHER], ""]);
  await page.click("Siguiente");
  assert.deepEqual([noteOf(choice(DUE)), opened(), focus()], [CHOOSE, [DATE], "7 días"]);
  await page.click("7 días"); await tapRow(page, DATE); await tapDay(page, "2026-10-20");
  assert.equal(noteOf(choice(DUE)), "Vence el 27 Oct 2026");
});

test("a draft from before that was paid at once has no due date to show or to save, and its credit starts at the usual days", async () => {
  const page = await editing({ issued_on: "2026-10-20", due_on: "2026-10-10" });
  assert.equal(choice(DUE) === null, true);
  await page.click("A crédito");
  assert.deepEqual([answers(DUE), noteOf(choice(DUE))], [["7 días", "15 días *", "30 días", OTHER], "Vence el 4 Nov 2026"], "the date that the draft kept is not read");
  await page.click("Al contado"); await page.click("Guardar borrador");
  assert.deepEqual([sent(page).payment_type, sent(page).due_on], ["cash", ""]);
});

test("a draft from before that kept the due date of an invoice paid at once is still the saved one, so Siguiente saves nothing", async () => {
  const page = await editing({ issued_on: "2026-10-20", due_on: "2026-10-20" }), before = page.calls.length;
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), page.routes(before).includes("save")], ["Tu factura está lista", false]);
});

test.each([[true, "2026-10-20"], [false, ""]])("with the practice example %s, an invoice that goes back to paid at once is due on «%s»", async (example, due) => {
  const { act, useState } = await import("react"), { createRoot } = await import("react-dom/client"), { I18nextProvider } = await import("react-i18next");
  const { default: InvoiceTermsStep } = await import("@/components/business-app/invoicing/InvoiceTermsStep");
  const { newInvoice } = await import("@/components/business-app/invoicing/invoice-preview-model");
  const i18n = await translate("es-419"), sentDue: string[] = [];
  function Step() {
    const [invoice, setInvoice] = useState({ ...newInvoice("one", "M-001"), issuedOn: "2026-10-20", dueOn: "2026-10-20" });
    return <InvoiceTermsStep id="terms" invoice={invoice} example={example} locked={false} needsTaxId={false} field={null} reported={() => null} onChange={setInvoice} onNext={next => { sentDue.push(next.dueOn); }} />;
  }
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  teardownWith(async () => { await act(async () => root.unmount()); host.remove(); });
  await act(async () => root.render(<I18nextProvider i18n={i18n}><Step /></I18nextProvider>));
  for (const name of ["A crédito", "Al contado"]) await act(async () => [...host.querySelectorAll<HTMLElement>('[role="radio"]')].find(radio => radio.textContent === name)?.click());
  await act(async () => host.querySelector("form")?.requestSubmit());
  assert.deepEqual(sentDue, [due]);
});

test("a text that the printed note has no room for says so at once in its row, keeps every letter, and Siguiente waits until it fits", async () => {
  const page = await creating();
  await tapRow(page, NOTE); await write(page, "n".repeat(ROOM + 1));
  assert.deepEqual([noteOf(text()), text()?.value.length], [NO_ROOM, ROOM + 1]);
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), opened(), page.routes().includes("save")], ["Condiciones", [NOTE], false]);
  await write(page, "n".repeat(ROOM));
  assert.equal(page.has(NO_ROOM), false);
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), sent(page).notes.length], ["Tu factura está lista", ROOM]);
});

test("two texts share the room of the printed note with the blank line between them, and each row says when they pass it", async () => {
  const half = (ROOM - 2) / 2, page = await editing({ notes: "n".repeat(half), instructions: "i".repeat(half) });
  await tapRow(page, HOW);
  assert.equal(noteOf(text()), "", "together they fill the note");
  await write(page, "i".repeat(half + 1));
  assert.equal(noteOf(text()), NO_ROOM);
  await tapRow(page, NOTE);
  assert.equal(noteOf(text()), NO_ROOM, "the other text can make the room too");
  await write(page, "n".repeat(half - 1));
  assert.equal(page.has(NO_ROOM), false);
});

test.each([
  ["a free invoice", { payment_type: "free" as const }, PAY, "Este dato se guardó, pero no se admite para emitir esta factura.", "Al contado"],
  ["no payment", { payment_type: null }, PAY, CHOOSE, "Al contado"],
  ["prices with ITBIS", { tax_inclusion: "included" as const }, PRICES, "Puedes guardar esta selección. La emisión con ITBIS incluido aún no está disponible.", "ITBIS no incluido"],
  ["no answer about prices", { tax_inclusion: null }, PRICES, CHOOSE, "ITBIS no incluido"],
])("a draft from before with %s opens, says it where it can be corrected, and goes on after one tap", async (_, more, question, says, answer) => {
  const page = await editing(more);
  assert.deepEqual([answers(question).length, page.has(says)], [2, says.includes("ITBIS incluido")], "only what the answer means is there before the person had her turn");
  await page.click("Siguiente");
  assert.deepEqual([page.heading(), noteOf(choice(question)), choice(question)?.contains(document.activeElement)], ["Condiciones", says, true]);
  await page.click(answer);
  assert.deepEqual([answers(question)[0], page.has(says)], [`${answer} *`, false], "the question stays, so the person sees her answer");
  await page.click("Siguiente");
  assert.equal(page.heading(), "Tu factura está lista");
});

test("the first answer that is missing takes the focus, in the order of the page", async () => {
  const page = await editing({ payment_type: null, income_type: null, tax_inclusion: null });
  await page.click("Siguiente");
  assert.deepEqual([choice(PAY)?.contains(document.activeElement), noteOf(choice(PRICES)), opened(), noteOf(choice(INCOME))], [true, CHOOSE, [INCOME], CHOOSE]);
  await page.click("Al contado"); await page.click("ITBIS no incluido"); await page.click("Siguiente");
  assert.equal(choice(INCOME)?.contains(document.activeElement), true);
});

test("the old text «Condiciones» shows only in a draft that has one", async () => {
  const page = await editing({ terms: "30 días" });
  assert.deepEqual(rows().at(-1), ["Condiciones", "30 días"]);
  await tapRow(page, "Condiciones"); await write(page, "");
  assert.deepEqual(rows().at(-1), ["Condiciones", "Agregar"], "it stays while the person is here");
  await page.click("Siguiente"); await page.click("Volver");
  assert.deepEqual([sent(page).terms, rows().at(-1)], ["", [NOTE, "Agregar"]]);
});

test("while a save runs nothing changes, nothing turns off, and the focus stays", async () => {
  const page = await editing({ document_type: "E31", payment_type: "credit", due_on: "2026-11-15" }), save = held();
  page.on("save", () => save.answer);
  await page.fill("#invoice-taxId", "131793891"); await tapRow(page, INCOME);
  const state = () => [answers(TYPE), answers(PAY), answers(DUE), rows(), incomes(), opened(), taxId()?.value], before = state();
  await page.click("Guardar borrador");
  await page.act(async () => choice(INCOME)?.querySelector("input")?.focus());
  for (const name of ["Consumo", "Al contado", "30 días", OTHER]) await page.click(name);
  await tapIncome(page, "Otros ingresos"); await page.fill("#invoice-taxId", "1");
  assert.deepEqual(state(), before);
  assert.deepEqual([taxId()?.readOnly, form()?.querySelectorAll(":disabled").length, choice(INCOME)?.contains(document.activeElement)], [true, 0, true]);
  save.release(page.server.record); await page.settle();
});

test.each([["the date of the invoice", DATE, "2026-10-20"], ["the due date", OTHER, "2026-11-20"]])("a day of %s that is tapped while a save runs changes nothing", async (_, name, iso) => {
  const page = await editing({ payment_type: "credit", due_on: "2026-11-15" }), save = held();
  page.on("save", () => save.answer);
  await page.click("7 días"); await page.click("A crédito");
  if (name === DATE) await tapRow(page, DATE); else await page.click(name);
  await page.click("Guardar borrador"); await tapDay(page, iso);
  assert.deepEqual([valueOf(DATE), noteOf(choice(DUE)), grid() !== null, focus()], ["Hoy, 31 Oct 2026", "Vence el 7 Nov 2026", true, iso]);
  save.release(page.server.record); await page.settle();
});

test("a text takes no letters while a save runs", async () => {
  const page = await editing({ notes: "Gracias" }), save = held();
  page.on("save", () => save.answer);
  await page.click("Crédito fiscal"); await tapRow(page, NOTE); await page.click("Guardar borrador"); await write(page, "Otra");
  assert.deepEqual([text()?.readOnly, text()?.value], [true, "Gracias"]);
  save.release(page.server.record); await page.settle();
});

test("a number that the server refuses for a new customer says so at its field, also when it was typed without hyphens", async () => {
  const page = await mount({ record: null });
  await page.click("Crear factura"); await page.fill("#invoice-customer-search", "Ferretería El Roble");
  await page.act(async () => [...document.querySelectorAll<HTMLElement>('[role="option"]')].at(-1)?.click()); await page.settle();
  await page.click("Siguiente"); await page.writeLine(); await page.click("Siguiente"); await page.click("Crédito fiscal");
  page.on("customer", () => refusal(422, "business_request_invalid", { field_errors: { tax_id: "tax_id" } }));
  await page.fill("#invoice-taxId", "131793891"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), taxId()?.value, noteOf(taxId()), focus()], ["Condiciones", "1-31-79389-1", BAD_ID, "invoice-taxId"]);
});

test("what a tap opens comes into view", async () => {
  const page = await creating(), seen = await scrolledIntoView(async () => { await tapRow(page, NOTE); await page.click("A crédito"); await page.click(OTHER); },
    (opened, { block }) => `${opened.querySelector('[role="grid"]') ? "month" : opened.querySelector("textarea") ? "text" : opened.id} ${block}`);
  assert.deepEqual(seen, ["text nearest", "month nearest"]);
});

test("the same step in English", async () => {
  const page = await creating({ language: "en" });
  assert.deepEqual([page.heading(), answers("Document type"), noteOf(choice("Document type")), answers("Payment")], ["Terms", ["Consumer *", "Tax credit"], "The customer doesn't use it for taxes.", ["Paid now *", "On credit"]]);
  assert.deepEqual(rows(), [["Date", "Today, Oct 31, 2026"], ["Income type", "Operating income"], ["Payment instructions", "Add"], ["Note to customer", "Add"]]);
  await page.click("Tax credit"); await page.click("On credit");
  assert.deepEqual([noteOf(choice("Document type")), document.querySelector('label[for="invoice-taxId"]')?.textContent, answers("Due in"), noteOf(choice("Due in"))], ["The customer uses it for taxes.", "Customer's RNC or cédula", ["7 days", "15 days *", "30 days", "Other date"], "Due Nov 15, 2026"]);
});
