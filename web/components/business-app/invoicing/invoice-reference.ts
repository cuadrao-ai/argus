import type { TFunction } from "i18next";
import { countedSend, type ListedInvoice } from "@/lib/business-invoices-api";
import { formatDate } from "../business-format";

/** The draft's own name. An invoice in the editor has no number yet, also after a send that the DGII rejected, so the editor shows this one. */
export function draftReference(record: Pick<ListedInvoice, "created_at">, t: TFunction, locale: string): string {
  const instant = new Date(record.created_at);
  if (Number.isNaN(instant.getTime())) return t("business.invoicing.draft_reference_undated");
  return t("business.invoicing.draft_reference", { date: formatDate(instant, locale, { day: "numeric", month: "short", year: "numeric" }) });
}
/** The number once a send holds one, and before that the draft's own name. */
export function invoiceReference(record: Pick<ListedInvoice, "stage" | "operation" | "issuance" | "created_at">, t: TFunction, locale: string): string {
  return (countedSend(record)?.number ?? record.operation?.number) || draftReference(record, t, locale);
}
