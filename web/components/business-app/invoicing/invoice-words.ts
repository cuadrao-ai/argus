import type { TFunction } from "i18next";
import lines from "@cuadrao/shared/invoice-lines.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { InvoiceProblem } from "@/lib/business-invoices-api";
import { formatMoney } from "../business-format";
import { dgiiOptionName } from "../receipt-fact-presentation";
import { invoicingErrorText } from "./customer-validation";
import { lineField } from "./invoice-preview-model";

/** `unanswered`: no usable answer, so nobody knows what the server did. */
export type Refusal = "fields" | "issuer" | "certificate" | "numbers" | "changed" | "sent" | "totals" | "conflict" | "file" | "stale" | "missing" | "access" | "off" | "other" | "unanswered";
const REFUSALS: Record<string, Refusal> = {
  invoice_not_ready: "fields",
  invoice_issuer_incomplete: "issuer",
  invoice_certificate_required: "certificate",
  invoice_range_unavailable: "numbers",
  invoice_review_changed: "changed",
  invoice_already_prepared: "sent",
  invoice_totals_version_changed: "totals",
  invoice_version_conflict: "conflict",
  invoice_artifact_unavailable: "file",
  invoice_observation_conflict: "stale",
  business_record_not_found: "missing",
  business_permission_denied: "access",
  business_invoicing_unavailable: "off",
};
export function refusalOf(error: unknown): Refusal {
  if (!(error instanceof InvoiceProblem) || error.status >= 500) return "unanswered";
  return REFUSALS[error.code] ?? (error.status === 401 || error.status === 403 ? "access" : "other");
}

export const EDITOR_STEPS = ["customer", "items", "terms", "review"] as const;
export type EditorStep = typeof EDITOR_STEPS[number];
/** The steps that hold fields. */
export type FieldStep = Exclude<EditorStep, "review">;
type FieldRow = { field: string; label: string; reason: string; step: FieldStep };
type InvoiceShape = { items: readonly { id: string }[] };
const PREVIEW = "business.invoicing_preview.", FISCAL = "business.invoicing.";
const FIELDS: Record<string, [label: string, step: FieldStep]> = {
  customer_id: [`${PREVIEW}customer`, "customer"],
  "customer_input.name": [`${PREVIEW}customer_name`, "customer"],
  "customer_input.email": [`${PREVIEW}customer_email`, "customer"],
  "customer_input.tax_id": [`${PREVIEW}customer_taxId_required`, "terms"],
  "customer_input.address": [`${PREVIEW}customer_address`, "customer"],
  "customer_input.phone": [`${PREVIEW}customer_phone`, "customer"],
  items: [`${PREVIEW}items`, "items"],
  currency: [`${PREVIEW}currency`, "items"],
  issued_on: ["business.dossier.row.date", "terms"],
  due_on: [`${FISCAL}due_in`, "terms"],
  payment_type: ["business.dossier.section.payment", "terms"],
  income_type: [`${FISCAL}income_type`, "terms"],
  tax_inclusion: [`${FISCAL}tax_inclusion`, "terms"],
  terms: [`${PREVIEW}terms`, "terms"],
  instructions: [`${PREVIEW}instructions`, "terms"],
  notes: [`${PREVIEW}notes`, "terms"],
};
const TAX = "business.terms.itbis";
const ITEM_FIELDS: Record<string, string> = { description: `${PREVIEW}description`, quantity: `${PREVIEW}quantity`, price: `${PREVIEW}price`, classification: `${PREVIEW}kind_ask`, tax: TAX, tax_treatment: TAX, discount: `${PREVIEW}discount` };
/** The fields that a person answers with a tap. */
const CHOICES = /^(items\..+\.(classification|tax_treatment)|payment_type|due_on|tax_inclusion|income_type)$/;
const REASONS: Record<string, string> = {
  required: `${PREVIEW}error_required`,
  // The server says it of a date that is not there.
  date: `${PREVIEW}error_required`,
  tax_id: `${PREVIEW}error_tax_id`,
  email: `${PREVIEW}error_email`,
  due_date: `${PREVIEW}error_due_date`,
  quantity: `${PREVIEW}error_quantity`,
  amount: `${PREVIEW}error_discount`,
  zero: "money.zero",
  total: `${PREVIEW}error_total`,
  tax: `${FISCAL}error_tax_rate`,
  unsupported_tax_rate: `${FISCAL}error_tax_rate`,
  exempt_requires_zero: `${FISCAL}error_exempt_tax`,
  excluded_required: `${FISCAL}included_help`,
  unsupported_payment_type: `${FISCAL}field_unsupported`,
  archived: `${PREVIEW}schedules_archived_customer`,
  foreign_currency_pending_rate: `${FISCAL}foreign_save_only`,
};
const COUNTED: [pattern: RegExp, words: (t: TFunction, count: string, locale: string) => string][] = [
  [/^provider_max_(\d+)$/, (t, count) => t("business.settings.profile_error_length", { count: Number(count) })],
  [/^provider_combined_max_(\d+)$/, (t, count) => t(`${FISCAL}error_texts_length`, { replace: { count } })],
  [/^required_from_(\d+)$/, (t, count, locale) => t(`${FISCAL}error_buyer_id_limit`, { amount: formatMoney(count, "DOP", locale) })],
];
const namesTheBuyer = (reason: string) => reason === "required" || reason.startsWith("required_from_");

const { whole_digits, decimals, max_quantity } = lines.numbers;
/** The numbers that the sentences about the lines say. The shared files own them, and the words hold none. */
export const LINE_LIMITS = { lines: limits.invoice.lines, digits: whole_digits, decimals, least: (10 ** -decimals).toFixed(decimals), most: max_quantity.toLocaleString("en-US") };

export function fieldReason(t: TFunction, field: string, reason: string, locale: string): string {
  for (const [pattern, words] of COUNTED) { const count = pattern.exec(reason)?.[1]; if (count) return words(t, count, locale); }
  if (reason === "required" && field === "items") return t(`${PREVIEW}error_items`, LINE_LIMITS);
  if ((reason === "required" || reason === "date") && CHOICES.test(field)) return t(`${FISCAL}unset`);
  if (reason === "decimal") return t(field.endsWith(".quantity") ? `${PREVIEW}error_quantity` : field.endsWith(".tax") ? `${FISCAL}error_tax_rate` : `${PREVIEW}error_price`, LINE_LIMITS);
  // The customer's own rules answer for a customer saved on the way to its invoice.
  if (/^phone_|_length$/.test(reason)) return invoicingErrorText(t, reason);
  return t(REASONS[reason] ?? `${FISCAL}field_unsupported`, LINE_LIMITS);
}
/** A type of income in the short words of the form, or with the DGII's own name. */
export const incomeTypeName = (t: TFunction, type: number): string => t(`${FISCAL}income_type_${type}`) || dgiiOptionName(t, "income_type", String(type));
/** Whether the invoice needs its customer's RNC or cédula: the type of invoice says it, or the server's reason does. */
export const needsBuyerTaxId = (documentType: "E31" | "E32", reason?: string) => documentType === "E31" || reason !== undefined && namesTheBuyer(reason);

const stepOf = (field: string): FieldStep => FIELDS[field]?.[1] ?? (/^items(\.|$)/.test(field) ? "items" : field.startsWith("customer_") ? "customer" : "terms");
/** The first step that holds one of these fields, and the first of its fields. The form of a new customer has every field of a customer. */
export function firstWrong(errors: Record<string, string>, onNewCustomer = false): { step: FieldStep; field: string } | null {
  const wrong = Object.keys(errors).map(field => ({ step: onNewCustomer && field.startsWith("customer_") ? "customer" as const : stepOf(field), field }));
  return EDITOR_STEPS.map(step => wrong.find(found => found.step === step)).find(Boolean) ?? null;
}

/** A row starts with a capital; the same words inside a sentence do not. */
export const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);
/** What is missing, in the order of the steps: the first row is `firstWrong`. */
export function fieldRows(t: TFunction, errors: Record<string, string>, invoice: InvoiceShape, locale: string): FieldRow[] {
  const rows = Object.entries(errors).map(([field, reason]) => {
    const line = lineField(field), index = line ? invoice.items.findIndex(({ id }) => id === line[0]) : -1;
    const step = stepOf(field);
    const label = line && ITEM_FIELDS[line[1]] ? [index < 0 ? null : capital(t(`${PREVIEW}item_unnamed`, { number: index + 1 })), t(ITEM_FIELDS[line[1]])].filter(Boolean).join(" · ")
      : t(FIELDS[field]?.[0] ?? `${PREVIEW}editor_step_${step}`);
    return { field, label, reason: fieldReason(t, field, reason, locale), step };
  });
  return EDITOR_STEPS.flatMap(step => rows.filter(row => row.step === step));
}

const ISSUER: Record<string, string> = { legal_name: "business.dgii.legal_name.label", rnc: "business.dgii.tax_id_rnc", address: "business.settings.profile_address", email: "business.settings.profile_email" };
export const issuerNames = (t: TFunction, errors: Record<string, string>): string[] => Object.keys(errors).filter(key => key in ISSUER).map(key => t(ISSUER[key]));

const NOT_SENT: Record<string, "moment" | "number" | "certificate"> = {
  temporary_authority_error: "moment", service_unreachable: "moment",
  number_already_used: "number", number_in_progress: "number",
  certificate_invalid: "certificate", certificate_required: "certificate", certificate_expired: "certificate", certificate_password: "certificate", certificate_format: "certificate",
};
/** `reason`: what went wrong. `ask`: what a person who may issue does next. `support`: the support line follows. `mistake`: a refusal with no words of its own. */
type NotSentWords = { reason: string | null; ask: string | null; help: "support" | "mistake" | null };
/** Why an invoice did not go out. `diagnostic` is the attempt's own reason; `undefined` means no answer came and no attempt exists. */
export function notSentWords(t: TFunction, diagnostic: string | null | undefined): NotSentWords {
  const why = diagnostic === undefined ? "moment" : NOT_SENT[diagnostic ?? ""];
  if (why === "moment" || why === "number") return { reason: null, ask: t(`${FISCAL}${why === "moment" ? "try_in_a_moment" : "number_used"}`), help: null };
  return why === "certificate" ? { reason: t(`${FISCAL}certificate_missing`), ask: null, help: "support" } : { reason: null, ask: null, help: "mistake" };
}
