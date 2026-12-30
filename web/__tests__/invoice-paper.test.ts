import { describe, expect, test } from "bun:test";
import { invoiceForEditor } from "@/components/business-app/invoicing/invoice-editor-adapter";
import { paperFromCopy, paperFromDraft } from "@/components/business-app/invoicing/invoice-paper";
import type { DraftAmounts, InvoiceDraft } from "@/lib/business-invoices-api";
import { creditCopy, incompleteInvoice, invoiceId, readyInvoice, serverCopy } from "./fixtures/business-invoice-fixture";

type Item = InvoiceDraft["items"][number];
/** What the screen holds of a saved invoice. */
const typed = (data: Partial<InvoiceDraft> = {}) => invoiceForEditor({ ...readyInvoice(), ...data }, invoiceId);
const line = (more: Partial<Item> = {}): Item => ({ ...readyInvoice().items[0], ...more });
const answered: DraftAmounts = {
  amounts: { subtotal: "1500.00", discount: "0.00", tax: "270.00", total: "1770.00" }, line_amounts: [{ id: "line-1", net: "1500.00", tax: "270.00", total: "1770.00" }],
  taxable: "1500.00", exempt: "0.00", tax_buckets: [{ indicator: 1, rate: "18", base: "1500.00", tax: "270.00" }],
};
const unanswered = { seller: null, amounts: null };
const address = "Calle Uno 1, Santo Domingo de Guzmán, Distrito Nacional";

describe("the server's printed copy", () => {
  // The invoice's own data says something else in every field that the copy also has.
  const own = typed({ customer_input: { ...readyInvoice().customer_input, name: "Typed name", tax_id: "001-0000001-1", address: "Typed address", email: "compras@example.test" }, instructions: "Transferencia al Banco Sintético", notes: "Gracias", terms: "30 días", issued_on: "2026-01-01", due_on: "2026-01-02" });

  test("everything is the copy's, except the customer's email and the texts", () => {
    expect(paperFromCopy(creditCopy(), own)).toEqual({
      documentType: "E31", number: "E310000006000", expiresOn: "2028-12-31",
      seller: { tradeName: "Colmado Sintético", legalName: "Comercial Sintética SRL", rnc: "131000001", address },
      buyer: { name: "Ferretería Luna", taxId: "130228418", email: "compras@example.test", address: "Av. Duarte 112, Santiago" },
      issuedOn: "2026-12-22", paymentType: "credit", dueOn: "2027-01-21", currency: "DOP",
      lines: [
        { key: "0", description: "Revisión general", quantity: "1", unit: null, price: "2500.00", discount: "250.00", tax: "405.00", net: "2250.00", exempt: false },
        { key: "1", description: "Aceite de motor", quantity: "4", unit: 43, price: "450.00", discount: null, tax: "324.00", net: "1800.00", exempt: false },
        { key: "2", description: "Libro de mantenimiento", quantity: "1", unit: 6, price: "600.00", discount: null, tax: "0.00", net: "600.00", exempt: true },
      ],
      taxable: "4050.00", exempt: "600.00", taxes: [{ rate: "18", tax: "729.00" }], total: "5379.00",
      instructions: "Transferencia al Banco Sintético", notes: "Gracias", terms: "30 días",
      verification: { picture: "data:image/png;base64,iVBORw0KGgo=", code: "K7m2Qz", signedOn: "2026-12-22T11:27:53-04:00" },
    });
  });
  test("the currency is the copy's, whatever the invoice says now", () => {
    expect(paperFromCopy(creditCopy(), typed({ currency: "USD" })).currency).toBe("DOP");
  });
  test("the last day of the number is on the sheet when the copy of the server has one, and the app decides nothing", () => {
    expect(paperFromCopy({ ...creditCopy(), document_type: "E32" }, own).expiresOn).toBe("2028-12-31");
    expect(paperFromCopy({ ...creditCopy(), sequence_expires_on: null }, own).expiresOn).toBeNull();
  });
  test("the copy of a review has no number, no QR and no code", () => {
    expect(paperFromCopy(serverCopy(), own)).toMatchObject({ number: null, verification: null });
  });
  test("the due date is only on a sale on credit", () => {
    expect(paperFromCopy({ ...creditCopy(), payment_type: "cash" }, own).dueOn).toBeNull();
  });
  test("a subtotal, a discount and a tax of zero are not on the sheet", () => {
    const { totals } = serverCopy();
    expect(paperFromCopy({ ...serverCopy(), tax_buckets: [{ indicator: 3, rate: "0", base: "1500.00", tax: "0.00" }] }, own)).toMatchObject({ taxable: "1500.00", exempt: null, taxes: [], lines: [{ discount: null }] });
    expect(paperFromCopy({ ...serverCopy(), totals: { ...totals, taxable: "0.00", exempt: "0.50" } }, own)).toMatchObject({ taxable: null, exempt: "0.50" });
  });
  test("a copy from before the unit and the tax lines still opens", () => {
    const { subtotal, discount, tax, total } = serverCopy().totals;
    const before = { ...serverCopy("E320000000001"), sequence_expires_on: undefined, verification: undefined, tax_buckets: undefined, seller: { rnc: "131000001", legal_name: "Comercial Sintética SRL", trade_name: "" }, totals: { subtotal, discount, tax, total }, lines: [{ description: "Servicio mensual", quantity: "1", unit_price: "1500.00", net: "1500.00" }] };
    expect(paperFromCopy(before, own)).toMatchObject({
      number: "E320000000001", expiresOn: null, seller: { tradeName: "", address: "" }, taxable: null, exempt: null, taxes: [], total: "1770.00", verification: null,
      lines: [{ description: "Servicio mensual", quantity: "1", unit: null, price: "1500.00", discount: null, tax: null, net: "1500.00", exempt: false }],
    });
  });
});

describe("the invoice that a person writes", () => {
  const only = (item: Partial<Item>) => {
    const draft = typed({ items: [line(item)] });
    return paperFromDraft({ ...draft, items: draft.items.map(shown => ({ ...shown, unit: item.unit })) }, unanswered).lines[0];
  };
  test("what is typed is there at once, with nothing of the Business and no amount", () => {
    const paper = paperFromDraft(typed({ items: [line({ quantity: "2", price: "750", discount: "50" })] }), unanswered);
    expect(paper).toMatchObject({ documentType: "E32", number: null, expiresOn: null, issuedOn: "2026-12-25", paymentType: "cash", dueOn: null, currency: "DOP", taxable: null, exempt: null, taxes: [], total: null, verification: null });
    expect(paper.seller).toEqual({ tradeName: "", legalName: "", rnc: "", address: "" });
    expect(paper.lines).toEqual([{ key: "line-1", description: "Servicio mensual", quantity: "2", unit: null, price: "750.00", discount: "50.00", tax: null, net: null, exempt: false }]);
  });
  test("every amount is the server's, and it finds its line by its id", () => {
    const paper = paperFromDraft(typed({ items: [line({ id: "line-2", description: "" }), line()] }), { ...unanswered, amounts: answered });
    expect(paper.lines.map(({ key, tax, net }) => [key, tax, net])).toEqual([["line-2", null, null], ["line-1", "270.00", "1500.00"]]);
    expect(paper).toMatchObject({ taxable: "1500.00", exempt: null, taxes: [{ rate: "18", tax: "270.00" }], total: "1770.00" });
  });
  test("a line keeps its amounts while another one has none", () => {
    expect(paperFromDraft(typed(), { ...unanswered, amounts: { ...answered, amounts: null, taxable: null, exempt: null, tax_buckets: [] } })).toMatchObject({ lines: [{ tax: "270.00", net: "1500.00" }], taxable: null, taxes: [], total: null });
  });
  test("the Business is as the server names it, and a missing trade name stays missing", () => {
    const { seller } = serverCopy();
    expect(paperFromDraft(typed(), { ...unanswered, seller }).seller).toEqual({ tradeName: "Colmado Sintético", legalName: "Comercial Sintética SRL", rnc: "131000001", address });
    expect(paperFromDraft(typed(), { ...unanswered, seller: { ...seller, trade_name: "", address: "" } }).seller).toMatchObject({ tradeName: "", legalName: "Comercial Sintética SRL", address: "Santo Domingo de Guzmán, Distrito Nacional" });
  });
  test("the due date is only on a sale on credit", () => {
    expect(paperFromDraft(typed({ payment_type: "credit", due_on: "2027-01-24" }), unanswered)).toMatchObject({ paymentType: "credit", dueOn: "2027-01-24" });
    expect(paperFromDraft(typed({ payment_type: "cash", due_on: "2027-01-24" }), unanswered).dueOn).toBeNull();
  });
  test("a product has a unit, and a service has none also when it was a product before", () => {
    expect([only({ classification: "goods", unit: 24 }).unit, only({ classification: "goods" }).unit, only({ classification: "services", unit: 24 }).unit]).toEqual([24, 43, null]);
  });
  test("a line at 0% is exempt only when the person says so", () => {
    expect((["exempt", "taxable", null] as const).map(tax_treatment => only({ tax: "0", tax_treatment }).exempt)).toEqual([true, false, false]);
  });
  test("a price or a discount that is not an amount yet is not known", () => {
    expect(only({ quantity: "", price: "", discount: "" })).toMatchObject({ quantity: "", price: null, discount: null });
    expect(only({ price: "1.234", discount: "x" })).toMatchObject({ price: null, discount: null });
    expect(only({ price: "9999999,9", discount: "0" })).toMatchObject({ price: "9999999.90", discount: null });
  });
  test("an invoice of the earlier flow has no printed copy, and keeps its number", () => {
    expect(paperFromDraft(typed({ document_type: "E31" }), { ...unanswered, number: "E310000000004" })).toMatchObject({ number: "E310000000004", expiresOn: null, verification: null });
  });
  test("a draft from before opens as it is", () => {
    expect(paperFromDraft(invoiceForEditor(incompleteInvoice(), invoiceId), unanswered)).toMatchObject({ issuedOn: "", paymentType: null, dueOn: null, lines: [], total: null, buyer: { name: "", taxId: "", email: "", address: "" } });
    const free = typed({ payment_type: "free", tax_inclusion: "included", currency: "USD", terms: "Pago a 30 días", items: [line({ tax: "10", tax_treatment: null, classification: null })] });
    expect(paperFromDraft(free, { ...unanswered, amounts: { amounts: null, line_amounts: [] } })).toMatchObject({ paymentType: "free", currency: "USD", terms: "Pago a 30 días", taxable: null, exempt: null, taxes: [], total: null, lines: [{ price: "1500.00", unit: null, tax: null, net: null, exempt: false }] });
  });
});
