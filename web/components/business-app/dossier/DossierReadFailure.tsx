"use client";

import { FileX2, Trash2 } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ReceiptAttention } from "@/lib/business-api";
import { dangerButtonClass, dangerIconButtonClass } from "../business-ui";
import { useRecordTray } from "../record-tray";
import styles from "./dossier.module.css";

const explanations: Partial<Record<ReceiptAttention, string>> = {
  not_a_receipt: "business.file_read.not_a_receipt_body",
  outcome_unknown: "business.file_read.outcome_unknown_body",
  read_deadline_passed: "business.file_read.read_deadline_passed_body",
  unreadable: "business.file_read.unreadable_body",
};

/** Reasons titled with other words than `business.attention_short`. A cut-off answer has none of its own yet (#2660), so it shows the list's label for a read that failed. */
export const READ_FAILURE_TITLES: Partial<Record<ReceiptAttention, string>> = {
  answer_cut_off: "business.bandeja.label.cant_read",
  not_a_receipt: "business.file_read.not_a_receipt_title",
  unreadable: "business.file_read.unreadable_title",
};

export default function DossierReadFailure({ reason, retry, problem, children }: { reason: ReceiptAttention; retry: boolean; problem: string | null; children?: ReactNode }) {
  const { t } = useTranslation();
  const title = READ_FAILURE_TITLES[reason] ?? `business.attention_short.${reason}`;
  const body = explanations[reason];
  return <section role="alert" aria-label={t("business.bandeja.label.cant_read")} className={`rounded-surface ${styles.failedRead}`} data-testid="receipt-attention">
    <span className={`rounded-item ${styles.failedIcon}`}><FileX2 size={22} aria-hidden="true" /></span>
    <h3>{t(title)}</h3>
    {body ? <p>{t(body)}</p> : null}
    {retry ? <p className={styles.retryConsent}>{t("business.review.retry_consent")}</p> : null}
    {children}
    {problem ? <p>{problem}</p> : null}
  </section>;
}

export function ReadStateDelete({ onClick, disabled }: { onClick: () => void; disabled: boolean }) {
  const { t } = useTranslation();
  const tray = useRecordTray();
  const narrow = tray ? tray.narrow === true : true;
  const label = t("business.document_delete.menu");
  return <button type="button" title={narrow ? label : undefined} aria-label={label} disabled={disabled} onClick={onClick}
    className={narrow ? dangerIconButtonClass : dangerButtonClass}>
    <Trash2 size={16} aria-hidden="true" />{narrow ? null : label}
  </button>;
}
