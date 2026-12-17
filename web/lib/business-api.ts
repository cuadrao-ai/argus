import { z } from "zod";
import type { Purchase606, RecordsCurrency } from "./business-reports-api";
import type { BusinessEmailDelivery, BusinessEmailDetail, BusinessEmailIntake } from "./business-email";
import { browserAuthGeneration, requireBrowserAuthGeneration } from "./browser-auth-generation";
import { authenticatedRequestHeaders } from "./chat-auth-ownership";
import { apiFailure, apiFetch, apiFetchIfChanged, businessFetch, CUADRAO_API_BASE_URL, argusApiRequestHeaders, serverRequestId } from "./argus-api-transport";
import type { ArgusLanguage } from "./language-features";
import type { PersonName } from "./person-name";
import type { SentBy } from "./sent-by";
import { inheritedValueSchema, LISTO_GAPS, readBusinessDossier, type BusinessApprovalAction, type BusinessDossier, type BusinessDuplicateDecision, type BusinessFactPatch, type BusinessMontosReview, type BusinessRecordContext, type ListoGap, type RecordReadiness, type ShownSuggestions } from "./business-dossier";
import type { DgiiDeclaration, TaxId } from "./business-dgii";
import { onBusinessReadFailure, onSessionEnded } from "./failure-screen";
import { getChosenGrant } from "./business-grant";
import { resendRefusalSchema, type ResendRefusal } from "./business-invite-resend";
import { fileLanguage, serverFileName } from "./server-file";
import { businessSettingsRequest } from "./business-profile-api";

/**
 * The Business pilot's view of `/api/v1/business`. The backend owns every
 * fact here: statuses, totals, review fields and links. The web renders them.
 */

export type CurrencyCode = string;
export type DecimalString = string;

export type ReceiptStatus =
  | "saved"
  | "queued"
  | "preparing"
  | "review_ready"
  | "needs_attention"
  | "confirmed"
  | "dismissed";

export type ReceiptChannel = "web" | "whatsapp" | "email";

/** Why a `needs_attention` receipt needs the owner. The backend decides it. */
export const RECEIPT_ATTENTIONS = [
  "unreadable",
  "ai_unavailable",
  "interrupted",
  "outcome_unknown",
  "no_purchase_found",
  "not_a_receipt",
  "several_purchases",
  "source_unavailable",
  "check_details",
  "duplicate",
  "read_budget_day",
  "read_budget_month",
  "read_deadline_passed",
  "answer_cut_off",
  "other",
] as const;
export type ReceiptAttention = (typeof RECEIPT_ATTENTIONS)[number];

export type ReceiptReviewFields = {
  merchant: string | null;
  occurred_on: string | null;
  amount: DecimalString | null;
  currency: CurrencyCode | null;
  category_id: string | null;
  account_id: string | null;
};

export type ReceiptActivity = {
  state: "saved_unread" | "reading" | "ready" | "read_failed" | "blocked" | "inactive";
  unread: boolean;
  completion_cursor: string | null;
};
/**
 * The Bandeja's counts, from the server only. `unread_count` is new activity
 * this person has not opened; `pending_review_count` is every row the Bandeja
 * lists (receipts not yet saved or dismissed, and notes no receipt carries).
 */
export type ReceiptActivityCounts = {
  reading_count: number;
  unread_count: number;
  presentation: "working" | "unread" | "none";
  pending_review_count: number;
  /** Rows a person can review now: the Bandeja's Por revisar. */
  ready_to_review_count: number;
  /** The Bandeja's Listos tab. Absent in older payloads. */
  bandeja_listo_count?: number;
  /** The Bandeja's Por resolver tab: every other row it lists. Absent in older payloads. */
  bandeja_attention_count?: number;
  bandeja_eliminados_count?: number;
  /** Transacciones' Por igualar over every period. Null while bank matching is off, which is not 0. Absent in older payloads. */
  por_igualar_count?: number | null;
  /** Receipts that left the Bandeja saved as a record, or dismissed, over every receipt whichever view was read. Absent from servers older than #1353. */
  confirmed_count?: number;
  dismissed_count?: number;
};
/** What an action that moves a Bandeja row answers with: the counts as the server reads them after it. */
export type CountedAnswer = { inbox_counts: ReceiptActivityCounts };
/** Which Bandeja buckets a receipt sits in, by the predicates the counts sum. A closed receipt and an email original sit in none. */
export type BandejaMembership = { por_revisar: boolean; con_problema: boolean; leyendo: boolean };
/** The server's one Bandeja group of an open receipt: `reason` is its one plain word, null when Listos. A closed receipt has no group. `draft_id` and `version` are what an approval of this row names. */
/** The one word the Bandeja list shows for a row. The server picks it; null for a row the list does not label. */
export type BandejaLabel = "reading" | "cant_read" | "needs_attention" | "ready" | "accepted";
export type BandejaGroup = { group: "listo" | "attention" | "reading" | "eliminados" | null; reason: string | null; label: BandejaLabel | null; draft_id: string | null; version: number | null };
/** `purge_at` is when the server purges the document for good. */
export type DocumentDeletion = { actor: PersonName & { actor_id: string }; at: string; purge_at: string; key: string; previous_state: { state: string; group: "attention" | "listo" | null } };
export type DocumentDeleteAccess = { deleted?: DocumentDeletion | null; delete_available?: boolean; restore_available?: boolean };
export type ReceiptReading = { scope_version: number; enabled: boolean; available: boolean; can_change: boolean; disclosure: string; disclosure_token: string | null; route: { gateway: string; interpretation: { model: string }[]; reply: unknown[] } | null; consented_at: string | null; revoked_at: string | null };

export function getReceiptActivity(signal?: AbortSignal): Promise<ReceiptActivityCounts> {
  return apiFetch("/business/receipt-activity", { signal, businessRead: "collection" });
}
export function setReceiptReading(reading: ReceiptReading, enabled: boolean, language: ArgusLanguage, signal?: AbortSignal): Promise<ReceiptReading> {
  return apiFetch("/business/receipt-reading", { method: "POST", signal, headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({ enabled, scope_version: reading.scope_version, disclosure_token: reading.disclosure_token, language }) });
}
export function markReceiptRead(id: string, completionCursor: string): Promise<ReceiptActivity> {
  return apiFetch(`/business/receipts/${encodeURIComponent(id)}/read`, { method: "POST", body: JSON.stringify({ completion_cursor: completionCursor }) });
}

export type ReceiptPartOrigin = {
  channel: "web" | "whatsapp" | "email";
  sent_by: SentBy | null;
  display_fields: readonly ("channel" | "sent_by" | "filename" | "size_bytes")[];
};

export type ReceiptSummary = ReceiptReviewFields & DocumentDeleteAccess & {
  id: string;
  /** For a created document only, the shared upload that serves its preview. The row ID remains the draft ID. */
  source_receipt_id?: string;
  title: string | null;
  title_is_file_name?: boolean;
  activity?: ReceiptActivity | null;
  /** The server's Bandeja membership; absent from servers older than #1353, which reads as in no bucket. */
  bandeja?: BandejaMembership | null;
  bandeja_group?: BandejaGroup | null;
  channel: ReceiptChannel;
  /** Who brought it in, whatever the channel; null when the server has nothing stored that says. */
  sent_by?: SentBy | null;
  /** Marked by a person as no part of the Business: left out of the totals, kept visible. */
  personal?: boolean;
  /** Who marked it, when that was someone other than the owner; absent otherwise. */
  personal_marked_by?: PersonName | null;
  /** The server says the receipt's facts exist (a draft owns it), so an empty fiscal_value means no fiscal number; absent before a read. */
  fiscal_known?: boolean;
  /** The fiscal number the draft carries (NCF or e-CF); absent without one or before a read. */
  fiscal_value?: "ncf" | "ecf" | null;
  /** A person stated it has no comprobante fiscal and it carries no NCF or e-CF: it counts in the totals, stays out of the 606 and 607. Absent when false. */
  sin_comprobante?: boolean;
  /** The accountant's 606 answer for a personal receipt with a fiscal number; absent until given. */
  include_606?: boolean | null;
  /** Who gave the 606 answer; absent while there is none. */
  include_606_by?: PersonName | null;
  /** The caller may mark or unmark it: anyone holding prepare, on a receipt that has a draft. */
  personal_editable?: boolean;
  /** `venta` is an invoice this business already issued. Absent means a receipt. */
  document_type?: "recibo" | "venta";
  join_available?: boolean;
  part_count?: 1 | 2;
  part_origins?: readonly ReceiptPartOrigin[];
  /** The type was read from the document (its RNC is the Business's own), not picked; absent when false. */
  document_type_detected?: boolean;
  /** True while the draft is open and the caller can prepare: the type can still change. */
  document_type_editable?: boolean;
  filename: string | null;
  /** The sender's own words sent with the file (a WhatsApp caption), verbatim. */
  source_text?: string | null;
  media_type: string;
  preview_media_type?: string | null;
  size_bytes: number;
  received_at: string;
  status: ReceiptStatus;
  error_code: string | null;
  attention: ReceiptAttention | null;
  /** With attention `duplicate`: the receipt this one may repeat. */
  duplicate_of?: string | null;
  /** The upload found the same bytes already saved; this is that receipt. */
  replayed?: boolean;
  /** The owner may ask for a consented AI read now. */
  preparable: boolean;
  /** The server's read-in-flight flag. The screens read `bandeja.leyendo`, which the server derives from it. */
  read_pending?: boolean;
  /** The owner may fill in the one purchase by hand from version 0. */
  enterable: boolean;
  /** Email deliveries this document arrived in, if any. */
  email_delivery_ids?: string[];
  /** The email itself, whose attachment is already a receipt; never prepared or approved. */
  email_original?: boolean;
  expense_id: string | null;
};

export type ReceiptEvidenceLine = {
  description: string;
  amount: DecimalString | null;
};

export type ReceiptDetail = ReceiptSummary & {
  /** The Business this receipt belongs to and what the caller may do there; null when the API cannot say. */
  record_context: BusinessRecordContext | null;
  draft_id: string | null;
  version: number;
  evidence: {
    merchant: string | null;
    occurred_on: string | null;
    total: DecimalString | null;
    currency: CurrencyCode | null;
    tax: DecimalString | null;
    tip: DecimalString | null;
    service: DecimalString | null;
    lines: ReceiptEvidenceLine[];
  } | null;
  missing_fields: (keyof ReceiptReviewFields)[];
};

export async function fetchBusinessExport(start: string, end: string, signal?: AbortSignal, expectedGrant = getChosenGrant()): Promise<{ blob: Blob; filename: string }> {
  const generation = browserAuthGeneration();
  const grant = expectedGrant;
  const requireScope = () => {
    signal?.throwIfAborted();
    requireBrowserAuthGeneration(generation);
    if (getChosenGrant() !== grant) throw new Error("Business selection changed");
  };
  const authHeaders = await authenticatedRequestHeaders();
  requireScope();
  const query = new URLSearchParams({ start, end });
  const response = await businessFetch(`/business/exports?${query}`, {
    headers: argusApiRequestHeaders(fileLanguage(), authHeaders, grant), credentials: "include", cache: "no-store", signal,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = new Error("Business export unavailable") as Error & { status: number; code: string; requestId?: string };
    error.status = response.status;
    error.requestId = serverRequestId(response, body);
    error.code = body?.detail?.code ?? body?.code ?? "unknown";
    throw error;
  }
  // The server names the package; the web saves it under that name.
  const filename = serverFileName(response);
  if (response.headers.get("Content-Type")?.split(";")[0].trim() !== "application/zip" || !filename) throw new Error("Invalid Business export response");
  const blob = await response.blob();
  requireScope();
  return { blob, filename };
}

function fetchDossier(path: string, options?: Parameters<typeof apiFetch>[1]): Promise<BusinessDossier> {
  return apiFetch<unknown>(path, options).then(readBusinessDossier);
}

export async function getBusinessDossier(draftId: string): Promise<BusinessDossier> {
  return fetchDossier(`/business/drafts/${encodeURIComponent(draftId)}/dossier`, { businessRead: "resource" });
}

export async function reviewBusinessDraft(draftId: string, version: number, facts: BusinessFactPatch, idempotencyKey: string): Promise<BusinessDossier> {
  return fetchDossier(`/business/drafts/${encodeURIComponent(draftId)}/review`, {
    method: "PATCH",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ version, facts }),
  });
}

export async function resolveBusinessDuplicate(draftId: string, version: number, otherDraftId: string, otherVersion: number, decision: BusinessDuplicateDecision, idempotencyKey: string): Promise<BusinessDossier> {
  return fetchDossier(`/business/drafts/${encodeURIComponent(draftId)}/duplicate-resolution`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ version, other_draft_id: otherDraftId, other_version: otherVersion, decision }),
  });
}

/** Compra or Venta on an open draft. Null clears a picked type so the server detects it again. */
export async function setBusinessDraftDocumentType(draftId: string, version: number, documentType: "recibo" | "venta" | null, idempotencyKey: string): Promise<BusinessDossier> {
  return fetchDossier(`/business/drafts/${encodeURIComponent(draftId)}/review`, {
    method: "PATCH",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ version, document_type: documentType }),
  });
}

export type BusinessApprovalOptions = {
  /** Every gap the owner saw and chose to accept over. */
  acceptGaps?: readonly ListoGap[];
  /** The blank answers the screen showed filled in for the owner. */
  suggestions?: ShownSuggestions;
};

/** The dossier's `approval_action` names the action the draft takes. */
export async function approveBusinessDraft(draftId: string, version: number, idempotencyKey: string, action: BusinessApprovalAction, { acceptGaps, suggestions }: BusinessApprovalOptions = {}): Promise<BusinessDossier & CountedAnswer> {
  const answer = await apiFetch<CountedAnswer>(`/business/drafts/${encodeURIComponent(draftId)}/approve`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ version, action, ...(acceptGaps?.length ? { accept_gaps: acceptGaps } : {}), ...(suggestions ? { suggestions } : {}) }),
  });
  return { ...readBusinessDossier(answer), inbox_counts: answer.inbox_counts };
}

const listoGap = z.enum([...LISTO_GAPS, ...RECEIPT_ATTENTIONS]);
const notListo = z.object({
  status: z.literal(422),
  code: z.literal("not_listo"),
  context: z.object({ gaps: z.array(listoGap).nonempty(), confirmable: z.array(listoGap) }),
});

/** The gap list and the confirmable subset the server saw when it refused an approval. */
export function approvalRefusalGaps(error: unknown) {
  const refusal = notListo.safeParse(error);
  return refusal.success ? refusal.data.context : null;
}

/** The draft an approval refused as a second copy of: `duplicate_comprobante` names it in `context.existing_record_id`. */
export function duplicateRecordId(error: unknown): string | null {
  const { code, context } = (error ?? {}) as { code?: unknown; context?: { existing_record_id?: unknown } | null };
  const id = context?.existing_record_id;
  return code === "duplicate_comprobante" && typeof id === "string" && id ? id : null;
}

/** The owner or a prepare-holder marks a receipt as personal (no part of it is the Business's) or takes the mark back. */
export async function markBusinessPersonal(draftId: string, version: number, personal: boolean, idempotencyKey: string): Promise<BusinessDossier> {
  return fetchDossier(`/business/drafts/${encodeURIComponent(draftId)}/personal`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ version, personal }),
  });
}

/** The accountant answers whether a personal receipt with a fiscal number goes into the 606. */
export async function decideBusinessFiscalInclusion(draftId: string, version: number, include: boolean, idempotencyKey: string): Promise<BusinessDossier> {
  return fetchDossier(`/business/drafts/${encodeURIComponent(draftId)}/fiscal-inclusion`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ version, include }),
  });
}

export async function settleBusinessRemainder(draftId: string, version: number, idempotencyKey: string): Promise<BusinessDossier> {
  return fetchDossier(`/business/drafts/${encodeURIComponent(draftId)}/remainder/settle`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ version }),
  });
}

export type DocumentActionAnswer = CountedAnswer & {
  document_id: string;
  deleted: boolean;
  purge_at?: string | null;
  registros_count?: number | null;
};

export function deleteBusinessDocument(id: string, key: string): Promise<DocumentActionAnswer> {
  return apiFetch(`/business/drafts/${encodeURIComponent(id)}/delete`, { method: "POST", headers: { "Idempotency-Key": key }, body: "{}" });
}

export function restoreBusinessDocument(id: string, key: string): Promise<DocumentActionAnswer> {
  return apiFetch(`/business/drafts/${encodeURIComponent(id)}/restore`, { method: "POST", headers: { "Idempotency-Key": key }, body: "{}" });
}

export function purgeBusinessDocument(id: string, key: string): Promise<DocumentActionAnswer> {
  return apiFetch(`/business/drafts/${encodeURIComponent(id)}/purge`, { method: "POST", headers: { "Idempotency-Key": key }, body: "{}" });
}

/** The account types POST /business/accounts accepts; the server's ExpenseAccountType. */
export const EXPENSE_ACCOUNT_TYPES = ["cash", "checking", "savings", "credit_card"] as const;
export type ExpenseAccountType = (typeof EXPENSE_ACCOUNT_TYPES)[number];


export type BusinessAccount = {
  id: string;
  nickname: string | null;
  type: string;
  currency: CurrencyCode;
};

export type ReceivingChannels = Readonly<{
  email: Readonly<{ available: boolean }>;
  /** `linked` and `last4` are the acting person's own number, not the Business's. Absent in older payloads. */
  whatsapp: Readonly<{ available: boolean; linked?: boolean; last4?: string | null }>;
}>;

export const NO_RECEIVING_CHANNELS: ReceivingChannels = { email: { available: false }, whatsapp: { available: false } };

/** Only an explicit workspace answer enables a receiving channel. With no answer yet the channels are unknown (null), never off. */
export function businessReceivingChannels(workspace: Pick<BusinessWorkspaceInfo, "receiving_channels"> | null | undefined): ReceivingChannels | null {
  if (!workspace) return null;
  if (!workspace.receiving_channels) return NO_RECEIVING_CHANNELS;
  const { email, whatsapp } = workspace.receiving_channels;
  return { email: { available: email?.available === true }, whatsapp: { available: whatsapp?.available === true, linked: whatsapp?.linked === true, last4: whatsapp?.last4 ?? null } };
}

export type BusinessWorkspaceInfo = {
  /** The Business's own country and currency. Absent in older payloads. */
  country?: BusinessCountry;
  currency?: CurrencyCode;
  records_default_currency: RecordsCurrency;
  accounts: BusinessAccount[];
  currencies: CurrencyCode[];
  /** Whether Business conversations can be started or continued at all. */
  /** Whether the server offers Facturación to this person; the one switch. */
  invoicing_available: boolean;
  /** Whether the server offers Por cobrar and Por pagar; the one switch. Absent in older payloads. */
  settlement_available?: boolean;
  /** Whether the server lets a typed note start a draft; the one switch. Absent in older payloads. */
  typed_notes_available?: boolean;
  /** Whether the server joins two files as one receipt; the one switch. Absent in older payloads. */
  receipt_parts_available?: boolean;
  /** Server-owned channel availability, independent of address or linking state. */
  receiving_channels?: ReceivingChannels;
  /** What a receipt upload accepts. The backend's document settings own it. */
  receipt_limits: ReceiptLimits & { part_media_types: string[] };
  /** The Business's reading permission arrives before its lists render; null means unavailable. */
  receipt_reading?: ReceiptReading | null;
};

/** The Business's own currency, the one reader of the workspace `currency`. A workspace still loading, or an older server without the field, is unknown, never pesos. */
export function businessWorkspaceCurrency(workspace: Pick<BusinessWorkspaceInfo, "currency"> | null | undefined): CurrencyCode | null {
  return workspace?.currency || null;
}

/** The one reader of `invoicing_available`: an older payload without the field offers no Facturación. */
export function businessInvoicingAvailable(workspace: BusinessWorkspaceInfo): boolean {
  return workspace.invoicing_available === true;
}

/** The one reader of `settlement_available`: an older payload, or none yet, offers no Por cobrar or Por pagar. */
export function businessSettlementAvailable(workspace: Pick<BusinessWorkspaceInfo, "settlement_available"> | null | undefined): boolean {
  return workspace?.settlement_available === true;
}

/** The one reader of `receipt_parts_available`: an older payload, or none yet, joins no files. */
export function businessReceiptPartsAvailable(workspace: Pick<BusinessWorkspaceInfo, "receipt_parts_available"> | null | undefined): boolean {
  return workspace?.receipt_parts_available === true;
}

/** The one reader of `typed_notes_available`: an older payload, or none yet, offers no "Escríbelo". */
export function businessTypedNotesAvailable(workspace: Pick<BusinessWorkspaceInfo, "typed_notes_available"> | null | undefined): boolean {
  return workspace?.typed_notes_available === true;
}

export type ReceiptLimits = {
  max_bytes: number;
  media_types: string[];
};

export type BusinessExpense = {
  id: string;
  merchant: string | null;
  amount: DecimalString;
  currency: CurrencyCode;
  category_id: string | null;
  account_id: string | null;
  funding?: "owner_funds";
  occurred_on: string;
  receipt_id: string | null;
  /** The bridge draft that recorded it, when one did: the record to open when no single receipt is named. Absent for a hand-entered expense. */
  draft_id?: string | null;
  /** Marked by a person as no part of the Business: left out of the totals, kept visible. */
  personal?: boolean;
  /** Who marked it, when that was someone other than the owner; absent otherwise. */
  personal_marked_by?: PersonName | null;
  /** The server settles a saved expense's fiscal standing: the number it carries, or none. */
  fiscal_known?: boolean;
  /** The fiscal number the draft carries (NCF or e-CF); absent without one. */
  fiscal_value?: "ncf" | "ecf" | null;
  /** A person stated it has no comprobante fiscal and it carries no NCF or e-CF: it counts in the totals, stays out of the 606 and 607. Absent when false. */
  sin_comprobante?: boolean;
  /** The accountant's 606 answer for a personal expense with a fiscal number; absent until given. */
  include_606?: boolean | null;
  /** Who gave the 606 answer; absent while there is none. */
  include_606_by?: PersonName | null;
};

/** One saved expense with when it was recorded and its revision; both null when the money read does not say. `dgii_606` is its Registros row's 606 answers, null for a record the 606 never lists; absent from an older backend. */
export type BusinessExpenseDetail = BusinessExpense & RecordReadiness & { recorded_at: string | null; revision: number | null; dgii_606?: Purchase606 | null };

export type BusinessOverview = {
  from: string;
  to: string;
  /** The server's day in the Business time zone: the one clock for "today". */
  today: string;
  /** The Business's own country and currency. Absent in older payloads. */
  country?: BusinessCountry;
  currency?: CurrencyCode;
  /** "Gastos reales": every approved expense of the period that is not personal. */
  totals: { currency: CurrencyCode; amount: DecimalString; count: number }[];
  /** "Con valor fiscal": those that carry an NCF or an e-CF. Absent in older payloads. */
  fiscal_totals?: { currency: CurrencyCode; amount: DecimalString; count: number }[];
  /** "Sin comprobante fiscal": real minus fiscal, per currency; what does not go into the 606. */
  without_fiscal_totals?: { currency: CurrencyCode; amount: DecimalString; count: number }[];
  last_received_at: string | null;
  last_confirmed_at: string | null;
  /** Saved expenses the chosen period leaves out, so none looks vanished. */
  outside_period_count: number;
  outside_period_latest_on: string | null;
};

export type BusinessCaptureInput = { text: string; draft?: { draft_id: string; version: number } };
export type BusinessCapture = DocumentDeleteAccess & {
  bandeja_group?: BandejaGroup | null;
  /** Who typed it, as the server names them for this viewer. */
  sent_by?: SentBy | null;
  draft_id: string;
  /** The draft's current version, which also counts approvals and settlements. */
  version: number;
  /** The revision this note created: the number the draft's history lists, the one a person sees. */
  revision: number;
  source_id: string;
  text: string;
  received_at: string;
  review_state: BusinessDossier["review_state"];
  /** How many notes of the same draft came before this one, over every note of the draft. */
  earlier_count?: number;
};
/** One page of notes. `has_more` says more exist past the limit; the route has no cursor. */
export type BusinessCapturePage = { items: BusinessCapture[]; has_more?: boolean };

/** `grant` is the Business the note was written in; a queued or retried note passes its own, bound when the person acted. */
export async function captureBusinessNote(input: BusinessCaptureInput, key: string, grant: string | null = getChosenGrant()): Promise<BusinessDossier> {
  const generation = browserAuthGeneration();
  const authHeaders = await authenticatedRequestHeaders();
  requireBrowserAuthGeneration(generation);
  const response = await businessFetch("/business/captures", {
    method: "POST",
    credentials: "include",
    headers: argusApiRequestHeaders({ "Idempotency-Key": key }, authHeaders, grant),
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { code?: unknown; detail?: unknown };
    const problem = typeof body.detail === "object" && body.detail !== null ? body.detail as { code?: unknown } : body;
    const code = typeof problem.code === "string" ? problem.code : "unknown";
    throw Object.assign(new Error("Capture request could not be confirmed"), { status: response.status, code, requestId: serverRequestId(response, body) });
  }
  return readBusinessDossier(await response.json());
}

/** `inbox` asks for the notes the Bandeja lists: drafts awaiting review that no receipt carries. */
export async function listBusinessCaptures(limit = 20, view: "inbox" | "all" | "eliminados" = "all", offset = 0): Promise<BusinessCapturePage> {
  const params = new URLSearchParams({ limit: String(limit), view });
  if (offset) params.set("offset", String(offset));
  return apiFetch<BusinessCapturePage>(`/business/captures?${params}`, { businessRead: "collection" });
}


/** A country code the server sent. The server owns which countries exist and which it offers. */
export type BusinessCountry = string;

/** The owner's one Business space. Business records live only inside it. */
export type BusinessSpace = {
  id: string;
  /** Null while the Business keeps its starting name. */
  name: string | null;
  /** Absent in older payloads. */
  country?: BusinessCountry;
  currency?: CurrencyCode;
};

/**
 * Reads the owner's Business space and creates it only when the server
 * confirms it is missing. The server names a new space in `language`.
 */
export async function startBusinessSpace(language: ArgusLanguage): Promise<BusinessSpace> {
  const generation = browserAuthGeneration();
  try {
    return await apiFetch<BusinessSpace>("/business/space");
  } catch (error) {
    const problem = error as { status?: number; code?: string } | null;
    if (problem?.status !== 404 || problem.code !== "business_space_missing") throw error;
  }
  requireBrowserAuthGeneration(generation);
  return apiFetch("/business/space", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ language }),
  });
}

/** One Business the person may enter, through one live grant of theirs; the server's answer, names included. */
export type GrantedSpace = {
  space_id: string;
  name: string | null;
  logo_url?: string | null;
  grant_id: string;
  role: "owner" | "accountant";
  business_role?: BusinessRole;
  permissions?: BusinessPermission[];
  capabilities: ("read" | "prepare" | "approve")[];
  /** Whether the one-time "you now have access" line was dismissed; always true for the own Business. */
  access_seen: boolean;
  /** The Business's RNC or cédula, digits only; null or absent until one is saved. */
  tax_id?: TaxId | null;
};

const directorySpace = z.object({
  space_id: z.string(), name: z.string().nullable(), grant_id: z.string(),
  role: z.enum(["owner", "accountant"]),
  business_role: z.enum(["owner", "admin", "editor", "viewer"]).optional(),
  permissions: z.array(z.enum(["read", "prepare", "approve", "manage", "assign_owner", "download", "export"])).optional(),
  capabilities: z.array(z.enum(["read", "prepare", "approve"])),
  access_seen: z.boolean(),
  tax_id: z.object({ type: z.enum(["rnc", "cedula"]), value: z.string() }).strict().nullable().optional(),
}).passthrough();
const closedDirectorySpace = directorySpace.pick({ space_id: true, name: true, grant_id: true, role: true }).extend({
  closed_at: z.iso.datetime({ offset: true }), reopen_until: z.iso.datetime({ offset: true }),
});
const businessDirectory = z.object({
  spaces: z.array(directorySpace),
  closed_spaces: z.array(closedDirectorySpace).default([]),
  invitations_available: z.boolean().optional().default(false),
  can_start_business: z.boolean().optional(),
  notifications_available: z.boolean().optional(),
  countries: z.array(z.string()).optional(),
});
export type ClosedGrantedSpace = z.infer<typeof closedDirectorySpace>;
export type BusinessDirectory = {
  spaces: GrantedSpace[];
  closed_spaces: ClosedGrantedSpace[];
  invitations_available?: boolean;
  /** Whether the server lets this person start a Business of their own. */
  can_start_business?: boolean;
  /** Whether the server offers this person the bell. */
  notifications_available?: boolean;
  /** The countries the server offers a new Business, in the server's order. */
  countries?: BusinessCountry[];
};

/** Live and held-closed grants, distinguished by the server. */
export async function getBusinessDirectory(signal?: AbortSignal, expectedUserId?: string): Promise<BusinessDirectory> {
  return businessDirectory.parse(await apiFetch<unknown>("/business/spaces", { signal, expectedUserId }));
}

/** Every Business the person may enter, their own first. */
export async function getBusinessSpaces(): Promise<GrantedSpace[]> {
  return (await getBusinessDirectory()).spaces;
}

/** The person dismissed the one-time access line for one of their grants; remembered server side. */
export async function markBusinessAccessSeen(grantId: string): Promise<void> {
  const generation = browserAuthGeneration();
  const grant = getChosenGrant();
  const authHeaders = await authenticatedRequestHeaders();
  requireBrowserAuthGeneration(generation);
  const response = await businessFetch(`/business/spaces/${encodeURIComponent(grantId)}/seen`, {
    method: "POST",
    credentials: "include",
    headers: argusApiRequestHeaders(undefined, authHeaders, grant),
  });
  if (!response.ok) throw new Error(`API error ${response.status}`);
}

/** The person's acceptance of one wording of the consent screen, kept server side; null until accepted. */
export type BusinessConsent = { version: string; accepted_at: string | null };

export function getBusinessConsent(version: string): Promise<BusinessConsent> {
  return apiFetch(`/business/consent?version=${encodeURIComponent(version)}`);
}

export function acceptBusinessConsent(version: string): Promise<BusinessConsent> {
  return apiFetch("/business/consent", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ version }),
  });
}

export async function getBusinessWorkspace(language: ArgusLanguage = "en"): Promise<BusinessWorkspaceInfo> {
  return apiFetch(`/business/workspace?language=${encodeURIComponent(language)}`, { businessRead: "collection" });
}

export async function getBusinessOverview(
  from: string,
  to: string | null,
): Promise<BusinessOverview> {
  const query = new URLSearchParams(to === null ? { from } : { from, to });
  return apiFetch(`/business/overview?${query}`, { businessRead: "collection" });
}

export type ListoItem = { draft_id: string; version: number };
export type ListoApproval = { draft_id: string; outcome: "applied" | "refused" | "outcome_unknown"; code?: string | null; activity_id?: string | null; existing_record_id?: string | null };
/** The owner approves a named list of Listos receipts: one result per item, in the order named. Replaying the key repeats each item's answer. */
export function approveBusinessListos(items: readonly ListoItem[], idempotencyKey: string): Promise<{ results: ListoApproval[] } & CountedAnswer> {
  return apiFetch("/business/drafts/approve-listos", { method: "POST", headers: { "Idempotency-Key": idempotencyKey }, body: JSON.stringify({ items }) });
}

/** `version` names the Business's lists as this answer saw them; null when the server sent none. */
export type ReceiptPage = { items: ReceiptSummary[]; activity: ReceiptActivityCounts; version?: string | null; due_at?: string | null };

export async function getBusinessReceiptPage(view: "inbox" | "all", signal?: AbortSignal): Promise<ReceiptPage> {
  const answer = await apiFetchIfChanged<ReceiptPage>(`/business/receipts?view=${view}`, null, { signal, businessRead: "collection" });
  return { ...answer!.body, version: answer!.version };
}

/** The Bandeja page when the Business's lists changed since `known`; null when they did not. */
export async function getBusinessReceiptChanges(known: string | null, signal?: AbortSignal): Promise<ReceiptPage | null> {
  const answer = await apiFetchIfChanged<ReceiptPage>("/business/receipts?view=inbox", known, { signal, businessRead: "collection" });
  return answer && { ...answer.body, version: answer.version };
}

export async function listBusinessReceipts(
  view: "inbox" | "all",
): Promise<ReceiptSummary[]> {
  const page = await apiFetch<{ items: ReceiptSummary[] }>(
    `/business/receipts?view=${view}`, { businessRead: "collection" },
  );
  return page.items;
}

export async function getBusinessReceipt(id: string, signal?: AbortSignal): Promise<ReceiptDetail> {
  return apiFetch(`/business/receipts/${encodeURIComponent(id)}`, { signal, businessRead: "resource" });
}

export async function getBusinessExpense(expenseId: string): Promise<BusinessExpenseDetail> {
  return apiFetch<BusinessExpenseDetail>(`/business/expenses/${encodeURIComponent(expenseId)}`, { businessRead: "resource" });
}

export async function listBusinessExpenses(
  from: string,
  to: string | null,
): Promise<BusinessExpense[]> {
  const query = new URLSearchParams(to === null ? { from } : { from, to });
  const page = await apiFetch<{ items: BusinessExpense[] }>(
    `/business/expenses?${query}`, { businessRead: "collection" },
  );
  return page.items;
}

/** Retry-After as seconds or an HTTP date, in milliseconds from now; null when absent or unreadable. */
export function retryAfterMs(header: string | null, now = Date.now()): number | null {
  if (header === null || header.trim() === "") return null;
  const seconds = Number(header);
  if (Number.isFinite(seconds)) return Math.max(0, seconds * 1000);
  const at = Date.parse(header);
  return Number.isNaN(at) ? null : Math.max(0, at - now);
}

/** Bytes of one upload sent so far; `total` is the whole file. */
export type UploadProgressListener = (sent: number, total: number) => void;

type UploadError = Error & { status: number; code: string; retryAfterMs: number | null };

function uploadError(status: number, body: string, retryAfter: string | null): UploadError {
  let code: string | undefined;
  try {
    code = (JSON.parse(body) as { code?: string }).code;
  } catch {
    code = undefined;
  }
  const error = new Error(code ?? `API error ${status}`) as UploadError;
  error.status = status;
  error.code = code ?? "unknown";
  error.retryAfterMs = retryAfterMs(retryAfter);
  return error;
}

/**
 * One receipt file to the Inbox. With a progress listener the body goes over
 * XMLHttpRequest, the one browser API that reports bytes sent; a lost
 * connection rejects with a TypeError, as fetch does, so it reads as offline.
 */
export async function uploadBusinessReceipt(
  file: File,
  consentToPrepare: boolean,
  idempotencyKey: string,
  /** Null leaves the header out so the server detects the type; a picked type turns detection off. */
  documentType: "recibo" | "venta" | null = null,
  onProgress?: UploadProgressListener,
  /** The Business the file was added in; the queue passes it, so a file sent or retried after a switch still lands there. */
  grant: string | null = getChosenGrant(),
): Promise<ReceiptSummary> {
  const generation = browserAuthGeneration();
  const authHeaders = await authenticatedRequestHeaders();
  requireBrowserAuthGeneration(generation);
  const headers = argusApiRequestHeaders(
    {
      "Content-Type": file.type,
      "Idempotency-Key": idempotencyKey,
      "X-Document-Filename": encodeURIComponent(file.name),
      ...(documentType ? { "X-Document-Type": documentType } : {}),
      ...(consentToPrepare ? { "X-Extraction-Consent": "true" } : {}),
    },
    authHeaders,
    grant,
  );
  return sendBusinessUpload<ReceiptSummary>("/business/receipts", file, file.size, headers, onProgress);
}

export async function addBusinessPart(draftId: string, file: File, key: string, onProgress?: UploadProgressListener, grant = getChosenGrant()): Promise<AddedReceiptPart> {
  const generation = browserAuthGeneration();
  const auth = await authenticatedRequestHeaders();
  requireBrowserAuthGeneration(generation);
  const headers = argusApiRequestHeaders({ "Idempotency-Key": key }, auth, grant);
  headers.delete("Content-Type");
  const body = new FormData();
  body.append("file", file);
  return sendBusinessUpload<AddedReceiptPart>(`/business/drafts/${encodeURIComponent(draftId)}/parts`, body, file.size, headers, onProgress);
}

async function sendBusinessUpload<T>(path: string, body: File | FormData, size: number, headers: Headers, onProgress?: UploadProgressListener): Promise<T> {
  if (onProgress && typeof XMLHttpRequest !== "undefined") {
    return new Promise<T>((resolve, reject) => {
      const request = new XMLHttpRequest();
      const heard = onSessionEnded();
      request.open("POST", `${CUADRAO_API_BASE_URL}${path}`);
      request.withCredentials = true;
      headers.forEach((value, key) => request.setRequestHeader(key, value));
      request.upload.onprogress = (event) => onProgress(event.loaded, event.lengthComputable ? event.total : size);
      request.onload = () => {
        heard(request.status);
        if (request.status >= 200 && request.status < 300) {
          try {
            resolve(JSON.parse(request.responseText) as T);
          } catch (error) {
            reject(error);
          }
        } else {
          reject(uploadError(request.status, request.responseText, request.getResponseHeader("Retry-After")));
        }
      };
      request.onerror = () => reject(new TypeError("Network request failed"));
      request.onabort = () => reject(new TypeError("Upload aborted"));
      request.send(body);
    });
  }
  const response = await businessFetch(path, {
    method: "POST",
    body,
    credentials: "include",
    headers,
  });
  if (!response.ok) throw uploadError(response.status, await response.text().catch(() => ""), response.headers.get("Retry-After"));
  return response.json() as Promise<T>;
}

export type AddedReceiptPart = { draft_id: string; version: number; receipt_id: string };

export function createBusinessDocuments(draftId: string, version: number, indexes: readonly number[], key: string) {
  return apiFetch<{ draft_ids: string[] }>(`/business/drafts/${encodeURIComponent(draftId)}/create-documents`, {
    method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ version, document_indexes: indexes }),
  });
}

export function joinBusinessParts(draftIds: readonly string[], key: string) {
  return apiFetch("/business/drafts/join", { method: "POST", body: JSON.stringify({ draft_ids: draftIds }), headers: { "Idempotency-Key": key } });
}

export function separateBusinessParts(draftId: string, key: string) {
  return apiFetch(`/business/drafts/${encodeURIComponent(draftId)}/separate`, { method: "POST", headers: { "Idempotency-Key": key } });
}

/** A source fetch that never answers ends here, so the preview can say so and offer a retry instead of loading forever. */
export const RECEIPT_SOURCE_TIMEOUT_MS = 30_000;

export type ReceiptFilePurpose = "preview" | "source";

export async function fetchBusinessReceiptSource(id: string, options: { purpose?: ReceiptFilePurpose; signal?: AbortSignal; timeoutMs?: number } = {}): Promise<Blob> {
  const generation = browserAuthGeneration();
  const grant = getChosenGrant();
  const report = onBusinessReadFailure("resource", grant);
  const requireScope = () => {
    options.signal?.throwIfAborted();
    requireBrowserAuthGeneration(generation);
    if (getChosenGrant() !== grant) throw new Error("Business selection changed");
  };
  const authHeaders = await authenticatedRequestHeaders();
  requireScope();
  const timeout = AbortSignal.timeout(options.timeoutMs ?? RECEIPT_SOURCE_TIMEOUT_MS);
  const response = await businessFetch(
    `/business/receipts/${encodeURIComponent(id)}/${options.purpose ?? "source"}`,
    { credentials: "include", cache: "no-store", headers: argusApiRequestHeaders(undefined, authHeaders, grant), signal: options.signal ? AbortSignal.any([options.signal, timeout]) : timeout },
  );
  if (!response.ok) {
    const error = await apiFailure(response, generation);
    requireScope();
    report(error);
    throw error;
  }
  const blob = await response.blob();
  requireScope();
  return blob;
}

export async function prepareBusinessReceipt(id: string): Promise<ReceiptSummary> {
  return apiFetch(`/business/receipts/${encodeURIComponent(id)}/prepare`, {
    method: "POST",
    headers: { "X-Extraction-Consent": "true" },
  });
}

export async function confirmBusinessReceipt(
  id: string,
  version: number,
  idempotencyKey: string,
): Promise<ReceiptDetail> {
  return apiFetch(`/business/receipts/${encodeURIComponent(id)}/confirm`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ version }),
  });
}

export async function getBusinessEmailIntake(): Promise<BusinessEmailIntake> {
  return apiFetch("/business/email", { businessRead: "resource" });
}

export async function createBusinessEmailAddress(): Promise<BusinessEmailIntake> {
  return apiFetch("/business/email", { method: "POST" });
}

export async function listBusinessEmailDeliveries(): Promise<BusinessEmailDelivery[]> {
  const page = await apiFetch<{ items: BusinessEmailDelivery[] }>("/business/email/deliveries", { businessRead: "collection" });
  return page.items;
}

export async function getBusinessEmailDelivery(id: string): Promise<BusinessEmailDetail> {
  return apiFetch(`/business/email/deliveries/${encodeURIComponent(id)}`, { businessRead: "resource" });
}

export async function retryBusinessEmailDelivery(id: string): Promise<{ id: string }> {
  return apiFetch(`/business/email/deliveries/${encodeURIComponent(id)}/retry`, { method: "POST" });
}

/** Who may act in the owner's Business. The grant is the only authority. */
export type BusinessAccessCapability = "read" | "prepare" | "approve";
export type BusinessRole = "owner" | "admin" | "editor" | "viewer";
export type BusinessPermission = "read" | "prepare" | "approve" | "manage" | "assign_owner" | "download" | "export";
export type BusinessAccessGrant = {
  id: string;
  email: string | null;
  /** The profile name, null without one: the row shows the email. */
  display_name: string | null;
  capabilities: BusinessAccessCapability[];
  created_at: string;
  owner: boolean;
  business_role?: BusinessRole;
  permissions?: BusinessPermission[];
};
export type BusinessAccessInvite = { id: string; email: string; created_at: string; expires_at: string; state: "pending" | "expired"; requested_role?: BusinessRole;
  /** Seconds the server asks to wait before Reenviar, counted from its answer. */
  resend_refusal?: ResendRefusal | null;
  resend_wait_seconds?: number };
export type BusinessAccess = {
  grants: BusinessAccessGrant[];
  invites: BusinessAccessInvite[];
  invite_delivery?: "not_configured" | "accepted" | "failed" | "uncertain" | null;
  invitations_available?: boolean;
};
const businessRole = z.enum(["owner","admin","editor","viewer"]);
const permission = z.enum(["read","prepare","approve","manage","download","export","assign_owner"]);
const accessProjection = z.object({
  grants:z.array(z.object({id:z.string(),email:z.string().nullable(),display_name:z.string().nullable(),capabilities:z.array(z.enum(["read","prepare","approve"])),created_at:z.string(),owner:z.boolean(),business_role:businessRole.optional(),permissions:z.array(permission).optional()}).passthrough()),
  invites:z.array(z.object({id:z.string(),email:z.string(),created_at:z.string(),expires_at:z.string(),state:z.enum(["pending","expired"]),requested_role:businessRole.optional(),resend_refusal:resendRefusalSchema.nullish(),resend_wait_seconds:z.number().int().nonnegative().optional()})),
  invite_delivery:z.enum(["not_configured","accepted","failed","uncertain"]).nullable().optional(),
  invitations_available: z.boolean().optional().default(false),
});

export async function getBusinessAccess(): Promise<BusinessAccess> {
  return accessProjection.parse(await businessSettingsRequest("/business/access", { businessRead: "resource" }));
}

/** Create a pending invitation with the requested canonical role. */
export async function giveBusinessAccess(email: string, role: BusinessRole = "editor", key = crypto.randomUUID()): Promise<BusinessAccess> {
  return accessProjection.parse(await businessSettingsRequest("/business/access", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": key },
    body: JSON.stringify({ email, role }),
  }));
}

export async function resendBusinessAccessInvite(id: string): Promise<BusinessAccess> {
  return accessProjection.parse(await businessSettingsRequest(`/business/access/invites/${encodeURIComponent(id)}/resend`, { method: "POST" }));
}

export async function revokeBusinessAccessGrant(id: string): Promise<void> {
  await businessSettingsRequest(`/business/access/grants/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export async function revokeBusinessAccessInvite(id: string): Promise<void> {
  await businessSettingsRequest(`/business/access/invites/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export const changeBusinessRole = async (id: string, role: BusinessRole): Promise<BusinessAccess> => accessProjection.parse(await businessSettingsRequest(`/business/access/grants/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ role }) }));
/** Accepts the invitation `id` to the Business `business_id`; the server checks it is this person's and alive. */
export const acceptBusinessInvitation = async (invitation: { id: string; business_id: string }): Promise<{ space_id: string; grant_id: string }> => z.object({space_id:z.string(),grant_id:z.string()}).parse(await businessSettingsRequest(`/business/invitations/${encodeURIComponent(invitation.id)}/accept`, { method: "POST", body: JSON.stringify({ space_id: invitation.business_id }) }));
export type BusinessInvitationCommand = { email: string; role: BusinessRole; command_key: string };
export type BusinessInvitationResult = { command_key:string; email:string; invite_id:string|null; state:"already_member"|"accepted"|"revoked"|"pending"|"expired"|"refused"; delivery:"pending"|"accepted"|"failed"|"not_configured"|"uncertain"|null; code:string|null };
const invitationResult=z.object({command_key:z.string(),email:z.string(),invite_id:z.string().nullable(),state:z.enum(["already_member","accepted","revoked","pending","expired","refused"]),delivery:z.enum(["pending","accepted","failed","not_configured","uncertain"]).nullable(),code:z.string().nullable()});
export const inviteBusinessMembers = async (recipients:BusinessInvitationCommand[]):Promise<{results:BusinessInvitationResult[]}> => z.object({results:z.array(invitationResult)}).parse(await businessSettingsRequest("/business/access/invitations",{method:"POST",body:JSON.stringify({recipients})}));

/** Owner action: bind a receipt whose preparation grant is no longer live to the owner's current grant. */
export async function rebindBusinessReceipt(id: string): Promise<ReceiptDetail> {
  return apiFetch(`/business/receipts/${encodeURIComponent(id)}/rebind`, { method: "POST" });
}

export async function reviewBusinessMontos(draftId: string, version: number, montos: BusinessMontosReview, key: string): Promise<BusinessDossier> {
  return fetchDossier(`/business/drafts/${encodeURIComponent(draftId)}/review`, { method: "PATCH", headers: { "Idempotency-Key": key }, body: JSON.stringify({ version, montos }) });
}

type AmountInput = { state: "known"; value: string } | { state: "unknown"; value: null };
/** A draft to preview: typed main amounts, and the unsaved fiscal form with the links it holds apart and puts back. */
export type BusinessAmountsPreviewInput = Partial<Record<"amount" | "itbis" | "net_amount" | "legal_tip" | "discount", AmountInput>> & { declaration?: DgiiDeclaration; override_inherited?: string[]; restore_inherited?: string[] };
export const amountsPreviewSchema = z.object({ net_amount: z.object({ amount: z.string().nullable(), source: z.enum(["read", "calculated", "edited"]).nullable(), calculated: z.string().nullable().optional() }), mismatch: z.object({ code: z.literal("amounts_mismatch"), difference: z.string() }).nullable(), inheritance: z.record(z.string(), inheritedValueSchema), dgii_calculated: z.object({ billed_amount: z.string(), itbis_advance: z.string().nullable() }).nullable().optional() });
export type BusinessAmountsPreview = z.infer<typeof amountsPreviewSchema>;
export async function previewBusinessAmounts(draftId: string, version: number, amounts: BusinessAmountsPreviewInput): Promise<BusinessAmountsPreview> {
  return amountsPreviewSchema.parse(await apiFetch<unknown>(`/business/drafts/${encodeURIComponent(draftId)}/amounts-preview`, { businessRead: "resource", method: "POST", body: JSON.stringify({ version, ...amounts }) }));
}
