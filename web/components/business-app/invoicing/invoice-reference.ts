import type { TFunction } from "i18next";
import type { ListedInvoice } from "@/lib/business-invoices-api";
import { formatDate } from "../business-format";

/** The number once a send holds one, and before that the draft's own name. */
export function invoiceReference(record: Pick<ListedInvoice, "operation" | "issuance" | "created_at">, t: TFunction, locale: string): string {
  const number = record.issuance && record.issuance.state !== "not_sent" ? record.issuance.number : record.operation?.number;
  if (number) return number;
  const instant = new Date(record.created_at);
  if (Number.isNaN(instant.getTime())) return t("business.invoicing.draft_reference_undated");
  return t("business.invoicing.draft_reference", { date: formatDate(instant, locale, { day: "numeric", month: "short", year: "numeric" }) });
}
