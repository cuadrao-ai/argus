import type { TFunction } from "i18next";
import type { BusinessDossier, BusinessDuplicateCandidate, ListoGap, ReviewFlag, ReviewFlagCode } from "@/lib/business-dossier";
import { documentFamily, factLabel } from "@/lib/counterparty-term";
import { formatRnc } from "@/lib/rnc-status";
import { READ_FACT_ROWS, RECORD_FIELDS, type ReviewRow } from "./receipt-fact-rows";
import type { SaveRow } from "./receipt-review-save";
import { formatMoney } from "./business-format";

/** The words of the "Parece repetido" flow: the problem and the compare view. */
export const DUPLICATE_KEYS = "business.receipts.duplicate_resolution";

export function duplicateBasisKey(basis: BusinessDuplicateCandidate["basis"], type?: BusinessDossier["document_type"]): string {
  return `${DUPLICATE_KEYS}.basis.${basis === "fiscal_number" && documentFamily(type) === "sale" ? "fiscal_number_sale" : basis}`;
}

/** The dossier's tabs. Documento joins them only in the narrow size. */
export type DossierTab = "general" | "documento" | "fiscal" | "detalles" | "historial";

/** One problem the server names on the record, as the panel says it: its code, its words, and the row that fixes it. */
export type DossierProblem = {
  key: string;
  /** A Bandeja gap (`ListoGap`) on an open record, an export reason (`missing`) on an accepted one. */
  reason: string;
  title: string;
  text: string;
  tab: DossierTab;
  /** The row the problem points at; null when no row holds it. */
  row: ReviewRow | null;
  /** The tab and the row, as the problem list says where to go, or whose document this is. */
  where: string;
  /** No row fixes it and `where` says more than the title: the header opens the list for it alone. */
  listed?: boolean;
  /** Only on the "Parece repetido" problem: the first document this one may repeat. */
  compare?: string;
  amountComparison?: { totals?: string; difference: string };
};

type Standing = Pick<BusinessDossier, "listo_gaps" | "missing" | "reasons" | "review_flags" | "duplicate_candidates" | "document_type" | "facts" | "year_to_check"> & Partial<Pick<BusinessDossier, "blockers" | "document_type_editable">>;

const GAP = "business.dossier.gap";
/** Copy the locked design does not hold yet waits here for its owner. */
const PLACEHOLDER_GAP = "business.dossier.placeholder.gap";
function problemRow(field: string | null | undefined): ReviewRow | null {
  if (field === "ncf") return "fiscal_number";
  if (field === "document_type") return field;
  return READ_FACT_ROWS.find(row => row === field) ?? RECORD_FIELDS.find(row => row === field) ?? null;
}
/** The gaps whose words the flag copy already owns. */
const OWN_WORDS: Partial<Record<string, string>> = { invalid_rnc: "business.dossier.review_flag.rnc_check_digit", invalid_ncf: "business.dossier.review_flag.ncf_malformed" };
/** A flag whose own gap already names it: `review_flag` says the others. */
const OWN_GAP: Partial<Record<ReviewFlagCode, ListoGap>> = { rnc_check_digit: "invalid_rnc", ncf_malformed: "invalid_ncf" };
/** A `confirm` flag the 606 holds an accepted record for under another reason (`dgii_line.qr_hold`): the row says the flag's words. */
const HELD_AS: Partial<Record<ReviewFlagCode, string>> = { ncf_type_differs: "invalid_ncf" };
/** A flag that says only its title: the problem list and the row's status slot both show it. */
const TITLE_ONLY: Partial<Record<ReviewFlagCode, string>> = { ncf_type_differs: "business.dossier.review_flag.ncf_malformed.title" };

/** The reasons that say whose document this is, in place of the row: the party the server names, or a wrong type. */
const WHOSE: Partial<Record<string, "party" | "type">> = { made_out_to_other: "party", issued_by_other: "party", looks_like_sale: "type", looks_like_purchase: "type", purchase_only_number: "type" };

/** The name of a row of the form: the General cards, the problem list and the save lines say the same word. */
export function dossierRowLabel(t: TFunction, row: SaveRow | "ncf" | "ecf", dossier: { document_type?: BusinessDossier["document_type"]; facts?: Pick<BusinessDossier["facts"], "fiscal"> } | null): string {
  const fiscal = dossier?.facts?.fiscal;
  switch (row) {
    case "rnc": return (fiscal?.rnc.value ?? "").replace(/\D/g, "").length === 11 ? t("business.dossier.row.cedula") : t("business.dossier.field.rnc");
    case "fiscal_number": return fiscal?.ecf.state === "known" ? t("business.dossier.field.ecf") : t("business.dossier.field.ncf");
    case "occurred_on": return t("business.dossier.row.date");
    case "net_amount": return t("business.dossier.row.subtotal");
    case "itbis": return t("business.terms.itbis");
    case "legal_tip": return t("business.terms.legal_tip");
    case "discount": return t("business.terms.discount");
    case "amount": return t("business.terms.total");
    case "currency": return t("business.dossier.field.currency");
    case "document_type": return t("business.dossier.type_label");
    case "category": return t("business.dossier.placeholder.expense_type");
    case "payment_method": case "sale_payment": return t("business.dossier.placeholder.payment_form");
    case "income_type": return t("business.dossier.placeholder.income_type");
    default: return factLabel(t, row, documentFamily(dossier?.document_type));
  }
}

function amountComparison(flag: ReviewFlag, dossier: Standing, t: TFunction, currency: string, locale: string): DossierProblem["amountComparison"] {
  if (flag.difference == null) return;
  const money = (value: string) => formatMoney(value, currency, locale);
  const difference = t("business.terms.difference", { amount: money(flag.difference) });
  if (flag.computed_sum == null || flag.includes_extra_charges == null || dossier.facts.amount.value == null) return { difference };
  const label = flag.includes_extra_charges ? "calculated_total" : "subtotal_itbis";
  const totals = [
    `${t("business.terms.total")} ${money(dossier.facts.amount.value)}`,
    `${t(`business.dossier.confirm.placeholder.${label}`)} ${money(flag.computed_sum)}`,
  ].join(" · ");
  return { totals, difference };
}

function rowSection(row: ReviewRow, t: TFunction, general: string): string {
  if (["amount", "net_amount", "itbis", "legal_tip", "discount", "currency"].includes(row)) return t("business.terms.montos_title");
  if (["rnc", "fiscal_number", "counterparty", "occurred_on", "kind", "funding", "document_type"].includes(row)) return t("business.dossier.card.comprobante");
  return general;
}

/**
 * The problems the server names on the record, in its order: the Bandeja gaps
 * and their flags while it is open, the reasons the export holds it for once
 * accepted. The server sends one of the two lists for each state. The pill's
 * reason, the problem list, the row status slots and the approval action read
 * this one list. Nothing here decides a reason.
 */
export function dossierProblems(dossier: Standing, t: TFunction): DossierProblem[] {
  const locale = t("business.terms.difference", { returnDetails: true }).usedLng;
  const currency = dossier.facts.currency.state === "known" ? dossier.facts.currency.value : null;
  const flags = dossier.review_flags ?? [];
  const candidate = dossier.duplicate_candidates?.[0];
  const general = t("business.dossier.tab.general");
  const words = (reason: string, part: "title" | "text") => t([
    `${OWN_WORDS[reason] ?? `${GAP}.${reason}`}.${part}`,
    `${PLACEHOLDER_GAP}.${reason}.${part}`,
    ...(part === "title" ? [`business.attention_short.${reason}`] : []),
    ...(dossier.reasons?.[reason] ? [dossier.reasons[reason].words] : []),
  ], { defaultValue: "" });
  const otherFlags = flags.filter(item => !OWN_GAP[item.code]);
  const issues = [...(dossier.listo_gaps ?? []), ...(dossier.missing ?? [])].flatMap<{ reason: string; key: string; flag?: ReviewFlag }>((reason, index) => {
    const key = `${index}-${reason}`;
    if (reason === "review_flag" && otherFlags.length) {
      return otherFlags.map(flag => ({ reason, key: `${key}-${flag.code}`, flag }));
    }
    return [{ reason, key, flag: flags.find((item) => item.confirm && HELD_AS[item.code] === reason) }];
  });
  return issues.map(({ reason, key, flag }): DossierProblem => {
    if (reason === "duplicate") {
      const basis = candidate ? duplicateBasisKey(candidate.basis, dossier.document_type) : null;
      return { key, reason, title: t(`${DUPLICATE_KEYS}.title`), text: basis ? t(basis) : words(reason, "text"), tab: "general", row: null, where: `${general} · ${t(`${DUPLICATE_KEYS}.compare`)}`, compare: candidate?.draft_id };
    }
    if (WHOSE[reason]) {
      const detail = dossier.reasons?.[reason];
      const number = detail?.party ? formatRnc(detail.party.tax_id) : null;
      const name = detail?.party?.name;
      const line = WHOSE[reason] === "type" ? words(reason, "text")
        : number ? [t(`${GAP}.${reason}.text`, { name: name ?? number }), ...(name ? [number] : [])].join("\n") : "";
      const row = dossier.document_type_editable ? problemRow(detail?.field) : null;
      return { key, reason, title: words(reason, "title"), text: line, tab: "general", row, where: line, listed: Boolean(detail && line) && !row };
    }
    // `blocked` is the server's blockers: the first field one names is where the fix is.
    const blockedField = reason === "blocked" ? dossier.blockers?.find((blocker) => blocker.field)?.field ?? null : null;
    const row = reason === "check_details" && dossier.year_to_check ? "occurred_on"
      : blockedField ?? problemRow(flag?.field ?? dossier.reasons?.[reason]?.field);
    const comparison = flag?.code === "amounts_mismatch" && currency ? amountComparison(flag, dossier, t, currency, locale) : undefined;
    const titleKey = flag ? TITLE_ONLY[flag.code] : undefined;
    const titleOnly = titleKey ? t(titleKey) : null;
    const text = titleOnly ?? (reason === "invalid_rnc" && !flags.some((item) => item.code === "rnc_check_digit") ? t("business.dgii.rnc_check.invalid_length.reason")
      : flag?.code === "amounts_mismatch" ? comparison?.difference ?? words(reason, "text")
      : flag ? t(`business.dossier.review_flag.${flag.code}.text`)
      : words(reason, "text"));
    return {
      key, reason, title: titleOnly ?? (flag?.code === "amounts_mismatch" ? t("business.dossier.confirm.placeholder.amounts_mismatch") : words(reason, "title")), text, tab: "general", row,
      where: row ? `${rowSection(row, t, general)} · ${dossierRowLabel(t, row, dossier)}` : general,
      amountComparison: comparison,
    };
  });
}

/** The problems that point at one row, for its status slot. */
export function rowProblems(problems: readonly DossierProblem[], row: SaveRow): DossierProblem[] {
  return problems.filter((problem) => problem.row === row);
}

/** What a row's status slot says of its problems: each sentence once. */
export function problemWords(problems: readonly DossierProblem[]): string {
  return [...new Set(problems.map((problem) => problem.text))].join("\n");
}
