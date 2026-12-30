import assert from "node:assert/strict";
import { test } from "bun:test";
import type { SavedInvoice } from "@/lib/business-invoices-api";
import { supportEmail } from "@/lib/support-email";
import { reviewDigest, sentInvoice, serverCopy } from "./fixtures/business-invoice-fixture";
import { LINE, SAYS, held, registerEmitirPage, lost, mount, onRevisar, refusal, unmount, type Page } from "./fixtures/invoice-emitir-page";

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
  assert.deepEqual([page.says(), page.off("Emitiendo…"), page.off("Volver")], [SAYS.ready, [true], [true]]);
  await pencilsWait(page); await staysOpen(page);
  await page.click("Emitiendo…");
  assert.equal(page.routes().filter(route => route === "issue").length, 1);
  page.server.record = sentInvoice("waiting"); send.release(page.server.record); await page.settle();
  assert.deepEqual(page.badge(), ["En proceso", "neutral"]);
  assert.ok(page.focused().includes(LINE.waiting), "the result has the focus");
});

/** The server's rule for a tap: while the last send is alive, the same copy answers as it stands and another copy is refused. Only a tap with no live send goes out. */
function oneSendForEachInvoice(page: Page) {
  const sent: string[] = [];
  page.on("issue", (body: Record<string, unknown>) => {
    const last = page.server.record?.issuance?.state;
    if (last && !["rejected", "not_sent"].includes(last)) return body.digest === reviewDigest ? page.server.record : refusal(409, "invoice_review_changed");
    sent.push("this tab");
    return (page.server.record = sentInvoice("waiting"));
  });
  return { sent, otherTab: (record: SavedInvoice) => { sent.push("the other tab"); page.server.record = record; } };
}
test.each<["waiting" | "accepted" | "unknown", string]>([["waiting", "En proceso"], ["accepted", "Emitida"], ["unknown", "Sin respuesta"]])("a tap in a second tab, after the first tab sent the same draft and it is %s, sends nothing and shows that invoice", async (state, badge) => {
  const page = await onRevisar(), { sent, otherTab } = oneSendForEachInvoice(page);
  otherTab(sentInvoice(state));
  await page.emitir();
  assert.deepEqual([sent, page.editorOpen(), page.badge()?.[0], page.buttons("Emitir factura").length], [["the other tab"], false, badge, 0]);
});

test("a tap in a second tab that looks at an older copy sends nothing, and says that the invoice already went out", async () => {
  const page = await onRevisar({}, page => page.on("review", (_, count) => count === 0 ? { digest: "a".repeat(64), representation: serverCopy() } : refusal(409, "invoice_already_prepared"))), { sent, otherTab } = oneSendForEachInvoice(page);
  otherTab(sentInvoice("accepted"));
  await page.emitir();
  assert.deepEqual([sent, page.editorOpen(), page.badge()?.[0], page.has(LINE.sent)], [["the other tab"], false, "Emitida", true]);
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
  assert.deepEqual(page.says(), SAYS.changed); assert.ok(page.documentText().includes("Comercial Renovada SRL"));
  assert.equal(page.routes().filter(route => route === "issue").length, 1, "the screen never sends again by itself");
  page.on("issue", () => undefined);
  await page.emitir();
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body.digest), [reviewDigest, "e".repeat(64)]);
  assert.deepEqual(page.badge(), ["Emitida", "approved"]);
});

test.each([["number_already_used", SAYS.notIssued(LINE.number)], ["service_unreachable", SAYS.notIssued(LINE.moment)], ["certificate_expired", [...SAYS.notIssued(LINE.certificate), LINE.support]]])("an invoice that did not go out for %s stays on Revisar with the reason, and Emitir sends the same review again", async (diagnostic, lines) => {
  const page = await onRevisar({}, page => page.on("issue", (_, count) => count === 0 ? (page.server.record = sentInvoice("not_sent", { diagnostic })) : undefined));
  await page.emitir();
  assert.deepEqual(page.says(), lines);
  assert.ok(page.focused().includes(lines[1]), "the result has the focus");
  await page.emitir();
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body), [{ expected_version: 1, digest: reviewDigest }, { expected_version: 1, digest: reviewDigest }]);
  assert.deepEqual(page.badge(), ["Emitida", "approved"]);
});

test("a reason with no words of its own says where to write and keeps the reference of the answer", async () => {
  const page = await onRevisar({}, page => page.on("issue", () => (page.server.record = sentInvoice("not_sent", { diagnostic: "sequence_expiry" }))));
  await page.emitir();
  assert.ok(page.has(NO_WORDS), "what happened, and where to write");
  assert.equal(document.querySelector('[data-testid="error-reference"]')?.getAttribute("title"), "synthetic-answer-0001");
  assert.equal(page.buttons("Emitir factura").length, 1);
});

test("a tap with no answer keeps «Emitiendo…» and reads only 3 s later, so a send that the server records after the connection dropped is found", async () => {
  const page = await onRevisar({}, page => page.on("issue", lost));
  const start = page.calls.length;
  await page.emitir();
  await page.pass(2.9);
  assert.deepEqual(page.routes(start), ["issue"], "nothing is read before 3 s");
  assert.deepEqual([page.says(), page.off("Emitiendo…"), page.off("Volver")], [SAYS.ready, [true], [true]]);
  await pencilsWait(page); await staysOpen(page);
  page.server.record = sentInvoice("sending");
  await page.pass(0.1);
  assert.deepEqual(page.routes(start).slice(0, 2), ["issue", "read"]);
  assert.equal(page.editorOpen(), false); assert.deepEqual(page.badge(), ["En proceso", "neutral"]);
  assert.equal(page.buttons("Emitir factura").length, 0);
});

test.each<[string, (page: Page) => void, string[]]>([
  ["found no send", () => {}, SAYS.notIssued(LINE.moment)],
  ["failed", page => page.on("read", lost), SAYS.unknown],
])("closing after a tap with no answer goes to the list and reads it again, also when the read %s", async (_, script, said) => {
  const page = await onRevisar({}, page => page.on("issue", lost));
  script(page);
  await page.emitir(); await page.pass(3);
  assert.deepEqual(page.says(), said);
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
  assert.deepEqual(page.says(), SAYS.notIssued(LINE.moment), "Revisar says what the tap found, as it does after a reload");
});

const listReads = (page: Page) => page.routes().filter(route => route === "list").length;

test("closing after a refusal with no name whose read failed goes to the list and reads it again", async () => {
  const page = await onRevisar({}, page => { page.on("issue", () => refusal(409, "invoice_version_invalid")); page.on("read", (_, count) => count === 1 ? lost() : undefined); });
  await page.emitir();
  assert.deepEqual([page.says(), page.buttons("Consultar estado").length], [SAYS.unknown, 1]);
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
  assert.deepEqual([page.says(), page.buttons("Emitir factura").length], [SAYS.notIssued(LINE.moment), 1]);
  page.on("read", lost);
  await page.emitir(); await page.pass(3);
  assert.deepEqual(page.says(), SAYS.unknown);
  assert.deepEqual(["Emitir factura", "Consultar estado"].map(text => page.buttons(text).length), [0, 1]);
  assert.deepEqual([...PENCILS, "Volver"].map(name => page.buttons(name).length), [0, 0, 0, 0], "no step opens, and there is no way back: a second invoice is the risk");
  const read = held(), reads = () => page.routes().filter(route => route === "read").length, asked = reads();
  page.on("read", () => read.answer);
  const [button] = page.buttons("Consultar estado"); button.focus();
  await page.click("Consultar estado"); await page.click("Consultar estado");
  assert.deepEqual([reads(), page.off("Consultar estado")], [asked + 1, [true]], "«Consultar estado» asks once at a time");
  assert.deepEqual([button.disabled, document.activeElement === button], [false, true], "a disabled button drops the keyboard focus, so it is off another way and the focus stays");
  read.release(Response.error()); await page.settle();
  assert.deepEqual([page.says(), page.buttons("Emitir factura").length], [[...SAYS.unknown, "No pudimos actualizar."], 0], "a failed read changes nothing");
  assert.deepEqual([page.off("Consultar estado"), document.activeElement === button], [[false], true], "the person can ask again from the keyboard");
  page.on("read", () => (page.server.record = sentInvoice("waiting")));
  await page.click("Consultar estado");
  assert.equal(page.editorOpen(), false); assert.deepEqual(page.badge(), ["En proceso", "neutral"]);
});

const NO_WORDS = `No pudimos emitir esta facturaSigue como borrador.Si crees que es un error, escríbenos a ${supportEmail}.`;
const REJECTION = { authority_reason: { code: "1385", message: "El RNC del comprador no es válido." } };
test.each<[string, SavedInvoice, SavedInvoice, string[] | null]>([
  ["no send, and now one is in process", sentInvoice(), sentInvoice("sending"), null],
  ["a send that did not go out, and now its number is in process", sentInvoice("not_sent", { diagnostic: "service_unreachable" }), sentInvoice("waiting"), null],
  ["a send that did not go out, and now the DGII rejected its number", sentInvoice("not_sent", { diagnostic: "service_unreachable" }), sentInvoice("rejected"), null],
  ["a send that did not go out, which is still the last one", sentInvoice("not_sent", { diagnostic: "certificate_expired" }), sentInvoice("not_sent", { diagnostic: "certificate_expired" }), SAYS.notIssued(LINE.moment)],
  ["a rejection, which is still the last send", sentInvoice("rejected", REJECTION), sentInvoice("rejected", REJECTION), SAYS.notIssued(LINE.moment, "")],
  ["a rejection, and now another number is rejected", sentInvoice("rejected", REJECTION), sentInvoice("rejected", { number: "E320000000002" }), null],
  ["a rejection, and now another number did not go out", sentInvoice("rejected", REJECTION), sentInvoice("not_sent", { number: "E320000000002", diagnostic: "certificate_expired" }), [...SAYS.notIssued(LINE.certificate), LINE.support]],
])("a tap with no answer on an invoice that had %s: only a send that was not there at the review is this tap's", async (_, before, after, stays) => {
  const page = await mount({ record: before });
  await page.openRow();
  if (before.stage === "rejected") await page.click("Editar");
  page.on("issue", () => { page.server.record = after; return lost(); });
  await page.emitir(); await page.pass(3);
  assert.equal(page.editorOpen(), stays !== null);
  if (stays === null) { assert.deepEqual([page.title(), page.badge()?.[0], page.buttons("Emitir factura").length], [after.issuance?.number, { processing: "En proceso", rejected: "Rechazada" }[after.stage as "processing" | "rejected"], 0]); return; }
  assert.deepEqual([page.says(), page.buttons("Emitir factura").length], [stays, 1], "the older send is not the answer to this tap");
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
  if (before.stage === "rejected") await page.click("Editar");
  script(page);
  const lists = () => page.routes().filter(route => route === "list").length, asked = lists();
  await page.emitir(); await then(page);
  assert.deepEqual(page.says(), SAYS.notIssued(LINE.moment));
  assert.deepEqual([page.rowBadge(), lists() - asked], [badge, reads]);
});

test("after a second send that did not go out, closing the editor of a rejected invoice asks nothing, saves nothing, and the list was read once", async () => {
  const page = await mount({ record: sentInvoice("rejected", REJECTION) });
  await page.openRow(); await page.click("Editar");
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
  assert.deepEqual(page.says(), SAYS.changed);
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
  assert.ok(page.has(NO_WORDS), "what happened, and where to write");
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
  ["a read of the list", 403, async page => { page.on("list", () => refusal(403, "business_permission_denied")); await page.tab("Borradores"); }],
  ["the opening of an invoice", 403, async page => { page.on("read", () => refusal(403, "business_permission_denied")); await page.openRow(); }, sentInvoice("accepted")],
  ["the reload of an invoice that changed", 403, async page => { await page.editDraft(); page.on("save", () => refusal(409, "invoice_version_conflict")); await page.click("Guardar borrador"); page.on("read", () => refusal(403, "business_permission_denied")); await page.click("Recargar datos"); }],
  ["the reload of a customer that changed", 403, async page => { await page.click("Clientes"); await page.openRow(); await page.click("Editar"); page.on("customer", () => refusal(409, "customer_version_conflict")); await page.click("Guardar cliente"); page.on("customers", () => refusal(403, "business_permission_denied")); await page.click("Recargar datos"); }],
])("access that is lost during %s (%i) leaves only the line that says so, and nothing asks again", async (_, __, lose, record = sentInvoice()) => {
  const page = await mount({ record });
  await lose(page);
  assert.equal(document.querySelector('[role="alert"]')?.textContent, "No tienes acceso a esta función.");
  assert.deepEqual([page.editorOpen(), page.badge(), document.querySelectorAll("tbody tr").length, page.buttons("Emitir factura").length], [false, null, 0, 0]);
  const asked = page.calls.length;
  await page.pass(600);
  assert.deepEqual(page.routes(asked), []);
});

test("totals from an older calculation are saved and reviewed once more without a word, and twice offers to try again", async () => {
  const page = await onRevisar({}, page => page.on("review", (_, count) => count === 0 ? refusal(409, "invoice_totals_version_changed") : undefined));
  assert.deepEqual(page.routes().filter(route => route !== "list" && route !== "read"), ["review", "save", "review"]);
  assert.deepEqual(page.says(), SAYS.ready, "the person had seen no copy yet, so nothing changed for them");
  await unmount();
  const stuck = await onRevisar({}, page => page.on("review", () => refusal(409, "invoice_totals_version_changed")));
  assert.equal(stuck.routes().filter(route => route === "save").length, 1);
  assert.deepEqual([stuck.says(), stuck.green()], [SAYS.failed, ["Reintentar"]]);
});

test("totals that the tap finds old are saved and reviewed again, and the new copy asks for a new tap with the line that says the data changed", async () => {
  const page = await onRevisar({}, page => page.on("issue", (_, count) => count === 0 ? refusal(409, "invoice_totals_version_changed") : undefined));
  page.on("review", () => ({ digest: "e".repeat(64), representation: { ...serverCopy(), totals: { ...serverCopy().totals, total: "1800.00" } } }));
  const start = page.calls.length;
  await page.emitir();
  assert.deepEqual(page.routes(start), ["issue", "save", "review"]);
  assert.deepEqual(page.says(), SAYS.changed); assert.ok(page.documentText().includes("RD$ 1,800.00"), "the new total is on the copy");
  assert.ok(page.focused().includes(SAYS.changed[1]), "the words have the focus");
  await page.pass(5);
  assert.equal(page.routes().filter(route => route === "issue").length, 1, "the screen never sends the new total by itself");
  await page.emitir();
  assert.deepEqual(page.calls.filter(call => call.route === "issue").map(call => call.body.digest), [reviewDigest, "e".repeat(64)]);
  assert.deepEqual(page.badge(), ["Emitida", "approved"]);
});

const VERSION_4: SavedInvoice = { ...sentInvoice(), version: 4, data: { ...sentInvoice().data, notes: "Nota de otra persona" } };
const conflicts = (times: number) => (_: unknown, count: number) => count <= times && count > 0 ? refusal(409, "invoice_version_conflict") : undefined;

test("a draft that another person changed shows its current version and says so, and that version is the one that goes out", async () => {
  const page = await onRevisar();
  page.on("review", conflicts(1));
  page.server.record = VERSION_4;
  await page.click("Editar condiciones");
  const start = page.calls.length;
  await page.click("Siguiente");
  assert.deepEqual([page.routes(start), page.says(), page.green()], [["review", "read", "review"], SAYS.changed, ["Emitir factura"]]);
  assert.ok(page.documentText().includes("Nota de otra persona"), "the invoice on the screen is the current one");
  assert.ok(page.focused().includes(SAYS.changed[1]), "the words have the focus");
  await page.emitir();
  assert.deepEqual(page.calls.findLast(call => call.route === "issue")?.body, { expected_version: 4, digest: reviewDigest });
});

test("a draft that changes again while its current version is read offers to try again, and never asks in a loop", async () => {
  const page = await onRevisar();
  page.on("review", conflicts(2));
  page.server.record = VERSION_4;
  await page.click("Editar condiciones");
  const start = page.calls.length;
  await page.click("Siguiente");
  assert.deepEqual([page.routes(start), page.says(), page.green()], [["review", "read", "review"], SAYS.failed, ["Reintentar"]]);
  await page.click("Reintentar");
  assert.deepEqual([page.routes(start).slice(3), page.says()], [["review"], SAYS.ready]);
});

test.each<[string, (page: Page) => Promise<void>]>([
  ["the tap", async page => { page.on("issue", () => refusal(409, "invoice_version_conflict")); await page.emitir(); }],
  ["the review", async page => { page.on("review", conflicts(1)); await page.click("Editar condiciones"); await page.click("Siguiente"); }],
])("when %s finds a newer version that another person already sent, its record opens with the reason after one read, and the list says its state", async (_, arrive) => {
  const page = await onRevisar(), start = page.calls.length;
  page.server.record = { ...sentInvoice("waiting"), version: 4 };
  await arrive(page);
  assert.equal(page.editorOpen(), false); assert.ok(page.has(LINE.sent));
  assert.deepEqual([page.badge()?.[0], page.rowBadge()], ["En proceso", "En proceso"]);
  assert.deepEqual(["read", "list"].map(route => page.routes(start).filter(asked => asked === route).length), [1, 1]);
});

test.each<[string, string[], "alert" | "status", (page: Page) => Promise<void>]>([
  ["a check", SAYS.checking, "status", async page => { page.on("review", () => held().answer); await page.click("Editar condiciones"); await page.click("Siguiente"); }],
  ["an invoice that is ready", SAYS.ready, "status", async () => {}],
  ["a change after the review", SAYS.changed, "alert", async page => { page.on("issue", (_, count) => count === 0 ? refusal(409, "invoice_review_changed") : undefined); await page.emitir(); }],
  ["an invoice that did not go out", SAYS.notIssued(LINE.moment), "alert", async page => { page.on("issue", () => (page.server.record = sentInvoice("not_sent", { diagnostic: "service_unreachable" }))); await page.emitir(); }],
  ["a tap that nobody answered", SAYS.unknown, "alert", async page => { page.on("issue", lost); page.on("read", lost); await page.emitir(); await page.pass(3); }],
])("on Revisar %s is heard: «%s» has the role %s", async (_, said, role, arrive) => {
  const page = await onRevisar();
  await arrive(page);
  assert.deepEqual(page.says(), said);
  assert.equal(document.querySelector('[data-testid="invoice-editor"] h3')?.closest('[role="alert"], [role="status"]')?.getAttribute("role"), role);
});
