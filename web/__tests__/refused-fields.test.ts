import { describe, expect, test } from "bun:test";
import { newInvoice, newLine, type InvoicePreview } from "@/components/business-app/invoicing/invoice-preview-model";
import { plainReason, stillRefused } from "@/components/business-app/invoicing/refused-fields";

const invoice = (): InvoicePreview => ({ ...newInvoice("one", ""), customer: { id: "c1", name: "Taller Brisa", email: "", phone: "", address: "", taxId: "" }, items: [{ ...newLine("a", "goods"), description: "Aceite", price: "450.00" }, { ...newLine("b", "services"), description: "Limpieza", price: "" }] });
const line = (id: string, patch: Partial<InvoicePreview["items"][number]>) => (from: InvoicePreview): InvoicePreview => ({ ...from, items: from.items.map(item => item.id === id ? { ...item, ...patch } : item) });
const left = (errors: Record<string, string>, change: (from: InvoicePreview) => InvoicePreview) => Object.keys(stillRefused(errors, invoice(), change(invoice())));

describe("a reason that the server gave", () => {
  test("stays while its field holds what was refused, and leaves with the first change of it", () => {
    const errors = { "items.a.description": "provider_max_80", "customer_input.name": "provider_max_150", issued_on: "date" };
    expect(left(errors, same => same)).toEqual(Object.keys(errors));
    expect(left(errors, line("a", { description: "Aceite 10W" }))).toEqual(["customer_input.name", "issued_on"]);
    expect(left(errors, from => ({ ...from, customer: { ...from.customer, name: "Taller" } }))).toEqual(["items.a.description", "issued_on"]);
    expect(left(errors, line("b", { description: "Otra" }))).toEqual(Object.keys(errors));
  });
  const both: [field: string, reason: string, change: (from: InvoicePreview) => InvoicePreview][] = [
    ["items.a.tax_treatment", "exempt_requires_zero", line("a", { tax: "0" })],
    ["items.a.tax", "tax", line("a", { taxTreatment: "exempt" })],
    ["items.a.discount", "amount", line("a", { quantity: "4" })],
    ["items.a.discount", "amount", line("a", { price: "900.00" })],
    ["due_on", "due_date", from => ({ ...from, issuedOn: "2026-01-01" })],
    ["notes", "provider_combined_max_250", from => ({ ...from, instructions: "" + from.instructions + "Transferencia" })],
    ["instructions", "provider_combined_max_250", from => ({ ...from, terms: "15 días" })],
    ["customer_input.tax_id", "required", from => ({ ...from, documentType: "E31" })],
    ["customer_input.tax_id", "required_from_250000", line("a", { price: "1.00" })],
  ];
  test.each(both)("about more than one field leaves when the other one changes: %s, %s", (field, reason, change) => {
    expect(left({ [field]: reason }, same => same)).toEqual([field]);
    expect(left({ [field]: reason }, change)).toEqual([]);
  });
  test("leaves with its line, and never lands on another one", () => {
    const errors = { "items.a.price": "decimal", "items.b.price": "decimal" };
    expect(left(errors, from => ({ ...from, items: from.items.slice(1) }))).toEqual(["items.b.price"]);
    expect(left(errors, from => ({ ...from, items: [...from.items, newLine("c")] }))).toEqual(Object.keys(errors));
  });
  test("about the whole list stays until a line changes what it is worth", () => {
    expect(left({ items: "total" }, line("a", { description: "Otro nombre" }))).toEqual(["items"]);
    expect(left({ items: "total" }, line("a", { price: "1.00" }))).toEqual([]);
    expect(left({ items: "required" }, from => ({ ...from, items: from.items.slice(1) }))).toEqual([]);
  });
  test("about a field that this app does not know stays until the next answer", () => {
    expect(left({ something_new: "required" }, line("a", { price: "1.00" }))).toEqual(["something_new"]);
  });
});

test("a price that is not there is missing, whatever the server calls it", () => {
  expect(plainReason("items.b.price", "decimal", invoice())).toBe("required");
  expect(plainReason("items.a.price", "decimal", invoice())).toBe("decimal");
  expect(plainReason("items.b.quantity", "decimal", invoice())).toBe("decimal");
  expect(stillRefused({ "items.b.price": "decimal" }, invoice(), invoice())).toEqual({ "items.b.price": "required" });
});
