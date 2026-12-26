import type { InvoiceDraft, InvoiceStage, SavedInvoice, SavedCustomer, InvoiceScope, SendState } from "@/lib/business-invoices-api";
export const invoiceId = "10000000-0000-4000-8000-000000000001";
export const invoiceScope: InvoiceScope = { userId: "invoice-test-person", businessId: "20000000-0000-4000-8000-000000000002", grantId: "30000000-0000-4000-8000-000000000003" };
export function incompleteInvoice(): InvoiceDraft {
  return { customer_id: null, customer_input: { name: "", email: "", tax_id: "", address: "", phone: "", notes: "" }, document_type: "E32", currency: "DOP", issued_on: "", due_on: "", items: [], terms: "", instructions: "", notes: "", delivery: { to: "", cc: [], message: "" }, payment_type: null, income_type: null, tax_inclusion: null };
}
export function savedInvoice(data = incompleteInvoice()): SavedInvoice {
  return { id: invoiceId, business_id: invoiceScope.businessId, version: 1, revision_id: "40000000-0000-4000-8000-000000000004", stage: "draft", data, field_errors: { payment_type: "required" }, amounts: null, line_amounts: [], operation: null, issuance: null, payment_state: "unknown", paid_amount: null, outstanding_amount: null, delivery_state: "not_sent", created_at: "2026-10-27T12:00:00Z", updated_at: "2026-10-27T12:00:00Z" };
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
    document_type: "E32" as const, currency: "DOP", number, issued_on: "2026-12-25", due_on: null, sequence_expires_on: null,
    seller: { rnc: "131000001", legal_name: "Comercial Sintética SRL", trade_name: "Colmado Sintético", branch: "", address: "Calle Uno 1", province_code: "01", municipality_code: "0101", province_name: "Distrito Nacional", municipality_name: "Santo Domingo de Guzmán" },
    buyer: { name: "Taller sintético", tax_id: "", address: "" }, payment_type: "cash" as const, income_type: 1 as const,
    lines: [{ description: "Servicio mensual", quantity: "1", unit_price: "1500.00", subtotal: "1500.00", discount: "0.00", net: "1500.00", rate: "18", tax: "270.00", indicator: 1 }],
    totals: { subtotal: "1500.00", taxable: "1500.00", exempt: "0.00", discount: "0.00", tax: "270.00", total: "1770.00" },
    tax_buckets: [{ indicator: 1, rate: "18", base: "1500.00", tax: "270.00" }], verification: null,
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
  return {
    ...savedInvoice(readyInvoice()), field_errors: {}, stage: state ? STAGES[state] : "draft",
    amounts: { subtotal: "1500.00", discount: "0.00", tax: "270.00", total: "1770.00" }, line_amounts: counts ? [] : [{ id: "line-1", net: "1500.00", total: "1770.00" }],
    issuance: state ? { state, number, diagnostic: null, representation: serverCopy(number), artifacts_ready: state === "accepted" || state === "accepted_conditional", authority_reason: null, ...more } : null,
  };
}

const TO_RESOLVE: readonly InvoiceStage[] = ["rejected", "uncertain"];
/** The list as the server answers it. The stage chooses the rows and the counts ignore it. A count that is zero does not come. */
export function invoicePage(saved: readonly SavedInvoice[], stage = "all") {
  const counts: Record<string, number> = {};
  for (const record of saved) for (const held of TO_RESOLVE.includes(record.stage) ? [record.stage, "to_resolve"] : [record.stage]) counts[held] = (counts[held] ?? 0) + 1;
  const items = saved.filter(record => stage === "all" || (stage === "to_resolve" ? TO_RESOLVE.includes(record.stage) : record.stage === stage));
  return { items, total: items.length, page: 1, page_size: 25 as const, stage_counts: counts, summaries: [], query_version: "synthetic" };
}
/** The same invoice as another one of the list, with what differs in its data. */
export function another(record: SavedInvoice, n: number, data: Partial<InvoiceDraft> = {}): SavedInvoice {
  return { ...record, id: `10000000-0000-4000-8000-${String(n).padStart(12, "0")}`, data: { ...record.data, ...data } };
}
