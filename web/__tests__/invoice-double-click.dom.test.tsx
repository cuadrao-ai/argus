import assert from "node:assert/strict";
import { test } from "bun:test";
import { sentInvoice } from "./fixtures/business-invoice-fixture";
import { mount, onRevisar, registerEmitirPage, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

const OTHER = { ...sentInvoice("rejected"), id: "50000000-0000-4000-8000-000000000099" };
/** A click of a real pointer. `nth` is its place in a double click. Answers whether the browser then does its own part, such as opening a link. */
async function hit(page: Page, target: Element | null | undefined, nth: 1 | 2) {
  assert.ok(target, "nothing to click");
  let goesOn = true;
  await page.act(async () => {
    target.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true, button: 0 }));
    goesOn = target.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, detail: nth }));
  });
  await page.settle();
  return goesOn;
}
const row = (at: number) => document.querySelectorAll("tbody tr td:first-child button, button[data-row]")[at];
const x = () => document.querySelector('[data-testid="side-drawer"] button[aria-label="Cerrar"], [role="dialog"] button[aria-label="Cerrar"]');

test("the second click of a double click on Emitir does nothing on the screen that the answer opened", async () => {
  const page = await onRevisar({ others: [OTHER] }); await page.pass(0.6);
  await hit(page, page.buttons("Emitir factura")[0], 1);
  assert.deepEqual([page.editorOpen(), page.badge()?.[0]], [false, "Emitida"]);
  const from = page.calls.length;
  for (const under of [row(1), page.buttons("Crear factura")[0], page.buttons("Descargar factura")[0], document.querySelector('[data-testid="connected-invoicing-workspace"]')]) {
    await hit(page, under, 2);
    assert.deepEqual([page.badge()?.[0], page.editorOpen(), page.files, page.routes(from)], ["Emitida", false, [], []], under?.textContent?.slice(0, 40));
  }
  await hit(page, row(1), 1);
  assert.equal(page.badge()?.[0], "Rechazada", "a new click counts");
});

test("a double click on «Crear factura» opens the form, and the second click does not close it", async () => {
  const page = await mount();
  await hit(page, page.buttons("Crear factura")[0], 1); await hit(page, x(), 2);
  assert.equal(page.editorOpen(), true);
  await hit(page, x(), 1);
  assert.equal(page.editorOpen(), false, "a new click counts");
});

test("a double click on a row reads the invoice once", async () => {
  const page = await mount({ record: sentInvoice("accepted") }), from = page.calls.length;
  await hit(page, row(0), 1); await hit(page, row(0), 2);
  assert.deepEqual([page.badge()?.[0], page.routes(from).filter(route => route === "read").length], ["Emitida", 1]);
});

test("a double click on a draft does not open the link that Revisar shows in that place", async () => {
  const page = await mount({ record: sentInvoice("not_sent", { diagnostic: "certificate_expired" }) }), link = () => document.querySelector('[data-testid="invoice-editor"] a[href^="mailto:"]');
  await hit(page, row(0), 1);
  assert.deepEqual([await hit(page, link(), 2), await hit(page, link(), 1)], [false, true]);
});

test("a double click on a customer opens it, and the second click does not close it", async () => {
  const page = await mount(); await page.click("Clientes");
  await hit(page, row(0), 1); await hit(page, x(), 2);
  assert.deepEqual(page.foot(), ["Más", "Editar"]);
  await hit(page, x(), 1);
  assert.deepEqual(page.foot(), [], "a new click counts");
});

test("a double click inside one screen counts twice", async () => {
  const page = await mount(); await page.startInvoice(); await page.writeLine(); await page.click("Siguiente"); await page.click("A crédito"); await page.click("Otra fecha");
  const month = () => document.querySelector('[role="grid"]')?.getAttribute("aria-labelledby"), title = () => document.getElementById(month() ?? "")?.textContent, first = title();
  await hit(page, page.buttons("Mes siguiente")[0], 1); await hit(page, page.buttons("Mes siguiente")[0], 2);
  assert.deepEqual([first, title()], ["noviembre de 2026", "enero de 2027"]);
});
