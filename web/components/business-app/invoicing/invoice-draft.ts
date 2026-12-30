import emailAddress from "@cuadrao/shared/email-address.json";
import lines from "@cuadrao/shared/invoice-lines.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import type { InvoiceDraft } from "@/lib/business-invoices-api";
import { recordsCurrencySchema, type RecordsCurrency } from "@/lib/business-reports-api";
import { emailAddressValid } from "@/lib/email-address";
import { customerErrors, customerPath, letters, tooLong } from "./customer-validation";

// The draft of an invoice and the rules of its fields. Nothing here comes from the full invoicing shell.
export type InvoiceCurrency = RecordsCurrency;
/** The id of a customer that is only in its invoice: Clientes has no copy. */
export const ONLY_IN_INVOICE = "inline-customer";
export type InvoiceCustomer = { id: string; name: string; email: string; phone: string; address: string; taxId: string };
export type InvoiceItem = { id: string; description: string; quantity: string; price: string; tax: string; discount?: string; classification?: InvoiceDraft["items"][number]["classification"]; taxTreatment?: InvoiceDraft["items"][number]["tax_treatment"]; unit?: number };
export type InvoiceEmailDraft = { to: string; cc: string; message: string };
export type InvoicePayment = { id: string; amount: number; currency: InvoiceCurrency; date: string; method: "transfer" | "cash" | "other"; reference: string };
export type InvoiceCorrectionKind = "full_cancellation" | "partial_credit" | "debit_adjustment";
export type InvoiceCorrection = {
  id: string; kind: InvoiceCorrectionKind; reason: string; amount: number;
  attempts: { number: number; status: "pending" | "confirmed" | "failed" }[];
};
export type InvoiceFiscalStatus = "not_submitted" | "processing" | "accepted" | "accepted_observations" | "rejected" | "failed" | "uncertain";
export type InvoicePreview = {
  fiscalInput: Pick<InvoiceDraft, "payment_type" | "income_type" | "tax_inclusion">;
  documentType: "E31" | "E32";
  fiscal: { status: InvoiceFiscalStatus; documentNumber?: string };
  id: string; reference: string; customer: InvoiceCustomer; currency: InvoiceCurrency;
  issuedOn: string; dueOn: string; items: InvoiceItem[]; terms: string; notes: string; instructions: string;
  issuance: "draft" | "issued" | "uncertain";
  delivery: "not_sent" | "prepared" | "sent" | "failed";
  emailDraft?: InvoiceEmailDraft;
  deliveryPreparation?: { channel: "email" | "link"; email: string };
  payments: InvoicePayment[];
  corrections: InvoiceCorrection[];
};
export const CURRENCIES = recordsCurrencySchema.options;

const { whole_digits, decimals, max_quantity } = lines.numbers;
const NUMBER = new RegExp(`^(\\d{1,${whole_digits}})(?:[.,](\\d{1,${decimals}}))?$`);
// Exact hundredths, bounded before multiplication; never parse a money input with float arithmetic.
export function hundredths(text: string): number | null {
  const match = NUMBER.exec(text.trim());
  return match ? Number(match[1] + (match[2] ?? "").padEnd(decimals, "0")) : null;
}
const quantityFits = (quantity: number | null): quantity is number => quantity !== null && quantity > 0 && quantity <= max_quantity * 100;
const timesPrice = (quantity: number, price: number) => Number((BigInt(quantity) * BigInt(price) + BigInt(50)) / BigInt(100));

const RATES = lines.itbis_rates.map(String);
/** The rates that a send takes: the ones of the buttons, and the 0% of an old draft. */
const SENT_RATES = [...RATES, "0"];
/** What the ITBIS buttons of a line offer, in their order. A new line starts with the first. */
export const TAX_CHOICES: readonly string[] = [...RATES, "exempt"];
/** The ITBIS of a line: a rate, or `exempt`. «0» is only in old drafts. Null when it holds none that an invoice can have. */
export function taxChoice({ tax, taxTreatment }: Pick<InvoiceItem, "tax" | "taxTreatment">): string | null {
  const rate = hundredths(tax);
  if (taxTreatment === "exempt") return rate === 0 ? "exempt" : null;
  return taxTreatment === "taxable" ? SENT_RATES.find(known => hundredths(known) === rate) ?? null : null;
}
export const withTax = (choice: string): Pick<InvoiceItem, "tax" | "taxTreatment"> => choice === "exempt" ? { tax: "0", taxTreatment: "exempt" } : { tax: choice, taxTreatment: "taxable" };
export type LineKind = NonNullable<InvoiceItem["classification"]>;
export const LINE_KINDS: readonly LineKind[] = ["goods", "services"];
/** An empty line. It takes the kind and the ITBIS of the line before it. */
export function newLine(id: string, classification: LineKind | null = null, tax: string | null = null): InvoiceItem {
  return { id, description: "", quantity: "1", price: "", ...withTax(tax !== null && TAX_CHOICES.includes(tax) ? tax : TAX_CHOICES[0]), discount: "", classification };
}
/** The name that the server gives to a field of a line, and the line and the field of such a name. */
export const linePath = (id: string, field: string) => `items.${id}.${field}`;
export const lineField = (path: string): [id: string, field: string] | null => { const [, id, field] = /^items\.(.+)\.([a-z_]+)$/.exec(path) ?? []; return field ? [id, field] : null; };
/** What a person fills in a line, in the order of the screen. */
export const LINE_FIELDS = ["description", "quantity", "price", "classification", "tax_treatment", "discount"] as const;
/** A reason about the rate has the name `tax`. The ITBIS of the screen shows it. */
type LineField = typeof LINE_FIELDS[number] | "tax";
/** What is missing or wrong in a line, with the server's own reasons. `invoice-ready-cases.json` is the table that both run. */
export function lineErrors(item: InvoiceItem): Partial<Record<LineField, string>> {
  const errors: Partial<Record<LineField, string>> = {};
  const quantity = hundredths(item.quantity), price = hundredths(item.price), rate = hundredths(item.tax), discount = hundredths(item.discount?.trim() || "0");
  const description = tooLong(item.description, limits.line.description_sent) ?? (item.description.trim() ? null : "required");
  if (description) errors.description = description;
  if (!quantityFits(quantity)) errors.quantity = quantity === null ? "decimal" : "quantity";
  if (!item.price.trim()) errors.price = "required";
  else if (!price) errors.price = price === 0 ? "zero" : "decimal";
  if (!item.classification) errors.classification = "required";
  if (rate === null) errors.tax = "decimal";
  else if (!SENT_RATES.some(known => hundredths(known) === rate)) errors.tax = "unsupported_tax_rate";
  if (!item.taxTreatment) errors.tax_treatment = "required";
  else if (rate && !errors.tax && item.taxTreatment === "exempt") errors.tax_treatment = "exempt_requires_zero";
  if (discount === null) errors.discount = "decimal";
  // The server compares a discount only on a line whose other numbers are right.
  else if (quantityFits(quantity) && price && rate !== null && rate <= 10000 && discount > timesPrice(quantity, price)) errors.discount = "amount";
  return errors;
}
/** The subtotal and the discount of a line in cents, with its rate in hundredths. Null while one of its numbers is wrong. */
export function lineBase(item: InvoiceItem) {
  const qty = hundredths(item.quantity), price = hundredths(item.price), rate = hundredths(item.tax);
  const discount = hundredths(item.discount?.trim() || "0");
  if (!quantityFits(qty) || price === null || rate === null || discount === null || rate > 10000) return null;
  const subtotal = timesPrice(qty, price);
  if (discount > subtotal) return null;
  return { subtotal, discount, rate };
}
export function invoiceEmailDraft(invoice: InvoicePreview): InvoiceEmailDraft {
  return invoice.emailDraft ?? { to: invoice.customer.email, cc: "", message: "" };
}
const CC_ADDRESSES = 5;
/** The most addresses a copy line holds, with a separator between each. */
export const CC_LINE_LENGTH = CC_ADDRESSES * (emailAddress.max_length + 1) - 1;
export function invoiceEmailErrors(email: InvoiceEmailDraft): Partial<Record<keyof InvoiceEmailDraft, string>> {
  const errors: Partial<Record<keyof InvoiceEmailDraft, string>> = {};
  if (!emailAddressValid(email.to)) errors.to = "email";
  const cc = email.cc.trim() ? email.cc.split(/[,;]/).map(value => value.trim()) : [];
  if (cc.length > CC_ADDRESSES || cc.some(value => !emailAddressValid(value))) errors.cc = "email_cc";
  if (email.message.length > limits.invoice.message) errors.message = "email_message";
  return errors;
}
export function validIsoDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T12:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}
export function validDraft(invoice: InvoicePreview) {
  return Object.keys(invoiceDraftErrors(invoice)).length === 0;
}
/** The texts of the printed note, by the server's rule. Terms that fit their own field of a send are not one of them. */
function printedTexts({ notes, terms, instructions }: Pick<InvoicePreview, "notes" | "terms" | "instructions">): [field: string, text: string][] {
  const texts = { notes, terms: letters(terms) > limits.invoice.payment_term_sent ? terms : "", instructions };
  return Object.entries(texts).filter(([, text]) => text);
}
/** What is missing or wrong in step 3, with the server's own names and reasons. Only a credit has a due date to answer. `invoice-ready-cases.json` is the table that both run. */
export function termsErrors(invoice: Pick<InvoicePreview, "issuedOn" | "dueOn" | "fiscalInput" | "notes" | "terms" | "instructions">): Record<string, string> {
  const { issuedOn, dueOn, fiscalInput: { payment_type, income_type, tax_inclusion } } = invoice, errors: Record<string, string> = {};
  if (!payment_type) errors.payment_type = "required";
  else if (payment_type === "free") errors.payment_type = "unsupported_payment_type";
  if (payment_type === "credit" && !validIsoDate(dueOn)) errors.due_on = "date";
  else if (payment_type === "credit" && validIsoDate(issuedOn) && dueOn < issuedOn) errors.due_on = "due_date";
  if (tax_inclusion !== "excluded") errors.tax_inclusion = tax_inclusion ? "excluded_required" : "required";
  if (!validIsoDate(issuedOn)) errors.issued_on = "date";
  if (!income_type) errors.income_type = "required";
  // The texts print together, with a blank line between them, and all of them answer for the room.
  const printed = printedTexts(invoice), room = limits.invoice.printed_note_sent;
  if (letters(printed.map(([, text]) => text).join("\n\n")) > room) for (const [field] of printed) errors[field] = `provider_combined_max_${room}`;
  return errors;
}
/** What is missing or wrong in an invoice, by the name that the server gives to each field. */
export function invoiceDraftErrors(invoice: InvoicePreview): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const [key, reason] of Object.entries(customerErrors(invoice.customer, invoice.documentType === "E31"))) errors[customerPath(key)] = reason;
  Object.assign(errors, termsErrors(invoice));
  for (const item of invoice.items) for (const [field, reason] of Object.entries(lineErrors(item))) errors[linePath(item.id, field)] = reason;
  if (invoice.items.length === 0 || invoice.items.length > limits.invoice.lines) errors.items = "required";
  // The total is zero when every line has its amount and its discount takes all of it: a line that is charged nothing has no ITBIS.
  else if (invoice.items.every(item => { const base = lineBase(item); return base !== null && base.subtotal === base.discount; })) errors.items = "total";
  return errors;
}
const inOrder = (_key: string, value: unknown) => value && typeof value === "object" && !Array.isArray(value) ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : 1)) : value;
/** Two copies of an invoice are the same when their keys are: the unit that a service keeps for later is not part of it. */
export const invoiceKey = (invoice: InvoicePreview) => JSON.stringify({ ...invoice, items: invoice.items.map(item => item.classification === "goods" ? item : { ...item, unit: undefined }) }, inOrder);
