import type { BusinessAccount, BusinessApprovalOptions, BusinessCapture, BusinessCaptureInput, BusinessExpense, ReceiptDetail } from "@/lib/business-api";
import { LISTO_GAPS, factsRevision, type BusinessActor, type BusinessApprovalAction, type BusinessDossier, type BusinessDraftRevision, type BusinessFact, type BusinessFactPatch, type BusinessFacts, type BusinessFunding, type BusinessMontosReview, type EditableDossierField, type ListoGap, type RefundCandidate } from "@/lib/business-dossier";
import type { DgiiDeclaration, DgiiField, DgiiFields, DgiiReview, PurchaseChoice, SuggestedField, SuggestionSources } from "@/lib/business-dgii";
import { noteGroup } from "./fixture-server-rules";

const SUGGESTED: readonly SuggestedField[] = ["category", "payment_method"];
/** A 606 answer still to give: none saved, or a tipo de gasto nobody confirmed. */
const blankAnswer = (dgii: DgiiDeclaration | null | undefined, field: SuggestedField) => !dgii?.[field] || (field === "category" && dgii.category_suggested === true);
/** A person's write keeps a suggestion's source only beside an answer it left as it was. */
function keptSources(before: DgiiDeclaration | null | undefined, after: DgiiDeclaration): DgiiDeclaration {
  const kept: SuggestionSources = Object.fromEntries(SUGGESTED.flatMap((field) => before?.suggestion_sources?.[field] && after[field] === before[field] ? [[field, before.suggestion_sources[field]]] : []));
  const next: DgiiDeclaration = { ...after };
  delete next.suggestion_sources;
  return Object.keys(kept).length ? { ...next, suggestion_sources: kept } : next;
}

/**
 * Where a sample record stands in the Bandeja, as the server states it: its
 * label, every reason it is not in Listos, and the ones a person may accept
 * over. Each record is given its standing. The sample copies no rule of
 * `bandeja_group.py`: a write that would change a real record's reasons leaves
 * a sample's as they were, and only an approval, which the sample answers
 * itself, states the accepted one.
 */
type Standing = Required<Pick<BusinessDossier, "bandeja_group" | "listo_gaps" | "confirmable" | "missing" | "reasons">>;
const LISTO: Standing = { bandeja_group: { group: "listo", reason: null, label: "ready" }, listo_gaps: [], confirmable: [], missing: [], reasons: {} };
const ACCEPTED: Standing = { bandeja_group: { group: null, reason: null, label: "accepted" }, listo_gaps: [], confirmable: [], missing: [], reasons: {} };
const blocked = { field: null, words: "business.dossier.placeholder.gap.blocked.title" };
const missingAmount = { field: "amount", words: "business.dossier.gap.missing_amount.title" };
const sinComprobante = { sin_comprobante: { field: "ncf", words: "business.dossier.placeholder.gap.sin_comprobante.title" } };
const receiptReasons: Readonly<Record<string, Standing["reasons"]>> = {
  "rcpt-ferreteria": sinComprobante,
  "rcpt-papeleria": sinComprobante,
  "rcpt-falta-rnc": { missing_rnc: { field: "rnc", words: "business.transactions.layout.workflow.missing.missing_rnc" } },
  "rcpt-falta-ncf": { missing_ncf: { field: "ncf", words: "business.transactions.layout.workflow.missing.missing_ncf" } },
  "rcpt-remitente": { unverified_sender: { field: null, words: "business.dossier.placeholder.gap.unverified_sender.title" } },
};
const attention = (gaps: readonly ListoGap[], reasons: Standing["reasons"], confirmable: readonly ListoGap[] = []): Standing => ({ missing: [], reasons, bandeja_group: { group: "attention", reason: gaps[0], label: "needs_attention" }, listo_gaps: [...gaps], confirmable: [...confirmable] });
/** The stand-in records that are not in Listos, each with the reasons the server would state for it. */
const STAND_IN_STANDING: Partial<Record<string, Standing>> = {
  unknown: attention(["blocked"], { blocked }),
  unknownAmount: attention(["missing_amount", "blocked"], { missing_amount: missingAmount, blocked }),
  income: attention(["blocked"], { blocked }),
  unknownKind: attention(["blocked"], { blocked }),
};

/**
 * What the server states for a regular purchase whose amounts it has not
 * checked: no note, no comprobante type, a 606 that lists it, and Tipo de ID
 * follows the RNC. Each sample record states these fields as the server would
 * for it. No write here works one out.
 */
const STATED_PURCHASE: Required<Pick<BusinessDossier, "amounts_check" | "note_kind" | "comprobante_type" | "kept_off_606" | "source_owned_fields">> = { amounts_check: { state: "unchecked" }, note_kind: null, comprobante_type: null, kept_off_606: false, source_owned_fields: ["id_type"] };
/** The comprobante type of every sample NCF, and so of the number each one starts with. */
export const SAMPLE_NCF_TYPE = "B01";
/** What the server states for a sample receipt's draft, given whole by the sample's data. */
export type StatedDraft = Partial<Pick<BusinessDossier, "net_amount" | "amounts_check" | "dgii" | "inheritance" | "dgii_calculated" | "declaration_suggestions" | "review_flags" | "comprobante_type">>;

export const dossierFixtureIds = {
  unknown: "10000000-0000-4000-8000-000000000001",
  ready: "10000000-0000-4000-8000-000000000002",
  readOnly: "10000000-0000-4000-8000-000000000003",
  stale: "10000000-0000-4000-8000-000000000004",
  denied: "10000000-0000-4000-8000-000000000005",
  outcomeUnknown: "10000000-0000-4000-8000-000000000006",
  unknownAmount: "10000000-0000-4000-8000-000000000007",
  income: "10000000-0000-4000-8000-000000000008",
  unprepared: "10000000-0000-4000-8000-000000000009",
  unknownKind: "10000000-0000-4000-8000-000000000010",
  fiscal: "10000000-0000-4000-8000-000000000011",
  proposal: "10000000-0000-4000-8000-000000000012",
  saveUnknown: "10000000-0000-4000-8000-000000000013",
  saveConcurrent: "10000000-0000-4000-8000-000000000014",
  recordedThenMarked: "10000000-0000-4000-8000-000000000015",
  /** The fiscal record with its date missing: something blocks approval. */
  fiscalBlocked: "10000000-0000-4000-8000-000000000016",
  /** The fiscal record with every save refused, so the failed state can be seen. */
  saveRefused: "10000000-0000-4000-8000-000000000017",
  /** The fiscal record with a receipt image as its original. */
  fiscalAttached: "10000000-0000-4000-8000-000000000018",
  /** The fiscal record whose e-CF file does not add up to its total. */
  totalsOff: "10000000-0000-4000-8000-000000000019",
  /** The fiscal record with both owner choices saved, so Historial shows their labels. */
  fiscalDeclared: "10000000-0000-4000-8000-000000000020",
  /** A record with no NCF or e-CF and no answer yet: it can be marked Sin recibo. */
  noNumber: "10000000-0000-4000-8000-000000000021",
  /** The fiscal record with no currency: its amount cannot be shown as money and approval waits for it. */
  noCurrency: "10000000-0000-4000-8000-000000000022",
  /** A Personal purchase on a consumer comprobante (B02): the 606 never lists it, so it has no 606 answers and no 606 question. */
  consumer: "10000000-0000-4000-8000-000000000023",
} as const;

export const EXPENSE_TYPES: Record<string, string> = { "01": "Gastos de personal", "02": "Gastos por trabajos, suministros y servicios", "03": "Arrendamientos", "04": "Gastos de activos fijo", "05": "Gastos de representación", "06": "Otras deducciones admitidas", "07": "Gastos financieros", "08": "Gastos extraordinarios", "09": "Compras y gastos que formarán parte del costo de venta", "10": "Adquisiciones de activos", "11": "Gastos de seguros" };
export const PAYMENT_FORMS: Record<string, string> = { "01": "Efectivo", "02": "Cheques/transferencias/depósito", "03": "Tarjeta crédito/débito", "04": "Compra a crédito", "05": "Permuta", "06": "Nota de crédito", "07": "Mixto" };
const sampleField = (name: string, label: string, kind: DgiiField["kind"] = "money", options: string[] = [], labels: Record<string, string> = {}): DgiiField => ({ name, label, kind, options, labels });
const SAMPLE_DGII_FIELDS: DgiiFields = {
  "606": [
    sampleField("rnc", "RNC o Cédula", "text"), sampleField("id_type", "Tipo Id", "select", ["1", "2"]),
    sampleField("category", "Tipo Bienes y Servicios Comprados", "select", Object.keys(EXPENSE_TYPES).sort(), EXPENSE_TYPES),
    sampleField("ncf", "NCF", "text"), sampleField("modified_ncf", "NCF ó Documento Modificado", "text"), sampleField("paid_on", "Fecha Pago", "date"),
    sampleField("services_amount", "Monto Facturado en Servicios"), sampleField("goods_amount", "Monto Facturado en Bienes"), sampleField("itbis", "ITBIS Facturado"),
    sampleField("itbis_withheld", "ITBIS Retenido"), sampleField("itbis_proportionality", "ITBIS sujeto a Proporcionalidad (Art. 349)"), sampleField("itbis_cost", "ITBIS llevado al Costo"), sampleField("itbis_perceived", "ITBIS percibido en compras"),
    sampleField("income_withholding_type", "Tipo de Retención en ISR", "select", ["01", "02", "03", "04", "05", "06", "07", "08", "09"]), sampleField("income_withheld", "Monto Retención Renta"), sampleField("income_perceived", "ISR Percibido en compras"),
    sampleField("selective_tax", "Impuesto Selectivo al Consumo"), sampleField("other_taxes", "Otros Impuesto/Tasas"), sampleField("legal_tip", "Monto Propina Legal"),
    sampleField("payment_method", "Forma de Pago", "select", Object.keys(PAYMENT_FORMS).sort(), PAYMENT_FORMS),
  ],
  "607": [
    sampleField("rnc", "RNC/Cédula o Pasaporte", "text"), sampleField("id_type", "Tipo Identificación", "select", ["1", "2", "3"]), sampleField("ncf", "Número Comprobante Fiscal", "text"), sampleField("modified_ncf", "Número Comprobante Fiscal Modificado", "text"),
    sampleField("income_type", "Tipo de Ingreso", "select", ["1", "2", "3", "4", "5", "6"]), sampleField("withheld_on", "Fecha de Retención", "date"), sampleField("billed_amount", "Monto Facturado"), sampleField("itbis", "ITBIS Facturado"),
    sampleField("itbis_withheld_by_third_parties", "ITBIS Retenido por Terceros"), sampleField("itbis_perceived", "ITBIS Percibido"), sampleField("income_withheld_by_third_parties", "Retención Renta por Terceros"), sampleField("income_perceived", "ISR Percibido"),
    sampleField("selective_tax", "Impuesto Selectivo al Consumo"), sampleField("other_taxes", "Otros Impuestos/Tasas"), sampleField("legal_tip", "Monto Propina Legal"),
    sampleField("cash", "Efectivo"), sampleField("bank", "Cheque/ Transferencia/ Depósito"), sampleField("card", "Tarjeta Débito/Crédito"), sampleField("credit", "Venta a Crédito"), sampleField("gift", "Bonos o Certificados de Regalo"), sampleField("barter", "Permuta"), sampleField("other_payment", "Otras Formas de Ventas"),
  ],
};
/** The buckets of a sale's payment split, as the server's 607 names them. */
const SALE_PAYMENT_FORMS = ["cash", "bank", "card", "credit", "gift", "barter", "other_payment"] as const;
const blank607 = (): DgiiDeclaration => ({ ...Object.fromEntries(SAMPLE_DGII_FIELDS["607"].filter(({ name }) => !["rnc", "ncf", "itbis"].includes(name)).map(({ name }) => [name, null])), form: "607" });
const printedIdentifier = (value: string | null) => value === null ? null : value.trim().replace(/(?<=[0-9])[-\s]+(?=[0-9])/g, "").toUpperCase();

const sourceId = "20000000-0000-4000-8000-000000000001";
const reviewSourceId = "20000000-0000-4000-8000-000000000002";
const actor: BusinessActor = {
  actor_id: "30000000-0000-4000-8000-000000000001",
  actor_kind: "member",
  display_name: "Ana Peña",
  shown_as: "name",
  grant_id: "40000000-0000-4000-8000-000000000001",
  issuer_id: "30000000-0000-4000-8000-000000000002",
  issuer_display_name: "Lucía Mateo",
  issuer_shown_as: "name",
};
const unknown = <T>(): BusinessFact<T> => ({ state: "unknown", value: null, origin: null, verified: false, source_ids: [] });
const known = <T>(value: T): Extract<BusinessFact<T>, { state: "known" }> => ({ state: "known", value, origin: "owner_stated", verified: false, source_ids: [sourceId] });

function receiptOrigin({ channel, sent_by, received_at, filename, size_bytes }: ReceiptDetail): NonNullable<BusinessDossier["origin"]> {
  return { channel, sent_by: sent_by ?? null, received_at, filename, size_bytes };
}

export function createDossierFixtures(accounts: BusinessAccount[]) {
  const currency: BusinessFacts["currency"] = { state: "known", value: "DOP", origin: "default", verified: false, source_ids: [] };
  const facts: BusinessFacts = {
    kind: known("expense"),
    amount: known("3450.00"),
    currency,
    occurred_on: known("2026-10-09"),
    counterparty: known("Ferretería La Esquina"),
    funding: unknown(),
    business_share: known({ kind: "all" }),
    receipt_state: known("no_receipt"),
    category_id: known("other"),
    fiscal: null,
  };
  const messageOrigin = { channel: "whatsapp" as const, sent_by: null, received_at: "2026-10-10T14:20:00Z", filename: null, size_bytes: null };
  const dossiers = new Map<string, BusinessDossier>();
  for (const [name, id] of Object.entries(dossierFixtureIds)) {
    const ready = name !== "unknown" && name !== "unknownAmount";
    const current: BusinessFacts = { ...facts, category_id: { ...known("other"), origin: "member_set", source_ids: [reviewSourceId] }, funding: ready ? { ...known({ kind: "business_account", account_id: accounts[0].id }), origin: "member_set", source_ids: [reviewSourceId] } : unknown(), amount: name === "unknownAmount" ? unknown() : facts.amount, kind: name === "unknownKind" ? unknown() : name === "income" ? known("income") : facts.kind };
    dossiers.set(id, {
      draft_id: id,
      title: "Ferretería La Esquina", retained_source_ids: [], original_connection_id: null, origin: messageOrigin,
      // The server's reading: every sample record has read facts.
      fiscal_known: true,
      space_id: "50000000-0000-4000-8000-000000000001",
      space_name: "Taller Lucía · negocio de muestra",
      accounts,
      version: 2,
      review_state: "open",
      facts: current,
      sources: [{ id: sourceId, kind: "message", channel: "whatsapp", received_at: "2026-10-10T14:20:00Z", text: "Ayer compré pintura y brochas para el taller en Ferretería La Esquina. Fueron 3,450. No tengo recibo." }, { id: reviewSourceId, kind: "web_action", channel: "web", received_at: "2026-10-10T14:25:00Z", text: JSON.stringify({ version: 1, facts: { category_id: { state: "known", value: "other" }, ...(ready ? { funding: { state: "known", value: { kind: "business_account", account_id: accounts[0].id } } } : {}) } }) }],
      questions: ready ? [] : [{ id: "60000000-0000-4000-8000-000000000001", draft_id: id, field: "funding", asked_of: "accountant", channel: "web", state: "open", prompt: "¿Cómo se pagó?", allowed_answers: ["known", "owner_does_not_know"], answer_source_id: null, created_at: "2026-10-10T14:22:00Z" }],
      history: [{ draft_id: id, version: 1, actor: { ...actor, actor_kind: "owner_via_agent", display_name: "Lucía Mateo vía Cuadrao" }, before: null, after: facts, source_ids: [sourceId], turn_key: null, created_at: "2026-10-10T14:21:00Z" }, { draft_id: id, version: 2, actor, before: facts, after: current, source_ids: [reviewSourceId], turn_key: null, created_at: "2026-10-10T14:25:00Z" }],
      capabilities: name === "readOnly" ? ["read"] : ["read", "prepare", "approve"],
      blockers: ready ? name === "unknownKind" ? [{ code: "missing_fields", field: "kind" }] : name === "income" ? [{ code: "unsupported_kind", field: "kind" }] : [] : [{ code: "unknown_funding", field: "funding" }, ...(name === "unknownAmount" ? [{ code: "missing_fields", field: "amount" as const }] : [])],
      approval_available: ready && name !== "readOnly" && name !== "income" && name !== "unknownKind",
      approval_result: null,
      ...STATED_PURCHASE,
      ...(STAND_IN_STANDING[name] ?? LISTO),
    });
  }
  const fiscalDossier = dossiers.get(dossierFixtureIds.fiscal)!;
  const fiscalBefore: BusinessFacts = { ...fiscalDossier.facts, receipt_state: known("fiscal_receipt"), fiscal: { rnc: unknown(), ncf: known("B0100000098"), ecf: unknown(), itbis: known("100.01") } };
  // The e-CF fixture carries a DGII QR: the RNC came from it; the merchant is the read's suggestion, not yet confirmed.
  const fiscalAfter: BusinessFacts = { ...fiscalBefore, counterparty: { ...known("Ferretería La Esquina"), origin: "extracted" }, fiscal: { rnc: { ...known("131999888"), origin: "qr_decoded" }, ncf: known("B0100000099"), ecf: { state: "owner_does_not_know", value: null, origin: "owner_stated", verified: false, source_ids: [sourceId] }, itbis: { state: "known", value: "526.27", origin: "matched", verified: true, source_ids: [sourceId] } } };
  const fiscalChecks: BusinessDossier["ecf_checks"] = { encf: "E310000000777", tipo_ecf: "31", checked_at: "2026-10-10T14:25:00Z", checks: [
    { name: "signature_integrity", state: "verified", code: null, detail: {} },
    { name: "totals_arithmetic", state: "verified", code: null, detail: { monto_total: "33254.91", sum_of_parts: "33254.91" } },
    { name: "read_matches_xml", state: "failed", code: "read_differs", detail: { itbis: "read=526.27 xml=526.72" } },
    { name: "certificate_validity", state: "verified", code: "revocation_not_checked", detail: { signed_at: "09-10-2026 14:05:00", at_signature: "valid", today: "valid", revocation: "not_checked" } },
    { name: "certificate_issuer", state: "not_checked", code: "issuer_not_on_trust_list", detail: { issuer: "Autoridad Ficticia de Prueba" } },
    { name: "subject_rnc", state: "verified", code: null, detail: {} },
    { name: "dgii_accepted", state: "not_checked", code: "network_not_in_tier_a", detail: {} },
    { name: "security_code", state: "not_checked", code: "no_printed_code", detail: { expected: "AbC123" } },
    { name: "qr_present", state: "verified", code: null, detail: { host: "ecf.dgii.gov.do", encf: "E310000000777", rnc_emisor: "131999888" } },
    { name: "qr_matches_read", state: "verified", code: null, detail: {}, read_vs_qr: { rnc: { read: "131999888", qr: "131999888" }, ecf: { read: "E310000000777", qr: "E310000000777" } } },
  ] };
  const fiscalQr: BusinessDossier["dgii_qr"] = { url: "https://ecf.dgii.gov.do/ecf/consultatimbre?RncEmisor=131999888&ENCF=E310000000777&MontoTotal=3450.00&CodigoSeguridad=AbC123", host: "ecf.dgii.gov.do", rnc_emisor: "131999888", encf: "E310000000777", monto_total: "3450.00", codigo_seguridad: "AbC123", fecha_emision: "2026-10-09", fecha_firma: null, rnc_comprador: null };
  dossiers.set(fiscalDossier.draft_id, { ...fiscalDossier, comprobante_type: SAMPLE_NCF_TYPE, net_amount: { amount: "2923.73", source: "calculated" }, amounts_check: { state: "adds_up" }, declaration_suggestions: { category: { value: "02", source: "last_choice" }, payment_method: { value: "03", source: "last_choice" } }, fiscal_value: "ncf", ecf_checks: fiscalChecks, ecf_checks_panel_available: true, dgii_qr: fiscalQr, facts: fiscalAfter, sources: [{ id: sourceId, kind: "message", channel: "whatsapp", received_at: "2026-10-10T14:20:00Z", text: "El RNC es 131999888, el NCF es B0100000099 y el ITBIS es 526.27. No sé el e-CF." }], history: [{ draft_id: fiscalDossier.draft_id, version: 2, actor: { ...actor, actor_kind: "owner_via_agent", display_name: "Lucía Mateo vía Cuadrao" }, before: fiscalBefore, after: fiscalAfter, source_ids: [sourceId], turn_key: null, created_at: "2026-10-10T14:25:00Z" }] });
  const fiscalSample = dossiers.get(fiscalDossier.draft_id)!;
  dossiers.set(dossierFixtureIds.saveRefused, { ...fiscalSample, draft_id: dossierFixtureIds.saveRefused });
  dossiers.set(dossierFixtureIds.fiscalBlocked, { ...fiscalSample, draft_id: dossierFixtureIds.fiscalBlocked, facts: { ...fiscalAfter, occurred_on: unknown() }, blockers: [{ code: "fact_required", field: "occurred_on" }], approval_available: false, ...attention(["missing_date"], { missing_date: { field: "occurred_on", words: "business.transactions.layout.workflow.missing.missing_date" } }) });
  dossiers.set(dossierFixtureIds.noCurrency, { ...fiscalSample, draft_id: dossierFixtureIds.noCurrency, facts: { ...fiscalAfter, currency: unknown() }, blockers: [{ code: "fact_required", field: "currency" }], approval_available: false, ...attention(["missing_currency"], { missing_currency: { field: "currency", words: "business.dossier.placeholder.gap.missing_currency.title" } }) });
  dossiers.set(dossierFixtureIds.fiscalAttached, { ...fiscalSample, draft_id: dossierFixtureIds.fiscalAttached, retained_source_ids: [sourceId], original_connection_id: "rcpt-ferreteria", origin: { ...messageOrigin, filename: "recibo-ferreteria.jpg" }, sources: [{ id: sourceId, kind: "attachment", channel: "whatsapp", received_at: "2026-10-10T14:20:00Z", connection_id: "rcpt-ferreteria", filename: "recibo-ferreteria.jpg", media_type: "image/jpeg", preview_media_type: "image/jpeg" }] });
  dossiers.set(dossierFixtureIds.totalsOff, { ...fiscalSample, draft_id: dossierFixtureIds.totalsOff, ecf_checks: { ...fiscalChecks, checks: fiscalChecks.checks.map((check) => check.name === "totals_arithmetic" ? { ...check, state: "failed" as const, code: "totals_mismatch", detail: { monto_total: "3450.00", sum_of_parts: "3449.00" } } : check) } });
  const declaredSourceId = "20000000-0000-4000-8000-000000000020";
  const declaration: DgiiDeclaration = { form: "606", category: "02", payment_method: "03", id_type: "1", goods_amount: null, services_amount: "2923.73", paid_on: null };
  dossiers.set(dossierFixtureIds.fiscalDeclared, { ...fiscalSample, draft_id: dossierFixtureIds.fiscalDeclared, version: 3, dgii: declaration, history: [...fiscalSample.history, { draft_id: dossierFixtureIds.fiscalDeclared, version: 3, actor, before: fiscalAfter, after: fiscalAfter, before_dgii: null, after_dgii: declaration, source_ids: [declaredSourceId], turn_key: null, created_at: "2026-10-10T14:28:00Z" }] });
  // The server states a consumer purchase's type, keeps it off the 606, offers no 606 answer and asks no 606 question.
  const consumerFacts: BusinessFacts = { ...fiscalAfter, business_share: { state: "known", value: { kind: "none" }, origin: "member_set", verified: true, source_ids: [reviewSourceId] }, fiscal: { ...fiscalAfter.fiscal!, ncf: { ...known("B0200000412"), origin: "extracted" } } };
  dossiers.set(dossierFixtureIds.consumer, { ...fiscalSample, draft_id: dossierFixtureIds.consumer, facts: consumerFacts, sources: [{ id: sourceId, kind: "message", channel: "whatsapp", received_at: "2026-10-10T14:20:00Z", text: "El RNC es 131999888, el NCF es B0200000412 y el ITBIS es 526.27." }], history: [{ ...fiscalSample.history[0], draft_id: dossierFixtureIds.consumer, before: { ...fiscalBefore, fiscal: { ...fiscalBefore.fiscal!, ncf: known("B0200000411") } }, after: consumerFacts }], ecf_checks: null, ecf_checks_panel_available: false, dgii_qr: null, declaration_suggestions: {}, personal: true, fiscal_value: "ncf", fiscal_question_applies: false, comprobante_type: "B02", kept_off_606: true });
  const noNumberSample = dossiers.get(dossierFixtureIds.noNumber)!;
  const unanswered = (side: BusinessFacts): BusinessFacts => ({ ...side, receipt_state: unknown() });
  dossiers.set(noNumberSample.draft_id, { ...noNumberSample, facts: unanswered(noNumberSample.facts), history: noNumberSample.history.map((revision) => ({ ...revision, before: revision.before && unanswered(revision.before), after: unanswered(revision.after) })) });
  const proposalDossier = dossiers.get(dossierFixtureIds.proposal)!;
  dossiers.set(proposalDossier.draft_id, { ...proposalDossier, origin: null, facts: { ...proposalDossier.facts, funding: { ...known({ kind: "business_account", account_id: accounts[0].id }), origin: "extracted" }, category_id: { ...known("other"), origin: "extracted" } }, sources: [{ id: sourceId, kind: "agent_proposal", channel: "web", received_at: "2026-10-10T14:20:00Z", text: "Propuesta: gasto de 3,450 DOP en Ferretería La Esquina para pintura del taller. Revisar antes de aprobar." }], history: [{ ...proposalDossier.history[0], after: { ...proposalDossier.facts, funding: { ...known({ kind: "business_account", account_id: accounts[0].id }), origin: "extracted" }, category_id: { ...known("other"), origin: "extracted" } } }] });
  // Revision 2 approved (the approval took version 3), then Elena marked it Personal: revision 4.
  const marked = dossiers.get(dossierFixtureIds.recordedThenMarked)!;
  const elena: BusinessActor = { ...actor, actor_id: "30000000-0000-4000-8000-000000000003", grant_id: "40000000-0000-4000-8000-000000000003", display_name: "Elena Reyes" };
  const personalSourceId = "20000000-0000-4000-8000-000000000016";
  const personalFacts: BusinessFacts = { ...marked.facts, business_share: { state: "known", value: { kind: "none" }, origin: "member_set", verified: true, source_ids: [personalSourceId] } };
  dossiers.set(marked.draft_id, { ...marked, ...ACCEPTED, version: 4, review_state: "accepted", approval_available: false, personal: true, personal_marked_by: { display_name: elena.display_name, email: null, shown_as: "name" }, facts: personalFacts, sources: [...marked.sources, { id: personalSourceId, kind: "web_action", channel: "web", received_at: "2026-10-10T15:05:00Z", text: JSON.stringify({ version: 3, personal: true }) }], history: [...marked.history, { draft_id: marked.draft_id, version: 4, actor: elena, before: marked.facts, after: personalFacts, source_ids: [personalSourceId], turn_key: null, created_at: "2026-10-10T15:05:00Z" }], approval_result: { status: "recorded", activity_id: "70000000-0000-4000-8000-000000000002", reviewed_version: 2, approved_revision: 2, approved_at: "2026-10-10T14:40:00Z", actor } });
  // The three gates the server serves on a dossier, by the rules its actions enforce. The sample's
  // owner holds approve, so a prepare-holder without it stands in for the accountant.
  const approvalActions: Record<string, BusinessApprovalAction> = { expense: "record_expense", income: "record_income", refund: "record_refund" };
  const refundCandidates = (draft: BusinessDossier): RefundCandidate[] => {
    const { kind, occurred_on: day, currency: money, fiscal } = draft.facts;
    const number = fiscal?.ecf.value ?? fiscal?.ncf.value ?? "";
    const creditNote = /^[BE](04|34)/.test(number);
    if (!(kind.value === "refund" || creditNote) || day.state !== "known" || money.state !== "known") return [];
    const from = new Date(`${day.value}T12:00:00Z`);
    from.setUTCDate(from.getUTCDate() - 30);
    const earliest = from.toISOString().slice(0, 10);
    const rnc = fiscal?.rnc.state === "known" ? fiscal.rnc.value : null;
    return [...dossiers.values()]
      .filter((other) => other.approval_result?.status === "recorded" && other.facts.kind.value === "expense" && other.facts.currency.value === money.value && other.facts.amount.state === "known" && other.facts.occurred_on.state === "known" && other.facts.occurred_on.value >= earliest && other.facts.occurred_on.value <= day.value && (!rnc || other.facts.fiscal?.rnc.value === rnc))
      .sort((a, b) => (b.facts.occurred_on.value ?? "").localeCompare(a.facts.occurred_on.value ?? ""))
      .slice(0, 20)
      .map((other) => ({ id: other.approval_result?.status === "recorded" ? other.approval_result.activity_id : other.draft_id, merchant: other.facts.counterparty.value, occurred_on: other.facts.occurred_on.value ?? "", amount: other.facts.amount.value ?? "", currency: money.value }));
  };
  const factsEditable = (draft: BusinessDossier) => !draft.deleted && draft.capabilities.includes("prepare") && (draft.review_state === "open" || (draft.review_state === "accepted" && draft.capabilities.includes("approve")));
  const declarationEditable = (draft: BusinessDossier) => factsEditable(draft) && draft.facts.kind.value !== "income";
  const editableFields = (draft: BusinessDossier): EditableDossierField[] => {
    if (!factsEditable(draft)) return [];
    const fields: EditableDossierField[] = ["kind", "amount", "occurred_on", "counterparty", "funding", "business_share", "receipt_state", "category_id", "rnc", "fiscal_number", "itbis", "net_amount", "legal_tip", "discount", "document_type", "due_on", "modified_ncf"];
    if (draft.review_state === "open" || (draft.facts.kind.value === "expense" && draft.dgii?.actual_refund === true)) fields.push("actual_refund");
    if (draft.review_state === "open" || draft.facts.funding.value?.kind !== "business_account") fields.push("currency");
    return fields;
  };
  const isSale = (draft: BusinessDossier) => draft.document_type === "venta";
  const paidForms = (draft: BusinessDossier) => SALE_PAYMENT_FORMS.filter((name) => Number(draft.dgii?.[name] ?? 0) > 0);
  const served = (draft: BusinessDossier): Pick<BusinessDossier, "approval_action" | "fiscal_inclusion_available" | "refund_candidates" | "declaration_editable" | "declaration_suggestions" | "payment_split_editable" | "sale_payment"> => ({
    declaration_editable: declarationEditable(draft) && !isSale(draft),
    payment_split_editable: factsEditable(draft) && isSale(draft),
    // The one form a sale was paid in: the only bucket of its split, when it holds the whole total.
    sale_payment: isSale(draft) ? { form: paidForms(draft).length === 1 && draft.facts.amount.state === "known" && Number(draft.dgii?.[paidForms(draft)[0]]) === Number(draft.facts.amount.value) ? paidForms(draft)[0] : null, options: [...SALE_PAYMENT_FORMS] } : null,
    // The server offers a suggestion only for an answer the record lacks.
    // Only on an open expense, whose approval saves it, and only for an answer the record lacks.
    declaration_suggestions: Object.fromEntries(SUGGESTED.map((field) => [field, declarationEditable(draft) && draft.review_state === "open" && draft.facts.kind.value === "expense" && blankAnswer(draft.dgii, field) ? draft.declaration_suggestions?.[field] ?? null : null])),
    approval_action: draft.approval_available && draft.facts.kind.state === "known" ? approvalActions[draft.facts.kind.value] ?? null : null,
    fiscal_inclusion_available: draft.capabilities.includes("prepare") && !draft.capabilities.includes("approve") && (draft.review_state === "open" || draft.review_state === "accepted") && draft.personal === true && Boolean(draft.fiscal_value),
    refund_candidates: refundCandidates(draft),
  });
  const reviewReceipts = new Map<string, { input: string; result: BusinessDossier }>();
  const fail = (status: number, code: string, context?: unknown): never => { throw Object.assign(new Error(code), { status, code, context, requestId: `sample-${code}` }); };
  const get = (id: string) => {
    const found = dossiers.get(id);
    if (!found) return fail(404, "draft_not_found");
    const stated = found.facts.receipt_state.state === "known" && (found.facts.receipt_state.value === "no_receipt" || found.facts.receipt_state.value === "informal_receipt");
    const editable = editableFields(found);
    const offers = served(found);
    return structuredClone({ document_type: "recibo" as const, ...found, sin_comprobante: stated && !found.fiscal_value, facts_editable: factsEditable(found), editable_fields: editable, document_type_editable: editable.includes("document_type"), ...offers });
  };
  let receiptDraftCount = 0;
  let captureCount = 0;
  const captures: BusinessCapture[] = [];
  const captureReceipts = new Map<string, { input: string; draftId: string }>();
  const writeDeclaration = (id: string, version: number, key: string, body: unknown, change: (current: BusinessDossier, stated: <T>(value: T | null) => BusinessFact<T>) => { facts?: BusinessFacts; dgii: DgiiDeclaration }, links: Pick<BusinessMontosReview, "override_inherited" | "restore_inherited"> = {}) => {
    if (!key) fail(422, "idempotency_key_required");
    const input = JSON.stringify({ id, version, body });
    const prior = reviewReceipts.get(key);
    if (prior) return prior.input === input ? structuredClone(prior.result) : fail(409, "idempotency_conflict");
    const current = get(id);
    if (!current.facts_editable) fail(403, "permission_denied");
    if (current.version !== version) fail(409, "stale_version");
    if (id === dossierFixtureIds.saveRefused) fail(422, "validation_error");
    const actionSourceId = `20000000-0000-4000-8000-${String(current.version + 1).padStart(12, "0")}`;
    const stated = <T>(value: T | null): BusinessFact<T> => value === null ? { state: "unknown", value: null, origin: "member_set", verified: false, source_ids: [actionSourceId] } : { state: "known", value, origin: "member_set", verified: false, source_ids: [actionSourceId] };
    const { facts: nextFacts = current.facts, dgii: written } = change(current, stated);
    // The write is kept as it was sent: a field it names is held apart or linked again, at the value its record states. No other value moves.
    const inheritance = { ...current.inheritance };
    const dgii = keptSources(current.dgii, written);
    for (const name of links.override_inherited ?? []) if (inheritance[name]) inheritance[name] = { ...inheritance[name], inherited: false };
    for (const name of links.restore_inherited ?? []) if (inheritance[name]) { inheritance[name] = { ...inheritance[name], inherited: true }; dgii[name] = inheritance[name].value; }
    const fiscalValue = nextFacts.fiscal?.ecf.state === "known" ? "ecf" : nextFacts.fiscal?.ncf.state === "known" ? "ncf" : null;
    const next: BusinessDossier = { ...current, version: current.version + 1, facts: nextFacts, fiscal_value: fiscalValue, dgii, inheritance, sources: [...current.sources, { id: actionSourceId, kind: "web_action", channel: "web", text: JSON.stringify({ version, body }), received_at: "2026-10-10T14:30:00Z" }], history: [...current.history, { draft_id: id, version: current.version + 1, actor, before: current.facts, after: nextFacts, before_dgii: current.dgii ?? null, after_dgii: dgii, source_ids: [actionSourceId], turn_key: null, created_at: "2026-10-10T14:30:00Z" }] };
    dossiers.set(id, next);
    reviewReceipts.set(key, { input, result: get(id) });
    return get(id);
  };
  const reviewFacts = (id: string, version: number, patch: BusinessFactPatch, key: string) => {
    if (!key) fail(422, "idempotency_key_required");
    const input = JSON.stringify({ id, version, facts: patch });
    const prior = reviewReceipts.get(key);
    if (prior) return prior.input === input ? structuredClone(prior.result) : fail(409, "idempotency_conflict");
    const current = get(id);
    if (!current.facts_editable) fail(403, "permission_denied");
    if (current.version !== version) fail(409, "stale_version");
    const required = (["amount", "currency", "occurred_on"] as const).find((field) => patch[field]?.state === "unknown");
    if (current.review_state === "accepted" && required) fail(422, "fact_required", { field: required });
    if (id === dossierFixtureIds.saveRefused) fail(422, "validation_error");
    if (id === dossierFixtureIds.saveConcurrent && version === 2) {
      const otherSourceId = "20000000-0000-4000-8000-000000000014";
      const otherFacts: BusinessFacts = { ...current.facts, counterparty: { state: "known", value: "Corrección de otra persona", origin: "member_set", verified: false, source_ids: [otherSourceId] } };
      dossiers.set(id, { ...current, title: "Corrección de otra persona", version: 3, facts: otherFacts, sources: [...current.sources, { id: otherSourceId, kind: "web_action", channel: "web", received_at: "2026-10-10T14:31:00Z", text: JSON.stringify({ version, facts: { counterparty: { state: "known", value: "Corrección de otra persona" } } }) }], history: [...current.history, { draft_id: id, version: 3, actor: { ...actor, actor_id: "30000000-0000-4000-8000-000000000003", grant_id: "40000000-0000-4000-8000-000000000003", display_name: "Elena Reyes" }, before: current.facts, after: otherFacts, source_ids: [otherSourceId], turn_key: null, created_at: "2026-10-10T14:31:00Z" }] });
      throw new TypeError("Synthetic request interrupted before write; another human advanced the draft");
    }
    const actionSourceId = `20000000-0000-4000-8000-${String(current.version + 1).padStart(12, "0")}`;
    const updated = Object.fromEntries(Object.entries(patch).filter(([, fact]) => fact !== undefined).map(([key, fact]) => [key, { ...fact, origin: "member_set", verified: false, source_ids: [actionSourceId] }])) as Partial<BusinessFacts>;
    const next: BusinessDossier = { ...current, version: current.version + 1, facts: { ...current.facts, ...updated }, sources: [...current.sources, { id: actionSourceId, kind: "web_action", channel: "web", text: JSON.stringify({ version, facts: patch }), received_at: "2026-10-10T14:30:00Z" }], history: [...current.history, { draft_id: id, version: current.version + 1, actor, before: current.facts, after: { ...current.facts, ...updated }, source_ids: [actionSourceId], turn_key: null, created_at: "2026-10-10T14:30:00Z" }] };
    if (next.facts.funding.state === "known") {
      next.questions = next.questions.map((question) => question.field === "funding" ? { ...question, state: "answered", answer_source_id: actionSourceId } : question);
      next.blockers = next.blockers.filter((blocker) => blocker.field !== "funding");
    }
    if (next.facts.kind.state === "known" && next.facts.kind.value === "expense") next.blockers = next.blockers.filter((blocker) => blocker.field !== "kind");
    next.blockers = next.blockers.filter((blocker) => !(blocker.code === "fact_required" && blocker.field && next.facts[blocker.field]?.state === "known"));
    if (patch.net_amount) next.net_amount = { amount: next.facts.net_amount?.value ?? null, source: next.facts.net_amount?.value == null ? null : "edited" };
    next.approval_available = next.review_state === "open" && next.blockers.length === 0 && next.capabilities.includes("approve") && next.facts.kind.state === "known" && next.facts.kind.value === "expense";
    dossiers.set(id, next);
    reviewReceipts.set(key, { input, result: get(id) });
    if (id === dossierFixtureIds.saveUnknown && version === 2) throw new TypeError("Synthetic saved response interrupted");
    return get(id);
  };
  return {
    dgiiFields: async () => structuredClone(SAMPLE_DGII_FIELDS),
    reviewFiscal: async (id: string, version: number, review: DgiiReview, key: string) => writeDeclaration(id, version, key, review, (current, stated) => {
      const number = printedIdentifier(review.fiscal.ncf);
      const rnc = printedIdentifier(review.fiscal.rnc);
      const fiscal = { ...(current.facts.fiscal ?? { rnc: unknown<string>(), ncf: unknown<string>(), ecf: unknown<string>(), itbis: unknown<string>() }) };
      const held = (fact: BusinessFact<string>) => fact.state === "known" ? fact.value : null;
      if (printedIdentifier(held(fiscal.rnc)) !== rnc) fiscal.rnc = stated(rnc);
      if (printedIdentifier(held(fiscal.ecf) ?? held(fiscal.ncf)) !== number) {
        fiscal.ecf = stated(number?.startsWith("E") ? number : null);
        fiscal.ncf = stated(number?.startsWith("E") ? null : number);
      }
      const itbis = held(fiscal.itbis);
      if (itbis === null || review.fiscal.itbis === null ? itbis !== review.fiscal.itbis : Number(itbis) !== Number(review.fiscal.itbis)) fiscal.itbis = stated(review.fiscal.itbis);
      return { facts: { ...current.facts, fiscal }, dgii: review.declaration };
    }, review.montos),
    reviewPurchase: async (id: string, version: number, purchase: PurchaseChoice, key: string) => writeDeclaration(id, version, key, purchase, (current) => {
      const blank = Object.fromEntries(SAMPLE_DGII_FIELDS["606"].filter(({ name }) => !["rnc", "ncf", "itbis"].includes(name)).map(({ name }) => [name, null]));
      const dgii: DgiiDeclaration = { ...blank, actual_refund: false, purchase_activity_id: null, ...current.dgii, ...purchase, form: "606" };
      return { dgii };
    }),
    // The server puts the record's whole total in the picked bucket and clears the others.
    reviewSalePayment: async (id: string, version: number, form: string, key: string) => writeDeclaration(id, version, key, { sale_payment_form: form }, (current) => {
      if (!isSale(current)) fail(422, "fiscal_direction_unsupported");
      if (current.facts.amount.state !== "known") fail(422, "fact_required", { field: "amount" });
      const split = Object.fromEntries(SALE_PAYMENT_FORMS.map((name) => [name, name === form ? Number(current.facts.amount.value).toFixed(2) : null]));
      return { dgii: { ...blank607(), ...(current.dgii?.form === "607" ? current.dgii : {}), ...split, form: "607" } };
    }),
    captureNote: async (request: BusinessCaptureInput, key: string) => {
      const input = JSON.stringify(request);
      const receipt = captureReceipts.get(key);
      if (receipt) return receipt.input === input ? get(receipt.draftId) : fail(409, "idempotency_conflict");
      if (!request.text.trim() || [...request.text].length > 20000 || request.text.includes("\0")) fail(422, "invalid_request");
      const previous = request.draft ? get(request.draft.draft_id) : null;
      if (previous && !previous.capabilities.includes("prepare")) fail(403, "permission_denied");
      if (previous && previous.review_state !== "open") fail(409, "business_draft_not_open");
      if (previous && previous.version !== request.draft?.version) fail(409, "stale_version");
      const index = ++captureCount;
      const id = previous?.draft_id ?? `90000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
      const noteSourceId = `91000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
      const receivedAt = new Date(Date.UTC(2026, 9, 10, 15, 0, index)).toISOString();
      const current: BusinessFacts = previous?.facts ?? { kind: unknown(), amount: unknown(), currency: structuredClone(currency), occurred_on: unknown(), counterparty: unknown(), funding: unknown(), business_share: unknown(), receipt_state: unknown(), category_id: unknown(), fiscal: null };
      const version = (previous?.version ?? 0) + 1;
      const sentBy = { id: `member:${actor.actor_id}`, kind: "member" as const, person: { display_name: actor.display_name, email: null, shown_as: actor.shown_as } };
      const next: BusinessDossier = {
        ...(previous ?? get(dossierFixtureIds.unknown)), draft_id: id, version, facts: current,
        title: previous?.title ?? null,
        origin: previous ? previous.origin : { channel: "note", sent_by: sentBy, received_at: receivedAt, filename: null, size_bytes: null },
        sources: [...(previous?.sources ?? []), { id: noteSourceId, kind: "message", channel: "web", received_at: receivedAt, text: request.text }],
        questions: previous?.questions ?? [],
        history: [...(previous?.history ?? []), { draft_id: id, version, actor, before: previous?.facts ?? null, after: current, source_ids: [noteSourceId], turn_key: null, created_at: receivedAt }],
        blockers: previous?.blockers ?? [{ code: "missing_fields", field: "kind" }, { code: "missing_fields", field: "amount" }, { code: "unknown_funding", field: "funding" }],
        approval_available: previous?.approval_available ?? false, approval_result: null,
        ...(previous ? {} : attention(["missing_amount", "blocked"], { missing_amount: missingAmount, blocked })),
      };
      dossiers.set(id, next);
      captures.push({ draft_id: id, version, revision: version, source_id: noteSourceId, text: request.text, received_at: receivedAt, review_state: "open", sent_by: sentBy });
      captureReceipts.set(key, { input, draftId: id });
      return get(id);
    },
    captures: async (limit = 20, view: "inbox" | "all" | "eliminados" = "all", offset = 0) => {
      if (view === "eliminados") return { items: [], has_more: false };
      if (!Number.isInteger(limit) || limit < 1 || limit > 50) fail(422, "invalid_request");
      // The Bandeja's notes, as the API answers them: drafts awaiting review that no receipt carries.
      const listed = (note: BusinessCapture) => view === "all" || (["open", "accepting"].includes(get(note.draft_id).review_state) && !get(note.draft_id).sources.some((item) => item.kind === "attachment"));
      const newestFirst = (a: BusinessCapture, b: BusinessCapture) => b.received_at.localeCompare(a.received_at) || b.source_id.localeCompare(a.source_id);
      // As the server counts it: every note of the draft before this one, whatever page is shown.
      const earlier = (note: BusinessCapture) => captures.filter((other) => other.draft_id === note.draft_id && newestFirst(other, note) > 0).length;
      const found = captures.filter(listed).sort(newestFirst);
      const items = found.slice(offset, offset + limit).map((note) => { const current = get(note.draft_id); return { ...note, version: current.version, review_state: current.review_state, earlier_count: earlier(note), bandeja_group: noteGroup(current.review_state, note.draft_id, current.version) }; });
      return { items, has_more: found.length > offset + limit };
    },
    /**
     * The draft of a sample receipt, with the history the server writes. A read
     * (`by: "read"`) is revision 1 by the extractor, for the person whose grant
     * it used: read values from the file, and the answers no read gives left
     * open. A mark a person gave after it is revision 2, by that person. A
     * receipt a person filled in by hand (`by: "person"`) starts as theirs.
     * `stated` holds what the server states for this receipt's draft: its
     * Subtotal, its Montos check, its 606 with each link, and the answers it
     * suggests. The sample works none of them out, and no write here moves
     * one. `savedDeclaration` says a person saved that 606, as a revision.
     */
    createReceiptDraft: (receipt: ReceiptDetail, { fiscal, confirmable, by = "read", stated: served = {}, savedDeclaration = false }: { fiscal?: { rnc: string | null; ncf: string | null; itbis: string | null }; confirmable?: boolean; by?: "read" | "person"; stated?: StatedDraft; savedDeclaration?: boolean } = {}) => {
      const id = `80000000-0000-4000-8000-${String(++receiptDraftCount).padStart(12, "0")}`;
      const read = by === "read";
      const stated = <T>(value: T): BusinessFact<T> => ({ state: "known", value, origin: "member_set", verified: false, source_ids: [reviewSourceId] });
      const found = <T>(value: T): BusinessFact<T> => read ? { state: "known", value, origin: "extracted", verified: false, source_ids: [sourceId] } : stated(value);
      const scalar = (value: string | null): BusinessFact<string> => value ? found(value) : unknown();
      const answer = <T>(value: T | null | undefined): BusinessFact<T> => value == null || read ? unknown() : stated(value);
      const first: BusinessFacts = {
        kind: found("expense"),
        amount: scalar(receipt.amount),
        currency: scalar(receipt.currency),
        occurred_on: scalar(receipt.occurred_on),
        counterparty: scalar(receipt.merchant),
        funding: answer(receipt.account_id ? { kind: "business_account" as const, account_id: receipt.account_id } : null),
        business_share: answer({ kind: "all" as const }),
        receipt_state: answer(receipt.sin_comprobante ? "no_receipt" as const : fiscal ? "fiscal_receipt" as const : "informal_receipt" as const),
        category_id: answer(receipt.category_id),
        fiscal: fiscal ? { rnc: scalar(fiscal.rnc), ncf: scalar(fiscal.ncf), ecf: unknown(), itbis: scalar(fiscal.itbis) } : null,
        ...(read && served.net_amount?.source === "read" && served.net_amount.amount !== null ? { net_amount: found(served.net_amount.amount) } : {}),
      };
      // The draft stands where its row does: the row's reason, and whether a person may accept over it, as the earlier draft of this receipt said.
      const reason = LISTO_GAPS.find((gap) => gap === receipt.bandeja_group?.reason);
      const earlier = receipt.draft_id ? dossiers.get(receipt.draft_id)?.confirmable ?? [] : [];
      const standing = reason ? attention([reason], receiptReasons[receipt.id] ?? {}, confirmable ?? earlier.includes(reason) ? [reason] : []) : LISTO;
      const marked = read && receipt.sin_comprobante;
      const current: BusinessFacts = marked ? { ...first, receipt_state: stated("no_receipt") } : first;
      // The read ends a moment after the file arrives, and a person marks it after that: seconds, so no sample time runs ahead of the clock for long.
      const later = (seconds: number) => new Date(Date.parse(receipt.received_at) + seconds * 1000).toISOString();
      const source = { id: sourceId, kind: "attachment" as const, channel: receipt.channel, received_at: receipt.received_at, connection_id: receipt.id, filename: receipt.filename, media_type: receipt.media_type, preview_media_type: receipt.preview_media_type };
      const action = { id: reviewSourceId, kind: "web_action" as const, channel: "web" as const, received_at: read ? later(20) : receipt.received_at, text: JSON.stringify(read ? { version: 1, facts: { receipt_state: { state: "known", value: "no_receipt" } } } : { version: receipt.version - 1, fields: { merchant: receipt.merchant, amount: receipt.amount, currency: receipt.currency, occurred_on: receipt.occurred_on, account_id: receipt.account_id, category_id: receipt.category_id } }) };
      const history: BusinessDraftRevision[] = [{ draft_id: id, version: 1, actor: read ? { ...actor, actor_kind: "extractor" } : actor, before: null, after: first, source_ids: [read ? sourceId : reviewSourceId], turn_key: null, created_at: read ? later(10) : receipt.received_at, before_document_type: null, after_document_type: "recibo" }];
      if (marked) history.push({ draft_id: id, version: 2, actor, before: first, after: current, source_ids: [reviewSourceId], turn_key: null, created_at: later(20) });
      dossiers.set(id, {
        title: receipt.title, retained_source_ids: [sourceId], original_connection_id: receipt.id, origin: receiptOrigin(receipt),
        draft_id: id, space_id: receipt.record_context?.space_id ?? "fixture-space", space_name: receipt.record_context?.space_name ?? "Mi negocio", accounts: receipt.record_context?.accounts ?? [],
        capabilities: receipt.record_context?.capabilities ?? [], version: history.length, review_state: "open", facts: current, sources: read && !marked ? [source] : [source, action], questions: [],
        history,
        blockers: [], approval_available: true, approval_result: null,
        sin_comprobante: receipt.sin_comprobante, personal: receipt.personal, personal_marked_by: receipt.personal_marked_by,
        ...STATED_PURCHASE, ...standing, ...served,
      });
      const shown = dossiers.get(id)!;
      if (shown.dgii && savedDeclaration) {
        const saved = shown.dgii;
        const savedSourceId = "20000000-0000-4000-8000-000000000021";
        dossiers.set(id, {
          ...shown, version: shown.version + 1,
          sources: [...shown.sources, { id: savedSourceId, kind: "web_action", channel: "web", received_at: later(40), text: JSON.stringify({ version: shown.version, dgii: { declaration: saved }, montos: { override_inherited: ["paid_on"] } }) }],
          history: [...shown.history, { draft_id: id, version: shown.version + 1, actor, before: current, after: current, before_dgii: null, after_dgii: saved, source_ids: [savedSourceId], turn_key: null, created_at: later(40) }],
        });
      }
      return id;
    },
    /**
     * The approved draft behind a saved sample gasto, with the history the server writes. One from `receipt` is
     * read first (revision 1, by the extractor), then a person gives how it was paid. One with no receipt is a
     * person's entry. Every value is the record's own; none is worked out.
     */
    createRecordDraft: (record: BusinessExpense, receipt?: ReceiptDetail) => {
      const id = `80000000-0000-4000-8000-${String(++receiptDraftCount).padStart(12, "0")}`;
      const by = (origin: "extracted" | "member_set", source: string) => <T>(value: T | null | undefined): BusinessFact<T> => value == null ? unknown() : { state: "known", value, origin, verified: false, source_ids: [source] };
      const stated = by("member_set", reviewSourceId);
      const found = receipt ? by("extracted", sourceId) : stated;
      const at = (seconds: number) => new Date(Date.parse(receipt?.received_at ?? `${record.occurred_on}T14:00:00Z`) + seconds * 1000).toISOString();
      const funding = stated<BusinessFunding>(record.funding === "owner_funds" ? { kind: "owner_funds" } : record.account_id ? { kind: "business_account", account_id: record.account_id } : null);
      const first: BusinessFacts = {
        kind: found("expense"),
        amount: found(record.amount),
        currency: found(record.currency),
        occurred_on: found(record.occurred_on),
        counterparty: found(record.merchant),
        funding: receipt ? unknown() : funding,
        business_share: receipt ? unknown() : stated({ kind: record.personal ? "none" : "all" }),
        receipt_state: receipt ? unknown() : stated("no_receipt"),
        category_id: receipt ? unknown() : stated(record.category_id),
        fiscal: record.fiscal_value ? { rnc: unknown(), ncf: found(`${SAMPLE_NCF_TYPE}${String(receiptDraftCount).padStart(8, "0")}`), ecf: unknown(), itbis: unknown() } : null,
      };
      const facts: BusinessFacts = { ...first, funding };
      const action = { id: reviewSourceId, kind: "web_action" as const, channel: "web" as const, received_at: at(20), text: JSON.stringify(receipt ? { version: 1, facts: { funding: { state: "known", value: funding.value } } } : { version: 0, fields: { merchant: record.merchant, amount: record.amount, currency: record.currency, occurred_on: record.occurred_on, account_id: record.account_id, category_id: record.category_id } }) };
      const revision = (version: number, before: BusinessFacts | null, after: BusinessFacts, read: boolean): BusinessDraftRevision => ({ draft_id: id, version, actor: read ? { ...actor, actor_kind: "extractor" } : actor, before, after, source_ids: [read ? sourceId : reviewSourceId], turn_key: null, created_at: at(read ? 10 : 20), ...(version === 1 ? { before_document_type: null, after_document_type: "recibo" as const } : {}) });
      const history = receipt ? [revision(1, null, first, true), revision(2, first, facts, false)] : [revision(1, null, facts, false)];
      dossiers.set(id, {
        title: record.merchant, retained_source_ids: receipt ? [sourceId] : [], original_connection_id: receipt?.id ?? null, origin: receipt ? receiptOrigin(receipt) : null,
        draft_id: id, space_id: receipt?.record_context?.space_id ?? "fixture-space", space_name: receipt?.record_context?.space_name ?? "Mi negocio", accounts,
        capabilities: receipt?.record_context?.capabilities ?? ["read", "prepare", "approve"], version: history.length + 1, review_state: "accepted", facts, questions: [], history,
        sources: receipt ? [{ id: sourceId, kind: "attachment", channel: receipt.channel, received_at: receipt.received_at, connection_id: receipt.id, filename: receipt.filename, media_type: receipt.media_type, preview_media_type: receipt.preview_media_type }, action] : [action],
        blockers: [], approval_available: false,
        approval_result: { status: "recorded", activity_id: record.id, reviewed_version: history.length, approved_revision: history.length, approved_at: at(60), actor },
        personal: record.personal, personal_marked_by: record.personal_marked_by,
        ...STATED_PURCHASE, ...ACCEPTED, comprobante_type: record.fiscal_value ? SAMPLE_NCF_TYPE : null,
      });
      return id;
    },
    dossier: async (id: string) => id === dossierFixtureIds.unprepared ? fail(409, "draft_not_prepared") : get(id),
    reviewMontos: async (id: string, version: number, montos: BusinessMontosReview, key: string) => reviewFacts(id, version, { net_amount: montos.net_amount, legal_tip: montos.legal_tip, discount: montos.discount }, key),
    reviewDraft: async (id: string, version: number, patch: BusinessFactPatch, key: string) => reviewFacts(id, version, patch, key),
    setDocumentType: async (id: string, version: number, documentType: "recibo" | "venta") => {
      const current = get(id);
      if (current.version !== version) fail(409, "stale_version");
      if (!current.document_type_editable) fail(422, "document_type_locked");
      if (id === dossierFixtureIds.saveRefused) fail(422, "validation_error");
      // A new type drops the other form's declaration; a sale starts its 607 with nothing answered.
      const dgii = documentType === current.document_type ? current.dgii : documentType === "venta" ? blank607() : null;
      dossiers.set(id, { ...current, version: current.version + 1, document_type: documentType, document_type_detected: undefined, dgii, history: [...current.history, { draft_id: id, version: current.version + 1, actor, before: current.facts, after: current.facts, before_document_type: current.document_type, after_document_type: documentType, source_ids: [], turn_key: null, created_at: "2026-10-10T14:30:00Z" }] });
      return get(id);
    },
    settleRemainder: async (id: string, version: number) => {
      const current = get(id);
      if (!current.capabilities.includes("approve")) fail(403, "permission_denied");
      if (current.version !== version) fail(409, "stale_version");
      if (current.review_state !== "accepted") fail(422, "business_draft_not_recorded");
      if (!current.unrecorded_purchases) fail(422, "business_remainder_none");
      dossiers.set(id, { ...current, version: current.version + 1, unrecorded_purchases: 0 });
      return get(id);
    },
    approveDraft: async (id: string, version: number, action: BusinessApprovalAction = "record_expense", { acceptGaps = [], suggestions }: BusinessApprovalOptions = {}) => {
      const current = get(id);
      if (current.approval_action && action !== current.approval_action) fail(422, "invalid_request");
      if (id === dossierFixtureIds.denied) fail(403, "permission_denied");
      if (id === dossierFixtureIds.stale) {
        // Another person saved a revision first: the facts changed, so the
        // history lists that revision and the header names it.
        const otherSourceId = "20000000-0000-4000-8000-000000000015";
        const otherFacts: BusinessFacts = { ...current.facts, amount: { state: "known", value: "3550.00", origin: "member_set", verified: false, source_ids: [otherSourceId] } };
        dossiers.set(id, { ...current, version: current.version + 1, facts: otherFacts, history: [...current.history, { draft_id: id, version: current.version + 1, actor: { ...actor, actor_id: "30000000-0000-4000-8000-000000000003", grant_id: "40000000-0000-4000-8000-000000000003", display_name: "Elena Reyes" }, before: current.facts, after: otherFacts, source_ids: [otherSourceId], turn_key: null, created_at: "2026-10-10T14:32:00Z" }] });
        fail(409, "stale_version");
      }
      if (current.version !== version) fail(409, "stale_version");
      if (!current.approval_available) fail(422, "unresolved_facts");
      const gaps = current.listo_gaps ?? [];
      const confirmable = current.confirmable ?? [];
      if (gaps.some((gap) => !confirmable.includes(gap) || !acceptGaps.includes(gap))) fail(422, "not_listo", { gaps, confirmable });
      if (id === dossierFixtureIds.outcomeUnknown) {
        const next: BusinessDossier = { ...current, ...LISTO, review_state: "accepting", approval_available: false, approval_result: { status: "outcome_unknown", code: "recording_unknown", reviewed_version: version } };
        dossiers.set(id, next);
        throw new TypeError("Synthetic connection interrupted");
      }
      // The approval saves each suggestion the person saw into its blank answer, with its source.
      const taken = SUGGESTED.flatMap((field) => suggestions?.[field] ? [[field, suggestions[field]!] as const] : []);
      if (taken.some(([field]) => !blankAnswer(current.dgii, field))) fail(422, "suggestion_stale");
      const saved: DgiiDeclaration | null | undefined = taken.length ? { ...(current.dgii ?? { form: "606" }), ...Object.fromEntries(taken.map(([field, { value }]) => [field, value])), ...(taken.some(([field]) => field === "category") ? { category_suggested: false } : {}), suggestion_sources: { ...current.dgii?.suggestion_sources, ...Object.fromEntries(taken.map(([field, { source }]) => [field, source])) } } : current.dgii;
      const next: BusinessDossier = { ...current, ...ACCEPTED, dgii: saved, version: current.version + 1, review_state: "accepted", approval_available: false, approval_result: { status: "recorded", activity_id: "70000000-0000-4000-8000-000000000001", reviewed_version: version, approved_revision: factsRevision(current), approved_at: "2026-10-10T14:40:00Z", actor } };
      dossiers.set(id, next);
      return get(id);
    },
  };
}
