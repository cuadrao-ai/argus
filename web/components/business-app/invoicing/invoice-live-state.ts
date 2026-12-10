import type { SavedInvoice } from "@/lib/business-invoices-api";

// These are labels for the server observation, never locally inferred transitions.
export function invoiceStatusKey(invoice:SavedInvoice) {
  if (invoice.issuance) return `state_${invoice.issuance.state}`;
  const prior = invoice.operation?.state;
  if (!prior) return "draft";
  if (prior.submission === "unknown" || prior.reconciliation === "conflict") return "uncertain_stage";
  if (prior.legal === "ACCEPTED") return "state_accepted";
  if (prior.legal === "ACCEPTED_WITH_OBSERVATIONS") return "state_accepted_conditional";
  if (prior.legal === "REJECTED") return "state_rejected";
  return prior.submission === "prepared" ? "prepare_state" : "processing";
}
