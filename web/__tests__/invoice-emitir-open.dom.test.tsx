import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SavedInvoice, SendState } from "@/lib/business-invoices-api";
import { clearToasts } from "@/components/business-app/foundation/toasts";
import { supportEmail } from "@/lib/support-email";
import { invoiceScope, sentInvoice, serverCopy } from "./fixtures/business-invoice-fixture";
import { LINE, LINE_INPUT, READER, SAYS, held, lost, mount, onRevisar, refusal, registerEmitirPage, unmount, type Route } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

const REASON = { code: "1385", message: "El RNC del comprador no es válido." }, SAID = "La DGII dice: “El RNC del comprador no es válido.” (código 1385)";
const PHONE = 390, FILES = ["Más", "Descargar factura"];

test("a Lector reads the invoice and its state, has no button, and never asks the service", async () => {
  const page = await mount({ record: sentInvoice("waiting"), permissions: READER });
  await page.openRow();
  await page.pass(120);
  assert.ok(page.has(LINE.waiting)); assert.ok(page.has("Puedes consultar esta factura. No tienes permiso para cambiarla."));
  assert.equal(document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])').length, 0);
  assert.equal(page.routes().includes("reconcile"), false); assert.equal(page.has("No pudimos actualizar."), false, "nothing was asked, so nothing failed");
});

test.each<[SendState | null, Partial<NonNullable<SavedInvoice["issuance"]>>, string[], string[]]>([
  [null, {}, [], [LINE.notIssued]],
  ["not_sent", { diagnostic: "service_unreachable" }, [LINE.notIssued], [LINE.moment]],
  ["not_sent", { diagnostic: "number_already_used" }, [LINE.notIssued], [LINE.number]],
  ["not_sent", { diagnostic: "certificate_expired" }, [LINE.notIssued, LINE.certificate, LINE.support], []],
  ["not_sent", { diagnostic: null }, [LINE.notIssued, `Si crees que es un error, escríbenos a ${supportEmail}.`], []],
  ["rejected", { authority_reason: REASON }, [SAID], [LINE.rejected]],
  ["accepted", {}, [], [LINE.files]],
])("a Lector who opens an invoice whose send is %s %j reads %j, with no button and never %j, which asks to edit or to issue", async (state, more, says, hides) => {
  const page = await mount({ record: sentInvoice(state, more), permissions: READER });
  await page.openRow();
  for (const line of [...says, "Puedes consultar esta factura. No tienes permiso para cambiarla."]) assert.ok(page.has(line), `the Lector reads «${line}»`);
  for (const line of hides) assert.equal(page.has(line), false, `the Lector never reads «${line}»`);
  assert.equal(document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])').length, 0);
  assert.deepEqual(page.routes().filter(route => !["list", "read", "setup"].includes(route)), [], "a Lector only reads");
});

test.each(["processing", "uncertain", "issued", "rejected"] as const)("an invoice of the earlier flow whose stage is %s has no send: the screen never asks about it, and offers nothing", async stage => {
  const operation = { id: "60000000-0000-4000-8000-000000000006", invoice_id: sentInvoice().id, invoice_revision_id: sentInvoice().revision_id, business_id: invoiceScope.businessId, case_id: "synthetic-saved-revision", kind: "E32", number: "E320000000009", payload_digest: "a".repeat(64), provider_id: null, state: { submission: "prepared", processing: "unreported", legal: "unreported", xml: "unreported", pdf: "unreported", delivery: "not_requested", reconciliation: "not_needed", diagnostics: [], needs_review: false } };
  const page = await mount({ record: { ...sentInvoice(), stage, operation } as SavedInvoice });
  await page.openRow(); await page.pass(600);
  assert.equal(page.title(), "E320000000009");
  assert.deepEqual(page.routes(), ["list", "read"]);
  assert.equal(document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])').length, 0);
  for (const line of [LINE.rejected, LINE.waiting, LINE.unknown, LINE.files]) assert.equal(page.has(line), false, `never «${line}»`);
});

test("after Emitir the open invoice is read first at 5 s, then at 10, 15, 25, 45 and 90, and the list is not read again while the stage is the same", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => (page.server.record = sentInvoice("waiting"))));
  await page.emitir();
  const count = (route: Route) => page.routes().filter(called => called === route).length, lists = count("list");
  assert.deepEqual([page.badge()?.[0], count("reconcile")], ["En proceso", 0], "nothing is read at once");
  await page.pass(4.9); assert.equal(count("reconcile"), 0);
  await page.pass(0.1); assert.equal(count("reconcile"), 1);
  for (const seconds of [5, 5, 10, 20, 45]) await page.pass(seconds);
  assert.deepEqual([count("reconcile"), page.buttons("Consultar estado").length, count("list")], [6, 1, lists]);
});

test("an open invoice in process is read on its schedule, then asked only by the person, and the list refreshes once when it changes", async () => {
  const page = await mount({ record: sentInvoice("waiting") });
  await page.openRow();
  const reads = () => page.routes().filter(route => route === "reconcile").length;
  assert.deepEqual([reads(), page.routes().filter(route => route === "list").length], [1, 1], "opened from the list, it asks at once, and a row that opens in the stage of the list reads no list");
  assert.ok(page.has(LINE.waiting)); assert.equal(page.buttons("Consultar estado").length, 0);
  for (const seconds of [5, 5, 10, 20, 45]) await page.pass(seconds);
  assert.equal(reads(), 6); assert.equal(page.buttons("Consultar estado").length, 1);
  await page.pass(600);
  assert.equal(reads(), 6, "after the last read nothing asks by itself");
  const lists = page.routes().filter(route => route === "list").length;
  assert.equal(lists, 1, "reads that find the same stage read no list");
  page.server.record = sentInvoice("accepted");
  await page.click("Consultar estado");
  assert.deepEqual(page.badge(), ["Emitida", "approved"]);
  assert.equal(page.routes().filter(route => route === "list").length, lists + 1);
  assert.deepEqual(page.foot(), ["Más", "Descargar factura"]);
});

test("a failed open keeps the invoice that is open as it is, and the list says that it did not load", async () => {
  const page = await mount({ record: sentInvoice("waiting") });
  await page.openRow();
  page.on("read", lost);
  await page.openRow();
  assert.deepEqual([page.title(), page.badge()?.[0], page.has("No pudimos cargar estos datos."), page.buttons("Reintentar").length], ["E320000000001", "En proceso", true, 1]);
});

test("a row that opens in another stage than the list says reads the list once, and a row that left the tab of the list reads it only when its stage changes", async () => {
  const page = await mount();
  const lists = () => page.routes().filter(route => route === "list").length;
  page.server.record = sentInvoice("waiting"); page.on("review", () => refusal(409, "invoice_already_prepared"));
  await page.openRow();
  assert.deepEqual([page.badge()?.[0], page.rowBadge(), lists()], ["En proceso", "En proceso", 2]);
  await page.tab("Borradores");
  assert.deepEqual([page.rowBadge(), lists()], [null, 3], "the tab «Borradores» has no row for an invoice in process");
  for (const seconds of [5, 5, 10]) await page.pass(seconds);
  assert.equal(lists(), 3, "reads that find the same stage read no list");
  page.server.record = sentInvoice("accepted");
  await page.pass(20);
  assert.deepEqual([page.badge()?.[0], lists()], ["Emitida", 4]);
});

test.each<[SendState, Partial<NonNullable<SavedInvoice["issuance"]>>, string, string[], string[]]>([
  ["sending", {}, "En proceso", ["Emitiendo…"], []],
  ["waiting", {}, "En proceso", [LINE.waiting], []],
  ["unknown", {}, "Sin respuesta", [LINE.unknown], ["Consultar estado"]],
  ["accepted", {}, "Emitida", [], FILES],
  ["accepted", { artifacts_ready: false }, "Emitida", [LINE.files], []],
  ["accepted_conditional", { authority_reason: REASON }, "Emitida", ["Aceptada con observaciones", SAID], FILES],
  ["rejected", { authority_reason: REASON }, "Rechazada", [LINE.rejected, SAID], ["Editar"]],
  ["rejected", { authority_reason: { code: "1385", message: "" } }, "Rechazada", [LINE.rejected, "La DGII dice: código 1385"], ["Editar"]],
  ["rejected", {}, "Rechazada", [LINE.rejected], ["Editar"]],
])("an open invoice whose send is %s %j is «%s», says %j and offers %j on a computer and on a phone, with the last one in green", async (state, more, stage, lines, foot) => {
  for (const width of [1440, PHONE]) {
    const page = await mount({ record: sentInvoice(state, more), width });
    page.on("reconcile", () => new Promise(() => {}));
    await page.openRow();
    assert.deepEqual([page.badge()?.[0], page.foot(), page.green()], [stage, foot, foot.slice(-1)], `at ${width}`);
    if (width === PHONE) assert.equal(document.querySelector(".argus-sheet-footer") !== null, foot.length > 0, "a phone draws no foot with nothing in it");
    const said = [...document.querySelectorAll('[data-testid="invoice-record"] [role="status"] p')].map(line => line.textContent);
    assert.deepEqual(said, lines, "nothing else, and nothing twice");
    for (const hidden of ["Cobros", "Correcciones", "Envío"]) assert.equal(page.has(hidden), false, `«${hidden}» is hidden`);
    assert.ok(["Comercial Sintética SRL", "1,500.00", "RD$ 1,770.00"].every(part => page.documentText().includes(part)), page.documentText());
    await unmount(); document.body.innerHTML = "";
  }
});

test.each([["waiting", {}, true], ["unknown", {}, true], ["accepted", { artifacts_ready: false }, false]] as const)("the lines of an invoice whose send is %s %j have a spinner while the app asks about it: %p", async (state, more, turns) => {
  const page = await mount({ record: sentInvoice(state, more) });
  await page.openRow();
  const spinner = () => document.querySelector('[data-testid="invoice-record"] [role="status"] svg') !== null;
  assert.equal(spinner(), turns, "an issued invoice waits for nothing from the DGII, only for its files");
  for (const seconds of [5, 5, 10, 20, 45]) await page.pass(seconds);
  assert.deepEqual([spinner(), page.foot()], [false, ["Consultar estado"]], "the person asks from here on");
});

test("the panel is called by the invoice and its number, and shows its state beside the word", async () => {
  const page = await mount({ record: sentInvoice("accepted") });
  await page.openRow();
  const heading = document.querySelector('[data-testid="side-drawer"] h2')!;
  assert.deepEqual([heading.textContent, heading.querySelector(".sr-only")?.textContent], ["Factura E320000000001Emitida", " E320000000001"]);
});

test.each<["waiting" | "unknown" | "accepted" | "rejected", Partial<NonNullable<SavedInvoice["issuance"]>>, string[], string[]]>([
  ["waiting", {}, ["Processing", "Sent to the DGII. Waiting for its answer."], []],
  ["unknown", {}, ["No response", "We don't know yet whether the DGII received this invoice. Don't make another one for the same sale."], ["Check status"]],
  ["accepted", { artifacts_ready: false }, ["Issued", "We don't have the invoice file yet."], []],
  ["accepted", {}, ["Issued"], ["More", "Download invoice"]],
  ["rejected", { authority_reason: REASON }, ["Rejected", "The DGII rejected this invoice. Edit it and issue it again. It will get a new number.", "The DGII says: “El RNC del comprador no es válido.” (code 1385)"], ["Edit"]],
])("in English an open invoice whose send is %s %j says %j and offers %j", async (state, more, says, foot) => {
  const page = await mount({ record: sentInvoice(state, more), language: "en" });
  page.on("reconcile", () => new Promise(() => {}));
  await page.openRow();
  for (const line of says) assert.ok(page.has(line), `it says «${line}»`);
  assert.deepEqual(page.foot(), foot);
});

test("the code of the DGII never breaks in two lines", async () => {
  const page = await mount({ record: sentInvoice("rejected", { authority_reason: REASON }) });
  await page.openRow();
  const code = [...document.querySelectorAll('[data-testid="invoice-record"] [role="status"] *')].find(node => node.textContent === "(código 1385)");
  assert.match(code?.className ?? "", /\bwhitespace-nowrap\b/);
});

test("a draft that a Lector opens has the Business as an invoice prints it, asked once", async () => {
  const page = await mount({ permissions: READER });
  page.on("setup", () => ({ profile: { ...serverCopy().seller, legal_name: "Comercial Renovada SRL" } }));
  await page.openRow();
  assert.deepEqual([page.badge()?.[0], page.foot(), page.routes()], ["Borrador", [], ["list", "read", "setup"]]);
  assert.ok(["Comercial Renovada SRL", "RNC 1-31-00000-1"].every(part => page.documentText().includes(part)), page.documentText());
});

test("an answer that comes while the invoice is open is a short notice, and an invoice that opens as issued has none", async () => {
  const page = await onRevisar();
  await page.emitir();
  assert.deepEqual([page.badge()?.[0], page.notices()], ["Emitida", ["Factura emitida"]]);
  await unmount(); clearToasts(); document.body.innerHTML = "";

  const waits = await mount({ record: sentInvoice("waiting") });
  await waits.openRow(); await waits.pass(5);
  assert.deepEqual([waits.badge()?.[0], waits.notices()], ["En proceso", []]);
  waits.server.record = sentInvoice("accepted", { artifacts_ready: false }); await waits.pass(5);
  assert.deepEqual([waits.badge()?.[0], waits.notices()], ["Emitida", ["Factura emitida"]]);
  waits.server.record = sentInvoice("accepted"); await waits.pass(10);
  assert.deepEqual([waits.foot(), waits.notices()], [FILES, ["Factura emitida"]], "the files that come later are no second answer");
  await unmount(); clearToasts(); document.body.innerHTML = "";

  const issued = await mount({ record: sentInvoice("accepted", { artifacts_ready: false }) });
  await issued.openRow(); await issued.pass(5);
  assert.deepEqual([issued.badge()?.[0], issued.routes().filter(route => route === "reconcile").length, issued.notices()], ["Emitida", 2, []]);
});

test("the other section closes the open invoice, because the list behind it stays in use", async () => {
  const page = await mount({ record: sentInvoice("accepted") });
  await page.openRow(); await page.click("Clientes");
  assert.equal(page.badge(), null);
  await page.click("Facturas");
  assert.equal(page.badge(), null, "it does not come back by itself");
});

test("a rejected invoice that the person corrected shows what the DGII rejected, and «Editar» opens what is saved now, with no number", async () => {
  const saved = sentInvoice("rejected", { texts: { customer_email: "antes@example.test", notes: "Como salió", terms: "", instructions: "" } }), price = "2000.00";
  const corrected: SavedInvoice = { ...saved, version: 2, data: { ...saved.data, customer_input: { ...saved.data.customer_input, email: "ahora@example.test" }, items: [{ ...saved.data.items[0], price }], notes: "Precio corregido" }, amounts: { subtotal: price, discount: "0.00", tax: "360.00", total: "2360.00" }, line_amounts: [{ id: "line-1", net: price, total: "2360.00" }] };
  const page = await mount({ record: corrected });
  await page.openRow();
  assert.deepEqual(page.badge(), ["Rechazada", "attention"]); assert.equal(page.title(), "E320000000001");
  for (const text of ["Comercial Sintética SRL", "e-NCF E320000000001", "1 × 1,500.00", "RD$ 1,770.00", "Como salió", "antes@example.test"]) assert.ok(page.documentText().includes(text), `the document shows «${text}»`);
  for (const text of ["2,000.00", "2,360.00", "Precio corregido", "ahora@example.test"]) assert.equal(page.documentText().includes(text), false, `«${text}» did not go out`);
  assert.ok(document.querySelector("tbody tr")?.textContent?.includes("1,770.00"), "the row of the list has the total that the DGII rejected");
  const start = page.calls.length;
  await page.click("Editar"); await page.click("Editar detalles");
  assert.equal(page.documentText().includes("RD$ 2,360.00"), true);
  assert.equal(page.documentText().includes("E320000000001"), false, "the corrected invoice has no number yet");
  assert.equal(page.routes(start).includes("amounts"), false, "the saved amounts need no request");
});

for (const [device, width] of [["a phone", 390], ["a computer", 1440]] as const) test(`on ${device} a rejected invoice goes from its row to Revisar with the reason of the DGII, and its correction goes out with a new tap`, async () => {
  const page = await mount({ width, record: sentInvoice("rejected", { authority_reason: REASON }) });
  await page.openRow();
  assert.deepEqual([page.badge()?.[0], page.foot()], ["Rechazada", ["Editar"]]);
  const start = page.calls.length, asked = () => page.routes(start).filter(route => route !== "setup");
  await page.click("Editar");
  assert.deepEqual([page.says(), page.green(), asked()], [["La DGII rechazó esta factura", "Edítala y emítela de nuevo. Llevará otro número.", SAID], ["Emitir factura"], ["review"]]);
  assert.ok(page.focused().includes(SAID), "the reason has the focus");
  page.on("save", body => (page.server.record = { ...page.server.record!, version: 2, data: (body as unknown as { data: SavedInvoice["data"] }).data }));
  await page.click("Editar detalles"); await page.fill(LINE_INPUT("description"), "Servicio corregido"); await page.click("Siguiente");
  assert.deepEqual([page.says(), asked()], [SAYS.ready, ["review", "save", "review"]], "the person corrected it, so the old reason is gone");
  page.on("issue", () => (page.server.record = sentInvoice("accepted", { number: "E320000000002" })));
  await page.emitir();
  assert.deepEqual([page.calls.findLast(call => call.route === "issue")?.body.expected_version, page.title(), page.badge()?.[0]], [2, "E320000000002", "Emitida"]);
});

test("closing Revisar of a rejected invoice goes back to its panel, and nothing is saved or sent", async () => {
  const page = await mount({ record: sentInvoice("rejected", { authority_reason: REASON }) }), start = page.calls.length;
  await page.openRow(); await page.click("Editar"); await page.click("Cerrar");
  assert.deepEqual([page.editorOpen(), page.badge()?.[0], page.has(SAID)], [false, "Rechazada", true]);
  assert.deepEqual(page.routes(start).filter(route => ["save", "issue"].includes(route)), []);
});

test("while a save has no answer, «Editar» of a rejected invoice waits, and the panel offers to try that save again", async () => {
  const page = await mount({ record: sentInvoice("rejected") });
  page.on("save", lost);
  await page.openRow(); await page.click("Editar"); await page.click("Editar detalles");
  await page.fill(LINE_INPUT("quantity"), "2"); await page.click("Guardar borrador");
  await page.click("Cerrar"); await page.click("Descartar cambios");
  assert.deepEqual([page.editorOpen(), page.foot(), page.off("Editar"), page.buttons("Reintentar la misma solicitud").length], [false, ["Editar"], [true], 1]);
  await page.click("Editar");
  assert.equal(page.editorOpen(), false);
});

test("an invoice that may be at the DGII never offers Editar or Emitir, only Consultar estado, from the moment it opens", async () => {
  const page = await mount({ record: sentInvoice("unknown") });
  await page.openRow();
  const said = () => [...document.querySelectorAll('[data-testid="invoice-record"] [role="status"] p')].map(line => line.textContent);
  assert.deepEqual([page.foot(), said()], [["Consultar estado"], [LINE.unknown]]);
  for (const seconds of [5, 5, 10, 20, 45]) await page.pass(seconds);
  assert.deepEqual([page.foot(), page.green(), said()], [["Consultar estado"], ["Consultar estado"], [LINE.unknown]]);
  page.on("reconcile", lost);
  await page.click("Consultar estado");
  assert.deepEqual([page.badge(), said()], [["Sin respuesta", "caution"], [LINE.unknown, "No pudimos actualizar."]]);
});

test("a tap on «Consultar estado» while the app asks by itself waits for that answer, and asks nothing more", async () => {
  const page = await mount({ record: sentInvoice("unknown") }), own = held();
  page.on("reconcile", () => own.answer);
  await page.openRow();
  const asked = () => page.routes().filter(route => route === "reconcile").length;
  assert.deepEqual([asked(), page.off("Consultar estado")], [1, [false]]);
  await page.click("Consultar estado"); await page.click("Consultar estado");
  assert.deepEqual([asked(), page.off("Consultar estado")], [1, [true]], "the button turns for the read that runs");
  own.release(sentInvoice("accepted")); await page.settle();
  assert.deepEqual([page.badge()?.[0], page.has("Consultar estado"), asked()], ["Emitida", false, 1]);
});

test("«Consultar estado» is off while it asks, and when nothing changed it comes back and the state is said again", async () => {
  const page = await mount({ record: sentInvoice("waiting") });
  await page.openRow();
  await page.pass(600);
  const check = held(), said: string[] = [];
  page.on("reconcile", () => check.answer);
  const state = document.querySelector('[data-testid="invoice-record"] [role="status"]');
  assert.ok(state !== null, "the state of the invoice is a status");
  const heard = new MutationObserver(changes => { for (const change of changes) for (const node of change.addedNodes) if (node.textContent) said.push(node.textContent); });
  heard.observe(state, { childList: true, subtree: true });
  const asked = page.routes().filter(route => route === "reconcile").length;
  const [button] = page.buttons("Consultar estado"); button.focus();
  await page.click("Consultar estado"); await page.click("Consultar estado");
  assert.deepEqual([page.off("Consultar estado"), button.getAttribute("aria-busy"), state.querySelectorAll("svg").length, said], [[true], "true", 0, []], "the button turns while it asks, with nothing said yet");
  assert.deepEqual([button.disabled, document.activeElement === button], [false, true], "a disabled button drops the keyboard focus, so it is off another way and the focus stays");
  assert.equal(page.routes().filter(route => route === "reconcile").length, asked + 1, "a second tap asks nothing while the first is open");
  check.release(sentInvoice("waiting")); await page.settle();
  heard.disconnect();
  assert.deepEqual([page.off("Consultar estado"), button.getAttribute("aria-busy"), document.activeElement === button], [[false], null, true]);
  assert.deepEqual(said, [LINE.waiting], "a screen reader hears the state again");
  assert.deepEqual(page.badge(), ["En proceso", "neutral"]);
});

test("a new state is heard: the badge of the open invoice is a status, and it takes the focus when the lines that held it go", async () => {
  const page = await mount({ record: sentInvoice("waiting") });
  await page.openRow();
  const badge = () => document.querySelector('[data-testid="side-drawer"] [role="status"] [data-stage]')?.textContent ?? null;
  assert.deepEqual([badge(), page.focused()], ["En proceso", LINE.waiting]);
  page.server.record = sentInvoice("accepted");
  await page.pass(5);
  assert.deepEqual([badge(), page.focused(), document.activeElement?.getAttribute("role")], ["Emitida", "Emitida", "status"]);
});

test("an invoice that may be at the DGII and that a read finds as a draft says that it did not go out, and is read no more", async () => {
  const page = await mount({ record: sentInvoice("unknown") });
  await page.openRow();
  const count = (route: string) => page.routes().filter(name => name === route).length, lists = count("list");
  page.server.record = sentInvoice("not_sent", { diagnostic: "service_unreachable" });
  await page.pass(5);
  assert.deepEqual(page.badge(), ["Borrador", "neutral"]);
  assert.deepEqual([page.has(LINE.notIssued), page.has(LINE.moment), page.has(LINE.unknown)], [true, true, false]);
  assert.ok(page.focused().includes(LINE.notIssued), "the new state has the focus");
  const reads = count("reconcile");
  for (const seconds of [5, 10, 20, 45]) await page.pass(seconds);
  assert.deepEqual([count("reconcile"), count("list")], [reads, lists + 1], "a draft is not read again, and the list was read once for the new stage");
  assert.deepEqual(page.foot(), ["Revisar"]);
  await page.click("Revisar");
  assert.deepEqual(page.says(), SAYS.notIssued(LINE.moment), "Revisar opens with the reason");
});

test("an answer that comes while the person is on a button leaves the focus there", async () => {
  const page = await mount({ record: sentInvoice("waiting") });
  await page.openRow();
  const close = document.querySelector<HTMLElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]');
  close?.focus();
  page.server.record = sentInvoice("accepted");
  await page.pass(5);
  assert.deepEqual([page.badge()[0], document.activeElement?.getAttribute("aria-label")], ["Emitida", "Cerrar"]);
});

test("an issued invoice with no files yet asks by itself, then offers Consultar estado, and the files take its place when they come", async () => {
  const page = await mount({ record: sentInvoice("accepted", { artifacts_ready: false }) });
  await page.openRow();
  assert.deepEqual(page.badge(), ["Emitida", "approved"]); assert.ok(page.has(LINE.files));
  assert.deepEqual(page.foot(), []);
  for (const seconds of [5, 5, 10, 20, 45]) await page.pass(seconds);
  assert.ok(page.has(LINE.files));
  assert.deepEqual(page.foot(), ["Consultar estado"]);
  page.server.record = sentInvoice("accepted");
  await page.click("Consultar estado");
  assert.equal(page.has(LINE.files), false);
  assert.deepEqual(page.foot(), FILES);
  assert.equal(page.routes().filter(route => route === "list").length, 1, "files that come change no stage, so the list is not read again");
});
