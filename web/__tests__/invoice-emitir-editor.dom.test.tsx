import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SavedInvoice } from "@/lib/business-invoices-api";
import { readyInvoice, sentInvoice } from "./fixtures/business-invoice-fixture";
import { LINE_INPUT, READER, SAYS, held, registerEmitirPage, lost, mount, onRevisar, unmount } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

/** «Total con ITBIS» at the foot of a phone. */
const total = () => document.querySelector("[data-footer-slot] strong")?.textContent;

test("an invoice that answers late never takes the place of the editor that the person opened after it", async () => {
  const page = await mount();
  const read = held(); page.on("read", () => read.answer);
  await page.openRow();
  await page.click("Crear factura");
  read.release(page.server.record); await page.settle();
  assert.equal(page.editorOpen(), true, "the new invoice keeps the screen");
});

test("a new invoice that opens after a review starts on its first step, never on the earlier review", async () => {
  const page = await onRevisar();
  await page.click("Cerrar"); await page.click("Crear factura");
  assert.deepEqual([page.editorOpen(), page.heading(), page.buttons("Emitir factura").length], [true, "¿Para quién es esta factura?", 0]);
});

test.each([["a phone", 390], ["a computer", 1440]] as const)("on %s every step starts at the top of its panel with the focus on what it says, and the tap on Emitir moves nothing", async (_, width) => {
  const page = await mount({ width }), issue = held();
  page.on("issue", () => issue.answer);
  await page.editDraft();
  const scrollBox = () => document.querySelector('[data-testid="invoice-editor"] h3')!.closest<HTMLElement>(".overflow-y-auto")!;
  const starts: [string, number][] = [];
  for (const button of ["Siguiente", "Siguiente", "Siguiente", "Volver", "Volver"]) { scrollBox().scrollTop = 320; await page.click(button); starts.push([page.focused(), scrollBox().scrollTop]); }
  assert.deepEqual(starts, [["Detalles", 0], ["Condiciones", 0], [SAYS.ready.join(""), 0], ["Condiciones", 0], ["Detalles", 0]]);
  await page.click("Siguiente"); await page.click("Siguiente");
  scrollBox().scrollTop = 480;
  await page.emitir();
  assert.deepEqual([page.buttons("Emitiendo…").length, scrollBox().scrollTop], [1, 480], "the page stays where the person tapped");
  issue.release(sentInvoice("accepted")); await page.settle();
});

test.each([["a phone", 390], ["a computer", 1440]] as const)("on %s the way back stays on Revisar and does nothing while the invoice is saved and while it goes out", async (_, width) => {
  const save = held(), issue = held(), page = await mount({ width });
  page.on("save", () => save.answer.then(() => undefined)); page.on("issue", () => issue.answer);
  await page.openRow(); await page.click("Editar detalles"); await page.fill(LINE_INPUT("quantity"), "2"); await page.click("Siguiente");
  assert.deepEqual(page.says(), SAYS.checking, "the save runs");
  await page.click("Volver");
  assert.deepEqual(page.says(), SAYS.checking);
  save.release(undefined); await page.settle();
  await page.emitir(); await page.click("Volver");
  assert.deepEqual([page.says(), page.buttons("Emitiendo…").length], [SAYS.ready, 1], "the send runs");
  issue.release(page.server.record = sentInvoice("not_sent", { diagnostic: "service_unreachable" })); await page.settle();
  await page.click("Volver");
  assert.equal(page.heading(), "Condiciones", "nothing runs any more");
});

test("the editor of a rejected invoice never shows the number that the DGII rejected, because the next send takes another", async () => {
  const page = await mount({ record: sentInvoice("rejected") });
  await page.openRow();
  assert.equal(page.title(), "E320000000001", "the open invoice keeps the number that the DGII rejected");
  await page.click("Editar");
  const named = () => [page.title(), page.documentText().includes("Borrador"), document.querySelector('[data-testid="side-drawer"]')?.textContent?.includes("E320000000001")];
  assert.deepEqual([page.heading(), ...named()], ["La DGII rechazó esta factura", "Crear factura", true, false], "Revisar shows the copy of the server under the same name");
  await page.click("Editar cliente");
  assert.deepEqual([page.heading(), ...named()], ["¿Para quién es esta factura?", "Crear factura", true, false]);
});

test("a new invoice starts with one of the first line, and a Lector gets no way to make one", async () => {
  const page = await mount({ record: null });
  await page.startInvoice();
  assert.equal(document.querySelector<HTMLInputElement>(LINE_INPUT("quantity"))?.value, "1");
  await unmount();
  const reader = await mount({ record: null, permissions: READER });
  assert.ok(reader.has("Todavía no hay facturas guardadas."));
  assert.deepEqual(["Crear factura", "Añade un cliente", "Prepara tu primera factura"].map(text => [...document.querySelectorAll("button")].filter(button => button.textContent?.includes(text)).length), [0, 0, 0]);
});

test("the amounts come from the server half a second after the last key, with the ITBIS that the person chose", async () => {
  const page = await mount({ width: 390 });
  await page.editDraft(); await page.click("Siguiente");
  assert.equal(total(), "RD$ 1,770.00", "a saved line shows the saved amount with no request");
  await page.click("Servicio · ITBIS 18%"); await page.click("Exento"); await page.click("18%");
  await page.pass(5);
  const start = page.calls.length;
  assert.equal(page.routes().includes("amounts"), false, "the choice that came back to the saved one asks for nothing");
  await page.fill(LINE_INPUT("quantity"), "2"); await page.click("16%");
  await page.pass(0.4);
  assert.deepEqual([page.routes(start), total()], [[], "RD$ 1,770.00"], "nothing is asked before half a second, and the last amounts stay");
  await page.pass(0.1);
  assert.deepEqual(page.routes(start), ["amounts"]);
  assert.deepEqual([page.calls.at(-1)?.body.tax_inclusion, (page.calls.at(-1)?.body.items as SavedInvoice["data"]["items"]).map(({ quantity, tax, tax_treatment }) => [quantity, tax, tax_treatment])], ["excluded", [["2", "16", "taxable"]]]);
  assert.equal(total(), "RD$ 3,540.00");
  page.on("amounts", lost);
  await page.fill(LINE_INPUT("quantity"), "3");
  await page.pass(0.5);
  assert.equal(total(), "-", "a failed answer never leaves an old amount for new data");
});

test("beside the form the invoice shows the line before ITBIS as the server gives it", async () => {
  const page = await mount();
  await page.editDraft(); await page.click("Siguiente");
  await page.fill(LINE_INPUT("quantity"), "2"); await page.pass(0.5);
  assert.deepEqual(["3,000.00", "RD$ 3,540.00"].map(amount => page.documentText().includes(amount)), [true, true]);
});

test("Exento on a line that had no ITBIS choice asks for the amounts again", async () => {
  const older = readyInvoice(), page = await mount({ record: { ...sentInvoice(), data: { ...older, items: [{ ...older.items[0], tax: "0", tax_treatment: null }] }, amounts: null, line_amounts: [] } });
  await page.editDraft(); await page.click("Siguiente"); await page.pass(5);
  const start = page.calls.length;
  await page.click("Servicio · ITBIS"); await page.click("Exento"); await page.pass(0.5);
  assert.deepEqual(page.routes(start), ["amounts"]);
});

test("an older amounts answer is cut when a key follows, and never shows over the newer one", async () => {
  const page = await mount({ width: 390 });
  await page.editDraft(); await page.click("Siguiente");
  const older = held(), amounts = (net: string, sum: string) => ({ amounts: { subtotal: net, discount: "0.00", tax: "0.00", total: sum }, line_amounts: [{ id: "line-1", net, total: sum }] });
  page.on("amounts", (_, count) => count === 0 ? older.answer : amounts("4500.00", "5310.00"));
  await page.fill(LINE_INPUT("quantity"), "2"); await page.pass(0.5);
  await page.fill(LINE_INPUT("quantity"), "3"); await page.pass(0.5);
  const asked = page.calls.filter(call => call.route === "amounts");
  assert.deepEqual([asked.map(call => call.cut()), total()], [[true, false], "RD$ 5,310.00"], "one request in flight: the older one is cut");
  older.release(amounts("3000.00", "3540.00")); await page.settle();
  assert.equal(total(), "RD$ 5,310.00", "the late answer changes nothing");
});

test("no amounts are asked on Revisar or after the tap, also when a key came just before", async () => {
  const page = await mount();
  await page.editDraft(); await page.click("Siguiente");
  const start = page.calls.length, save = held();
  page.on("save", (body, count) => count === 0 ? save.answer.then(() => undefined) : undefined);
  await page.fill(LINE_INPUT("quantity"), "2");
  await page.click("Siguiente"); await page.click("Siguiente");
  await page.pass(5);
  assert.deepEqual(page.routes(start), ["save"], "the key that came just before Revisar asks for no amounts, also while the save is open");
  save.release(undefined); await page.settle();
  assert.equal(page.heading(), "Tu factura está lista");
  await page.pass(5); await page.click("Emitir factura"); await page.pass(5);
  assert.deepEqual(page.routes(start).filter(route => route !== "list"), ["save", "review", "issue"]);
});

test("a new invoice asks for no amounts until a number of a line changes", async () => {
  const page = await mount({ record: null });
  await page.startInvoice();
  await page.fill(LINE_INPUT("description"), "Servicio mensual"); await page.pass(5);
  assert.equal(page.routes().includes("amounts"), false);
  await page.fill(LINE_INPUT("price"), "1500"); await page.pass(0.5);
  assert.equal(page.routes().filter(route => route === "amounts").length, 1);
});

test("a customer typed in the editor is created once, however many times the invoice goes to Revisar", async () => {
  const page = await mount({ record: null });
  await page.click("Crear factura");
  await page.fill("#invoice-customer-search", "Ferretería Nueva"); await page.settle();
  await page.act(async () => document.querySelector<HTMLButtonElement>('[role="listbox"] [role="option"]:last-of-type')?.click()); await page.settle();
  await page.click("Siguiente");
  await page.writeLine();
  await page.click("Siguiente"); await page.click("Siguiente");
  assert.equal(page.heading(), "Tu factura está lista");
  const posted = () => page.calls.filter(call => call.route === "customer").length;
  assert.deepEqual([posted(), page.routes().filter(route => route === "save").length, (page.calls.find(call => call.route === "save")?.body.data as SavedInvoice["data"]).customer_id], [1, 1, "60000000-0000-4000-8000-000000000006"]);
  await page.click("Volver"); await page.click("Siguiente");
  await page.click("Volver"); await page.click("Volver"); await page.fill(LINE_INPUT("description"), "Servicio de diciembre"); await page.click("Siguiente"); await page.click("Siguiente");
  await page.emitir();
  assert.deepEqual([posted(), page.routes().filter(route => route === "save").length, page.badge()?.[0]], [1, 2, "Emitida"]);
});
