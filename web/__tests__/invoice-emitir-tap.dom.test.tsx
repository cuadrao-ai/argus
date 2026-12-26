import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SavedInvoice } from "@/lib/business-invoices-api";
import { supportEmail } from "@/lib/support-email";
import { reviewDigest, sentInvoice, serverCopy } from "./fixtures/business-invoice-fixture";
import { LINE, heardAs, held, registerEmitirPage, lost, mount, onRevisar, refusal, unmount, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

const PENCILS = ["Editar cliente", "Editar detalles", "Editar condiciones"];
/** The pencils stay as drawn while a send is open, and none opens its step. */
async function pencilsWait(page: Page) {
  const heading = page.heading();
  for (const pencil of PENCILS) { await page.click(pencil); assert.equal(page.heading(), heading, `«${pencil}» waits`); }
}
const closeX = async (page: Page) => { const x = document.querySelector<HTMLButtonElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]')!; await page.act(async () => x.click()); await page.settle(); };
/** Nobody leaves the screen that sent the invoice while its answer is on the way. */
async function staysOpen(page: Page) {
  await closeX(page);
  await page.act(async () => { (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })); });
  assert.deepEqual([page.editorOpen(), document.querySelector('[role="alertdialog"]') === null], [true, true], "the panel stays, and asks nothing");
}

test("a second tap while the send is open sends once, and everything else is off", async () => {
  const send = held();
  const page = await onRevisar({}, page => page.on("issue", () => send.answer));
  await page.pass(0.6);
  const [emitir] = page.buttons("Emitir factura");
  await page.act(async () => { emitir.click(); emitir.click(); }); await page.settle();
  assert.ok(page.has("Emitiendo…"));
  assert.deepEqual(page.off("Volver"), [true]);
  await pencilsWait(page); await staysOpen(page);
  await page.click("Emitiendo…");
  assert.equal(page.routes().filter(route => route === "issue").length, 1);
  page.server.record = sentInvoice("waiting"); send.release(page.server.record); await page.settle();
  assert.deepEqual(page.badge(), ["En proceso", "neutral"]);
  assert.ok(page.focused().includes(LINE.waiting), "the result has the focus");
});

test.each(["review", "save"] as const)("an invoice already sent from another tab opens its record with the reason when the %s is refused, and nothing goes out", async route => {
  const page = await mount();
  await page.editDraft(); await page.click("Siguiente");
  if (route === "save") await page.fill("#invoice-line-1-description", "Otra descripción");
  page.on(route, () => { page.server.record = sentInvoice("waiting"); return refusal(409, "invoice_already_prepared"); });
  await page.click("Siguiente"); await page.click("Siguiente");
  assert.equal(page.editorOpen(), false);
  assert.ok(page.has(LINE.sent)); assert.deepEqual(page.badge(), ["En proceso", "neutral"]);
  assert.equal(page.routes().includes("issue"), false);
  assert.deepEqual([page.buttons("Emitir factura").length, page.buttons("Editar borrador").length, page.buttons("Revisar").length], [0, 0, 0]);
});

test.each<[string, () => SavedInvoice, string]>([
  ["rejects it", () => sentInvoice("rejected", REJECTION), LINE.rejected],
  ["never got it", () => sentInvoice("not_sent", { diagnostic: "service_unreachable" }), LINE.notIssued],
])("the line that says the invoice cannot change goes when the DGII %s, because then it can", async (_, later, line) => {
  const page = await onRevisar({}, page => page.on("review", () => { page.server.record = sentInvoice("waiting"); return refusal(409, "invoice_already_prepared"); }));
  assert.deepEqual([page.has(LINE.sent), page.has(LINE.waiting)], [true, true]);
  page.server.record = later();
  await page.pass(5);
  assert.deepEqual([page.has(line), page.has(LINE.sent)], [true, false]);
});

test.each(["review", "save"] as const)("when the %s says that the invoice was already sent and its read fails, the editor closes and the list says so, with Reintentar", async route => {
  const page = await mount();
  await page.editDraft(); await page.click("Siguiente");
  if (route === "save") await page.fill("#invoice-line-1-description", "Otra descripción");
  page.on(route, () => { page.server.record = sentInvoice("waiting"); return refusal(409, "invoice_already_prepared"); });
  page.on("read", lost);
  await page.click("Siguiente"); await page.click("Siguiente");
  assert.deepEqual([page.editorOpen(), page.badge(), page.has("No pudimos cargar estos datos."), page.buttons("Reintentar").length, page.has("Descartar cambios")], [false, null, true, 1, false]);
  assert.equal(page.routes().includes("issue"), false);
  await page.click("Reintentar");
  assert.deepEqual([page.rowBadge(), page.buttons("Reintentar").length], ["En proceso", 0]);
});

test("a change after the review shows the new copy and asks for a new tap", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => refusal(409, "invoice_review_changed")));
  page.on("review", () => ({ digest: "e".repeat(64), representation: { ...serverCopy(), seller: { ...serverCopy().seller, legal_name: "Comercial Renovada SRL" } } }));
  await page.emitir();
  assert.ok(page.has(LINE.changed)); assert.ok(page.documentText().includes("Comercial Renovada SRL"));
  assert.equal(page.routes().filter(route => route === "issue").length, 1, "the screen never sends again by itself");
  page.on("issue", () => undefined);
  await page.emitir();
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body.digest), [reviewDigest, "e".repeat(64)]);
  assert.deepEqual(page.badge(), ["Emitida", "approved"]);
});

test.each([["number_already_used", [LINE.notIssued, LINE.number]], ["service_unreachable", [LINE.notIssued, LINE.moment]], ["certificate_expired", [LINE.notIssued, LINE.certificate, LINE.support]]])("an invoice that did not go out for %s stays on Revisar with the reason, and Emitir sends the same review again", async (diagnostic, lines) => {
  const page = await onRevisar({}, page => page.on("issue", (_, count) => count === 0 ? (page.server.record = sentInvoice("not_sent", { diagnostic })) : undefined));
  await page.emitir();
  assert.equal(page.editorOpen(), true); assert.equal(page.heading(), "Tu factura está lista");
  for (const line of lines) assert.ok(page.has(line), `Revisar shows «${line}»`);
  assert.ok(page.focused().includes(LINE.notIssued), "the result has the focus");
  await page.emitir();
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body), [{ expected_version: 1, digest: reviewDigest }, { expected_version: 1, digest: reviewDigest }]);
  assert.deepEqual(page.badge(), ["Emitida", "approved"]);
});

test("a reason with no words of its own says where to write and keeps the reference of the answer", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => (page.server.record = sentInvoice("not_sent", { diagnostic: "sequence_expiry" }))));
  await page.emitir();
  assert.ok(page.has(LINE.notIssued)); assert.ok(page.has(`Si crees que es un error, escríbenos a ${supportEmail}.`));
  assert.equal(document.querySelector('[data-testid="error-reference"]')?.getAttribute("title"), "synthetic-answer-0001");
  assert.equal(page.buttons("Emitir factura").length, 1);
});

test("a tap with no answer keeps «Emitiendo…» and reads only 3 s later, so a send that the server records after the connection dropped is found", async () => {
  const page = await onRevisar({}, page => page.on("issue", lost));
  const start = page.calls.length;
  await page.emitir();
  await page.pass(2.9);
  assert.deepEqual(page.routes(start), ["issue"], "nothing is read before 3 s");
  assert.ok(page.has("Emitiendo…")); assert.equal(page.has(LINE.notIssued), false);
  assert.deepEqual(page.off("Volver"), [true]);
  await pencilsWait(page); await staysOpen(page);
  page.server.record = sentInvoice("sending");
  await page.pass(0.1);
  assert.deepEqual(page.routes(start).slice(0, 2), ["issue", "read"]);
  assert.equal(page.editorOpen(), false); assert.deepEqual(page.badge(), ["En proceso", "neutral"]);
  assert.deepEqual([page.buttons("Emitir factura").length, page.has(LINE.notIssued)], [0, false]);
});

test.each<[string, (page: Page) => void, string]>([
  ["found no send", () => {}, LINE.notIssued],
  ["failed", page => page.on("read", lost), LINE.unknown],
])("closing after a tap with no answer goes to the list and reads it again, also when the read %s", async (_, script, line) => {
  const page = await onRevisar({}, page => page.on("issue", lost));
  script(page);
  await page.emitir(); await page.pass(3);
  assert.ok(page.has(line));
  const lists = page.routes().filter(route => route === "list").length;
  const [x] = [...document.querySelectorAll<HTMLButtonElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]')];
  await page.act(async () => x.click()); await page.settle();
  assert.deepEqual([page.editorOpen(), page.routes().filter(route => route === "list").length], [false, lists + 1]);
  assert.equal(page.badge(), null, "the draft that was open before the tap does not come back: the list says what it is now");
});

test("after a send that did not go out, the draft goes back to the list and says why when it opens again", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => (page.server.record = sentInvoice("not_sent", { diagnostic: "service_unreachable" }))));
  await page.emitir(); await closeX(page);
  assert.deepEqual([page.editorOpen(), page.badge(), page.rowBadge()], [false, null, "Borrador"]);
  await page.openRow();
  assert.deepEqual([page.has(LINE.notIssued), page.has(LINE.moment)], [true, true], "Revisar says what the tap found, as it does after a reload");
});

const listReads = (page: Page) => page.routes().filter(route => route === "list").length;

test("closing after a refusal with no name whose read failed goes to the list and reads it again", async () => {
  const page = await onRevisar({}, page => { page.on("issue", () => refusal(409, "invoice_version_invalid")); page.on("read", (_, count) => count === 1 ? lost() : undefined); });
  await page.emitir();
  assert.deepEqual([page.has(LINE.unknown), page.buttons("Consultar estado").length], [true, 1]);
  const lists = listReads(page);
  await closeX(page);
  assert.deepEqual([page.editorOpen(), listReads(page) - lists, page.badge()], [false, 1, null], "nobody here knows what the draft is now, so the list says it");
});

test("the next editor forgets a tap that got no answer: it closes and reads no list", async () => {
  const page = await onRevisar({}, page => page.on("issue", lost));
  await page.emitir(); await page.pass(3);
  await closeX(page);
  await page.editDraft();
  const lists = listReads(page);
  await closeX(page);
  assert.deepEqual([page.editorOpen(), listReads(page) - lists], [false, 0]);
});

test("a lost answer with no attempt offers Emitir again, and with a failed read only Consultar estado", async () => {
  const page = await onRevisar({}, page => page.on("issue", lost));
  await page.emitir(); await page.pass(3);
  assert.ok(page.has(LINE.notIssued)); assert.ok(page.has(LINE.moment)); assert.equal(page.buttons("Emitir factura").length, 1);
  page.on("read", lost);
  await page.emitir(); await page.pass(3);
  assert.ok(page.has(LINE.unknown));
  assert.deepEqual(["Emitir factura", "Consultar estado"].map(text => page.buttons(text).length), [0, 1]);
  assert.deepEqual([...PENCILS, "Volver"].map(name => page.buttons(name).length), [0, 0, 0, 0], "no step opens, and there is no way back: a second invoice is the risk");
  const read = held(), reads = () => page.routes().filter(route => route === "read").length, asked = reads();
  page.on("read", () => read.answer);
  const [button] = page.buttons("Consultar estado"); button.focus();
  await page.click("Consultar estado"); await page.click("Consultar estado");
  assert.deepEqual([reads(), page.off("Consultar estado")], [asked + 1, [true]], "«Consultar estado» asks once at a time");
  assert.deepEqual([button.disabled, document.activeElement === button], [false, true], "a disabled button drops the keyboard focus, so it is off another way and the focus stays");
  read.release(Response.error()); await page.settle();
  assert.ok(page.has("No pudimos actualizar.")); assert.equal(page.buttons("Emitir factura").length, 0, "a failed read changes nothing");
  assert.deepEqual([page.off("Consultar estado"), document.activeElement === button], [[false], true], "the person can ask again from the keyboard");
  page.on("read", () => (page.server.record = sentInvoice("waiting")));
  await page.click("Consultar estado");
  assert.equal(page.editorOpen(), false); assert.deepEqual(page.badge(), ["En proceso", "neutral"]);
});

const REJECTION = { authority_reason: { code: "1385", message: "El RNC del comprador no es válido." } };
test.each<[string, SavedInvoice, SavedInvoice, string[] | null]>([
  ["no send, and now one is in process", sentInvoice(), sentInvoice("sending"), null],
  ["a send that did not go out, and now its number is in process", sentInvoice("not_sent", { diagnostic: "service_unreachable" }), sentInvoice("waiting"), null],
  ["a send that did not go out, and now the DGII rejected its number", sentInvoice("not_sent", { diagnostic: "service_unreachable" }), sentInvoice("rejected"), null],
  ["a send that did not go out, which is still the last one", sentInvoice("not_sent", { diagnostic: "certificate_expired" }), sentInvoice("not_sent", { diagnostic: "certificate_expired" }), [LINE.notIssued, LINE.moment]],
  ["a rejection, which is still the last send", sentInvoice("rejected", REJECTION), sentInvoice("rejected", REJECTION), [LINE.notIssued, LINE.moment]],
  ["a rejection, and now another number is rejected", sentInvoice("rejected", REJECTION), sentInvoice("rejected", { number: "E320000000002" }), null],
  ["a rejection, and now another number did not go out", sentInvoice("rejected", REJECTION), sentInvoice("not_sent", { number: "E320000000002", diagnostic: "certificate_expired" }), [LINE.notIssued, LINE.certificate]],
])("a tap with no answer on an invoice that had %s: only a send that was not there at the review is this tap's", async (_, before, after, stays) => {
  const page = await mount({ record: before });
  await page.openRow();
  if (before.stage === "rejected") { await page.click("Editar"); for (let step = 0; step < 3; step += 1) await page.click("Siguiente"); }
  page.on("issue", () => { page.server.record = after; return lost(); });
  await page.emitir(); await page.pass(3);
  assert.equal(page.editorOpen(), stays !== null);
  if (stays === null) { assert.deepEqual([page.title(), page.badge()?.[0], page.buttons("Emitir factura").length], [after.issuance?.number, { processing: "En proceso", rejected: "Rechazada" }[after.stage as "processing" | "rejected"], 0]); return; }
  for (const line of stays) assert.ok(page.has(line), `Revisar says «${line}»`);
  assert.deepEqual([page.buttons("Emitir factura").length, page.has(LINE.rejected), page.has("Código de la DGII")], [1, false, false], "the older send is not the answer to this tap");
});

const NOT_SENT = sentInvoice("not_sent", { number: "E320000000002", diagnostic: "service_unreachable" });
test.each<[string, SavedInvoice, (page: Page) => void, (page: Page) => Promise<void>, [string, number]]>([
  ["a rejected invoice, by the answer to the tap", sentInvoice("rejected", REJECTION), page => page.on("issue", () => (page.server.record = NOT_SENT)), async () => {}, ["Borrador", 1]],
  ["a rejected invoice, by the read after a refusal with no name", sentInvoice("rejected", REJECTION), page => page.on("issue", () => { page.server.record = NOT_SENT; return refusal(409, "invoice_version_invalid"); }), async () => {}, ["Borrador", 1]],
  ["a rejected invoice, by «Consultar estado» when that read failed", sentInvoice("rejected", REJECTION), page => { page.on("issue", () => { page.server.record = NOT_SENT; return refusal(409, "invoice_version_invalid"); }); page.on("read", (_, count) => count === 1 ? lost() : undefined); }, async page => { await page.click("Consultar estado"); }, ["Borrador", 1]],
  ["a first draft, which was a draft already", sentInvoice(), page => page.on("issue", () => (page.server.record = NOT_SENT)), async () => {}, ["Borrador", 0]],
])("a send that did not go out leaves a draft, and the list says so: %s", async (_, before, script, then, [badge, reads]) => {
  const page = await mount({ record: before });
  await page.openRow();
  if (before.stage === "rejected") { await page.click("Editar"); for (let step = 0; step < 3; step += 1) await page.click("Siguiente"); }
  script(page);
  const lists = () => page.routes().filter(route => route === "list").length, asked = lists();
  await page.emitir(); await then(page);
  assert.ok(page.has(LINE.notIssued));
  assert.deepEqual([page.rowBadge(), lists() - asked], [badge, reads]);
});

test("after a second send that did not go out, closing the editor of a rejected invoice asks nothing, saves nothing, and the list was read once", async () => {
  const page = await mount({ record: sentInvoice("rejected", REJECTION) });
  await page.openRow(); await page.click("Editar"); for (let step = 0; step < 3; step += 1) await page.click("Siguiente");
  page.on("issue", () => (page.server.record = NOT_SENT));
  const count = (route: "list" | "save") => page.routes().filter(called => called === route).length, lists = count("list");
  await page.emitir();
  const [x] = [...document.querySelectorAll<HTMLButtonElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]')];
  await page.act(async () => x.click()); await page.settle();
  assert.deepEqual([page.editorOpen(), page.has("Descartar cambios"), count("save"), count("list") - lists], [false, false, 0, 1]);
  assert.deepEqual([page.badge(), page.rowBadge()], [null, "Borrador"]);
});

test("a lost answer never moves the tap to a version that this screen did not review", async () => {
  const page = await onRevisar({}, page => page.on("issue", (body, count) => {
    if (count === 0) { page.server.record = { ...sentInvoice(), version: 2, data: { ...sentInvoice().data, notes: "Nota de otra pestaña" } }; return lost(); }
    return body.expected_version === 2 ? undefined : refusal(409, "invoice_version_conflict");
  }));
  await page.emitir(); await page.pass(3);
  await page.emitir();
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body.expected_version), [1, 1]);
  assert.ok(page.has(LINE.conflict)); assert.equal(page.buttons("Emitir factura").length, 0);
  await page.click("Recargar datos");
  assert.ok(page.documentText().includes("Nota de otra pestaña"), "the document shows the version that goes out");
  await page.emitir();
  assert.equal(page.calls.findLast(call => call.route === "issue")?.body.expected_version, 2);
});

test("a refusal that can come after the send is read like a lost answer, so Emitir never shows over a live send", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => { page.server.record = sentInvoice("unknown"); return refusal(409, "invoice_observation_conflict"); }));
  const start = page.calls.length;
  await page.emitir();
  assert.deepEqual(page.routes(start).slice(0, 2), ["issue", "read"]);
  assert.equal(page.editorOpen(), false); assert.deepEqual(page.badge(), ["Sin respuesta", "caution"]);
  assert.equal(page.buttons("Emitir factura").length, 0);
});

test("a refusal with no words of its own, and no send behind it, says where to write with the reference of the refusal", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => refusal(409, "invoice_version_invalid")));
  await page.emitir();
  assert.ok(page.has(LINE.notIssued)); assert.ok(page.has(`Si crees que es un error, escríbenos a ${supportEmail}.`));
  assert.equal(document.querySelector('[data-testid="error-reference"]')?.getAttribute("title"), "synthetic-request-0001");
  assert.equal(page.buttons("Emitir factura").length, 1);
});

test.each<[string, number, (page: Page) => Promise<void>, SavedInvoice?]>([
  ["the review", 403, async page => { page.on("review", () => refusal(403, "business_permission_denied")); await page.openRow(); }],
  ["the tap", 403, async page => { page.on("issue", () => refusal(403, "business_permission_denied")); await page.openRow(); await page.emitir(); }],
  ["the tap", 401, async page => { page.on("issue", () => refusal(401, "session_expired")); await page.openRow(); await page.emitir(); }],
  ["the read after a tap with no answer", 403, async page => { page.on("issue", lost); await page.openRow(); page.on("read", () => refusal(403, "business_permission_denied")); await page.emitir(); await page.pass(3); }],
  ["a read of the open invoice", 403, async page => { page.server.record = sentInvoice("waiting"); page.on("reconcile", () => refusal(403, "business_permission_denied")); await page.openRow(); }, sentInvoice("unknown")],
  ["a read of the open invoice", 401, async page => { page.server.record = sentInvoice("waiting"); page.on("reconcile", () => refusal(401, "session_expired")); await page.openRow(); }, sentInvoice("unknown")],
])("access that is lost during %s (%i) leaves only the line that says so, and nothing asks again", async (_, __, lose, record = sentInvoice()) => {
  const page = await mount({ record });
  await lose(page);
  assert.equal(document.querySelector('[role="alert"]')?.textContent, "No tienes acceso a esta función.");
  assert.deepEqual([page.editorOpen(), page.badge(), document.querySelectorAll("tbody tr").length, page.buttons("Emitir factura").length], [false, null, 0, 0]);
  const asked = page.calls.length;
  await page.pass(600);
  assert.deepEqual(page.routes(asked), []);
});

test("totals from an older calculation are saved and reviewed once more without a word, and twice says to reload", async () => {
  const page = await onRevisar({}, page => page.on("review", (_, count) => count === 0 ? refusal(409, "invoice_totals_version_changed") : undefined));
  assert.deepEqual(page.routes().filter(route => route !== "list" && route !== "read"), ["review", "save", "review"]);
  assert.equal(page.heading(), "Tu factura está lista");
  assert.deepEqual([page.has(LINE.conflict), page.has(LINE.changed)], [false, false], "the person had seen no copy yet, so nothing changed for them");
  await unmount();
  const stuck = await onRevisar({}, page => page.on("review", () => refusal(409, "invoice_totals_version_changed")));
  assert.equal(stuck.routes().filter(route => route === "save").length, 1);
  assert.ok(stuck.has(LINE.conflict)); assert.deepEqual([stuck.buttons("Recargar datos").length, stuck.buttons("Emitir factura").length], [1, 0]);
});

test("totals that the tap finds old are saved and reviewed again, and the new copy asks for a new tap with the line that says the data changed", async () => {
  const page = await onRevisar({}, page => page.on("issue", (_, count) => count === 0 ? refusal(409, "invoice_totals_version_changed") : undefined));
  page.on("review", () => ({ digest: "e".repeat(64), representation: { ...serverCopy(), totals: { ...serverCopy().totals, total: "1800.00" } } }));
  const start = page.calls.length;
  await page.emitir();
  assert.deepEqual(page.routes(start), ["issue", "save", "review"]);
  assert.ok(page.has(LINE.changed)); assert.ok(page.documentText().includes("RD$ 1,800.00"), "the new total is on the copy");
  assert.ok(page.focused().includes(LINE.changed), "the line has the focus");
  await page.pass(5);
  assert.equal(page.routes().filter(route => route === "issue").length, 1, "the screen never sends the new total by itself");
  await page.emitir();
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body.digest), [reviewDigest, "e".repeat(64)]);
  assert.deepEqual(page.badge(), ["Emitida", "approved"]);
});

test("Recargar datos that finds the invoice sent from another tab opens its record with the reason, and the list says its state", async () => {
  const review = held();
  const page = await onRevisar();
  page.on("review", (_, count) => count === 1 ? refusal(409, "invoice_version_conflict") : review.answer);
  await page.click("Editar condiciones"); await page.click("Siguiente");
  page.server.record = sentInvoice("waiting");
  const lists = () => page.routes().filter(route => route === "list").length, asked = lists();
  await page.click("Recargar datos");
  review.release(refusal(409, "invoice_already_prepared")); await page.settle();
  assert.equal(page.editorOpen(), false); assert.ok(page.has(LINE.sent));
  assert.deepEqual([page.badge()?.[0], page.rowBadge(), lists() - asked], ["En proceso", "En proceso", 1]);
});

test("a draft that someone else changed says so, and Recargar datos reads the current version, which is the one reviewed and sent", async () => {
  const page = await onRevisar();
  page.on("review", (_, count) => count === 1 ? refusal(409, "invoice_version_conflict") : undefined);
  await page.click("Editar condiciones"); await page.click("Siguiente");
  assert.ok(page.has(LINE.conflict)); assert.equal(page.buttons("Emitir factura").length, 0);
  page.server.record = { ...sentInvoice(), version: 4 };
  const start = page.calls.length;
  await page.click("Recargar datos");
  assert.deepEqual(page.routes(start), ["read", "review"]);
  assert.equal(page.heading(), "Tu factura está lista");
  await page.emitir();
  assert.deepEqual(page.calls.findLast(call => call.route === "issue")?.body, { expected_version: 4, digest: reviewDigest });
});

test.each<[string, string, "alert" | "status", (page: Page) => Promise<void>]>([
  ["a change after the review", LINE.changed, "alert", async page => { page.on("issue", (_, count) => count === 0 ? refusal(409, "invoice_review_changed") : undefined); await page.emitir(); }],
  ["an invoice that did not go out", LINE.notIssued, "alert", async page => { page.on("issue", () => (page.server.record = sentInvoice("not_sent", { diagnostic: "service_unreachable" }))); await page.emitir(); }],
  ["a tap that nobody answered", LINE.unknown, "alert", async page => { page.on("issue", lost); page.on("read", lost); await page.emitir(); await page.pass(3); }],
  ["a draft that someone else changed", LINE.conflict, "alert", async page => { page.on("issue", () => refusal(409, "invoice_version_conflict")); await page.emitir(); }],
])("on Revisar %s is heard: «%s» has the role %s", async (_, line, role, arrive) => {
  const page = await onRevisar();
  await arrive(page);
  assert.equal(heardAs(line), role);
});
