import { z } from "zod";
import emailAddress from "@cuadrao/shared/email-address.json";
import incomeTypes from "@cuadrao/shared/invoice-income-types.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { browserAuthGeneration, requireBrowserAuthGeneration } from "./browser-auth-generation";
import { authenticatedRequestHeaders } from "./chat-auth-ownership";
import { argusApiRequestHeaders, businessFetch, serverRequestId } from "./argus-api-transport";
import { getChosenGrant, subscribeChosenGrant } from "./business-grant";
import { checkBusinessDetails } from "./business-profile-api";
import { recordsCurrencySchema, type RecordsCurrency } from "./business-reports-api";

const uuid = z.string().uuid();
/** The DGII's codes for a type of income, in its order. The server reads the same file. */
export const INCOME_TYPES: readonly number[] = incomeTypes.codes;
const text = (max: number) => z.string().max(max);
/** The server's lengths for a customer, by form field. */
export const customerInputLimits = { name: limits.customer.name, email: emailAddress.max_length, taxId: limits.customer.tax_id, address: limits.customer.address, phone: limits.customer.phone };
export const customerInputSchema = z.strictObject({ name: text(customerInputLimits.name), email: text(customerInputLimits.email), tax_id: text(customerInputLimits.taxId), address: text(customerInputLimits.address), phone: text(customerInputLimits.phone), notes: text(limits.customer.notes) });
const itemSchema = z.strictObject({ id: z.string().min(1), description: text(limits.line.description), quantity: z.string(), unit: z.number().int().optional(), price: z.string(), tax: z.string(), discount: z.string(), classification: z.enum(["goods", "services"]).nullable(), tax_treatment: z.enum(["taxable", "exempt"]).nullable() });
export const invoiceDraftSchema = z.strictObject({
  customer_id: uuid.nullable(), customer_input: customerInputSchema,
  document_type: z.enum(["E31", "E32"]), currency: recordsCurrencySchema, issued_on: z.string(), due_on: z.string(),
  items: z.array(itemSchema).max(limits.invoice.lines).refine(items => new Set(items.map(item => item.id)).size === items.length),
  terms: text(limits.invoice.terms), instructions: text(limits.invoice.instructions), notes: text(limits.invoice.notes),
  delivery: z.strictObject({ to: text(emailAddress.max_length), cc: z.array(text(emailAddress.max_length)), message: text(limits.invoice.message) }),
  payment_type: z.enum(["cash", "credit", "free"]).nullable(), income_type: z.literal(INCOME_TYPES).nullable(), tax_inclusion: z.enum(["excluded", "included"]).nullable(),
});
export const operationSchema = z.object({
  id: uuid, business_id: uuid, invoice_id: uuid.nullable(), invoice_revision_id: uuid.nullable(), case_id: z.string(), kind: z.enum(["E31", "E32"]), number: z.string(), payload_digest: z.string().regex(/^[a-f0-9]{64}$/), provider_id: z.string().nullable(),
  state: z.object({ submission: z.enum(["prepared", "contacted", "unknown", "identified"]), processing: z.enum(["unreported", "REGISTERED", "TO_SEND", "WAITING_RESPONSE", "TO_NOTIFY", "FINISHED"]), legal: z.enum(["unreported", "ACCEPTED", "ACCEPTED_WITH_OBSERVATIONS", "REJECTED"]), xml: z.enum(["unreported", "available", "unavailable", "retrieval_failed"]), pdf: z.enum(["unreported", "available", "unavailable", "retrieval_failed"]), delivery: z.literal("not_requested"), reconciliation: z.enum(["not_needed", "pending", "identity_missing", "exhausted", "conflict"]), diagnostics: z.array(z.string()), needs_review: z.boolean() }),
});
export const customerSchema = z.object({ id: uuid, business_id: uuid, version: z.number().int().positive(), data: customerInputSchema, archived: z.boolean(), created_at: z.string(), updated_at: z.string() });
const amount = z.string().regex(/^\d+\.\d{2}$/);
const totalsSchema = z.object({ subtotal: amount, discount: amount, tax: amount, total: amount });
const attemptSchema = z.object({ state: z.enum(["sending", "waiting", "unknown", "accepted", "accepted_conditional", "rejected", "not_sent"]), number: z.string(), diagnostic: z.string().nullable() });
const taxBucketSchema = z.object({ indicator: z.number().int(), rate: z.string(), base: amount, tax: amount });
/** What the lines of a draft add up to. Here and in the printed copy, a field that older answers do not have is optional. */
const draftAmountsSchema = z.object({
  amounts: totalsSchema.nullable(), line_amounts: z.array(z.object({ id: z.string(), net: amount, tax: amount.optional(), total: amount })),
  taxable: amount.nullish(), exempt: amount.nullish(), tax_buckets: z.array(taxBucketSchema).optional(),
});
const issuerSchema = z.object({ rnc: z.string(), legal_name: z.string(), trade_name: z.string(), address: z.string().optional(), municipality_name: z.string().optional(), province_name: z.string().optional() });
/** The copy the server prints for a review and for a send: the fields the screen shows. */
const printedSchema = z.object({
  document_type: z.enum(["E31", "E32"]), currency: z.literal("DOP"), number: z.string().nullable(), issued_on: z.string(), due_on: z.string().nullable(), sequence_expires_on: z.string().nullish(),
  seller: issuerSchema, buyer: z.object({ name: z.string(), tax_id: z.string(), address: z.string() }),
  payment_type: z.enum(["cash", "credit"]), income_type: invoiceDraftSchema.shape.income_type.unwrap(),
  lines: z.array(z.object({ description: z.string(), quantity: z.string(), unit: z.number().int().nullish(), unit_price: amount, discount: amount.optional(), net: amount, tax: amount.optional(), indicator: z.number().int().optional() })),
  totals: totalsSchema.extend({ taxable: amount.optional(), exempt: amount.optional() }), tax_buckets: z.array(taxBucketSchema).optional(),
  verification: z.object({ qr_data_url: z.string(), security_code: z.string(), signed_on: z.string() }).nullish(),
});
/** What the row of an invoice shows. The server chooses each fact: what the DGII rejected, and otherwise the saved draft. */
const rowSchema = z.object({ number: z.string().nullable(), customer_name: z.string(), issued_on: z.string(), due_on: z.string().nullable(), total: amount.nullable(), currency: recordsCurrencySchema });
const listedInvoiceSchema = z.object({ id: uuid, business_id: uuid, version: z.number().int().positive(), revision_id: uuid, stage: z.enum(["draft", "issued", "processing", "rejected", "uncertain"]), data: invoiceDraftSchema, field_errors: z.record(z.string(), z.string()), row: rowSchema, amounts: totalsSchema.nullable(), operation: operationSchema.nullable(), issuance: attemptSchema.nullable(), payment_state: z.literal("unknown"), paid_amount: z.null(), outstanding_amount: z.null(), delivery_state: z.literal("not_sent"), created_at: z.string(), updated_at: z.string() });
export const invoiceSchema = listedInvoiceSchema.extend({ ...draftAmountsSchema.shape, issuance: attemptSchema.extend({ representation: printedSchema, texts: z.object({ customer_email: z.string(), notes: z.string(), terms: z.string(), instructions: z.string() }), artifacts_ready: z.boolean(), authority_reason: z.object({ code: z.string(), message: z.string() }).nullable() }).nullable() });
const reviewSchema = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/), representation: printedSchema });
function invoiceIdentity<T extends ListedInvoice>(value: T): T {
  if (value.operation && (value.operation.business_id !== value.business_id || value.operation.invoice_id !== value.id || value.operation.invoice_revision_id !== value.revision_id)) throw new InvoiceScopeChanged();
  return value;
}
const pagination = { total: z.number().int().nonnegative(), page: z.number().int().positive(), page_size: z.union([z.literal(25), z.literal(50), z.literal(100)]) };
const listedCustomerSchema = customerSchema.extend({ last_invoice: z.object({ number: z.string(), issued_on: z.string() }).nullable().default(null) });
const customerPageSchema = z.object({ items: z.array(listedCustomerSchema), ...pagination });
const invoicePageSchema = z.object({ items: z.array(listedInvoiceSchema), ...pagination, stage_counts: z.record(z.string(), z.number().int().nonnegative()), summaries: z.array(z.object({ currency: recordsCurrencySchema, billed: amount, collected: z.null(), outstanding: z.null() })) });
export type InvoiceDraft = z.infer<typeof invoiceDraftSchema>;
export type SavedInvoice = z.infer<typeof invoiceSchema>;
export type ListedInvoice = z.infer<typeof listedInvoiceSchema>;
export type InvoiceStage = ListedInvoice["stage"];
export type SendState = z.infer<typeof attemptSchema>["state"];
export type InvoiceReview = z.infer<typeof reviewSchema>;
export type InvoiceIssuer = z.infer<typeof issuerSchema>;
export type PrintedInvoice = z.infer<typeof printedSchema>;
export type DraftAmounts = z.infer<typeof draftAmountsSchema>;
export type SavedCustomer = z.infer<typeof customerSchema>;
export type ListedCustomer = z.infer<typeof listedCustomerSchema>;
export type CustomerInput = z.infer<typeof customerInputSchema>;
export type FiscalOperation = z.infer<typeof operationSchema>;
export type InvoiceScope = Readonly<{ userId: string; businessId: string; grantId: string | null }>;
export type InvoicePage = z.infer<typeof invoicePageSchema>;
export type CustomerPage = z.infer<typeof customerPageSchema>;
export type InvoiceQuery = { page: number; page_size: 25 | 50 | 100; search: string; stage?: "all" | "to_resolve" | InvoiceStage; currency?: RecordsCurrency; date_from?: string; date_to?: string; sort?: "newest" | "oldest" };
export const customerWriteSchema = z.strictObject({ data: customerInputSchema, archived: z.boolean(), expected_version: z.number().int().positive().nullable() });
export const invoiceWriteSchema = z.strictObject({ data: invoiceDraftSchema, expected_version: z.number().int().positive().nullable() });
export type InvoiceWrite = z.infer<typeof invoiceWriteSchema>;
export type CustomerWrite = z.infer<typeof customerWriteSchema>;
/** The send that counts. The server says it with the stage: a draft has none, also when its last send did not go out. An invoice of the earlier flow has a stage and no send. */
export function countedSend<Attempt>(invoice: { stage: InvoiceStage; issuance: Attempt | null }): Attempt | null {
  return invoice.stage === "draft" ? null : invoice.issuance;
}
/** Whether the PDF and the XML of an issued invoice are here. The stage does not say it. Null for an invoice that is not issued. */
export function filesHere(invoice: SavedInvoice): boolean | null {
  const sent = invoice.stage === "issued" ? countedSend(invoice) : null;
  return sent && sent.artifacts_ready;
}
/** A draft can be edited, and so can an invoice that the DGII rejected. In every other stage a send can still count, and nothing changes. */
export const editableStage = (stage: InvoiceStage): boolean => stage === "draft" || stage === "rejected";
export class InvoiceProblem extends Error {
  constructor(readonly status: number, readonly code: string, readonly fieldErrors: Record<string, string> = {}, readonly requestId?: string, readonly context?: unknown) { super(code); }
}
export class InvoiceScopeChanged extends Error { constructor() { super("Business invoice scope changed"); } }

async function request<T>(scope: InvoiceScope, path: string, options: RequestInit, consume: (response: Response) => Promise<T>, waitMs = 30_000): Promise<T> {
  const generation = browserAuthGeneration(), abort = new AbortController();
  let changed = false;
  const unsubscribe = subscribeChosenGrant(() => { if (getChosenGrant() !== scope.grantId) { changed = true; abort.abort(); } });
  const check = () => { options.signal?.throwIfAborted(); requireBrowserAuthGeneration(generation); if (changed || getChosenGrant() !== scope.grantId) throw new InvoiceScopeChanged(); };
  try {
    check();
    const auth = await authenticatedRequestHeaders(scope.userId);
    check();
    const signals = [abort.signal, AbortSignal.timeout(waitMs), ...(options.signal ? [options.signal] : [])];
    const response = await businessFetch(path, { ...options, cache: "no-store", credentials: "omit", signal: AbortSignal.any(signals), headers: argusApiRequestHeaders(options.headers, auth, scope.grantId) });
    check();
    if (!response.ok) {
      const body = z.record(z.string(), z.unknown()).catch({}).parse(await response.json().catch(() => ({})));
      check();
      const context = z.record(z.string(), z.unknown()).catch({}).parse(body.context);
      // A refusal that only names its reason sends it in `detail`, under the generic code.
      const code = body.code === "http_error" && typeof body.detail === "string" && /^[a-z0-9_]+$/.test(body.detail) ? body.detail : body.code;
      throw new InvoiceProblem(response.status, String(code ?? "invoice_request_failed"), z.record(z.string(), z.string()).catch({}).parse(context.field_errors), serverRequestId(response, body), context);
    }
    const result = await consume(response);
    check();
    return result;
  } finally { unsubscribe(); }
}
function scoped<T extends { business_id: string; id: string }>(scope: InvoiceScope, value: T, expectedId?: string | null): T {
  if (value.business_id !== scope.businessId || expectedId && value.id !== expectedId) throw new InvoiceScopeChanged();
  return value;
}
const idPath = (id: string) => encodeURIComponent(uuid.parse(id));
async function json<T>(scope: InvoiceScope, path: string, schema: z.ZodType<T>, options: RequestInit = {}): Promise<T> { return request(scope, path, options, async response => schema.parse(await response.json())); }
const queryString = (query: InvoiceQuery & { archived?: boolean }) => new URLSearchParams(Object.entries(query).filter(([, value]) => value !== undefined).map(([key, value]) => [key, String(value)])).toString();
export async function listInvoices(scope: InvoiceScope, query: InvoiceQuery, signal?: AbortSignal): Promise<InvoicePage> {
  const page = await json(scope, `/business/invoices?${queryString(query)}`, invoicePageSchema, { signal });
  page.items.forEach(item => invoiceIdentity(scoped(scope, item))); return page;
}
export async function listCustomers(scope: InvoiceScope, query: Pick<InvoiceQuery, "page" | "page_size" | "search"> & { archived?: boolean }, signal?: AbortSignal): Promise<CustomerPage> {
  const page = await json(scope, `/business/customers?${queryString(query)}`, customerPageSchema, { signal });
  page.items.forEach(item => scoped(scope, item)); return page;
}
export async function getInvoice(scope: InvoiceScope, id: string, signal?: AbortSignal): Promise<SavedInvoice> { return invoiceIdentity(scoped(scope, await json(scope, `/business/invoices/${idPath(id)}`, invoiceSchema, { signal }), id)); }
export async function saveInvoice(scope: InvoiceScope, id: string | null, key: string, body: InvoiceWrite, signal?: AbortSignal): Promise<SavedInvoice> {
  return invoiceIdentity(scoped(scope, await json(scope, `/business/invoices${id ? `/${idPath(id)}` : ""}`, invoiceSchema, { method: id ? "PUT" : "POST", headers: { "Idempotency-Key": z.string().min(1).max(200).parse(key) }, body: JSON.stringify(invoiceWriteSchema.parse(body)), signal }), id));
}
export async function getCustomer(scope: InvoiceScope, id: string, signal?: AbortSignal): Promise<SavedCustomer> { return scoped(scope, await json(scope, `/business/customers/${idPath(id)}`, customerSchema, { signal }), id); }
export async function saveCustomer(scope: InvoiceScope, id: string | null, key: string, body: CustomerWrite, signal?: AbortSignal): Promise<SavedCustomer> {
  return scoped(scope, await json(scope, `/business/customers${id ? `/${idPath(id)}` : ""}`, customerSchema, { method: id ? "PUT" : "POST", headers: { "Idempotency-Key": z.string().min(1).max(200).parse(key) }, body: JSON.stringify(customerWriteSchema.parse(body)), signal }), id);
}
/** The server's one phone rule: the number as a save stores it, or the code of what is wrong with it. */
export async function checkCustomerPhone(phone: string, signal?: AbortSignal): Promise<{ phone: string } | { refused: string }> {
  const { refused, savedForm } = await checkBusinessDetails({ phone }, signal);
  return refused.phone ? { refused: refused.phone.replace(/^invalid_business_/, "") } : { phone: savedForm.phone ?? phone };
}
const invoicePath = (id: string, action: string) => `/business/invoices/${idPath(id)}/${action}`;
const expectedVersion = (version: number) => z.number().int().positive().parse(version);
/** Whether this saved version can go out, and the copy the person approves. Writes nothing. */
export async function reviewInvoice(scope: InvoiceScope, id: string, version: number, signal?: AbortSignal): Promise<InvoiceReview> {
  return json(scope, invoicePath(id, "review"), reviewSchema, { method: "POST", body: JSON.stringify({ expected_version: expectedVersion(version) }), signal });
}
/** The outcome is `issuance.state`: a 202 can still be `not_sent`. `reference` is the id of the answer, for support. */
export async function issueInvoice(scope: InvoiceScope, id: string, version: number, digest: string, signal?: AbortSignal): Promise<{ invoice: SavedInvoice; reference?: string }> {
  const body = JSON.stringify({ expected_version: expectedVersion(version), digest: reviewSchema.shape.digest.parse(digest) });
  return request(scope, invoicePath(id, "issue"), { method: "POST", body, signal }, async response => ({ invoice: invoiceIdentity(scoped(scope, invoiceSchema.parse(await response.json()), id)), reference: serverRequestId(response, {}) }), 60_000);
}
/** One read of the sent invoice's status. A failed read answers with the invoice unchanged. */
export async function reconcileInvoice(scope: InvoiceScope, id: string, signal?: AbortSignal): Promise<SavedInvoice> {
  return invoiceIdentity(scoped(scope, await json(scope, invoicePath(id, "reconcile"), invoiceSchema, { method: "POST", signal }), id));
}
/** The Business as an invoice prints it, before the invoice has a copy of its own. */
export async function getInvoiceIssuer(scope: InvoiceScope, signal?: AbortSignal): Promise<InvoiceIssuer> {
  return (await json(scope, "/business/invoices/setup", z.object({ profile: issuerSchema }), { signal })).profile;
}
export async function previewAmounts(scope: InvoiceScope, draft: Pick<InvoiceDraft, "items" | "tax_inclusion">, signal?: AbortSignal): Promise<DraftAmounts> {
  return json(scope, "/business/invoices/amounts", draftAmountsSchema, { method: "POST", body: JSON.stringify({ items: draft.items, tax_inclusion: draft.tax_inclusion }), signal });
}
export async function downloadInvoiceArtifact(scope: InvoiceScope, id: string, kind: "xml" | "pdf", signal?: AbortSignal): Promise<Blob> {
  return request(scope, invoicePath(id, `artifacts/${kind}`), { signal }, async response => {
    if (response.headers.get("Content-Type")?.split(";")[0] !== (kind === "pdf" ? "application/pdf" : "application/xml")) throw new Error("Invalid invoice artifact");
    return response.blob();
  });
}
