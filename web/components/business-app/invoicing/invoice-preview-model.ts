import emailAddress from "@cuadrao/shared/email-address.json";
import lines from "@cuadrao/shared/invoice-lines.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { businessDay } from "@/lib/business-day";
import type { InvoiceDraft } from "@/lib/business-invoices-api";
import { recordsCurrencySchema, type RecordsCurrency } from "@/lib/business-reports-api";
import { emailAddressValid } from "@/lib/email-address";
import { customerErrors, customerPath, letters, tooLong } from "./customer-validation";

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
export type InvoiceFilter = "all" | "draft" | "outstanding" | "overdue" | "paid" | "void";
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
export function invoiceLineAmounts(item: InvoiceItem) {
  const base = lineBase(item);
  if (!base) return null;
  const { subtotal, discount, rate } = base;
  const tax = Number((BigInt(subtotal - discount) * BigInt(rate) + BigInt(5000)) / BigInt(10000));
  return { subtotal, discount, tax, total: subtotal - discount + tax };
}
export function invoiceAmounts(invoice: Pick<InvoicePreview, "items" | "payments">) {
  let subtotal = 0, discount = 0, tax = 0;
  for (const item of invoice.items) {
    const line = invoiceLineAmounts(item);
    if (!line) return null;
    subtotal += line.subtotal;
    discount += line.discount;
    tax += line.tax;
  }
  const total = subtotal - discount + tax;
  const paid = invoice.payments.reduce((sum, payment) => sum + payment.amount, 0);
  return { subtotal, discount, tax, total, paid, balance: total - paid };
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
export function correctionStatus(correction: InvoiceCorrection) {
  return correction.attempts[correction.attempts.length - 1].status;
}
export function isInvoiceVoid(invoice: InvoicePreview) {
  return invoice.corrections.some(correction => correction.kind === "full_cancellation" && correctionStatus(correction) === "confirmed");
}
export function invoiceSettlement(invoice: InvoicePreview) {
  const original = invoiceAmounts(invoice);
  if (!original) return null;
  const credited = invoice.corrections.reduce((sum, correction) => sum + (correctionStatus(correction) === "confirmed" && correction.kind !== "debit_adjustment" ? correction.amount : 0), 0);
  const debited = invoice.corrections.reduce((sum, correction) => sum + (correctionStatus(correction) === "confirmed" && correction.kind === "debit_adjustment" ? correction.amount : 0), 0);
  return { ...original, credited, debited, creditable: original.total + debited - credited, balance: original.balance + debited - credited };
}
export function correctionErrors(invoice: InvoicePreview, request: Pick<InvoiceCorrection, "kind" | "reason" | "amount">): Record<string, string> {
  const errors: Record<string, string> = {};
  const amount = invoiceSettlement(invoice);
  if (invoice.issuance !== "issued" || isInvoiceVoid(invoice) || !amount || request.kind !== "debit_adjustment" && amount.creditable <= 0) errors.invoice = "correction_unavailable";
  if (!request.reason.trim() || request.reason.trim().length > 500) errors.reason = "correction_reason";
  if (!amount || !Number.isSafeInteger(request.amount) || request.amount <= 0 || !Number.isSafeInteger(amount.creditable + request.amount) || (request.kind !== "debit_adjustment" && request.amount > amount.creditable)
    || (request.kind === "full_cancellation" && request.amount !== amount.creditable)) errors.amount = "correction_amount";
  return errors;
}
export function matchesInvoice(invoice: InvoicePreview, filter: InvoiceFilter, today = businessDay()) {
  const amounts = invoiceSettlement(invoice);
  if (filter === "all") return true;
  if (filter === "void") return isInvoiceVoid(invoice);
  if (filter === "draft") return invoice.issuance === "draft";
  if (invoice.issuance !== "issued" || !amounts || isInvoiceVoid(invoice)) return false;
  if (filter === "paid") return amounts.balance <= 0 && amounts.paid > 0;
  return amounts.balance > 0 && (filter !== "overdue" || invoice.dueOn < today);
}
export function invoiceState(invoice: InvoicePreview, today = businessDay()) {
  if (invoice.issuance !== "issued") return invoice.issuance;
  if (isInvoiceVoid(invoice)) return "void";
  const amount = invoiceSettlement(invoice);
  if (amount && amount.balance < 0) return "credit";
  if (matchesInvoice(invoice, "paid", today)) return "paid";
  if (amount?.balance === 0) return "credited";
  if (matchesInvoice(invoice, "overdue", today)) return "overdue";
  return invoice.payments.length ? "partial" : "outstanding";
}
export type InvoiceCommand =
  | { type: "save"; invoice: InvoicePreview }
  | { type: "issue"; id: string }
  | { type: "prepare"; id: string; preparation: NonNullable<InvoicePreview["deliveryPreparation"]> }
  | { type: "pay"; id: string; payment: InvoicePayment }
  | { type: "correct"; id: string; correction: Pick<InvoiceCorrection, "id" | "kind" | "reason" | "amount"> }
  | { type: "retry_correction"; id: string; correctionId: string }
  | { type: "resolve_correction"; id: string; correctionId: string; attempt: number; outcome: "confirmed" | "failed" };
export function invoiceReducer(invoices: InvoicePreview[], action: InvoiceCommand): InvoicePreview[] {
  if (action.type === "save") {
    if (action.invoice.issuance !== "draft") return invoices;
    const previous = invoices.find(invoice => invoice.id === action.invoice.id);
    if (previous && previous.issuance !== "draft") return invoices;
    return previous ? invoices.map(invoice => invoice.id === action.invoice.id ? action.invoice : invoice) : [...invoices, action.invoice];
  }
  return invoices.map(invoice => {
    if (invoice.id !== action.id) return invoice;
    if (action.type === "issue") return invoice.issuance === "draft" && validDraft(invoice) ? { ...invoice, issuance: "issued", fiscal: { status: "processing" } } : invoice;
    if (action.type === "prepare") return invoice.issuance === "issued" && (action.preparation.channel === "link" || emailAddressValid(action.preparation.email)) ? { ...invoice, delivery: "prepared", deliveryPreparation: action.preparation } : invoice;
    if (action.type === "correct") {
      if (!action.correction.id.trim() || invoice.corrections.some(item => item.id === action.correction.id || correctionStatus(item) === "pending")
        || Object.keys(correctionErrors(invoice, action.correction)).length) return invoice;
      return { ...invoice, corrections: [...invoice.corrections, { ...action.correction, reason: action.correction.reason.trim(), attempts: [{ number: 1, status: "pending" }] }] };
    }
    if (action.type === "retry_correction" || action.type === "resolve_correction") {
      const target = invoice.corrections.find(item => item.id === action.correctionId);
      if (!target) return invoice;
      const latest = target.attempts[target.attempts.length - 1];
      if (action.type === "retry_correction") {
        if (latest.status !== "failed" || invoice.corrections.some(item => correctionStatus(item) === "pending")
          || Object.keys(correctionErrors(invoice, target)).length) return invoice;
        return { ...invoice, corrections: invoice.corrections.map(item => item === target ? { ...item, attempts: [...item.attempts, { number: latest.number + 1, status: "pending" }] } : item) };
      }
      if (latest.status !== "pending" || action.attempt !== latest.number) return invoice;
      if (action.outcome === "confirmed" && Object.keys(correctionErrors(invoice, target)).length) return invoice;
      return { ...invoice, corrections: invoice.corrections.map(item => item === target ? { ...item, attempts: item.attempts.map(attempt => attempt === latest ? { ...attempt, status: action.outcome } : attempt) } : item) };
    }
    const amount = invoiceSettlement(invoice);
    const payment = action.payment;
    if (invoice.issuance !== "issued" || isInvoiceVoid(invoice) || !amount || invoice.payments.some(item => item.id === payment.id)
      || !Number.isSafeInteger(payment.amount) || payment.amount <= 0 || payment.amount > amount.balance
      || payment.currency !== invoice.currency || !validIsoDate(payment.date) || payment.date > businessDay()) return invoice;
    return { ...invoice, payments: [...invoice.payments, payment] };
  });
}
export function newInvoice(id: string, reference: string): InvoicePreview {
  return { documentType: "E32", fiscalInput: { payment_type: "cash", income_type: 1, tax_inclusion: "excluded" }, fiscal: { status: "not_submitted" }, id, reference, customer: { id: "", name: "", email: "", phone: "", address: "", taxId: "" }, currency: "DOP", issuedOn: businessDay(), dueOn: businessDay(), items: [newLine(`${id}-1`)], terms: "", notes: "", instructions: "", issuance: "draft", delivery: "not_sent", payments: [], corrections: [] };
}
export function invoiceFixtures(): InvoicePreview[] {
  const day = (offset: number) => { const d = new Date(`${businessDay()}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + offset); return d.toISOString().slice(0, 10); };
  const make = (id: string, name: string, price: string, issuance: InvoicePreview["issuance"], dueOffset: number): InvoicePreview => ({ ...newInvoice(id, `M-${id}`), customer: { id: `customer-${id}`, name, email: `cliente${id}@example.test`, phone: "", address: "", taxId: "" }, fiscalInput: { payment_type: "credit", income_type: 1, tax_inclusion: "excluded" }, issuedOn: day(-14), dueOn: day(dueOffset), items: [{ ...newLine(`${id}-1`, "services", "exempt"), price }], issuance, fiscal: { status: issuance === "issued" ? "accepted" : issuance === "uncertain" ? "uncertain" : "not_submitted" } });
  return [make("001", "Taller Brisa", "100.00", "draft", 7), make("002", "Colmado Aurora", "2400.00", "issued", -4), { ...make("003", "Estudio Palma", "800.00", "issued", 7), delivery: "failed" }, make("004", "Café Horizonte", "125.00", "uncertain", 7)];
}

export function invoicePreviewSeed(variant: string | null, reason: string): InvoicePreview[] {
  if (!variant || !["seeded", "correction-pending", "correction-failed", "correction-confirmed", "partial-confirmed", "credit-balance", "debit-confirmed", "fiscal-processing", "fiscal-accepted", "fiscal-observations", "fiscal-rejected", "fiscal-failed", "fiscal-uncertain"].includes(variant)) return [];
  let invoices = invoiceFixtures();
  if (variant === "seeded") return invoices;
  const fiscalVariants: Record<string, InvoiceFiscalStatus> = { "fiscal-processing": "processing", "fiscal-accepted": "accepted", "fiscal-observations": "accepted_observations", "fiscal-rejected": "rejected", "fiscal-failed": "failed", "fiscal-uncertain": "uncertain" };
  if (fiscalVariants[variant]) return invoices.map(invoice => invoice.id === "002" ? { ...invoice, fiscal: { status: fiscalVariants[variant] } } : invoice);
  const partial = variant === "partial-confirmed" || variant === "credit-balance";
  if (variant === "credit-balance") invoices = invoiceReducer(invoices, { type: "pay", id: "002", payment: { id: "fixture-payment", amount: 200000, currency: "DOP", date: businessDay(), method: "transfer", reference: "" } });
  invoices = invoiceReducer(invoices, { type: "correct", id: "002", correction: { id: "fixture-correction", kind: variant === "debit-confirmed" ? "debit_adjustment" : partial ? "partial_credit" : "full_cancellation", reason, amount: partial || variant === "debit-confirmed" ? 60000 : 240000 } });
  if (variant !== "correction-pending") invoices = invoiceReducer(invoices, { type: "resolve_correction", id: "002", correctionId: "fixture-correction", attempt: 1, outcome: variant === "correction-failed" ? "failed" : "confirmed" });
  return invoices;
}
