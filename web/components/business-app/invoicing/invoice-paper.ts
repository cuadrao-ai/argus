import lines from "@cuadrao/shared/invoice-lines.json";
import type { DraftAmounts, InvoiceDraft, InvoiceIssuer, InvoiceStage, PrintedInvoice } from "@/lib/business-invoices-api";
import { hundredths, type InvoiceItem, type InvoicePreview } from "./invoice-preview-model";
import { printedUnit } from "./invoice-units";

export type PaperLine = {
  key: string; description: string; quantity: string; unit: number | null; exempt: boolean;
  price: string | null; discount: string | null; tax: string | null; net: string | null;
};
/** An invoice as its sheet shows it. Null is a fact that does not apply, or that nobody knows yet. */
export type Paper = {
  documentType: PrintedInvoice["document_type"]; number: string | null; expiresOn: string | null;
  seller: { name: string; legalName: string; rnc: string; address: string };
  buyer: { name: string; taxId: string; email: string; address: string };
  issuedOn: string; paymentType: InvoiceDraft["payment_type"]; dueOn: string | null; currency: InvoicePreview["currency"];
  lines: PaperLine[];
  taxable: string | null; exempt: string | null; taxes: { rate: string; tax: string }[]; total: string | null;
  instructions: string; notes: string; terms: string;
  verification: { picture: string; code: string; signedOn: string } | null;
};
type Written = Pick<InvoicePreview, "documentType" | "customer" | "currency" | "issuedOn" | "dueOn" | "fiscalInput" | "instructions" | "notes" | "terms"> & { items: readonly (InvoiceItem & { unit?: number })[] };

const aboveZero = (amount: string | null | undefined) => amount && Number(amount) > 0 ? amount : null;
/** A typed amount, written like the server's. */
function typedAmount(text: string): string | null {
  const exact = hundredths(text);
  return exact === null ? null : (exact / 100).toFixed(2);
}
const subtotals = (amounts: Pick<DraftAmounts, "taxable" | "exempt" | "tax_buckets">): Pick<Paper, "taxable" | "exempt" | "taxes"> => ({
  taxable: aboveZero(amounts.taxable), exempt: aboveZero(amounts.exempt),
  taxes: (amounts.tax_buckets ?? []).filter(({ tax }) => aboveZero(tax)).map(({ rate, tax }) => ({ rate, tax })),
});
const sellerOf = (issuer: InvoiceIssuer): Paper["seller"] => ({
  name: issuer.trade_name, legalName: issuer.legal_name, rnc: issuer.rnc,
  address: [issuer.address, issuer.municipality_name, issuer.province_name].filter(Boolean).join(", "),
});
const texts = ({ instructions, notes, terms }: Written) => ({ instructions, notes, terms });

/** The copy that the server prints. Only the customer's email and the texts are the invoice's own, because the copy has none. */
export function paperFromCopy(copy: PrintedInvoice, own: Written, stage: InvoiceStage): Paper {
  return {
    documentType: copy.document_type, number: copy.number,
    expiresOn: stage === "issued" && copy.document_type === "E31" ? copy.sequence_expires_on ?? null : null,
    seller: sellerOf(copy.seller),
    buyer: { name: copy.buyer.name, taxId: copy.buyer.tax_id, email: own.customer.email, address: copy.buyer.address },
    issuedOn: copy.issued_on, paymentType: copy.payment_type, dueOn: copy.payment_type === "credit" ? copy.due_on : null, currency: own.currency,
    lines: copy.lines.map((line, index) => ({
      key: String(index), description: line.description, quantity: line.quantity, unit: line.unit ?? null, exempt: line.indicator === lines.exempt_indicator,
      price: line.unit_price, discount: aboveZero(line.discount), tax: line.tax ?? null, net: line.net,
    })),
    ...subtotals({ ...copy.totals, tax_buckets: copy.tax_buckets }), total: copy.totals.total,
    ...texts(own),
    verification: copy.verification ? { picture: copy.verification.qr_data_url, code: copy.verification.security_code, signedOn: copy.verification.signed_on } : null,
  };
}

/** An invoice without a printed copy: what is typed, with the amounts that the server answered for it. `business` is the name until `seller` arrives. */
export function paperFromDraft(draft: Written, { business, seller, amounts, number = null }: { business: string; seller: InvoiceIssuer | null; amounts: DraftAmounts | null; number?: string | null }): Paper {
  const { customer } = draft, paymentType = draft.fiscalInput?.payment_type ?? null;
  const known = seller ? sellerOf(seller) : { name: "", legalName: "", rnc: "", address: "" };
  return {
    documentType: draft.documentType, number, expiresOn: null,
    seller: { ...known, name: known.name || business },
    buyer: { name: customer.name, taxId: customer.taxId, email: customer.email, address: customer.address },
    issuedOn: draft.issuedOn, paymentType, dueOn: paymentType === "credit" ? draft.dueOn : null, currency: draft.currency,
    lines: draft.items.map(item => {
      const answer = amounts?.line_amounts.find(line => line.id === item.id);
      return {
        key: item.id, description: item.description, quantity: item.quantity, unit: printedUnit(item), exempt: item.taxTreatment === "exempt",
        price: typedAmount(item.price), discount: aboveZero(typedAmount(item.discount ?? "")), tax: answer?.tax ?? null, net: answer?.net ?? null,
      };
    }),
    ...subtotals(amounts ?? {}), total: amounts?.amounts?.total ?? null,
    ...texts(draft), verification: null,
  };
}
