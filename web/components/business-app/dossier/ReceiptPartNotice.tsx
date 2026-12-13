"use client";

import { CircleAlert, Clock3, ScanText } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { ReceiptPart } from "@/lib/business-dossier";

export default function ReceiptPartNotice({ part }: { part?: ReceiptPart }) {
  const { t } = useTranslation();
  if (!part || part.read_state === "read") return null;
  const kind = part.read_state;
  const Icon = kind === "cant_read" ? CircleAlert : kind === "reading" ? ScanText : Clock3;
  const key = {
    cant_read: "business.dossier.parts.failed",
    held_day: "business.file_read.held_day",
    held_month: "business.attention_short.read_budget_month",
    not_read: "business.dossier.placeholder.gap.not_read.title",
    reading: "business.bandeja.label.reading",
  }[kind];
  return <p data-testid="receipt-part-notice" data-state={kind} role={kind === "cant_read" ? "alert" : "status"}
    className={`flex items-center gap-3 rounded-item bg-[var(--d-hair)] px-4 py-3.5 text-[14px] leading-5 ${kind === "cant_read" ? "text-[#9e2f39] dark:text-[#ec9aa0]" : "text-[var(--d-soft)]"}`}>
    <Icon size={18} className="shrink-0" aria-hidden="true" />{t(key)}
  </p>;
}
