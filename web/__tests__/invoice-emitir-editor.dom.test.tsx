import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SavedInvoice } from "@/lib/business-invoices-api";
import { sentInvoice } from "./fixtures/business-invoice-fixture";
import { READER, held, invoiceEmitirFixture, lost, mount, onRevisar, unmount } from "./fixtures/invoice-emitir-page";

await invoiceEmitirFixture();

test("an invoice that answers late never takes the place of the editor that the person opened after it", async () => {
  const page = await mount();
  const read = held(); page.on("read", () => read.answer);
  await page.openRow();
  await page.click("Crear factura");
  read.release(page.server.record); await page.settle();
  assert.equal(page.editorOpen(), true, "the new invoice keeps the screen");
});

test("an editor that opens after a record took the screen starts on its first step, never on the earlier review", async () => {
  const page = await onRevisar();
  await page.openRow();
  assert.equal(page.editorOpen(), false);
  await page.click("Editar borrador");
  assert.deepEqual([page.editorOpen(), page.heading() === "Tu factura está lista", page.buttons("Emitir factura").length], [true, false, 0]);
});

test.each([["a phone", true], ["a computer", false]] as const)("on %s every step starts at the top of its panel with the focus on its heading, and the tap on Emitir moves nothing", async (_, phone) => {
  const { BELOW_DESKTOP_QUERY, BELOW_TABLET_QUERY } = await import("@/lib/responsive-layout");
  const wide = window.matchMedia;
  if (phone) window.matchMedia = ((query: string) => ({ matches: query === BELOW_DESKTOP_QUERY || query === BELOW_TABLET_QUERY, media: query, addEventListener: () => {}, removeEventListener: () => {} })) as unknown as typeof window.matchMedia;
  try {
    const page = await mount(), issue = held();
    page.on("issue", () => issue.answer);
    await page.openRow(); await page.click("Editar borrador");
    // The box that scrolls the editor: the body of the sheet on a phone, and of the drawer on a computer.
    const box = () => document.querySelector('[data-testid="invoice-editor"]')!.closest<HTMLElement>(".overflow-y-auto")!;
    const starts: [string, number][] = [];
    for (const button of ["Siguiente", "Siguiente", "Siguiente", "Detalles", "Volver"]) { box().scrollTop = 320; await page.click(button); starts.push([page.focused(), box().scrollTop]); }
    assert.deepEqual(starts, [["Detalles", 0], ["Condiciones", 0], ["Tu factura está lista", 0], ["Detalles", 0], ["¿Para quién es esta factura?", 0]]);
    await page.click("Siguiente"); await page.click("Siguiente"); await page.click("Siguiente");
    box().scrollTop = 480;
    await page.emitir();
    assert.deepEqual([page.buttons("Emitiendo…").length, box().scrollTop], [1, 480], "the page stays where the person tapped");
    issue.release(sentInvoice("accepted")); await page.settle();
  } finally { window.matchMedia = wide; }
});

test("the editor of a rejected invoice has the draft's own name under its title and on the paper, because the next send takes another number", async () => {
  const page = await mount({ record: sentInvoice("rejected") });
  await page.openRow();
  assert.equal(page.title(), "E320000000001", "the open invoice keeps the number that the DGII rejected");
  await page.click("Editar");
  const named = () => [document.querySelector('[data-testid="side-drawer"] h2')?.nextElementSibling?.textContent, page.documentText().includes("Borrador · 27 Oct 2026"), document.querySelector('[data-testid="invoice-editor"]')?.textContent?.includes("E320000000001")];
  assert.deepEqual(named(), ["Negocio sintético · Borrador · 27 Oct 2026", true, false]);
  for (let step = 0; step < 3; step += 1) await page.click("Siguiente");
  assert.deepEqual([page.heading(), ...named()], ["Tu factura está lista", "Negocio sintético · Borrador · 27 Oct 2026", true, false], "Revisar shows the copy of the server under the same name");
});

test("a new invoice starts with the choices that can go out, and a Lector gets no way to make one", async () => {
  const page = await mount({ record: null });
  await page.click("Crear factura");
  for (const step of ["items", "terms"]) { await page.click("Siguiente"); if (step === "items") { assert.equal(document.querySelectorAll('[data-testid="invoice-editor"] fieldset[data-expanded="true"]').length, 1, "the first line is open"); assert.equal(document.querySelector<HTMLInputElement>('input[aria-label="Cantidad 1"]')?.value, "1"); } }
  for (const text of ["Contado", "01 · Ingresos por operaciones (no financieros)", "ITBIS no incluido"]) assert.equal(page.buttons(text).length, 1, `Condiciones starts with «${text}»`);
  assert.deepEqual([...document.querySelectorAll<HTMLInputElement>("#invoice-issuedOn, #invoice-dueOn")].map(input => input.value), ["31 Oct 2026", "31 Oct 2026"]);
  await unmount();
  const reader = await mount({ record: null, permissions: READER });
  assert.ok(reader.has("Todavía no hay facturas guardadas."));
  assert.deepEqual(["Crear factura", "Añade un cliente", "Prepara tu primera factura"].map(text => [...document.querySelectorAll("button")].filter(button => button.textContent?.includes(text)).length), [0, 0, 0]);
});

test("Gravado fills 18 and Exento 0 on their own row, and the amounts come from the server half a second after the last key", async () => {
  const page = await mount();
  await page.openRow(); await page.click("Editar borrador"); await page.click("Siguiente");
  const tax = () => document.querySelector<HTMLInputElement>('input[aria-label="Impuesto % 1"]')?.value;
  const total = () => document.querySelector('[data-testid="invoice-editor"] fieldset[data-expanded="true"] strong')?.textContent;
  assert.equal(total(), "RD$ 1,770.00", "a saved line shows the saved amount with no request");
  await page.click("Gravado"); await page.click("Exento");
  assert.equal(tax(), "0");
  await page.click("Exento"); await page.click("Gravado");
  assert.equal(tax(), "18");
  await page.fill('input[aria-label="Impuesto % 1"]', "16");
  assert.equal(tax(), "16", "the person can change the rate that Gravado filled in");
  await page.click("Gravado");
  await page.act(async () => page.buttons("Gravado").at(-1)?.click()); await page.settle();
  assert.deepEqual([tax(), page.buttons("Gravado").length], ["16", 1], "choosing the treatment that is already chosen changes nothing");
  const start = page.calls.length;
  await page.fill('input[aria-label="Cantidad 1"]', "2");
  await page.pass(0.4);
  assert.deepEqual([page.routes(start), total()], [[], "RD$ 1,770.00"], "nothing is asked before half a second, and the last amounts stay");
  await page.pass(0.1);
  assert.deepEqual(page.routes(start), ["amounts"]);
  assert.deepEqual([page.calls.at(-1)?.body.tax_inclusion, (page.calls.at(-1)?.body.items as { quantity: string }[])[0].quantity], ["excluded", "2"]);
  assert.equal(total(), "RD$ 3,540.00"); assert.ok(page.documentText().includes("RD$ 3,000.00"), "the document shows the line before ITBIS");
  page.on("amounts", lost);
  await page.fill('input[aria-label="Cantidad 1"]', "3");
  await page.pass(0.5);
  assert.equal(total(), "-", "a failed answer never leaves an old amount for new data");
});

test("an older amounts answer is cut when a key follows, and never shows over the newer one", async () => {
  const page = await mount();
  await page.openRow(); await page.click("Editar borrador"); await page.click("Siguiente");
  const total = () => document.querySelector('[data-testid="invoice-editor"] fieldset[data-expanded="true"] strong')?.textContent;
  const older = held(), amounts = (net: string, sum: string) => ({ amounts: { subtotal: net, discount: "0.00", tax: "0.00", total: sum }, line_amounts: [{ id: "line-1", net, total: sum }] });
  page.on("amounts", (_, count) => count === 0 ? older.answer : amounts("4500.00", "5310.00"));
  await page.fill('input[aria-label="Cantidad 1"]', "2"); await page.pass(0.5);
  await page.fill('input[aria-label="Cantidad 1"]', "3"); await page.pass(0.5);
  const asked = page.calls.filter(call => call.route === "amounts");
  assert.deepEqual([asked.map(call => call.cut()), total()], [[true, false], "RD$ 5,310.00"], "one request in flight: the older one is cut");
  older.release(amounts("3000.00", "3540.00")); await page.settle();
  assert.equal(total(), "RD$ 5,310.00", "the late answer changes nothing");
});

test("no amounts are asked on Revisar or after the tap, also when a key came just before", async () => {
  const page = await mount();
  await page.openRow(); await page.click("Editar borrador"); await page.click("Siguiente");
  const start = page.calls.length, save = held();
  page.on("save", (body, count) => count === 0 ? save.answer.then(() => undefined) : undefined);
  await page.fill('input[aria-label="Cantidad 1"]', "2");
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
  await page.click("Crear factura"); await page.click("Siguiente");
  await page.fill('[data-testid="invoice-editor"] input[id$="-description"]', "Servicio mensual"); await page.pass(5);
  assert.equal(page.routes().includes("amounts"), false);
  await page.fill('input[aria-label="Precio 1"]', "1500"); await page.pass(0.5);
  assert.equal(page.routes().filter(route => route === "amounts").length, 1);
});

test("a customer typed in the editor is created once, however many times the invoice goes to Revisar", async () => {
  const page = await mount({ record: null });
  await page.click("Crear factura");
  await page.fill("#invoice-customer-search", "Ferretería Nueva"); await page.settle();
  await page.act(async () => document.querySelector<HTMLButtonElement>('[role="listbox"] [role="option"]:last-of-type')?.click()); await page.settle();
  await page.click("Siguiente");
  await page.fill('[data-testid="invoice-editor"] input[id$="-description"]', "Servicio mensual"); await page.fill('input[aria-label="Precio 1"]', "1500");
  await page.click("Siguiente"); await page.click("Siguiente");
  assert.equal(page.heading(), "Tu factura está lista");
  const posted = () => page.calls.filter(call => call.route === "customer").length;
  assert.deepEqual([posted(), page.routes().filter(route => route === "save").length, (page.calls.find(call => call.route === "save")?.body.data as SavedInvoice["data"]).customer_id], [1, 1, "60000000-0000-4000-8000-000000000006"]);
  await page.click("Volver"); await page.click("Siguiente");
  await page.click("Volver"); await page.click("Volver"); await page.fill('[data-testid="invoice-editor"] input[id$="-description"]', "Servicio de diciembre"); await page.click("Siguiente"); await page.click("Siguiente");
  await page.emitir();
  assert.deepEqual([posted(), page.routes().filter(route => route === "save").length, page.badge()?.[0]], [1, 2, "Emitida"]);
});
