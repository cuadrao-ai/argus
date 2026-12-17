import type { BusinessCapture } from "@/lib/business-api";
import assert from "node:assert/strict";
import { test } from "bun:test";
import { createFixtureBusinessDataSource } from "@/components/business-app/fixture-data";
import { admitReceptionRows, receptionMatches, receptionRows, receptionIndexMatches, receptionDocumentTitle, receptionTarget, listoItem, rowLabel } from "@/components/business-app/recepcion/reception-model";

async function sample() {
  const source = createFixtureBusinessDataSource();
  const receipts = await source.receipts("all");
  const emails = await source.emailDeliveries();
  return { receipts, emails, rows: receptionRows(receipts, [], emails) };
}

test("a receipt, a note and an email each show the label the server sent, and the sample has a row of every label", async () => {
  const source = createFixtureBusinessDataSource();
  const rows = receptionRows(await source.receipts("all"), (await source.captures(50, "inbox")).items, await source.emailDeliveries());
  for (const kind of ["receipt", "note", "email"] as const) {
    const row = rows.find(item => item.kind === kind);
    assert.ok(row, kind);
    const sent = row.kind === "receipt" ? row.receipt.bandeja_group : row.kind === "note" ? row.note.bandeja_group : row.email.delivery.bandeja_group;
    assert.ok(sent?.label, kind);
    assert.equal(rowLabel(row), sent.label);
  }
  assert.deepEqual([...new Set(rows.map(rowLabel))].sort(), ["accepted", "cant_read", "needs_attention", "reading", "ready"]);
});

test("Todos keeps approved arrivals, which sit in neither group", async () => {
  const { rows } = await sample();
  const approved = rows.find(row => row.kind === "receipt" && row.receipt.status === "confirmed");
  assert.ok(approved);
  assert.equal(receptionMatches(approved, "all"), true);
  assert.equal(receptionMatches(approved, "attention"), false);
  assert.equal(receptionMatches(approved, "listos"), false);
});

test("an email still being read shows only on Todos, as the counts have it, and a captured email does not duplicate its attachment", async () => {
  const { rows, emails } = await sample();
  const reading = rows.find(row => row.kind === "email" && row.email.standing === "reading");
  assert.ok(reading);
  assert.equal(receptionMatches(reading, "all"), true);
  assert.equal(receptionMatches(reading, "attention"), false);
  assert.equal(receptionMatches(reading, "listos"), false);
  for (const email of emails.filter(item => item.standing === null)) {
    assert.equal(rows.some(row => row.kind === "email" && row.id === email.id), false);
  }
});

test("every row opens its own record, whatever state it is in", async () => {
  const { rows } = await sample();
  const reading = rows.find(row => row.kind === "receipt" && row.receipt.read_pending);
  assert.ok(reading);
  assert.deepEqual(receptionTarget(reading), { kind: "receipt", receiptId: reading.id, list: "inbox" });
  const email = rows.find(row => row.kind === "email");
  assert.ok(email);
  assert.deepEqual(receptionTarget(email), { kind: "email", emailId: email.id });
  const recorded = rows.find(row => row.kind === "receipt" && row.receipt.expense_id);
  assert.ok(recorded?.kind === "receipt");
  assert.deepEqual(receptionTarget(recorded), { kind: "receipt", receiptId: recorded.id, list: "inbox" });
});

test("an arrival keeps source identity searchable without making its amount primary", async () => {
  const { rows } = await sample();
  const emailReceipt = rows.find(row => row.kind === "receipt" && row.receipt.sent_by?.kind === "email");
  assert.ok(emailReceipt?.kind === "receipt");
  assert.equal(receptionIndexMatches(emailReceipt, new Set([`documents:${emailReceipt.id}`])), true);
  assert.deepEqual(rows.map(row => row.receivedAt), [...rows].map(row => row.receivedAt).sort().reverse());
});


test("Bandeja search matches a receipt only by an indexed document id", async () => {
  const { rows } = await sample();
  const row = rows.find(item => item.id === "rcpt-ambiguous");
  assert.ok(row?.kind === "receipt");
  assert.equal(row.receipt.draft_id, null);
  assert.equal(row.receipt.merchant, null);
  assert.equal(row.receipt.title, "COLMADO DON PEDRO");
  assert.equal(receptionIndexMatches(row, new Set([`email_deliveries:${row.id}`])), false);
});

test("independent attachments keep distinct rows while their original email stays context", async () => {
  const { receipts, emails } = await sample();
  const delivery = { ...emails[0], id: "delivery-three", standing: null };
  const documents = ["a", "b", "c"].map(id => ({ ...receipts[0], id, email_delivery_ids: [delivery.id], filename: `${id}.pdf`, media_type: "application/pdf" }));
  const original = { ...receipts[0], id: "email-original", email_original: true };
  const rows = receptionRows([...documents, original], [], [delivery]);
  assert.equal(rows.length, 3);
  assert.deepEqual(new Set(rows.map(row => row.id)), new Set(["a", "b", "c"]));
  assert(rows.every(row => row.kind === "receipt"));
});

test("document identity uses captured facts and delivery exceptions retain their subject", async () => {
  const { rows } = await sample();
  const labels = { untitled: "Documento", pending: "Recepción en proceso", exception: "Llegada sin documento", text: "Entrada de texto" };
  const receipt = rows.find(row => row.kind === "receipt"); assert.ok(receipt?.kind === "receipt");
  assert.equal(receptionDocumentTitle({ ...receipt, receipt: { ...receipt.receipt, title: "original.pdf", merchant: null, filename: "original.pdf" } }, labels), "original.pdf");
  assert.equal(receptionDocumentTitle({ ...receipt, receipt: { ...receipt.receipt, title: "unreadable.jpg", attention: "unreadable", filename: "unreadable.jpg" } }, labels), "unreadable.jpg");
  for (const row of rows.filter(row => row.kind === "email")) assert.equal(receptionDocumentTitle(row, labels), row.email.delivery.subject?.trim() || (row.email.standing === "reading" ? labels.pending : labels.exception));
});


test("a typed note keeps its text, needs attention, and claims no file or sender", () => {
  const text = "Pagué 800 en efectivo por transporte.\nFue el viaje para recoger materiales.";
  const [note] = receptionRows([], [{ draft_id: "note-1", version: 1, revision: 1, source_id: "source-1", text, received_at: "2026-10-27T12:00:00Z", review_state: "open", bandeja_group: { group: "attention", reason: "not_read", label: "needs_attention", draft_id: "note-1", version: 1 } }], []);
  const labels = { untitled: "Contenido", pending: "En proceso", exception: "Sin documento", text: "Nota" };
  assert.equal(receptionDocumentTitle(note, labels), text.split("\n")[0]);
  assert.deepEqual(receptionTarget(note), { kind: "draft", draftId: note.id, list: "inbox" });
  assert.equal(receptionMatches(note, "attention"), true);
  assert.equal(receptionMatches(note, "listos"), false);
  assert.equal(receptionMatches(note, "all"), true);
  assert.equal(listoItem(note), null);
  assert.equal("receipt" in note, false);
});

test("a standalone note stays in the unfiltered list but never matches an indexed query", () => {
  const [note] = receptionRows([], [{ draft_id: "unindexed", text: "café", review_state: "open", received_at: "2026-12-05T08:00:00Z", revision: 1 } as BusinessCapture], []);
  assert.equal(receptionIndexMatches(note, null), true);
  assert.equal(receptionIndexMatches(note, new Set(["documents:unindexed", "email_deliveries:unindexed"])), false);
});

test("a note being approved is on Listos, as the server groups it, and names nothing to approve again", () => {
  const [note] = receptionRows([], [{ draft_id: "note-2", version: 3, revision: 3, source_id: "source-2", text: "Pagué 850", received_at: "2026-10-27T12:00:00Z", review_state: "accepting", bandeja_group: { group: "listo", reason: null, label: "ready", draft_id: null, version: null } }], []);
  assert.equal(receptionMatches(note, "listos"), true);
  assert.equal(receptionMatches(note, "attention"), false);
  assert.equal(receptionMatches(note, "all"), true);
  assert.equal(listoItem(note), null);
});

test("an email row sits on the tab its server group names", async () => {
  const { rows } = await sample();
  const emails = rows.filter(row => row.kind === "email");
  assert.ok(emails.length > 0);
  for (const row of emails) {
    if (row.kind !== "email") continue;
    const group = row.email.delivery.bandeja_group?.group;
    assert.ok(group === "attention" || group === "reading", row.id);
    assert.equal(receptionMatches(row, "attention"), group === "attention", row.id);
    assert.equal(receptionMatches(row, "listos"), false, row.id);
  }
});

test("only a Listos row names what an approval sends", async () => {
  const { rows } = await sample();
  const named = rows.flatMap(row => { const item = listoItem(row); return item ? [row] : []; });
  assert.ok(named.length > 0);
  assert.ok(named.every(row => receptionMatches(row, "listos")));
  assert.ok(rows.filter(row => receptionMatches(row, "attention")).every(row => listoItem(row) === null));
});

test("a document caption remains context and does not create another inbox item", async () => {
  const { receipts } = await sample();
  const receipt = { ...receipts[0], source_text: "Materiales para el negocio" };
  const rows = receptionRows([receipt], [], []);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].kind, "receipt");
});


test("delivery exception uses its sole filename when the subject is absent", async () => {
  const { rows } = await sample();
  const row = rows.find(row => row.kind === "email"); assert.ok(row?.kind === "email");
  const labels = { untitled: "Contenido", pending: "En proceso", exception: "Correo recibido", text: "Nota" };
  const delivery = { ...row.email.delivery, subject: null, parts: [{ id: "unsupported", filename: "pedido.zip", media_type: "application/zip", state: "rejected" as const, document_id: null, error_code: "unsupported" }] };
  assert.equal(receptionDocumentTitle({ ...row, email: { ...row.email, delivery } }, labels), "pedido.zip");
  assert.equal(receptionDocumentTitle({ ...row, email: { standing: "no_receipt", delivery: { ...delivery, parts: [] } } }, labels), "Correo recibido");
});

test("children with equal arrival times keep their scan order, not their UUID order", async () => {
  const { receipts } = await sample();
  const sameTime = { ...receipts[0], email_original: false, received_at: "2026-12-16T13:00:00Z" };
  const items = [
    { ...sameTime, id: "z-first", source_receipt_id: "scan" },
    { ...sameTime, id: "a-second", source_receipt_id: "scan" },
    { ...sameTime, id: "r-other" },
  ];
  assert.deepEqual(receptionRows(items, [], []).map(row => row.id), ["r-other", "z-first", "a-second"]);
});

test("a partial split fills the original row's slot and later children fit in scan order", async () => {
  const { receipts } = await sample();
  const seed = { ...receipts[0], email_original: false };
  const child = (id: string) => ({ ...seed, id, source_receipt_id: "scan" });
  const lone = (id: string) => ({ ...seed, id });
  const ids = (values: string[]) => values.map(id => `receipt:${id}`);
  const first = admitReceptionRows(ids(["ahead", "scan", "after"]), ids(["second"]),
    receptionRows([lone("ahead"), child("second"), lone("after")], [], []));
  assert.deepEqual(first, ids(["ahead", "scan", "second", "after"]));
  assert.deepEqual(admitReceptionRows(first, ids(["third", "first", "new-arrival"]),
    receptionRows([child("first"), child("second"), child("third"), lone("ahead"), lone("after"), lone("new-arrival")], [], [])),
    ids(["new-arrival", "ahead", "scan", "first", "second", "third", "after"]));
});
