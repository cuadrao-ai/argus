import type { TFunction } from "i18next";
import { countedSend, type ListedInvoice } from "@/lib/business-invoices-api";
import { formatDate } from "../business-format";

export function draftReference(record: Pick<ListedInvoice, "created_at">, t: TFunction, locale: string): string {
  const instant = new Date(record.created_at);
  if (Number.isNaN(instant.getTime())) return t("business.invoicing.draft_reference_undated");
  return t("business.invoicing.draft_reference", { date: formatDate(instant, locale, { day: "numeric", month: "short", year: "numeric" }) });
}
/** The number of an invoice that went out; a draft has none. */
export function invoiceNumber(record: Pick<ListedInvoice, "stage" | "operation" | "issuance">): string | null {
  return (countedSend(record)?.number ?? record.operation?.number) || null;
}
export function invoiceReference(record: Pick<ListedInvoice, "stage" | "operation" | "issuance" | "created_at">, t: TFunction, locale: string): string {
  return invoiceNumber(record) ?? draftReference(record, t, locale);
}
