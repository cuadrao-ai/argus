import type { TFunction } from "i18next";
import { businessDay } from "@/lib/business-day";
import { countedSend, type ListedInvoice } from "@/lib/business-invoices-api";
import { formatDay } from "../business-format";

export function draftReference(record: Pick<ListedInvoice, "created_at">, t: TFunction, locale: string): string {
  const instant = new Date(record.created_at);
  if (Number.isNaN(instant.getTime())) return t("business.invoicing.draft_reference_undated");
  return t("business.invoicing.draft_reference", { date: formatDay(businessDay(instant), locale) });
}
/** The number of an invoice that went out; a draft has none. */
export function invoiceNumber(record: Pick<ListedInvoice, "stage" | "operation" | "issuance">): string | null {
  return (countedSend(record)?.number ?? record.operation?.number) || null;
}
