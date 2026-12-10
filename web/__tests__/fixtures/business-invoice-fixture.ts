import type { InvoiceDraft, SavedInvoice, SavedCustomer, InvoiceScope } from "@/lib/business-invoices-api";
export const invoiceId = "10000000-0000-4000-8000-000000000001";
export const invoiceScope: InvoiceScope = { userId: "invoice-test-person", businessId: "20000000-0000-4000-8000-000000000002", grantId: "30000000-0000-4000-8000-000000000003" };
export function incompleteInvoice(): InvoiceDraft {
  return { customer_id: null, customer_input: { name: "", email: "", tax_id: "", address: "", phone: "", notes: "" }, document_type: "E32", currency: "DOP", issued_on: "", due_on: "", items: [], terms: "", instructions: "", notes: "", delivery: { to: "", cc: [], message: "" }, payment_type: null, income_type: null, tax_inclusion: null };
}
export function savedInvoice(data = incompleteInvoice()): SavedInvoice {
  return { id: invoiceId, business_id: invoiceScope.businessId, version: 1, revision_id: "40000000-0000-4000-8000-000000000004", data, field_errors: { payment_type: "required" }, amounts: null, operation: null, payment_state: "unknown", paid_amount: null, outstanding_amount: null, delivery_state: "not_sent", created_at: "2026-10-27T16:00:00Z", updated_at: "2026-10-27T16:00:00Z" };
}
export function savedCustomer(): SavedCustomer {
  return { id: "50000000-0000-4000-8000-000000000005", business_id: invoiceScope.businessId, version: 1, data: { name: "Taller sintético", email: "", tax_id: "", address: "", phone: "", notes: "" }, archived: false, created_at: "2026-10-27T00:00:00Z", updated_at: "2026-10-27T00:00:00Z" };
}

export const syntheticRepresentation = {
  document_type:"E32" as const, currency:"DOP" as const, number:null, issued_on:"2026-12-10", due_on:null,
  sequence_expires_on:null, income_type:1 as const, seller:{rnc:"",legal_name:"Synthetic issuer",trade_name:"",branch:"",address:"",province_code:"",municipality_code:"",province_name:"",municipality_name:"",logo_url:null},
  buyer:{name:"Synthetic customer",tax_id:"",address:""},payment_type:"cash" as const,
  lines:[{description:"Synthetic line",quantity:"1.000",unit_measure:43 as const,unit_price:"100.00",subtotal:"100.00",discount:"0.00",net:"100.00",rate:"18",tax:"18.00",indicator:1}],
  totals:{subtotal:"100.00",taxable:"100.00",exempt:"0.00",discount:"0.00",tax:"18.00",total:"118.00"},verification:null,
};
export const syntheticSetup = {
  profile:syntheticRepresentation.seller, email_configured:true,
  defaults:{income_type:1 as const,payment_type:"cash" as const},certificate:null,permissions:{configure:true,issue:true},ranges:[],dispatch_available:true,
};
