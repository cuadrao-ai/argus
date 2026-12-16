import partMedia from "@cuadrao/shared/receipt-part-media-types.json";
import type {
  BusinessAccount,
  BusinessExpense,
  ReceiptDetail,
  ReceiptReviewFields,
  BusinessAccessGrant,
  BusinessAccessInvite,
  ReceiptReading,
} from "@/lib/business-api";
import { createDossierFixtures, SAMPLE_NCF_TYPE, type StatedDraft } from "./dossier-fixtures";
import { wholeTaxId, type DgiiDeclaration, type FiscalProfile } from "@/lib/business-dgii";
import type { SentBy } from "@/lib/sent-by";
import { normalizeSearchText } from "@/lib/search-text";
import { emailSender, groupRow, projectActivity, served, servedCounts, servedEmail } from "./fixture-server-rules";
import type { BusinessDataSource } from "./business-data";
import { sampleActivityFeed } from "./actividad/activity-sample";
import { createFixtureSearch, SAMPLE_VENTAS } from "./search-fixtures";
import { sampleSetup } from "./inicio/setup-fixture";

/**
 * Synthetic records for the local design preview only. Every merchant and
 * amount is invented; the preview labels itself as sample data.
 */

const sampleReceiptMedia = ["application/pdf", "image/jpeg", "image/png"];
const sampleReceiptLimits = { max_bytes: 10 * 1024 * 1024, media_types: sampleReceiptMedia, part_media_types: partMedia };

const ACCOUNTS: BusinessAccount[] = [
  { id: "acct-ops", nickname: "Cuenta corriente", type: "checking", currency: "DOP" },
  { id: "acct-card", nickname: "Tarjeta del negocio", type: "credit_card", currency: "USD" },
];

function daysAgo(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return date.toISOString();
}

/** The local calendar day, matching how the period filter builds its range. */
function dayOnly(iso: string): string {
  const date = new Date(iso);
  const offset = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 10);
}

const member = (id: string, display_name: string): SentBy => ({ id: `member:${id}`, kind: "member", person: { display_name, email: null, shown_as: "name" } });

/** Who sent a sample receipt, as the server says it per channel: the member who uploaded it, the address of the first email that brought it, or the linked WhatsApp number. */
function sampleSender(channel: ReceiptDetail["channel"], deliveries: readonly string[] | undefined): SentBy | null {
  if (channel === "web") return member("sample-marta", "Marta");
  if (channel === "whatsapp") return { id: "whatsapp:sample-link", kind: "whatsapp", phone_last4: "4821" };
  return emailSender(SAMPLE_EMAILS.find((email) => email.id === deliveries?.[0])?.sender);
}

type SampleReceipt = ReceiptDetail & { confirmableGap?: boolean; /** What the server states for the receipt's draft. */ stated?: StatedDraft; /** A person saved the stated 606. */ savedDeclaration?: boolean };

function receipt(
  partial: Partial<SampleReceipt> & Pick<ReceiptDetail, "id" | "status" | "title">,
): SampleReceipt {
  const channel = partial.channel ?? "web";
  return {
    channel,
    sent_by: sampleSender(channel, partial.email_delivery_ids),
    filename: `${partial.id}.jpg`,
    media_type: "image/jpeg",
    preview_media_type: "image/jpeg",
    size_bytes: 412_000,
    received_at: daysAgo(1),
    error_code: null,
    attention: null,
    preparable: false,
    enterable: partial.status === "review_ready",
    read_pending: partial.status === "queued" || partial.status === "preparing",
    expense_id: null,
    merchant: null,
    occurred_on: null,
    amount: null,
    currency: null,
    category_id: null,
    account_id: null,
    record_context: { space_id: "fixture-space", space_name: "Mi negocio", accounts: ACCOUNTS, capabilities: ["read", "prepare", "approve"] },
    draft_id: null,
    version: 1,
    evidence: null,
    missing_fields: [],
    ...partial,
  };
}

/** What the backend lists for a receipt nobody has read. */
const UNREAD: ReceiptDetail["missing_fields"] = ["account_id", "amount", "currency", "occurred_on"];

function hoursAgo(hours: number): string {
  return new Date(Date.now() - hours * 3_600_000).toISOString();
}

/** A receipt the sample read in full, a draft of its own included; `reason` is what keeps it from Listos, null for one that is Listos. */
function read(id: string, reason: string | null, merchant: string, amount: string, partial: Partial<SampleReceipt>): SampleReceipt {
  return receipt({
    id,
    status: "review_ready",
    enterable: false,
    fiscal_known: true,
    fiscal_value: reason === "missing_ncf" ? null : "ncf",
    title: merchant,
    merchant,
    amount,
    currency: "DOP",
    occurred_on: dayOnly(daysAgo(1)),
    bandeja_group: groupRow(reason ? "attention" : "listo", reason),
    ...partial,
  });
}
/** Every field the server sends for a purchase's 606 nobody answered, in its order. */
const BLANK_606: DgiiDeclaration = {
  id_type: null, modified_ncf: null, selective_tax: null, other_taxes: null, legal_tip: null, form: "606", category: null, category_suggested: false,
  paid_on: null, services_amount: null, goods_amount: null, itbis_withheld: null, itbis_proportionality: null, itbis_cost: null, itbis_perceived: null,
  income_withholding_type: null, income_withheld: null, income_perceived: null, payment_method: null, actual_refund: false, purchase_activity_id: null,
};
const lastChoice = (category: string, paymentMethod: string) => ({ category: { value: category, source: "last_choice" as const }, payment_method: { value: paymentMethod, source: "last_choice" as const } });
type Listo606 = {
  /** The amount on each side of Monto facturado, and the two amounts the server calculates from the declaration. */
  services?: string; goods?: string; billed: string; advance: string;
  /** The answers the server suggests for a supplier it has seen. */
  suggestions?: ReturnType<typeof lastChoice>;
  /** The server states the receipt's date as the Fecha de pago the field follows. */
  paidOnReceiptDay?: boolean;
  /** A Fecha de pago a person saved apart from the receipt's date. */
  paidApart?: string;
};
/**
 * A Listo sample: a purchase read with its Total, Subtotal and ITBIS. Every
 * value of its 606 is written here as the server would state it for this
 * receipt: the declaration, each link and its source value, and the two
 * calculated amounts. Nothing is worked out from another value.
 */
function listo(id: string, merchant: string, amount: string, subtotal: string, itbis: string, declared: Listo606, partial: Partial<ReceiptDetail>): SampleReceipt {
  const day = dayOnly(daysAgo(1));
  const paidOn = declared.paidOnReceiptDay ? day : null;
  const link = (field: "net_amount" | "rnc" | "itbis" | "legal_tip" | "occurred_on", value: string | null, paired: string[] = [], inherited = true) => ({ field, value, inherited, paired_with: paired });
  return read(id, null, merchant, amount, {
    ...partial,
    evidence: { merchant, occurred_on: day, total: amount, currency: "DOP", tax: itbis, tip: null, service: null, lines: [] },
    savedDeclaration: declared.paidApart !== undefined,
    stated: {
      net_amount: { amount: subtotal, source: "read" },
      amounts_check: { state: "adds_up" },
      review_flags: [],
      ...(declared.suggestions ? { declaration_suggestions: declared.suggestions } : {}),
      dgii: { ...BLANK_606, id_type: "1", itbis, paid_on: declared.paidApart ?? paidOn, services_amount: declared.services ?? null, goods_amount: declared.goods ?? null },
      inheritance: {
        goods_amount: link("net_amount", declared.goods ?? null, ["services_amount"]),
        id_type: link("rnc", "1"),
        itbis: link("itbis", itbis),
        legal_tip: link("legal_tip", null),
        paid_on: link("occurred_on", paidOn, [], declared.paidApart === undefined),
        services_amount: link("net_amount", declared.services ?? null, ["goods_amount"]),
      },
      dgii_calculated: { billed_amount: declared.billed, itbis_advance: declared.advance },
    },
  });
}
const gap = read;

/** A sample receipt read with no tax: the server states its Total as the Subtotal it calculated. */
const NO_TAX_SUBTOTAL = (amount: string | null): NonNullable<StatedDraft["net_amount"]> => amount === null ? { amount: null, source: null } : { amount, source: "calculated" };

/** Approving this sample row is refused: the partial failure of an approval of many. */
const SAMPLE_REFUSED = "rcpt-listo-suplidora";
/** This one comes back unsettled once; replaying the key settles it, as on the server. */
const SAMPLE_UNSETTLED = "rcpt-listo-repuestos";

function seedReceipts(): SampleReceipt[] {
  return [
    receipt({
      id: "rcpt-ferreteria",
      title: "Ferretería La Esquina",
      // The owner said there is no comprobante: it counts, and stays out of the 606 and 607.
      sin_comprobante: true,
      bandeja_group: groupRow("attention", "sin_comprobante"),
      confirmableGap: true,
      // New since the last visit until it is opened, as the server marks it.
      activity: { state: "ready", unread: true, completion_cursor: "sample-ferreteria" },
      fiscal_known: true,
      status: "review_ready",
      channel: "whatsapp",
      personal_editable: true,
      filename: "IMG_2214.jpg",
      received_at: daysAgo(0),
      merchant: "Ferretería La Esquina",
      occurred_on: dayOnly(daysAgo(0)),
      amount: "3450.00",
      currency: "DOP",
      category_id: "other",
      missing_fields: ["account_id"],
      evidence: {
        merchant: "FERRETERIA LA ESQUINA SRL",
        occurred_on: dayOnly(daysAgo(0)),
        total: "3450.00",
        currency: "DOP",
        tax: "526.27",
        tip: null,
        service: null,
        lines: [
          { description: "Pintura blanca 1 gal", amount: "1850.00" },
          { description: "Brochas x3", amount: "1073.73" },
        ],
      },
    }),
    receipt({
      id: "rcpt-papeleria",
      title: "Papelería Central",
      // The owner said there is no comprobante: it counts, and stays out of the 606 and 607.
      sin_comprobante: true,
      bandeja_group: groupRow("attention", "sin_comprobante"),
      confirmableGap: true,
      fiscal_known: true,
      status: "review_ready",
      // The accountant marked it Personal; the owner sees who and can take it back.
      personal: true,
      personal_marked_by: { display_name: "Marta", email: null, shown_as: "name" },
      personal_editable: true,
      filename: "papeleria-oct.pdf",
      media_type: "application/pdf",
      received_at: daysAgo(1),
      merchant: "Papelería Central",
      occurred_on: dayOnly(daysAgo(2)),
      amount: "980.50",
      currency: "DOP",
      category_id: "shopping",
      account_id: "acct-ops",
      evidence: {
        merchant: "Papeleria Central",
        occurred_on: dayOnly(daysAgo(2)),
        total: "980.50",
        currency: "DOP",
        tax: "149.57",
        tip: null,
        service: null,
        lines: [],
      },
    }),
    receipt({
      id: "rcpt-blurry",
      title: "IMG_2209.jpg",
      // New since the last visit until it is opened, as the server marks it.
      activity: { state: "ready", unread: true, completion_cursor: "sample-blurry" },
      status: "needs_attention",
      channel: "whatsapp",
      filename: "IMG_2209.jpg",
      received_at: daysAgo(2),
      error_code: "unreadable_document",
      attention: "unreadable",
      enterable: true,
      version: 0,
      missing_fields: UNREAD,
    }),
    receipt({
      id: "rcpt-unknown",
      title: "IMG_2215.jpg",
      status: "needs_attention",
      filename: "IMG_2215.jpg",
      received_at: daysAgo(2),
      error_code: "document_preparation_outcome_unknown",
      attention: "outcome_unknown",
      preparable: true,
      enterable: true,
      version: 0,
      missing_fields: UNREAD,
    }),
    receipt({
      id: "rcpt-ambiguous",
      title: "COLMADO DON PEDRO",
      status: "needs_attention",
      channel: "email",
      email_delivery_ids: ["email-colmado"],
      filename: "colmado-oct.jpg",
      received_at: daysAgo(3),
      error_code: "receipt_purchase_ambiguous",
      attention: "several_purchases",
      enterable: true,
      version: 0,
      missing_fields: UNREAD,
      evidence: {
        merchant: "COLMADO DON PEDRO",
        occurred_on: dayOnly(daysAgo(3)),
        total: "706.10",
        currency: "DOP",
        tax: null,
        tip: null,
        service: null,
        lines: [
          { description: "Arroz 5 lb", amount: "325.00" },
          { description: "Aceite 1 L", amount: "410.00" },
        ],
      },
    }),
    receipt({
      id: "rcpt-saved",
      title: "almuerzo-cliente.png",
      email_delivery_ids: ["email-ferreteria"],
      email_original: true,
      status: "saved",
      filename: "almuerzo-cliente.png",
      media_type: "image/png",
      received_at: daysAgo(3),
      preparable: true,
      enterable: true,
      version: 0,
      missing_fields: UNREAD,
    }),
    receipt({
      id: "rcpt-reading",
      title: "IMG_2231.jpg",
      status: "queued",
      channel: "whatsapp",
      filename: "IMG_2231.jpg",
      received_at: hoursAgo(1),
      version: 0,
      missing_fields: UNREAD,
    }),
    listo("rcpt-listo-imprenta", "Imprenta Caribe", "4720.00", "4000.00", "720.00", { services: "4000.00", billed: "4000.00", advance: "720.00", suggestions: lastChoice("02", "03"), paidOnReceiptDay: true }, { channel: "email", email_delivery_ids: ["email-imprenta"], filename: "factura-1182.pdf", media_type: "application/pdf", received_at: hoursAgo(3) }),
    listo("rcpt-listo-gasolinera", "Gasolinera Ruta 3", "2100.00", "1779.66", "320.34", { goods: "1779.66", billed: "1779.66", advance: "320.34", suggestions: lastChoice("09", "01"), paidOnReceiptDay: true }, { channel: "whatsapp", filename: "IMG_2228.jpg", received_at: hoursAgo(5) }),
    listo(SAMPLE_REFUSED, "Suplidora Duarte", "8850.00", "7500.00", "1350.00", { billed: "0.00", advance: "1350.00" }, { filename: "suplidora-oct.pdf", media_type: "application/pdf", received_at: hoursAgo(7) }),
    listo(SAMPLE_UNSETTLED, "Repuestos El Cibao", "3186.00", "2700.00", "486.00", { billed: "0.00", advance: "486.00" }, { channel: "email", email_delivery_ids: ["email-repuestos"], filename: "repuestos-0931.pdf", media_type: "application/pdf", received_at: hoursAgo(9) }),
    listo("rcpt-listo-limpieza", "Limpieza Total", "1416.00", "1200.00", "216.00", { services: "1200.00", billed: "1200.00", advance: "216.00", suggestions: lastChoice("02", "02"), paidOnReceiptDay: true, paidApart: dayOnly(daysAgo(0)) }, { filename: "limpieza-oct.jpg", received_at: hoursAgo(26) }),
    gap("rcpt-falta-rnc", "missing_rnc", "Colmado La Bendición", "1250.00", { confirmableGap: true, channel: "whatsapp", filename: "IMG_2219.jpg", received_at: hoursAgo(28) }),
    gap("rcpt-falta-ncf", "missing_ncf", "Taller Peña", "5900.00", { confirmableGap: true, filename: "taller-oct.pdf", media_type: "application/pdf", received_at: hoursAgo(30) }),
    gap("rcpt-usd", "foreign_currency", "Servicios en la Nube SRL", "59.00", { channel: "email", email_delivery_ids: ["email-nube"], currency: "USD", filename: "nube-oct.pdf", media_type: "application/pdf", received_at: hoursAgo(32) }),
    gap("rcpt-remitente", "unverified_sender", "Papelería Nueva", "767.00", { channel: "email", email_delivery_ids: ["email-nueva"], filename: "papeleria-nueva.pdf", media_type: "application/pdf", received_at: hoursAgo(34) }),
    receipt({
      id: "rcpt-confirmed",
      title: "Nube Hosting",
      fiscal_known: true,
      status: "confirmed",
      filename: "hosting-sep.pdf",
      media_type: "application/pdf",
      received_at: daysAgo(6),
      merchant: "Nube Hosting",
      occurred_on: dayOnly(daysAgo(6)),
      amount: "24.00",
      currency: "USD",
      category_id: "other",
      account_id: "acct-card",
      expense_id: "exp-hosting",
      fiscal_value: "ncf",
      personal_editable: true,
    }),
  ];
}

function seedExpenses(): BusinessExpense[] {
  return [
    {
      id: "exp-hosting",
      fiscal_known: true,
      merchant: "Nube Hosting",
      amount: "24.00",
      currency: "USD",
      category_id: "other",
      account_id: "acct-card",
      occurred_on: dayOnly(daysAgo(6)),
      receipt_id: "rcpt-confirmed",
      fiscal_value: "ncf",
    },
    {
      id: "exp-gas",
      fiscal_known: true,
      merchant: "Estación Ruta 3",
      amount: "2100.00",
      currency: "DOP",
      category_id: "transport",
      account_id: "acct-ops",
      occurred_on: dayOnly(daysAgo(4)),
      receipt_id: null,
    },
    {
      id: "exp-imprenta",
      fiscal_known: true,
      merchant: "Imprenta Caribe",
      amount: "4800.00",
      currency: "DOP",
      category_id: "other",
      account_id: "acct-ops",
      occurred_on: dayOnly(daysAgo(5)),
      receipt_id: null,
    },
    {
      id: "exp-lunch",
      fiscal_known: true,
      merchant: "Comedor Doña Ana",
      amount: "1250.00",
      currency: "DOP",
      category_id: "dining",
      account_id: null,
      funding: "owner_funds",
      occurred_on: dayOnly(daysAgo(8)),
      receipt_id: null,
      personal: true,
      personal_marked_by: { display_name: "Marta", email: null, shown_as: "name" },
    },
  ];
}

function sampleReceiptImage(detail: ReceiptDetail): Blob {
  const lines = [
    detail.evidence?.merchant ?? detail.merchant ?? "RECIBO",
    detail.occurred_on ?? "",
    ...(detail.evidence?.lines ?? []).map(
      (line) => `${line.description}  ${line.amount ?? ""}`,
    ),
    detail.amount ? `TOTAL ${detail.currency ?? ""} ${detail.amount}` : "",
    "DATOS DE MUESTRA",
  ].filter(Boolean);
  const text = lines
    .map(
      (line, index) =>
        `<text x="24" y="${56 + index * 30}" font-family="monospace" font-size="16" fill="#191c1f">${line
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")}</text>`,
    )
    .join("");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="360" height="520" viewBox="0 0 360 520"><rect width="360" height="520" fill="#fffdf7"/><rect x="8" y="8" width="344" height="504" fill="none" stroke="#d9d4c7" stroke-dasharray="4 4"/>${text}</svg>`;
  return new Blob([svg], { type: "image/svg+xml" });
}

/**
 * Lets a browser test have the next write or search fail with a backend error code, the
 * way the live API answers, so each dialog's error mapping can be seen. The
 * preview only; the live source has no such switch.
 */
function injectedWriteError() {
  const holder = globalThis as { __businessFixtureFailNextWrite?: string };
  const code = holder.__businessFixtureFailNextWrite;
  if (!code) return null;
  delete holder.__businessFixtureFailNextWrite;
  return Object.assign(new Error(code), { status: 422, code });
}

function fold(value: string): string {
  return value.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

/** Close to the API's rule, for sample data: every query word inside the record's text. */
function matches(query: string, text: string): boolean {
  const words = normalizeSearchText(fold(query)).split(" ").filter(Boolean);
  const haystack = normalizeSearchText(fold(text));
  return words.length > 0 && words.every((word) => haystack.includes(word));
}

const delay = (ms = 240) => new Promise((resolve) => setTimeout(resolve, ms));

/** `accounts: "none"` starts a Business that has no account yet, as a new one does. `receiptReading` is the workspace's reading setting; without it the server offers none. */
export type FixtureOptions = Readonly<{ accounts?: "none"; inbox?: "empty" | "loading" | "failed"; receiptReading?: Partial<ReceiptReading> }>;

/** The synthetic server's reading setting: off, available and the owner's to change, unless a caller names otherwise. */
export function fixtureReceiptReading(over: Partial<ReceiptReading> = {}): ReceiptReading {
  return { scope_version: 1, enabled: false, available: true, can_change: true, disclosure: "Permiso sintético para leer documentos.", disclosure_token: "a".repeat(64), route: null, consented_at: null, revoked_at: null, ...over };
}

/** Sample access: the owner and one accountant with read and prepare. */
const access: { grants: BusinessAccessGrant[]; invites: BusinessAccessInvite[] } = {
  grants: [
    { id: "grant-owner", email: null, display_name: "Lucía", capabilities: ["read", "prepare", "approve"], created_at: "2026-10-01T12:00:00Z", owner: true },
    { id: "grant-contadora", email: "contadora@example.test", display_name: "Marta", capabilities: ["read", "prepare"], created_at: "2026-10-05T15:30:00Z", owner: false },
  ],
  invites: [],
};

// The sample's memory of dismissed access lines; the live app keeps it server side.
const seenGrants = new Set<string>();

export function createFixtureBusinessDataSource(
  { accounts: start, inbox, receiptReading }: FixtureOptions = {},
): BusinessDataSource & {
  saveReview: (
    id: string,
    version: number,
    fields: Partial<ReceiptReviewFields>,
  ) => Promise<ReceiptDetail>;
} {
  const accounts: BusinessAccount[] = start === "none" ? [] : [...ACCOUNTS];
  const sampleEmails = inbox === "empty" ? [] : SAMPLE_EMAILS;
  const { createReceiptDraft, createRecordDraft, ...dossierSource } = createDossierFixtures(ACCOUNTS);
  // Each read sample row has a draft of its own, so its review opens.
  let receipts = inbox === "empty" ? [] : seedReceipts().map(({ confirmableGap, stated, savedDeclaration, ...item }) => {
    if (!item.bandeja_group) return item;
    const fiscal = item.sin_comprobante ? undefined : {
      rnc: item.bandeja_group.reason === "missing_rnc" ? null : "199990021",
      ncf: item.fiscal_value ? `${SAMPLE_NCF_TYPE}${item.id.length.toString().padStart(8, "0")}` : null,
      itbis: item.evidence?.tax ?? null,
    };
    return { ...item, draft_id: createReceiptDraft(item, { fiscal, confirmable: confirmableGap, savedDeclaration, stated: { net_amount: NO_TAX_SUBTOTAL(item.amount), ...(fiscal?.ncf ? { comprobante_type: SAMPLE_NCF_TYPE } : {}), ...stated } }) };
  });
  if (inbox !== "empty") void dossierSource.captureNote({ text: "Pagué 800 en efectivo por transporte.\nFue el viaje para recoger los materiales del negocio." }, "sample-note");
  // Each saved sample gasto has the approved draft that recorded it, as on the server, so it opens its dossier.
  let expenses: BusinessExpense[] = seedExpenses().map((expense) => ({ ...expense, draft_id: createRecordDraft(expense, receipts.find((item) => item.id === expense.receipt_id)) }));
  receipts = receipts.map((item) => item.draft_id ? item : { ...item, draft_id: expenses.find((expense) => expense.receipt_id === item.id)?.draft_id ?? null });
  let counter = 0;
  // A synthetic name and RNC for the sample; the RNC is a made-up number.
  let fiscalProfile: FiscalProfile = { name: "Mi negocio", tax_id: { type: "rnc", value: "132764196" }, legal_name: null, can_edit: true };
  const uploads = new Map<string, ReceiptDetail>();

  const find = (id: string) => {
    const found = receipts.find((item) => item.id === id);
    if (!found) throw Object.assign(new Error("not_found"), { status: 404 });
    return found;
  };
  const replace = (next: ReceiptDetail) => {
    receipts = receipts.map((item) => (item.id === next.id ? next : item));
    return next;
  };
  const required: (keyof ReceiptReviewFields)[] = ["merchant", "occurred_on", "amount", "currency", "account_id"];
  const missing = (fields: ReceiptReviewFields) => required.filter((key) => !fields[key]);
  const unsettled = new Set<string>();
  /** A sample file named with "falla" loses its connection once at 90%, so the retry can be seen. */
  const failedOnce = new Set<string>();
  const search = createFixtureSearch({
    expenses: () => expenses,
    receipts: () => receipts,
    accounts: () => accounts,
    emails: () => sampleEmails.map(({ id, sender, subject, received_at, state }) => ({ id, sender, subject, received_at, state, inbox_group: "bandeja" as const })),
    matches,
    delay,
    injected: injectedWriteError,
  });

  // The sample's stand-in for the server's one count projection: every row
  // the Bandeja lists (never the email itself), notes no receipt carries,
  // and each email that is a row of its own.
  const countsNow = async () => {
    const notes = new Map((await dossierSource.captures(50, "inbox")).items.map((note) => [note.draft_id, note.bandeja_group]));
    return servedCounts(receipts, [...notes.values()], sampleEmails.map((email) => servedEmail(email).standing));
  };

  return {
    mode: "fixture",
    ...dossierSource,
    approveDraft: async (id, version, key, action, options) => {
      const dossier = await dossierSource.approveDraft(id, version, action, options);
      const receipt = receipts.find((item) => item.draft_id === id);
      if (receipt && dossier.approval_result?.status === "recorded") {
        const facts = dossier.facts;
        if (facts.amount.state === "known" && facts.currency.state === "known" && facts.occurred_on.state === "known" && facts.funding.state === "known" && facts.funding.value.kind === "business_account") {
          expenses = [{ id: dossier.approval_result.activity_id, fiscal_known: true, merchant: facts.counterparty.value, amount: facts.amount.value, currency: facts.currency.value, category_id: facts.category_id.value, account_id: facts.funding.value.account_id, occurred_on: facts.occurred_on.value, receipt_id: receipt.id, draft_id: id }, ...expenses];
          replace({ ...receipt, status: "confirmed", expense_id: dossier.approval_result.activity_id });
        }
      }
      void key;
      return { ...dossier, inbox_counts: await countsNow() };
    },
    approveListos: async (items, key) => {
      await delay(600);
      const injected = injectedWriteError();
      if (injected) throw injected;
      const results = items.map(({ draft_id }) => {
        const found = receipts.find((item) => item.draft_id === draft_id);
        if (!found) return { draft_id, outcome: "refused" as const, code: "business_record_not_found" };
        if (found.id === SAMPLE_REFUSED) return { draft_id, outcome: "refused" as const, code: "duplicate_comprobante", existing_record_id: "exp-gas" };
        if (found.id === SAMPLE_UNSETTLED && !unsettled.has(key)) {
          unsettled.add(key);
          return { draft_id, outcome: "outcome_unknown" as const, code: "business_recording_unsettled" };
        }
        const expenseId = `exp-${found.id}`;
        expenses = [{ id: expenseId, fiscal_known: true, merchant: found.merchant, amount: found.amount ?? "0", currency: found.currency ?? "DOP", category_id: found.category_id, account_id: found.account_id, occurred_on: found.occurred_on ?? dayOnly(daysAgo(0)), receipt_id: found.id, draft_id, fiscal_value: found.fiscal_value }, ...expenses];
        replace({ ...found, status: "confirmed", expense_id: expenseId });
        return { draft_id, outcome: "applied" as const, activity_id: expenseId };
      });
      return { results, inbox_counts: await countsNow() };
    },
    ensureSpace: async () => {
      await delay();
      return { id: "fixture-space", name: "Mi negocio" };
    },
    // The sample owner accepted the consent screen long ago.
    consent: async (version) => ({ version, accepted_at: "2026-10-01T12:00:00.000Z" }),
    acceptConsent: async (version) => ({ version, accepted_at: "2026-10-01T12:00:00.000Z" }),
    spaces: async () => {
      await delay();
      return [
        { space_id: "fixture-space", name: "Mi negocio", grant_id: "fixture-grant-own", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve", "manage", "assign_owner", "download", "export"], capabilities: ["read", "prepare", "approve"], access_seen: true, tax_id: fiscalProfile.tax_id },
        { space_id: "fixture-client", name: "Colmado Peña", grant_id: "fixture-grant-client", role: "accountant", business_role: "editor", permissions: ["read", "prepare", "download", "export"], capabilities: ["read", "prepare"], access_seen: seenGrants.has("fixture-grant-client"), tax_id: { type: "cedula", value: "40238172650" } },
      ];
    },
    markAccessSeen: async (grantId: string) => {
      await delay();
      seenGrants.add(grantId);
    },
    workspace: async () => {
      await delay();
      return {
        country: "DO",
        currency: "DOP",
        records_default_currency: "DOP",
        accounts: [...accounts],
        currencies: [...new Set(accounts.map((item) => item.currency))].sort(),
        invoicing_available: false,
        // The server's default: Por cobrar and Por pagar are off.
        settlement_available: false,
        // The server's default: a typed note starts no draft.
        typed_notes_available: false,
        // The server's default: no two files are joined as one receipt.
        receipt_parts_available: false,
        receiving_channels: { email: { available: true }, whatsapp: { available: true, linked: true, last4: "4821" } },
        receipt_limits: sampleReceiptLimits,
        receipt_reading: receiptReading ? fixtureReceiptReading(receiptReading) : null,
      };
    },
    overview: async (from, end) => {
      await delay();
      const today = new Date().toISOString().slice(0, 10);
      const to = end ?? today;
      const inPeriod = expenses.filter(
        (item) => item.occurred_on >= from && item.occurred_on <= to,
      );
      const byCurrency = new Map<string, { amount: number; count: number }>();
      for (const item of inPeriod) {
        const current = byCurrency.get(item.currency) ?? { amount: 0, count: 0 };
        byCurrency.set(item.currency, {
          amount: current.amount + Number(item.amount),
          count: current.count + 1,
        });
      }
      const sum = (items: typeof inPeriod) => {
        const by = new Map<string, { amount: number; count: number }>();
        for (const item of items) {
          const current = by.get(item.currency) ?? { amount: 0, count: 0 };
          by.set(item.currency, { amount: current.amount + Number(item.amount), count: current.count + 1 });
        }
        return [...by.entries()].map(([currency, total]) => ({ currency, amount: total.amount.toFixed(2), count: total.count }));
      };
      const real = inPeriod.filter((item) => !item.personal);
      return {
        from,
        to,
        today,
        totals: sum(real),
        fiscal_totals: sum(real.filter((item) => item.fiscal_value)),
        without_fiscal_totals: sum(real.filter((item) => !item.fiscal_value)),
        outside_period_count: expenses.length - inPeriod.length,
        outside_period_latest_on: expenses.filter((item) => !inPeriod.includes(item)).map((item) => item.occurred_on).sort().at(-1) ?? null,
        last_received_at: receipts[0]?.received_at ?? null,
        last_confirmed_at: daysAgo(6),
      };
    },
    receipts: async (view) => {
      await delay();
      return (view === "all"
        ? receipts
        : receipts.filter((item) => item.status !== "confirmed" && item.status !== "dismissed")).map(served);
    },
    receiptPage: async (view) => {
      await delay();
      // The full list alone, so the Bandeja's own states show inside a working Business.
      if (view === "all" && inbox === "loading") await new Promise(() => {});
      if (view === "all" && inbox === "failed") throw Object.assign(new Error("Sample server failure"), { status: 503, code: "business_unavailable", requestId: "sample-ref-7f3a9c21" });
      const items = view === "all" ? receipts : receipts.filter((item) => item.status !== "confirmed" && item.status !== "dismissed");
      return { items: items.map(served), activity: await countsNow() };
    },
    receipt: async (id) => {
      await delay();
      return served(find(id));
    },
    markReceiptRead: async (id, cursor) => {
      await delay(120);
      const item = find(id);
      const activity = { ...projectActivity(item), unread: false, completion_cursor: cursor };
      replace({ ...item, activity });
      return activity;
    },
    markPersonal: async (id, version, personal) => {
      await delay();
      // The preview acts as the owner: the owner's own mark names nobody else.
      for (const item of receipts) if (item.id === id || item.draft_id === id) replace({ ...item, personal, personal_marked_by: null });
      for (const item of expenses) if (item.receipt_id === id || item.draft_id === id) Object.assign(item, { personal, personal_marked_by: null });
      void version;
      return { ...await dossierSource.dossier(id), personal, personal_marked_by: null };
    },
    decideFiscalInclusion: async (id, version, include) => {
      await delay();
      for (const item of receipts) if (item.id === id || item.draft_id === id) replace({ ...item, include_606: include });
      for (const item of expenses) if (item.receipt_id === id || item.draft_id === id) item.include_606 = include;
      void version;
      return dossierSource.dossier(id);
    },
    receiptSource: async (id) => {
      await delay(120);
      return sampleReceiptImage(find(id));
    },
    expense: async (id) => {
      await delay();
      const found = expenses.find((item) => item.id === id) ?? SAMPLE_VENTAS.find((item) => item.id === id);
      if (!found) throw Object.assign(new Error("expense_not_found"), { status: 404, code: "expense_not_found" });
      return { ...found, recorded_at: `${found.occurred_on}T15:00:00Z`, revision: 1 };
    },
    expenses: async (from, end) => {
      await delay();
      const to = end ?? new Date().toISOString().slice(0, 10);
      return expenses
        .filter((item) => item.occurred_on >= from && item.occurred_on <= to)
        .sort((a, b) => b.occurred_on.localeCompare(a.occurred_on));
    },
    uploadReceipt: async (file, consentToPrepare, key, documentType, onProgress) => {
      const failOnce = /falla/i.test(file.name) && !failedOnce.has(key);
      const steps = 12;
      for (let step = 1; step <= steps; step += 1) {
        await delay(Math.min(400, 120 + file.size / 40_000));
        onProgress?.(Math.round((file.size * step) / steps), file.size);
        if (failOnce && step >= Math.round(steps * 0.9)) {
          failedOnce.add(key);
          throw new TypeError("Sample connection lost at 90%");
        }
      }
      const earlier = uploads.get(key);
      if (earlier) return served(earlier);
      counter += 1;
      const created = receipt({
        id: `rcpt-new-${counter}`,
        title: file.name,
        sent_by: member("sample-lucia", "Lucía"),
        status: consentToPrepare ? "queued" : "saved",
        filename: file.name,
        media_type: file.type,
        preview_media_type: sampleReceiptLimits.media_types.includes(file.type) ? "image/jpeg" : null,
        size_bytes: file.size,
        received_at: new Date().toISOString(),
        preparable: !consentToPrepare,
        enterable: !consentToPrepare,
        version: 0,
        missing_fields: UNREAD,
        // The sample reads a sale from a file named "venta"; a picked type always wins.
        document_type: documentType ?? (/venta/i.test(file.name) ? "venta" : "recibo"),
        ...(documentType ? {} : { document_type_detected: true }),
        document_type_editable: true,
      });
      receipts = [created, ...receipts];
      uploads.set(key, created);
      return served(created);
    },
    rebindReceipt: async (id) => {
      await delay();
      return served(find(id));
    },
    prepareReceipt: async (id) => {
      await delay();
      const current = find(id);
      if (!current.preparable) {
        throw Object.assign(new Error("document_busy"), { status: 409, code: "document_busy" });
      }
      return served(replace({ ...current, status: "queued", error_code: null, attention: null, preparable: false, enterable: false, read_pending: true }));
    },
    saveReview: async (id, version, fields) => {
      await delay();
      const current = find(id);
      if (current.version !== version) {
        throw Object.assign(new Error("stale_version"), { status: 409, code: "stale_version" });
      }
      const merged = { ...current, ...fields };
      const injected = injectedWriteError();
      if (injected) throw injected;
      const entered = current.enterable
        ? { status: "review_ready" as const, fiscal_known: true, error_code: null, attention: null, preparable: false, enterable: false }
        : {};
      const reviewed: ReceiptDetail = {
        ...merged,
        ...entered,
        version: current.version + 1,
        missing_fields: missing(merged),
      };
      return served(replace({ ...reviewed, draft_id: createReceiptDraft(reviewed, { by: "person" }) }));
    },
    confirmReceipt: async (id, version) => {
      await delay(400);
      const current = find(id);
      if (current.expense_id) return served(current);
      if (current.version !== version) {
        throw Object.assign(new Error("stale_version"), { status: 409, code: "stale_version" });
      }
      if (current.missing_fields.length > 0 || current.currency === null) {
        throw Object.assign(new Error("missing_fields"), { status: 422, code: "missing_fields" });
      }
      const account = accounts.find((item) => item.id === current.account_id);
      if (account && account.currency !== current.currency) {
        throw Object.assign(new Error("currency_mismatch"), { status: 422, code: "currency_mismatch" });
      }
      const expenseId = `exp-${id}`;
      expenses = [
        {
          id: expenseId,
          merchant: current.merchant,
          amount: current.amount ?? "0",
          currency: current.currency,
          category_id: current.category_id,
          account_id: current.account_id ?? "acct-ops",
          occurred_on: current.occurred_on ?? dayOnly(new Date().toISOString()),
          receipt_id: id,
        },
        ...expenses,
      ];
      return served(replace({ ...current, status: "confirmed", expense_id: expenseId }));
    },
    ...search,
    searchActivity: async (query) => {
      await delay();
      return { items: sampleActivityFeed().filter((item) => matches(query, [item.actor?.display_name, item.object?.label].join(" "))), next_cursor: null };
    },
    setup: async () => {
      await delay();
      return sampleSetup();
    },
    emailIntake: async () => {
      await delay();
      return { enabled: true, receiving_address: "recibos-7f3a9c21@recibos.cuadrao.example" };
    },
    fiscalProfile: async () => {
      await delay();
      return structuredClone(fiscalProfile);
    },
    saveFiscalProfile: async (input) => {
      await delay();
      fiscalProfile = { ...fiscalProfile, name: input.name || fiscalProfile.name, tax_id: input.tax_id ? wholeTaxId(input.tax_id.value) : null };
      return { ...structuredClone(fiscalProfile), retyped_drafts: 0 };
    },
    createEmailAddress: async () => {
      await delay();
      return { enabled: true, receiving_address: "recibos-7f3a9c21@recibos.cuadrao.example" };
    },
    emailDeliveries: async () => {
      await delay();
      return sampleEmails.map((item) => {
        const { text_body, ...delivery } = item;
        void text_body;
        return servedEmail(delivery);
      });
    },
    emailDelivery: async (id) => {
      await delay();
      const found = SAMPLE_EMAILS.find((item) => item.id === id);
      if (!found) throw Object.assign(new Error("not_found"), { status: 404 });
      return servedEmail(found);
    },
    retryEmailDelivery: async (id) => {
      await delay();
      return { id };
    },
    access: async () => {
      await delay();
      return { grants: [...access.grants], invites: [...access.invites] };
    },
    giveAccess: async (email) => {
      await delay();
      const address = email.trim().toLowerCase();
      if (!address.includes("@")) throw Object.assign(new Error("invalid_email"), { status: 422 });
      if (!access.invites.some((item) => item.email === address) && !access.grants.some((item) => item.email === address)) {
        const now = new Date();
        access.invites.push({ id: `inv-${access.invites.length + 1}`, email: address, created_at: now.toISOString(), expires_at: new Date(now.getTime() + 7 * 86_400_000).toISOString(), state: "pending" });
      }
      return { grants: [...access.grants], invites: [...access.invites] };
    },
    resendAccessInvite: async (id) => {
      await delay();
      const found = access.invites.find((item) => item.id === id);
      if (!found) throw Object.assign(new Error("not_found"), { status: 404 });
      const now = new Date();
      found.created_at = now.toISOString();
      found.expires_at = new Date(now.getTime() + 7 * 86_400_000).toISOString();
      found.state = "pending";
      return { grants: [...access.grants], invites: [...access.invites] };
    },
    revokeAccessGrant: async (id) => {
      await delay();
      const found = access.grants.find((item) => item.id === id);
      if (!found) throw Object.assign(new Error("not_found"), { status: 404 });
      if (found.owner) throw Object.assign(new Error("owner_grant_required"), { status: 409 });
      access.grants = access.grants.filter((item) => item.id !== id);
    },
    revokeAccessInvite: async (id) => {
      await delay();
      access.invites = access.invites.filter((item) => item.id !== id);
    },
  };
}

/**
 * The emails the sample received: the ferretería's and the colmado's each
 * saved a receipt, the gas station's is still being read, the boletín's zip
 * could not be saved, and the farmacia's hit an inactive address and can be retried.
 */
const sampleSaved = (id: string, subject: string, sender: string, filename: string, documentId: string, minutes: number) => ({
  id,
  state: "captured" as const,
  received_at: new Date(Date.now() - minutes * 60_000).toISOString(),
  updated_at: new Date(Date.now() - minutes * 60_000).toISOString(),
  original_document_id: null,
  retryable: false,
  subject,
  sender,
  sent_at: null,
  error_code: null,
  text_body: "Adjuntamos la factura.",
  parts: [{ id: "1.2", filename, media_type: "application/pdf", state: "captured" as const, document_id: documentId, error_code: null, repeat_of_delivery_id: null }],
});

const SAMPLE_EMAILS = [
  sampleSaved("email-imprenta", "Factura 1182", "facturas@imprentacaribe.example", "factura-1182.pdf", "rcpt-listo-imprenta", 180),
  sampleSaved("email-repuestos", "Factura 0931", "ventas@repuestoselcibao.example", "repuestos-0931.pdf", "rcpt-listo-repuestos", 540),
  sampleSaved("email-nube", "Invoice October", "billing@serviciosnube.example", "nube-oct.pdf", "rcpt-usd", 1920),
  sampleSaved("email-nueva", "Su factura", "ventas@papelerianueva.example", "papeleria-nueva.pdf", "rcpt-remitente", 2040),
  {
    id: "email-ferreteria",
    state: "captured" as const,
    received_at: new Date(Date.now() - 50 * 60_000).toISOString(),
    updated_at: new Date(Date.now() - 49 * 60_000).toISOString(),
    original_document_id: "rcpt-saved",
    retryable: false,
    subject: "Factura 0041 Ferretería La Esquina",
    sender: "ventas@ferreterialaesquina.example",
    sent_at: null,
    error_code: null,
    text_body: "Buenas tardes, adjunto la factura de hoy. Gracias por su compra.",
    parts: [
      { id: "1.2", filename: "IMG_2214.jpg", media_type: "image/jpeg", state: "captured" as const, document_id: "rcpt-ferreteria", error_code: null, repeat_of_delivery_id: null },
    ],
  },
  {
    id: "email-boletin",
    state: "rejected" as const,
    received_at: new Date(Date.now() - 26 * 3_600_000).toISOString(),
    updated_at: new Date(Date.now() - 26 * 3_600_000).toISOString(),
    original_document_id: null,
    retryable: false,
    subject: "Boletín semanal",
    sender: "noticias@proveedor.example",
    sent_at: null,
    error_code: "email_parts_rejected",
    text_body: null,
    parts: [
      { id: "1.2", filename: "boletin.zip", media_type: "application/zip", state: "rejected" as const, document_id: null, error_code: "unsupported_media_type" },
    ],
  },
  {
    id: "email-colmado",
    state: "captured" as const,
    received_at: daysAgo(3),
    updated_at: daysAgo(3),
    original_document_id: null,
    retryable: false,
    subject: "Factura del colmado",
    sender: "ventas@colmadoelprimo.example",
    sent_at: null,
    error_code: null,
    text_body: "Saludos, le enviamos la factura de la compra de esta semana.",
    parts: [
      { id: "1.2", filename: "colmado-oct.jpg", media_type: "image/jpeg", state: "captured" as const, document_id: "rcpt-ambiguous", error_code: null, repeat_of_delivery_id: null },
    ],
  },
  {
    id: "email-estacion",
    state: "processing" as const,
    received_at: new Date(Date.now() - 4 * 60_000).toISOString(),
    updated_at: new Date(Date.now() - 4 * 60_000).toISOString(),
    original_document_id: null,
    retryable: false,
    subject: "Recibo de combustible",
    sender: "facturas@estacion.example",
    sent_at: null,
    error_code: null,
    text_body: "Adjuntamos su recibo de combustible.",
    parts: [
      { id: "1.2", filename: "combustible.pdf", media_type: "application/pdf", state: "pending" as const, document_id: null, error_code: null },
    ],
  },
  {
    id: "email-farmacia",
    state: "rejected" as const,
    received_at: daysAgo(4),
    updated_at: daysAgo(4),
    original_document_id: null,
    retryable: true,
    subject: "Factura Farmacia Carol",
    sender: "facturas@farmaciacarol.example",
    sent_at: null,
    error_code: "email_route_unavailable",
    text_body: "Le remitimos la factura de su compra.",
    parts: [
      { id: "1.2", filename: "factura-farmacia.pdf", media_type: "application/pdf", state: "rejected" as const, document_id: null, error_code: null },
    ],
  },
];
