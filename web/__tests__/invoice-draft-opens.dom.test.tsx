import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SavedInvoice } from "@/lib/business-invoices-api";
import { readyInvoice, reviewDigest, sentInvoice, serverCopy } from "./fixtures/business-invoice-fixture";
import { LINE, READER, SAYS, held, lost, mount, refusal, registerEmitirPage, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

const editor = () => document.querySelector<HTMLElement>('[data-testid="invoice-editor"]');
const alerts = () => [...document.querySelectorAll('[role="alert"]')].map(node => node.textContent);
/** The same draft after another person saved it with another description. */
const newer = (): SavedInvoice => ({ ...sentInvoice(), version: 2, data: { ...readyInvoice(), items: [{ ...readyInvoice().items[0], description: "Servicio de otra persona" }] } });
const olderVersion = (body: Record<string, never>) => (body as { expected_version?: number }).expected_version === 1 ? refusal(409, "invoice_version_conflict") : { digest: reviewDigest, representation: { ...serverCopy(), lines: [{ ...serverCopy().lines[0], description: "Servicio de otra persona" }] } };

test("a tap on a draft opens Revisar at once, and asks for the invoice and its review at the same time", async () => {
  const page = await mount(), read = held(), review = held(), start = page.calls.length;
  page.on("read", () => read.answer); page.on("review", () => review.answer);
  await page.openRow();
  assert.deepEqual([page.editorOpen(), page.routes(start).toSorted()], [true, ["read", "review"]], "both are on their way");
  assert.ok(page.documentText().includes("Taller sintético") && page.documentText().includes("Servicio mensual"), "what the list holds shows without a wait");
  assert.deepEqual(page.off("Emitir factura"), [true]);
  read.release(undefined); review.release(undefined); await page.settle();
  await page.emitir();
  assert.deepEqual([page.badge()?.[0], page.routes(start).filter(route => route !== "list").toSorted()], ["Emitida", ["issue", "read", "review"]]);
});

test("the foot of a phone has the total of the list before any answer", async () => {
  const page = await mount({ width: 390 });
  page.on("read", () => held().answer); page.on("review", () => held().answer);
  await page.openRow();
  assert.ok(document.querySelector("[data-footer-slot]")?.textContent?.includes("RD$ 1,770.00"), document.querySelector("[data-footer-slot]")?.textContent ?? "no foot");
});

test.each(["the read", "the review"] as const)("a draft that another person saved opens with the newer version and without words, when %s answers first", async first => {
  const page = await mount(), read = held(), review = held();
  page.on("read", (_, count) => count === 0 ? read.answer.then(() => newer()) : newer());
  page.on("review", (body, count) => count === 0 ? review.answer.then(() => olderVersion(body)) : olderVersion(body));
  await page.openRow();
  const seen: (string | null)[][] = [];
  for (const answer of first === "the read" ? [read, review] : [review, read]) { answer.release(undefined); await page.settle(); seen.push(alerts()); }
  assert.deepEqual(seen, [[], []], "the person saw nothing yet, so nothing changed for them");
  assert.ok(page.documentText().includes("Servicio de otra persona"));
  await page.emitir();
  assert.equal((page.calls.find(call => call.route === "issue")?.body as { expected_version?: number }).expected_version, 2);
});

test("a draft that changes again while its newer version is read offers to try again", async () => {
  const page = await mount();
  page.on("review", () => refusal(409, "invoice_version_conflict"));
  await page.openRow();
  assert.deepEqual([page.says(), page.green(), page.routes().filter(route => route === "review").length], [SAYS.failed, ["Reintentar"], 2], "it asks again once, never in a loop");
});

test("a draft whose last send did not go out says why, and offers it again", async () => {
  const page = await mount({ record: sentInvoice("not_sent", { diagnostic: "number_already_used" }) });
  await page.openRow();
  assert.deepEqual([page.says(), page.off("Emitir factura")], [SAYS.notIssued(LINE.number), [true]]);
  await page.pass(0.6);
  assert.deepEqual(page.off("Emitir factura"), [false]);
});

test("a read that fails leaves Revisar as the review says it", async () => {
  const page = await mount();
  page.on("read", lost);
  await page.openRow();
  assert.deepEqual([page.editorOpen(), alerts()], [true, []]);
  await page.emitir();
  assert.equal(page.badge()?.[0], "Emitida");
});

test("a read that answers late never brings back a draft that left the screen", async () => {
  const page = await mount(), read = held();
  page.on("read", () => read.answer);
  await page.openRow(); await page.emitir(); await closePanel(page);
  read.release(undefined); await page.settle();
  assert.deepEqual([page.editorOpen(), page.title()], [false, null], "the panel that the person closed stays closed");
});

test("a draft that the server says it already sent, and still gives back as a draft, opens once to read and asks no more", async () => {
  const page = await mount(), start = page.calls.length;
  page.on("review", () => refusal(409, "invoice_already_prepared"));
  await page.openRow();
  assert.deepEqual([page.editorOpen(), page.badge()?.[0], page.routes(start).toSorted()], [false, "Borrador", ["read", "read", "review", "setup"]], "the sheet asks for the Business");
});

test("a Lector opens a draft only to read it", async () => {
  const page = await mount({ permissions: READER }), start = page.calls.length;
  await page.openRow();
  assert.deepEqual([page.editorOpen(), page.routes(start), page.buttons("Emitir factura").length], [false, ["read", "setup"], 0], "the invoice, and the Business of its sheet");
});

async function closePanel(page: Page) { const button = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button, [data-testid="side-drawer"] button')].find(node => node.getAttribute("aria-label") === "Cerrar")!; await page.act(async () => button.click()); await page.settle(); }

test("closing a draft goes back to the list and to its row", async () => {
  const page = await mount();
  await page.openRow(); await closePanel(page);
  assert.deepEqual([page.editorOpen(), page.title()], [false, null], "no other panel takes its place");
  assert.ok(document.activeElement?.closest("[data-row]"), "the keyboard is on the row of the draft");
});

test("a step of an opened draft has the saved amounts, and coming back with no change saves nothing", async () => {
  const page = await mount(), start = page.calls.length;
  await page.openRow(); await page.click("Editar detalles");
  assert.ok(page.documentText().includes("1,500.00") && page.documentText().includes("1,770.00"), page.documentText());
  await page.click("Siguiente");
  assert.deepEqual([page.routes(start).filter(route => ["save", "amounts"].includes(route)), page.says()], [[], SAYS.ready]);
});

test("each pencil of Revisar opens its step, and both ways out come back", async () => {
  const page = await mount();
  await page.openRow();
  for (const [pencil, step] of [["Editar cliente", "¿Para quién es esta factura?"], ["Editar condiciones", "Condiciones"], ["Editar detalles", "Detalles"]]) for (const out of ["Siguiente", "Volver"]) {
    await page.click(pencil);
    assert.equal(page.heading(), step);
    await page.click(out);
    assert.equal(page.heading(), "Tu factura está lista", `«${out}» of ${step} goes back`);
  }
});

const unitsSent = (page: Page) => (page.calls.filter(call => call.route === "save").at(-1)?.body.data as SavedInvoice["data"]).items.map(item => ["unit" in item, item.unit]);
test("the unit of a product goes with its line, and a service or a line without one sends no unit", async () => {
  const line = readyInvoice().items[0];
  const page = await mount({ record: { ...sentInvoice(), data: { ...readyInvoice(), items: [{ ...line, classification: "goods", unit: 24 }, { ...line, id: "line-2", unit: 24 }, { ...line, id: "line-3", classification: "goods" }] } } });
  await page.openRow(); await page.click("Editar detalles");
  assert.ok(editor()?.closest('[role="dialog"]')?.textContent?.includes("1 litro"), "the paper says the unit");
  await page.fill('[data-testid="invoice-editor"] input[id$="-description"]', "Aceite de motor");
  await page.click("Siguiente");
  assert.deepEqual(unitsSent(page), [[true, 24], [false, undefined], [false, undefined]]);
});
