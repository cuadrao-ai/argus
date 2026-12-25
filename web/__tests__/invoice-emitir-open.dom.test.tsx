import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SavedInvoice, SendState } from "@/lib/business-invoices-api";
import { invoiceScope, sentInvoice } from "./fixtures/business-invoice-fixture";
import { EDITOR, LINE, READER, heardAs, held, invoiceEmitirFixture, lost, mount, onRevisar, refusal, type Route } from "./fixtures/invoice-emitir-page";

await invoiceEmitirFixture();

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
  ["rejected", { authority_reason: { code: "1385", message: "El RNC del comprador no es válido." } }, ["Código de la DGII: 1385", "El RNC del comprador no es válido."], [LINE.rejected]],
  ["accepted", {}, [], [LINE.files]],
])("a Lector who opens an invoice whose send is %s %j reads %j, with no button and never %j, which asks to edit or to issue", async (state, more, says, hides) => {
  const page = await mount({ record: sentInvoice(state, more), permissions: READER });
  await page.openRow();
  for (const line of [...says, "Puedes consultar esta factura. No tienes permiso para cambiarla."]) assert.ok(page.has(line), `the Lector reads «${line}»`);
  for (const line of hides) assert.equal(page.has(line), false, `the Lector never reads «${line}»`);
  assert.equal(document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])').length, 0);
  assert.deepEqual(page.routes().filter(route => route !== "list" && route !== "read"), [], "a Lector only reads");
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
  assert.deepEqual(page.badge(), ["Emitida", "confirmed"]);
  assert.equal(page.routes().filter(route => route === "list").length, lists + 1);
  assert.deepEqual([page.buttons("Consultar estado").length, page.buttons("PDF oficial").length], [0, 1]);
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
  page.server.record = sentInvoice("waiting");
  await page.openRow();
  assert.deepEqual([page.badge()?.[0], page.rowBadge(), lists()], ["En proceso", "En proceso", 2]);
  page.on("list", () => ({ items: [], total: 0, page: 1, page_size: 25, stage_counts: { [page.server.record!.stage]: 1 }, summaries: [], query_version: "synthetic" }));
  await page.act(async () => document.querySelector<HTMLButtonElement>('[role="tab"]:nth-of-type(2)')!.click()); await page.settle();
  assert.deepEqual([page.rowBadge(), lists()], [null, 3], "the tab «Borradores» has no row for an invoice in process");
  for (const seconds of [5, 5, 10]) await page.pass(seconds);
  assert.equal(lists(), 3, "reads that find the same stage read no list");
  page.server.record = sentInvoice("accepted");
  await page.pass(20);
  assert.deepEqual([page.badge()?.[0], lists()], ["Emitida", 4]);
});

test.each<[SendState | null, Partial<NonNullable<SavedInvoice["issuance"]>>, string[], string[], string[]]>([
  [null, {}, [], ["Editar borrador", "Revisar"], ["Revisar"]],
  ["sending", {}, ["Emitiendo…"], [], []],
  ["unknown", {}, [LINE.unknown], [], []],
  ["accepted", { artifacts_ready: false }, [LINE.files], [], []],
  ["accepted_conditional", { authority_reason: { code: "1385", message: "El comprobante tiene una observación." } }, ["Aceptada con observaciones", "Código de la DGII: 1385", "El comprobante tiene una observación."], ["XML oficial", "PDF oficial"], []],
  ["rejected", { authority_reason: { code: "1385", message: "El RNC del comprador no es válido." } }, [LINE.rejected, "Código de la DGII: 1385", "El RNC del comprador no es válido."], ["Editar"], ["Editar"]],
  ["rejected", {}, [LINE.rejected], ["Editar"], ["Editar"]],
  ["not_sent", { diagnostic: "number_in_progress" }, [LINE.notIssued, LINE.number], ["Editar borrador", "Revisar"], ["Revisar"]],
])("an open invoice whose send is %s %j says %j and offers %j, with %j in green", async (state, more, lines, actions, green) => {
  const page = await mount({ record: sentInvoice(state, more) });
  page.on("reconcile", () => new Promise(() => {}));
  await page.openRow();
  for (const line of lines) assert.ok(page.has(line), `the record says «${line}»`);
  assert.equal(page.has("Código de la DGII"), lines.some(line => line.startsWith("Código de la DGII")));
  assert.deepEqual([...document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])')].map(button => button.textContent), actions);
  assert.deepEqual(page.green(), green);
  for (const hidden of ["Cobros", "Correcciones", "Envío"]) assert.equal(page.has(hidden), false, `«${hidden}» is hidden`);
  assert.equal(page.documentText().includes("Comercial Sintética SRL"), state !== null && state !== "not_sent", "only a sent invoice shows the seller that the server printed");
  assert.equal(document.querySelector('[data-testid="invoice-customer-document"] small')?.parentElement?.nextElementSibling?.textContent, "RD$ 1,500.00", "the line has its amount, which for a send that counts is only in the printed copy");
});

test("a rejected invoice that the person corrected shows what is saved now, with the total of the list, and its amounts in the editor", async () => {
  const saved = sentInvoice("rejected"), price = "2000.00";
  const corrected: SavedInvoice = { ...saved, version: 2, data: { ...saved.data, items: [{ ...saved.data.items[0], price }], notes: "Precio corregido" }, amounts: { subtotal: price, discount: "0.00", tax: "360.00", total: "2360.00" }, line_amounts: [{ id: "line-1", net: price, total: "2360.00" }] };
  const page = await mount({ record: corrected });
  await page.openRow();
  assert.deepEqual(page.badge(), ["Rechazada", "failed"]); assert.equal(page.title(), "E320000000001");
  for (const text of ["Comercial Sintética SRL", "1 × 2,000.00", "RD$ 2,360.00", "Precio corregido"]) assert.ok(page.documentText().includes(text), `the document shows «${text}»`);
  assert.equal(page.documentText().includes("1,770.00"), false, "the total of the rejected copy is not beside the corrected lines");
  assert.ok(document.querySelector("tbody tr")?.textContent?.includes("2,360.00"), "the list has the same total");
  const start = page.calls.length;
  await page.click("Editar"); await page.click("Siguiente");
  assert.equal(document.querySelector('[data-testid="invoice-editor"] fieldset[data-expanded="true"] strong')?.textContent, "RD$ 2,360.00");
  assert.equal(page.routes(start).includes("amounts"), false, "the saved amounts need no request");
});

test("an invoice that may be at the DGII never offers Editar or Emitir, and says where to write when the reads end", async () => {
  const page = await mount({ record: sentInvoice("unknown") });
  await page.openRow();
  assert.equal(page.has(LINE.support), false);
  for (const seconds of [5, 5, 10, 20, 45]) await page.pass(seconds);
  assert.ok(page.has(LINE.unknown)); assert.ok(page.has(LINE.support));
  assert.deepEqual([...document.querySelectorAll('[data-testid="side-drawer"] button:not([aria-label])')].map(button => button.textContent), ["Consultar estado"]);
  page.on("reconcile", lost);
  await page.click("Consultar estado");
  assert.ok(page.has("No pudimos actualizar.")); assert.deepEqual(page.badge(), ["Por confirmar", "uncertain"]);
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
  assert.deepEqual([page.off("Consultar estado"), state.querySelectorAll("svg").length, said], [[true], 1, []], "off and turning while it asks, with nothing said yet");
  assert.deepEqual([button.disabled, document.activeElement === button], [false, true], "a disabled button drops the keyboard focus, so it is off another way and the focus stays");
  assert.equal(page.routes().filter(route => route === "reconcile").length, asked + 1, "a second tap asks nothing while the first is open");
  check.release(sentInvoice("waiting")); await page.settle();
  heard.disconnect();
  assert.deepEqual([page.off("Consultar estado"), state.querySelectorAll("svg").length, document.activeElement === button], [[false], 0, true]);
  assert.deepEqual(said, [LINE.waiting], "a screen reader hears the state again");
  assert.deepEqual(page.badge(), ["En proceso", "processing"]);
});

test("a new state is heard: the badge of the open invoice is a status, and it takes the focus when the lines that held it go", async () => {
  const page = await mount({ record: sentInvoice("waiting") });
  await page.openRow();
  const badge = () => document.querySelector('[data-testid="side-drawer"] [role="status"] [data-state]')?.textContent ?? null;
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
  assert.deepEqual(page.badge(), ["Borrador", "draft"]);
  assert.deepEqual([page.has(LINE.notIssued), page.has(LINE.moment), page.has(LINE.unknown)], [true, true, false]);
  assert.ok(page.focused().includes(LINE.notIssued), "the new state has the focus");
  const reads = count("reconcile");
  for (const seconds of [5, 10, 20, 45]) await page.pass(seconds);
  assert.deepEqual([count("reconcile"), count("list")], [reads, lists + 1], "a draft is not read again, and the list was read once for the new stage");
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
  assert.deepEqual(page.badge(), ["Emitida", "confirmed"]); assert.ok(page.has(LINE.files));
  assert.deepEqual([page.buttons("Consultar estado").length, page.buttons("PDF oficial").length], [0, 0]);
  for (const seconds of [5, 5, 10, 20, 45]) await page.pass(seconds);
  assert.ok(page.has(LINE.files));
  assert.deepEqual([page.buttons("Consultar estado").length, page.buttons("PDF oficial").length], [1, 0]);
  page.server.record = sentInvoice("accepted");
  await page.click("Consultar estado");
  assert.equal(page.has(LINE.files), false);
  assert.deepEqual([page.buttons("Consultar estado").length, page.buttons("XML oficial").length, page.buttons("PDF oficial").length], [0, 1, 1]);
  assert.equal(page.routes().filter(route => route === "list").length, 1, "files that come change no stage, so the list is not read again");
});

test("a file that is not here yet says so, and an Editor downloads by the invoice", async () => {
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR });
  await page.openRow();
  page.on("file", () => refusal(409, "invoice_artifact_unavailable"));
  await page.click("PDF oficial");
  assert.ok(page.has("No pudimos descargar el archivo. Revisa tu acceso e inténtalo de nuevo."));
  assert.equal(page.routes().at(-1), "file");
});

test("XML and PDF tapped one after the other both arrive, each named after the number of the invoice", async () => {
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR });
  await page.openRow();
  const files = { xml: held(), pdf: held() };
  page.on("file", (_, __, path) => files[path.endsWith("/pdf") ? "pdf" : "xml"].answer);
  await page.click("XML oficial"); await page.click("PDF oficial");
  files.xml.release(undefined); files.pdf.release(undefined); await page.settle();
  assert.deepEqual([...page.files].sort(), ["E320000000001.pdf", "E320000000001.xml"]);
  assert.equal(page.has("No pudimos descargar el archivo."), false);
});

/** Two issued invoices in the list, each opened by its row. */
async function twoIssued() {
  const first = sentInvoice("accepted"), second = { ...sentInvoice("accepted", { number: "E320000000002" }), id: "10000000-0000-4000-8000-000000000009" };
  const page = await mount({ record: first, permissions: EDITOR });
  page.on("list", () => ({ items: [first, second], total: 2, page: 1, page_size: 25, stage_counts: { issued: 2 }, summaries: [], query_version: "synthetic" }));
  page.on("read", (_, __, path) => path.endsWith(second.id) ? second : first);
  await page.act(async () => document.querySelectorAll<HTMLButtonElement>('[role="tab"]')[2].click()); await page.settle();
  const row = (index: number) => page.act(async () => document.querySelectorAll<HTMLButtonElement>("tbody tr td:first-child button")[index].click());
  const cuts = () => page.calls.filter(call => call.route === "file").map(call => call.cut());
  return { page, second, row, open: async (index: number) => { await row(index); await page.settle(); }, cuts };
}
const FILE_FAILED = "No pudimos descargar el archivo.";

test("a file that fails says so on its own invoice, never on another that is open by then, and only until the invoice opens again", async () => {
  const { page, open } = await twoIssued();
  await open(0);
  const file = held(); page.on("file", () => file.answer);
  await page.click("PDF oficial");
  await open(1);
  file.release(refusal(409, "invoice_artifact_unavailable")); await page.settle();
  assert.deepEqual([page.title(), page.has(FILE_FAILED), document.querySelector('[data-testid="invoice-record"] [role="status"]') === null], ["E320000000002", false, true], "the other invoice says nothing, and has no empty place for it");
  page.on("file", () => refusal(409, "invoice_artifact_unavailable"));
  await page.click("PDF oficial");
  assert.equal(heardAs(FILE_FAILED), "alert", "its own file that fails says so, as an alert");
  await open(0);
  assert.deepEqual([page.title(), page.has(FILE_FAILED)], ["E320000000001", false]);
  await open(1);
  assert.deepEqual([page.title(), page.has(FILE_FAILED)], ["E320000000002", false], "the line was for that visit");
});

test("the line of a failed file goes when the file is asked again", async () => {
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR });
  await page.openRow();
  page.on("file", (_, count) => count === 0 ? refusal(409, "invoice_artifact_unavailable") : undefined);
  await page.click("PDF oficial");
  assert.ok(page.has(FILE_FAILED));
  await page.click("PDF oficial");
  assert.deepEqual([page.has(FILE_FAILED), page.files], [false, ["E320000000001.pdf"]]);
});

test("the same file asked on one invoice and then on another arrives for both", async () => {
  const { page, open, cuts } = await twoIssued();
  await open(0);
  const files = [held(), held()]; page.on("file", (_, count) => files[count].answer);
  await page.click("XML oficial"); await open(1); await page.click("XML oficial");
  assert.deepEqual(cuts(), [false, false], "the second invoice does not stop the file of the first");
  files[0].release(undefined); files[1].release(undefined); await page.settle();
  assert.deepEqual([...page.files].sort(), ["E320000000001.xml", "E320000000002.xml"]);
});

test("a second tap on the same file stops the first, so one file arrives", async () => {
  const { page, open, cuts } = await twoIssued();
  await open(0);
  const files = [held(), held()]; page.on("file", (_, count) => files[count].answer);
  await page.click("PDF oficial"); await page.click("PDF oficial");
  assert.deepEqual(cuts(), [true, false]);
  files[0].release(undefined); files[1].release(undefined); await page.settle();
  assert.deepEqual(page.files, ["E320000000001.pdf"]);
});

test("a download never ends the read of the invoice that is opening, and that read never ends the download", async () => {
  const { page, second, open, row, cuts } = await twoIssued();
  await open(0);
  const read = held(), file = held();
  page.on("read", () => read.answer); page.on("file", () => file.answer);
  await row(1);
  await page.click("PDF oficial");
  assert.deepEqual([page.calls.findLast(call => call.route === "read")?.cut(), cuts()], [false, [false]]);
  read.release(second); file.release(undefined); await page.settle();
  assert.deepEqual([page.title(), page.files], ["E320000000002", ["E320000000001.pdf"]]);
});

test("leaving the screen stops the files that are on their way", async () => {
  const { page, open, cuts } = await twoIssued();
  await open(0);
  const files = [held(), held()]; page.on("file", (_, count) => files[count].answer);
  await page.click("XML oficial"); await open(1); await page.click("PDF oficial");
  assert.deepEqual(cuts(), [false, false]);
  await page.leave();
  assert.deepEqual(cuts(), [true, true], "the file of each invoice");
});
