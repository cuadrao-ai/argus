"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { AlertCircle, ChevronRight, Loader2 } from "lucide-react";
import { supportEmail } from "@/lib/support-email";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { FOCUS_RING } from "../foundation/presentation";
import { primaryButtonClass, quietButtonClass, secondaryButtonClass } from "../business-ui";
import { dgiiOptionLabel } from "../receipt-fact-presentation";
import { useInvoiceWords } from "./InvoiceDocument";
import type { InvoicePreview } from "./invoice-preview-model";
import { fieldRows, issuerNames, notSentWords, type FieldStep } from "./invoice-words";
import type { OpenReview } from "./use-invoice-review";
import styles from "./invoicing-preview.module.css";

export function SupportLine() {
  const { t } = useInvoiceWords();
  const [before, after] = t("business.invoicing.support", { supportEmail }).split(supportEmail);
  return <p>{before}<a className={`rounded-mark font-medium underline decoration-black/25 underline-offset-4 ${FOCUS_RING}`} href={`mailto:${supportEmail}`}>{supportEmail}</a>{after}</p>;
}

export default function InvoiceReviewStep({ view, invoice, links, document, canManage, onStep, onRetry }: { view: OpenReview; invoice: InvoicePreview; links: ReactNode; document: ReactNode; canManage: boolean; onStep: (step: FieldStep) => void; onRetry: () => void }) {
  const { t, locale } = useInvoiceWords();
  const spoken = useRef<HTMLElement | null>(null), said = (node: HTMLElement | null) => { spoken.current = node; };
  useEffect(() => { spoken.current?.focus(); }, [view.kind]);
  const type = t(`business.comprobante_type.${invoice.documentType}`);
  if (view.kind === "fields") return <ul ref={said} tabIndex={-1} className={styles.missing}>{fieldRows(t, view.errors, invoice, locale).map(row => <li key={row.field}><button type="button" className={FOCUS_RING} onClick={() => onStep(row.step)}><span><strong>{row.label}</strong><small><AlertCircle size={16} aria-hidden="true" />{row.reason}</small></span><ChevronRight size={18} aria-hidden="true" /></button></li>)}</ul>;
  if (view.kind === "issuer") return <><ul ref={said} tabIndex={-1} className={styles.missing} data-names>{issuerNames(t, view.errors).map(name => <li key={name}><div><AlertCircle size={18} aria-hidden="true" /><strong>{name}</strong></div></li>)}</ul>{canManage ? null : <p className={styles.muted}>{t("business.settings.read_only")}</p>}</>;
  if (view.kind === "certificate" || view.kind === "numbers") return <div ref={said} tabIndex={-1} className={styles.notice}><strong>{view.kind === "certificate" ? t("business.invoicing.certificate_missing") : t("business.invoicing.numbers_missing", { type })}</strong><SupportLine /></div>;
  if (view.kind === "conflict" || view.kind === "failed") return <div role="alert" className={styles.notice}><p>{t(`business.invoicing.${view.kind === "conflict" ? "conflict" : "load_failed"}`)}</p><button type="button" className={quietButtonClass} onClick={onRetry}>{view.kind === "conflict" ? t("business.invoicing.reload") : t("common.retry")}</button></div>;
  const notice = "notice" in view ? view.notice : null, failure = notice && notice !== "changed" ? { ...notice, ...notSentWords(t, notice.diagnostic) } : null;
  const fiscal = "copy" in view ? view.copy : { document_type: invoice.documentType, ...invoice.fiscalInput };
  return <>
    {links}
    {view.kind === "lost" ? <div ref={said} tabIndex={-1} role="alert" className={styles.notice}><p>{t("business.invoicing.unknown_help")}</p>{view.failed ? <p>{t("common.refresh_failed")}</p> : null}</div> : null}
    {notice === "changed" ? <div ref={said} tabIndex={-1} role="alert" className={styles.notice}>{t("business.invoicing.review_changed")}</div> : null}
    {failure ? <div ref={said} tabIndex={-1} role="alert" className={styles.notice}>
      {[...failure.lines, ...(failure.ask ? [failure.ask] : [])].map(line => <p key={line}>{line}</p>)}
      {failure.help === "support" ? <SupportLine /> : failure.help === "mistake" ? <><p>{t("auth.business_unavailable.body", { supportEmail })}</p>{failure.reference ? <ReferenceCode reference={failure.reference} /> : null}</> : null}
    </div> : null}
    {document}
    <dl className={styles.facts}>
      <div><dt>{t("business.comprobante_type.title")}</dt><dd>{t(`business.comprobante_type.${fiscal.document_type}`)}</dd></div>
      <div><dt>{t("business.invoicing.payment_type")}</dt><dd>{fiscal.payment_type ? t(`business.invoicing.${fiscal.payment_type}`) : "-"}</dd></div>
      <div><dt>{t("business.invoicing.income_type")}</dt><dd>{fiscal.income_type ? dgiiOptionLabel(t, "income_type", String(fiscal.income_type)) : "-"}</dd></div>
    </dl>
  </>;
}

/** Whether a state of Revisar has a button to go on. */
export const hasPrimary = (view: OpenReview, canManage: boolean) => view.kind === "issuer" ? canManage : ["checking", "ready", "issuing", "lost"].includes(view.kind);

/** «Emitiendo…», «Consultar estado» and «Emitir factura» are one button on the page, so a press that began on one can end as a click on another. Each records its press. */
export function ReviewPrimary({ view, canManage, className, onBusiness, onPress, onIssue, onCheck }: { view: OpenReview; canManage: boolean; className: string; onBusiness: () => void; onPress: () => void; onIssue: (byPointer: boolean) => void; onCheck: () => void }) {
  const { word, t } = useInvoiceWords();
  const shape = `${primaryButtonClass} ${className}`;
  if (view.kind === "issuer") return canManage ? <button type="button" className={shape} onClick={onBusiness}>{word("readiness_settings")}</button> : null;
  if (view.kind === "issuing") return <button type="button" className={shape} aria-busy="true" aria-disabled="true" onPointerDown={onPress}><Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />{t("business.invoicing.issuing")}</button>;
  if (view.kind === "lost") return <button type="button" className={`${secondaryButtonClass} ${className} ${view.reading ? "opacity-40" : ""}`} aria-disabled={view.reading || undefined} onPointerDown={onPress} onClick={onCheck}>{word("check_status")}</button>;
  if (view.kind !== "checking" && view.kind !== "ready") return null;
  const off = view.kind !== "ready" || !view.tappable;
  return <button type="button" className={`${shape} ${off ? "opacity-40" : ""}`} aria-disabled={off || undefined} onPointerDown={onPress} onClick={event => onIssue(event.detail > 0)}>{t("business.invoicing.submit")}</button>;
}
