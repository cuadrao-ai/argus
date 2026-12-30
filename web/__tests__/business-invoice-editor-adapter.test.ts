import { expect, test } from "bun:test";
import { invoiceForEditor, draftFromEditor, newInvoiceDraft } from "@/components/business-app/invoicing/invoice-editor-adapter";
import { invoiceDraftErrors, invoiceKey, newLine } from "@/components/business-app/invoicing/invoice-preview-model";
import { incompleteInvoice, invoiceId, readyInvoice } from "./fixtures/business-invoice-fixture";

test("save/reload preserves draft decimal text, complete inputs and unknown fiscal choices", () => {
  const data = incompleteInvoice();
  data.customer_input = { name: "Partial name", email: "", tax_id: "123-456789-0", address: "a".repeat(500), phone: "8095550100", notes: "Keep undisplayed customer notes" };
  data.terms = "t".repeat(500); data.instructions = "i".repeat(500); data.notes = "n".repeat(500);
  data.items = [{ id: "stable-item", description: "d".repeat(160), quantity: "1.250", price: "100.010", tax: "18.00", discount: "0.000", classification: null, tax_treatment: null }];
  data.delivery = { to: "draft@example.test", cc: ["copy@example.test"], message: "Keep full delivery draft" };
  const editor = invoiceForEditor(data, invoiceId);
  expect(draftFromEditor(editor, data, [])).toEqual(data);
  expect(editor.payments).toEqual([]); expect(editor.delivery).toBe("not_sent");
});

test("only a credit has a due date: a new invoice holds none, and the one that an older draft kept is not read", () => {
  const old = { ...readyInvoice(), payment_type: "cash" as const, issued_on: "2026-12-25", due_on: "2026-12-10" };
  expect(newInvoiceDraft().due_on).toBe("");
  expect([invoiceForEditor(old, invoiceId).dueOn, invoiceForEditor({ ...old, payment_type: "credit" }, invoiceId).dueOn]).toEqual(["", "2026-12-10"]);
  expect(draftFromEditor(invoiceForEditor(old, invoiceId), old, []).due_on).toBe("");
});

test("a new invoice starts with the last answer to «¿Es un producto o un servicio?», and asks when there is none", () => {
  const [line] = newInvoiceDraft("goods").items;
  expect([line.classification, line.tax, line.tax_treatment, line.quantity, line.unit]).toEqual(["goods", "18", "taxable", "1", undefined]);
  expect(newInvoiceDraft(null).items[0].classification).toBeNull();
  expect(Object.keys(invoiceDraftErrors(invoiceForEditor(newInvoiceDraft("goods"), "new"))).map(field => field.split(".").at(-1))).toEqual(["name", "description", "price"]);
});

test("an invoice is the one that was saved when only its own bookkeeping differs, and another one after any change that would be saved", () => {
  const saved = invoiceForEditor(readyInvoice(), invoiceId), [first] = saved.items;
  const typed = { ...newLine(first.id, first.classification), description: first.description, quantity: first.quantity, price: first.price, tax: first.tax, taxTreatment: first.taxTreatment };
  expect(invoiceKey({ ...saved, items: [typed] })).toBe(invoiceKey(saved));
  // The unit that a service keeps, for the moment it is a product again, is not saved with it.
  expect(invoiceKey({ ...saved, items: [{ ...first, classification: "services", unit: 24 }] })).toBe(invoiceKey({ ...saved, items: [{ ...first, classification: "services" }] }));
  const other = [{ ...saved, notes: "Gracias" }, { ...saved, items: [{ ...first, classification: "goods" as const, unit: 24 }] }, { ...saved, items: [first, newLine("another")] }, { ...saved, customer: { ...saved.customer, phone: "8095550199" } }];
  for (const changed of other) expect(invoiceKey(changed)).not.toBe(invoiceKey(saved));
  expect(invoiceKey(other[1])).not.toBe(invoiceKey({ ...saved, items: [{ ...first, classification: "goods" }] }));
});
