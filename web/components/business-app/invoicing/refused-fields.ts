import { lineField, type InvoiceItem, type InvoicePreview } from "./invoice-preview-model";

const TEXTS = ["terms", "instructions", "notes"];
const FIELDS: Record<string, (invoice: InvoicePreview) => unknown> = {
  customer_id: invoice => invoice.customer.id,
  "customer_input.name": invoice => invoice.customer.name,
  "customer_input.email": invoice => invoice.customer.email,
  "customer_input.tax_id": invoice => invoice.customer.taxId,
  "customer_input.address": invoice => invoice.customer.address,
  "customer_input.phone": invoice => invoice.customer.phone,
  document_type: invoice => invoice.documentType,
  currency: invoice => invoice.currency,
  issued_on: invoice => invoice.issuedOn,
  due_on: invoice => invoice.dueOn,
  // What the lines are worth: their number, their amounts and their ITBIS.
  items: invoice => invoice.items.map(item => [item.quantity, item.price, item.tax, item.discount]),
  terms: invoice => invoice.terms,
  instructions: invoice => invoice.instructions,
  notes: invoice => invoice.notes,
  payment_type: invoice => invoice.fiscalInput?.payment_type,
  income_type: invoice => invoice.fiscalInput?.income_type,
  tax_inclusion: invoice => invoice.fiscalInput?.tax_inclusion,
};
const LINE_FIELDS: Record<string, (item: InvoiceItem) => unknown> = {
  description: item => item.description,
  quantity: item => item.quantity,
  price: item => item.price,
  discount: item => item.discount,
  tax: item => item.tax,
  tax_treatment: item => item.taxTreatment,
  classification: item => item.classification,
};
/** The other fields that a reason speaks of. */
const WITH: Record<string, readonly string[]> = {
  "customer_input.tax_id": ["document_type", "items"], due_on: ["issued_on"], terms: TEXTS, instructions: TEXTS, notes: TEXTS,
  discount: ["quantity", "price"], tax: ["tax_treatment"], tax_treatment: ["tax"],
};

const values = <T,>(name: string, read: Record<string, (from: T) => unknown>, from: T) => JSON.stringify([name, ...WITH[name] ?? []].map(field => read[field]?.(from) ?? null));
/** What the invoice holds where a reason points. Undefined when the line is not there any more. */
function heldAt(field: string, invoice: InvoicePreview): string | undefined {
  const line = lineField(field);
  if (!line) return values(field, FIELDS, invoice);
  const item = invoice.items.find(({ id }) => id === line[0]);
  return item && values(line[1], LINE_FIELDS, item);
}

/** The server says `decimal` for a price that is not there too. A person reads that it is missing. */
export function plainReason(field: string, reason: string, invoice: { items: readonly { id: string; price: string }[] }): string {
  const line = lineField(field);
  return reason === "decimal" && line?.[1] === "price" && invoice.items.find(({ id }) => id === line[0])?.price.trim() === "" ? "required" : reason;
}

/** The reasons that still hold: a reason leaves when what it speaks of is not what was refused. */
export function stillRefused(errors: Record<string, string>, refused: InvoicePreview, now: InvoicePreview): Record<string, string> {
  const standing: Record<string, string> = {};
  for (const [field, reason] of Object.entries(errors)) {
    const held = heldAt(field, now);
    if (held !== undefined && held === heldAt(field, refused)) standing[field] = plainReason(field, reason, now);
  }
  return standing;
}
