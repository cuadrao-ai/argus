import assert from "node:assert/strict";
import { test } from "bun:test";
import { sentInvoice } from "./fixtures/business-invoice-fixture";
import { LINE_INPUT, held, lost, mount, refusal, registerEmitirPage, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

const DESCRIPTION = '[data-testid="invoice-editor"] input[id$="-description"]';
const editor = () => document.querySelector<HTMLElement>('[data-testid="invoice-editor"]')!;
const named = (button: Element) => button.getAttribute("aria-label") ?? button.textContent?.trim();
const panel = () => editor().closest('[role="dialog"]')!;
/** What the foot holds, from left to right. */
const foot = () => [...panel().querySelectorAll('[data-footer-slot] > *')].map(part => part.textContent?.trim());
const line = () => { const bar = panel().querySelector('[role="progressbar"]')!; return [bar.getAttribute("aria-valuetext"), bar.querySelectorAll("[data-passed]").length]; };
const paperBeside = () => panel().querySelector('aside[aria-label="Vista previa"] [data-testid="invoice-paper"]') !== null;
const typable = () => [...editor().querySelectorAll<HTMLInputElement>("input, textarea")].filter(field => !field.readOnly && !field.disabled && !field.closest("fieldset[disabled]"));
const question = () => document.querySelector<HTMLElement>('[role="alertdialog"]');
async function answer(page: Page, name: string) {
  const button = [...question()?.querySelectorAll("button") ?? []].find(node => named(node) === name);
  assert.ok(button, `the question has no «${name}»`);
  await page.act(async () => button.click()); await page.settle();
}
async function closePanel(page: Page) { const button = [...panel().querySelectorAll("button")].find(node => named(node) === "Cerrar")!; await page.act(async () => button.click()); await page.settle(); }
async function editDraft(options: Parameters<typeof mount>[0] = {}) {
  const page = await mount(options);
  await page.editDraft();
  return page;
}

test("the panel is «Crear factura» with nothing under it, and its line says the step to a screen reader", async () => {
  const page = await editDraft();
  const title = panel().querySelector("h2")!;
  assert.deepEqual([title.textContent, title.nextElementSibling === null], ["Crear factura", true]);
  const steps = [line()];
  for (let step = 0; step < 3; step += 1) { await page.click("Siguiente"); steps.push(line()); }
  assert.deepEqual(steps, [["Paso 1 de 4: Cliente", 1], ["Paso 2 de 4: Detalles", 2], ["Paso 3 de 4: Condiciones", 3], ["Paso 4 de 4: Revisar", 4]]);
});

test("on a computer the foot keeps «Guardar borrador» apart from the way back and the way on, and Revisar has only the way back", async () => {
  const page = await editDraft();
  const feet = [foot()];
  for (let step = 0; step < 3; step += 1) { await page.click("Siguiente"); feet.push(foot()); }
  assert.deepEqual(feet, [["Guardar borrador", "Siguiente"], ["Guardar borrador", "Volver", "Siguiente"], ["Guardar borrador", "Volver", "Siguiente"], ["Volver"]]);
  assert.deepEqual(page.green(), ["Emitir factura"], "the one green button of Revisar is under its heading");
});

test("on a phone the foot has the total and one button, and the way back is beside the title", async () => {
  const page = await editDraft({ width: 390 });
  const back = () => [...panel().querySelectorAll("button")].filter(button => named(button) === "Volver").length;
  const seen = [[...foot(), back()]];
  for (let step = 0; step < 3; step += 1) { await page.click("Siguiente"); seen.push([...foot(), back()]); }
  assert.deepEqual(seen, [["Siguiente", 0], ["Total con ITBISRD$ 1,770.00", "Siguiente", 1], ["Total con ITBISRD$ 1,770.00", "Siguiente", 1], ["Total con ITBISRD$ 1,770.00", "Emitir factura", 1]]);
  assert.equal(page.buttons("Guardar borrador").length, 0, "on a phone the draft is kept from the question that closes");
});

test("the total of the foot is hidden with the other amounts, and says «-» while nobody knows it", async () => {
  const page = await editDraft({ width: 390 });
  await page.click("Siguiente");
  assert.ok(panel().querySelector("[data-footer-slot] .cuadrao-amount"), "«Ocultar montos» covers the total");
  page.on("amounts", lost);
  await page.fill(LINE_INPUT("quantity"), "3"); await page.pass(0.5);
  assert.deepEqual(foot(), ["Total con ITBIS-", "Siguiente"]);
});

test("the invoice is beside the form, and under Revisar when the panel is small", async () => {
  const page = await editDraft();
  assert.equal(paperBeside(), true);
  const small = [...panel().querySelectorAll("button")].find(button => named(button) === "Reducir editor")!;
  await page.act(async () => small.click());
  assert.equal(panel().querySelectorAll('[data-testid="invoice-paper"]').length, 0, "a small panel keeps the room for the form");
  for (let step = 0; step < 3; step += 1) await page.click("Siguiente");
  assert.deepEqual([paperBeside(), panel().querySelectorAll('[data-testid="invoice-paper"]').length], [false, 1]);
});

test("an editor with no change closes at once", async () => {
  const page = await editDraft();
  await closePanel(page);
  assert.deepEqual([page.editorOpen(), question() === null], [false, true]);
});

test.each([["a phone", 390], ["a computer", 1440]] as const)("closing on %s with a change asks, and only «Descartar cambios» drops it", async (_, width) => {
  const page = await editDraft({ width });
  await page.click("Siguiente");
  await page.fill(DESCRIPTION, "Servicio de diciembre");
  await closePanel(page);
  assert.ok(question()?.textContent?.includes("Cambios sin guardar") && question()?.textContent?.includes("Guarda el borrador para continuar después."), question()?.textContent ?? "no question");
  await answer(page, "Seguir editando");
  assert.deepEqual([question() === null, document.querySelector<HTMLInputElement>(DESCRIPTION)?.value], [true, "Servicio de diciembre"]);
  const start = page.calls.length;
  await closePanel(page); await answer(page, "Descartar cambios");
  assert.deepEqual([page.editorOpen(), page.routes(start).includes("save")], [false, false]);
});

test("«Guardar borrador» of the question saves, goes back to the list and says it there", async () => {
  const page = await editDraft();
  await page.click("Siguiente");
  await page.fill(DESCRIPTION, "Servicio de diciembre");
  await closePanel(page);
  const start = page.calls.length;
  await answer(page, "Guardar borrador");
  assert.deepEqual([page.routes(start), page.editorOpen(), document.querySelector('[role="region"], [aria-modal]') === null], [["save", "list"], false, true], "the list comes back, not another panel");
  assert.deepEqual([page.notices(), page.has("Guardando"), page.has("Guardado en este negocio.")], [["Borrador guardado"], false, false]);
});

test("another screen waits until the draft is saved", async () => {
  const page = await editDraft(), gone: string[] = [];
  await page.click("Siguiente");
  await page.fill(DESCRIPTION, "Servicio de diciembre");
  const save = held(); page.on("save", () => save.answer);
  await page.goElsewhere(() => gone.push("overview"));
  await answer(page, "Guardar borrador");
  assert.deepEqual([gone, page.editorOpen()], [[], true], "the save has no answer yet");
  save.release(); await page.settle();
  assert.deepEqual([gone, page.editorOpen(), page.server.record?.data.items[0].description], [["overview"], false, "Servicio de diciembre"]);
});

test("a save that fails keeps the person in the form, and trying again only saves", async () => {
  const page = await editDraft(), gone: string[] = [];
  await page.click("Siguiente");
  await page.fill(DESCRIPTION, "Servicio de diciembre");
  page.on("save", () => refusal(503, "temporary"));
  await page.goElsewhere(() => gone.push("overview")); await answer(page, "Guardar borrador");
  assert.deepEqual([gone, page.editorOpen(), document.querySelector<HTMLInputElement>(DESCRIPTION)?.value], [[], true, "Servicio de diciembre"]);
  page.on("save", () => undefined);
  await page.click("Reintentar la misma solicitud");
  assert.deepEqual([gone, page.editorOpen(), page.notices()], [[], false, ["Borrador guardado"]]);
});

test("while a save runs the button keeps the focus, nothing can be typed, and the panel stays", async () => {
  const page = await editDraft();
  await page.click("Siguiente");
  await page.fill(DESCRIPTION, "Servicio de diciembre");
  const save = held(); page.on("save", () => save.answer);
  const button = page.buttons("Guardar borrador")[0];
  assert.ok(typable().length > 0);
  await page.act(async () => { button.focus(); button.click(); });
  assert.deepEqual([page.focused(), button.disabled, button.getAttribute("aria-busy")], ["Guardar borrador", false, "true"]);
  assert.equal(typable().length, 0, "every field waits");
  await closePanel(page);
  assert.deepEqual([page.editorOpen(), question() === null], [true, true], "the answer comes back to the panel that sent it");
  save.release(refusal(503, "temporary")); await page.settle();
  assert.deepEqual([page.focused(), document.querySelector<HTMLInputElement>(DESCRIPTION)?.value, page.has("Reintentar")], ["Guardar borrador", "Servicio de diciembre", true]);
});

test("the paper has the Business as it is on an invoice: asked once for each opening, and only where the paper shows", async () => {
  const page = await editDraft();
  assert.ok(page.documentText().includes("Comercial Sintética SRL"), page.documentText());
  await page.click("Siguiente"); await page.click("Volver"); await page.click("Siguiente");
  assert.equal(page.routes().filter(route => route === "setup").length, 1);
});

test("a phone asks for no Business while no paper shows", async () => {
  const page = await editDraft({ width: 390 });
  for (let step = 0; step < 3; step += 1) await page.click("Siguiente");
  assert.deepEqual([page.heading(), page.routes().includes("setup")], ["Tu factura está lista", false], "the copy of the server has the Business");
});

test("a phone asks for the Business once, where Revisar has no copy of the server to show", async () => {
  const page = await mount({ width: 390 }), asked = () => page.routes().filter(route => route === "setup").length;
  page.on("review", (_, count) => count === 0 ? refusal(422, "invoice_not_ready", { field_errors: { "items.line-1.price": "decimal" } }) : undefined);
  await page.openRow();
  assert.deepEqual([page.heading(), asked(), page.documentText().includes("Comercial Sintética SRL")], ["Revisa estos datos", 1, true]);
  await page.click("Completar"); await page.fill(LINE_INPUT("price"), "1600"); await page.click("Siguiente");
  assert.deepEqual([page.heading(), asked()], ["Tu factura está lista", 1]);
});

test("the paper has a dash for the Business that does not come, never the name that the app has", async () => {
  const page = await mount({ record: sentInvoice() });
  page.on("setup", lost);
  await page.editDraft();
  assert.deepEqual([document.querySelector('[data-testid="invoice-paper"] header strong')?.textContent, page.documentText().includes("Negocio sintético"), page.editorOpen(), document.querySelector('[role="alert"]') === null], ["-", false, true, true]);
});

for (const [what, answer] of [["never comes", () => held().answer], ["fails", lost]] as const) test(`the form takes typing and goes on to Revisar while the answer about the Business ${what}`, async () => {
  const page = await mount({ record: null });
  page.on("setup", answer);
  await page.startInvoice();
  await page.writeLine({ description: "Servicio de diciembre", quantity: "2", price: "750" });
  assert.deepEqual([document.querySelector<HTMLInputElement>(DESCRIPTION)?.value, page.documentText().includes("Servicio de diciembre")], ["Servicio de diciembre", true]);
  await page.click("Siguiente"); assert.equal(page.heading(), "Condiciones");
  await page.click("Siguiente"); assert.equal(page.heading(), "Tu factura está lista");
  assert.equal(page.routes().filter(route => route === "setup").length, 1, "nobody asks again");
});
