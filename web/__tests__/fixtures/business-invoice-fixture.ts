import type { InvoiceDraft, InvoiceStage, SavedInvoice, SavedCustomer, InvoiceScope, SendState } from "@/lib/business-invoices-api";
export const invoiceId = "10000000-0000-4000-8000-000000000001";
export const invoiceScope: InvoiceScope = { userId: "invoice-test-person", businessId: "20000000-0000-4000-8000-000000000002", grantId: "30000000-0000-4000-8000-000000000003" };
export function incompleteInvoice(): InvoiceDraft {
  return { customer_id: null, customer_input: { name: "", email: "", tax_id: "", address: "", phone: "", notes: "" }, document_type: "E32", currency: "DOP", issued_on: "", due_on: "", items: [], terms: "", instructions: "", notes: "", delivery: { to: "", cc: [], message: "" }, payment_type: null, income_type: null, tax_inclusion: null };
}
/** An invoice with the `row` that the server gives it: what the DGII rejected, and otherwise the saved draft. */
export function shown(invoice: Omit<SavedInvoice, "row">): SavedInvoice {
  const { data, issuance } = invoice, copy = issuance?.state === "rejected" ? issuance.representation : null;
  const number = issuance && issuance.state !== "not_sent" ? issuance.number : invoice.operation?.number ?? null;
  return { ...invoice, row: copy
    ? { number, customer_name: copy.buyer.name, issued_on: copy.issued_on, due_on: copy.due_on, total: copy.totals.total, currency: "DOP" }
    : { number, customer_name: data.customer_input.name, issued_on: data.issued_on, due_on: data.payment_type === "credit" ? data.due_on : null, total: invoice.amounts?.total ?? null, currency: data.currency } };
}
export function savedInvoice(data = incompleteInvoice()): SavedInvoice {
  return shown({ id: invoiceId, business_id: invoiceScope.businessId, version: 1, revision_id: "40000000-0000-4000-8000-000000000004", stage: "draft", data, field_errors: { payment_type: "required" }, amounts: null, line_amounts: [], operation: null, issuance: null, payment_state: "unknown", paid_amount: null, outstanding_amount: null, delivery_state: "not_sent", created_at: "2026-10-27T12:00:00Z", updated_at: "2026-10-27T12:00:00Z" });
}
export function savedCustomer(): SavedCustomer {
  return { id: "50000000-0000-4000-8000-000000000005", business_id: invoiceScope.businessId, version: 1, data: { name: "Taller sintético", email: "", tax_id: "", address: "", phone: "", notes: "" }, archived: false, created_at: "2026-10-27T00:00:00Z", updated_at: "2026-10-27T00:00:00Z" };
}

/** An invoice that can go out: a saved customer, one line and the choices a new invoice starts with. */
export function readyInvoice(): InvoiceDraft {
  return { ...incompleteInvoice(), customer_id: savedCustomer().id, customer_input: savedCustomer().data, issued_on: "2026-12-25", due_on: "2026-12-25", items: [{ id: "line-1", description: "Servicio mensual", quantity: "1", price: "1500.00", tax: "18", discount: "", classification: "services", tax_treatment: "taxable" }], payment_type: "cash", income_type: 1, tax_inclusion: "excluded" };
}
/** The copy the server prints for `readyInvoice`, with every field that it sends. */
export function serverCopy(number: string | null = null) {
  return {
    document_type: "E32" as const, currency: "DOP" as const, number, issued_on: "2026-12-25", due_on: null, sequence_expires_on: null,
    seller: { rnc: "131000001", legal_name: "Comercial Sintética SRL", trade_name: "Colmado Sintético", branch: "", address: "Calle Uno 1", province_code: "01", municipality_code: "0101", province_name: "Distrito Nacional", municipality_name: "Santo Domingo de Guzmán" },
    buyer: { name: "Taller sintético", tax_id: "", address: "" }, payment_type: "cash" as const, income_type: 1 as const,
    lines: [{ description: "Servicio mensual", quantity: "1", unit: null as number | null, unit_price: "1500.00", subtotal: "1500.00", discount: "0.00", net: "1500.00", rate: "18", tax: "270.00", indicator: 1 }],
    totals: { subtotal: "1500.00", taxable: "1500.00", exempt: "0.00", discount: "0.00", tax: "270.00", total: "1770.00" },
    tax_buckets: [{ indicator: 1, rate: "18", base: "1500.00", tax: "270.00" }], verification: null,
  };
}
/** An accepted Crédito fiscal on credit: a service with a discount, goods by the unit, and an exempt line. */
export function creditCopy(number = "E310000006000") {
  return {
    ...serverCopy(number), document_type: "E31" as const, issued_on: "2026-12-22", due_on: "2027-01-21", sequence_expires_on: "2028-12-31", payment_type: "credit" as const,
    buyer: { name: "Ferretería Luna", tax_id: "130228418", address: "Av. Duarte 112, Santiago" },
    lines: [
      { description: "Revisión general", quantity: "1", unit: null, unit_price: "2500.00", subtotal: "2500.00", discount: "250.00", net: "2250.00", rate: "18", tax: "405.00", indicator: 1 },
      { description: "Aceite de motor", quantity: "4", unit: 43, unit_price: "450.00", subtotal: "1800.00", discount: "0.00", net: "1800.00", rate: "18", tax: "324.00", indicator: 1 },
      { description: "Libro de mantenimiento", quantity: "1", unit: 6, unit_price: "600.00", subtotal: "600.00", discount: "0.00", net: "600.00", rate: "0", tax: "0.00", indicator: 4 },
    ],
    totals: { subtotal: "4900.00", taxable: "4050.00", exempt: "600.00", discount: "250.00", tax: "729.00", total: "5379.00" },
    tax_buckets: [{ indicator: 1, rate: "18", base: "4050.00", tax: "729.00" }, { indicator: 4, rate: "0", base: "600.00", tax: "0.00" }],
    verification: { qr_url: "https://dgii.example.test/consulta", qr_data_url: "data:image/png;base64,iVBORw0KGgo=", security_code: "K7m2Qz", signed_on: "2026-12-22T11:27:53-04:00" },
  };
}
export const reviewDigest = "d".repeat(64);
const STAGES = { sending: "processing", waiting: "processing", unknown: "uncertain", accepted: "issued", accepted_conditional: "issued", rejected: "rejected", not_sent: "draft" } as const;
/**
 * `readyInvoice` saved, and after a send when `state` is given: the stage and the attempt as the server pairs them.
 * While a send can count, the lines are only in the printed copy, so `line_amounts` is empty.
 */
export function sentInvoice(state: SendState | null = null, more: Partial<NonNullable<SavedInvoice["issuance"]>> = {}): SavedInvoice {
  const number = "E320000000001", counts = state !== null && state !== "rejected" && state !== "not_sent";
  return shown({
    ...savedInvoice(readyInvoice()), field_errors: {}, stage: state ? STAGES[state] : "draft",
    amounts: { subtotal: "1500.00", discount: "0.00", tax: "270.00", total: "1770.00" }, line_amounts: counts ? [] : [{ id: "line-1", net: "1500.00", total: "1770.00" }],
    issuance: state ? { state, number, diagnostic: null, representation: serverCopy(number), texts: { customer_email: "", notes: "", terms: "", instructions: "" }, artifacts_ready: state === "accepted" || state === "accepted_conditional", authority_reason: null, ...more } : null,
  });
}

const TO_RESOLVE: readonly InvoiceStage[] = ["rejected", "uncertain"];
/** The list as the server answers it. The stage chooses the rows and the counts ignore it. A count that is zero does not come. */
export function invoicePage(saved: readonly SavedInvoice[], stage = "all") {
  const counts: Record<string, number> = {};
  for (const record of saved) for (const held of TO_RESOLVE.includes(record.stage) ? [record.stage, "to_resolve"] : [record.stage]) counts[held] = (counts[held] ?? 0) + 1;
  const items = saved.filter(record => stage === "all" || (stage === "to_resolve" ? TO_RESOLVE.includes(record.stage) : record.stage === stage));
  return { items: items.map(shown), total: items.length, page: 1, page_size: 25 as const, stage_counts: counts, summaries: [] };
}
/** The same invoice as another one of the list, with what differs in its data. */
export function another(record: SavedInvoice, n: number, data: Partial<InvoiceDraft> = {}): SavedInvoice {
  return shown({ ...record, id: `10000000-0000-4000-8000-${String(n).padStart(12, "0")}`, data: { ...record.data, ...data } });
}
