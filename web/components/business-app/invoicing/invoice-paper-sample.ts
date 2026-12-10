// The four design samples are one exempt service each. Supply the paper facts as
// data; an edited sample must never reuse these amounts or simulate signed proof.
import type { InvoicePreview } from "./invoice-preview-model";
import type { InvoiceRepresentation } from "@/lib/invoice-representation";

export function seedInvoicePaper(invoice: InvoicePreview, seller: string, description: string): InvoicePreview {
  const items = invoice.items.map(item => ({ ...item, description }));
  const price = items[0].price;
  const paper: InvoiceRepresentation = {
    currency: "DOP", document_type: invoice.documentType, number: null, sequence_expires_on: null,
    issued_on: invoice.issuedOn, due_on: invoice.dueOn, payment_type: "credit", income_type: 1,
    seller: { legal_name: seller, trade_name: "", branch: "", address: "", rnc: "", province_code: "", municipality_code: "", province_name: "", municipality_name: "" },
    buyer: { name: invoice.customer.name, tax_id: invoice.customer.taxId, address: invoice.customer.address },
    lines: [{ description, quantity: "1", unit_measure: 43, unit_price: price, discount: "0.00", subtotal: price, net: price, rate: "0", tax: "0.00", indicator: 4 }],
    totals: { subtotal: price, exempt: price, taxable: "0.00", discount: "0.00", tax: "0.00", total: price },
    tax_buckets: [], verification: null,
  };
  return { ...invoice, items, samplePaper: paper };
}
