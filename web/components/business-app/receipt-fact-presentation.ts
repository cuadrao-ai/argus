import type { BusinessAccount } from "@/lib/business-api";
import type { DgiiDeclaration, DgiiField } from "@/lib/business-dgii";
import type { BusinessFacts, BusinessFactField, BusinessFiscalField } from "@/lib/business-dossier";
import { formatAmount, formatDay, formatMoney, UNKNOWN_VALUE } from "./business-format";

/** An amount in the record's own currency. With no known currency it is unknown, or its digits beside `noCurrency` where the row names what it lacks, never a bare number. */
function moneyOrUnknown(amount: string, facts: BusinessFacts, locale: string, noCurrency?: string): string {
  if (facts.currency.state === "known") return formatMoney(amount, facts.currency.value, locale);
  return noCurrency ? `${formatAmount(amount, "", locale)} · ${noCurrency}` : UNKNOWN_VALUE;
}

export function presentBusinessFact(
  key: BusinessFactField,
  facts: BusinessFacts,
  accounts: BusinessAccount[],
  locale: string,
  labels: { unknown: string; ownerUnknown: string; ownerFunds: string; businessAccount: string; noCurrency?: string; value?: (key: BusinessFactField, value: string) => string },
): string {
  const fact = facts[key];
  if (!fact) return labels.unknown;
  if (fact.state !== "known") return fact.state === "owner_does_not_know" ? labels.ownerUnknown : labels.unknown;
  if (key === "funding") {
    const funding = facts.funding;
    if (funding.state !== "known") return labels.unknown;
    if (funding.value.kind === "owner_funds") return labels.ownerFunds;
    const id = funding.value.account_id;
    return accounts.find((account) => account.id === id)?.nickname ?? labels.businessAccount;
  }
  if (key === "business_share") {
    const share = facts.business_share;
    if (share.state !== "known") return labels.unknown;
    return share.value.kind === "partial" ? moneyOrUnknown(share.value.amount, facts, locale, labels.noCurrency) : labels.value?.(key, share.value.kind) ?? share.value.kind;
  }
  if (key === "amount" || key === "net_amount" || key === "legal_tip" || key === "discount") return moneyOrUnknown(String(fact.value), facts, locale, labels.noCurrency);
  if (key === "occurred_on") return formatDay(String(fact.value), locale);
  return labels.value?.(key, String(fact.value)) ?? String(fact.value);
}

export function presentFiscalFact(key: BusinessFiscalField, facts: BusinessFacts, locale: string, labels: { unknown: string; ownerUnknown: string; notRecorded: string; rncUnknown?: string; yes?: string; no?: string; noCurrency?: string }): string {
  const fact = facts.fiscal?.[key];
  if (!fact) return labels.notRecorded;
  // An RNC nobody knows says so by name; it is never shown as a number.
  if (fact.state === "unknown" && key === "rnc" && labels.rncUnknown) return labels.rncUnknown;
  if (fact.state !== "known") return fact.state === "owner_does_not_know" ? labels.ownerUnknown : labels.unknown;
  // The 606 answer reads as the Sí or No the accountant chose.
  if (typeof fact.value === "boolean") return (fact.value ? labels.yes : labels.no) ?? String(fact.value);
  return key === "itbis" ? moneyOrUnknown(fact.value, facts, locale, labels.noCurrency) : fact.value;
}

type Translate = (key: string, options: { defaultValue: string; postProcess?: string[] }) => string;

/** The fiscal editor falls back to the bare code. Filters supply their catalogue default
 * and display the translator's result, including an empty label for a missing key. */
export function dgiiOptionLabel(t: Translate, field: string, code: string, options?: { defaultValue: string }): string {
  const label = t(`business.dgii.option.${field}.${code}`, options ?? { defaultValue: code });
  return options ? label : label || code;
}

/** The DGII's name alone, for a list that does not show its codes. */
export const dgiiOptionName = (t: Translate, field: string, code: string): string => t(`business.dgii.option.${field}.${code}`, { defaultValue: code, postProcess: [] }) || code;

/** A DGII declaration value as the fiscal editor shows it at rest, with `unknown` for a value nobody gave. */
export function presentDgiiValue(field: DgiiField, value: DgiiDeclaration[string] | undefined, facts: BusinessFacts, locale: string, t: Translate, unknown: string): string {
  if (value === null || value === undefined) return unknown;
  const text = String(value);
  if (field.kind === "select") return dgiiOptionLabel(t, field.name, text);
  if (field.kind === "date") return formatDay(text, locale);
  if (field.kind === "money") return moneyOrUnknown(text, facts, locale);
  return text;
}
