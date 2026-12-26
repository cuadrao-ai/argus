"use client";

import type { ReactNode, Ref } from "react";
import type { TFunction } from "i18next";
import { AlertCircle, ChevronRight, Loader2, Mail } from "lucide-react";
import { supportEmail } from "@/lib/support-email";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { FOCUS_RING } from "../foundation/presentation";
import { primaryButtonClass } from "../business-ui";
import DgiiAnswer from "./DgiiAnswer";
import { useInvoiceWords } from "./InvoiceDocument";
import InvoiceNote from "./InvoiceNote";
import frame from "./invoice-editor.module.css";
import type { InvoicePreview } from "./invoice-preview-model";
import { fieldRows, incomeTypeName, issuerNames, notSentWords, type FieldStep } from "./invoice-words";
import type { OpenReview, ReviewNotice } from "./use-invoice-review";

export function SupportLine({ className }: { className?: string }) {
  const { t } = useInvoiceWords();
  const [before, after] = t("business.invoicing.support", { supportEmail }).split(supportEmail);
  return <p className={className}>{before}<a className={`rounded-mark font-medium underline decoration-black/25 underline-offset-4 ${FOCUS_RING}`} href={`mailto:${supportEmail}`}>{supportEmail}</a>{after}</p>;
}

const FISCAL = "business.invoicing.";
const failureOf = (t: TFunction, notice: ReviewNotice | null) => notice && notice !== "changed" && "diagnostic" in notice ? { ...notice, ...notSentWords(t, notice.diagnostic) } : null;
/** Whether Revisar has news: a problem, or what came of a send. */
export const hasNews = (view: OpenReview) => "notice" in view ? view.notice !== null : view.kind !== "checking";

/** What each state says: its heading, then its lines. A line that does not apply is empty. */
function wordsOf(t: TFunction, view: OpenReview, documentType: InvoicePreview["documentType"], canManage: boolean): string[] {
  const say = (...keys: string[]) => keys.map(key => t(`${FISCAL}${key}`)).join(" ");
  if ("notice" in view) {
    const { notice } = view, failure = failureOf(t, notice);
    if (failure) return [say("not_issued"), [failure.draft ? say("still_draft") : "", failure.reason, failure.ask].filter(Boolean).join(" ")];
    if (notice === "changed") return [say("review_changed"), say("review_changed_help")];
    return notice ? [say("rejected"), say("rejected_help")] : [t("business.invoicing_preview.editor_review_heading"), say("review_help")];
  }
  if (view.kind === "lost") return [say("unknown"), say("unknown_help"), view.failed ? t("common.refresh_failed") : ""];
  if (view.kind === "issuer") return [t("workspace_setup_preview.invoice_needs_title"), canManage ? "" : t("business.settings.read_only")];
  if (view.kind === "checking") return [t("workspace_setup_preview.checking_short"), say("review_help")];
  if (view.kind === "fields") return [say("review_fields"), say("draft_kept")];
  if (view.kind === "failed") return [say("load_failed"), say("draft_kept")];
  return [view.kind === "certificate" ? say("certificate_missing") : t(`${FISCAL}numbers_missing`, { type: say(`type_${documentType}`).toLowerCase() }), say("draft_kept", "support_help")];
}

type Props = {
  view: OpenReview; invoice: InvoicePreview; canManage: boolean;
  /** What the step says, which takes the focus. */
  words: Ref<HTMLDivElement>;
  /** Where the step holds them: the button on a computer, the invoice when it is not beside. */
  primary: ReactNode; paper: ReactNode;
  onStep: (step: FieldStep, field: string) => void;
};
export default function InvoiceReviewStep({ view, invoice, canManage, words, primary, paper, onStep }: Props) {
  const { t, locale } = useInvoiceWords();
  const notice = "notice" in view ? view.notice : null, failure = failureOf(t, notice);
  const [heading, ...lines] = wordsOf(t, view, invoice.documentType, canManage).filter(Boolean);
  const incomeType = "copy" in view ? view.copy.income_type : invoice.fiscalInput.income_type;
  return <>
    <div ref={words} tabIndex={-1} role={hasNews(view) ? "alert" : "status"} className="outline-none">
      <h3 className={frame.heading}>{heading.replace(/\.$/, "")}</h3>
      {lines.map(line => <p key={line} className={frame.under}>{line}</p>)}
      {notice && notice !== "changed" && "rejected" in notice && notice.rejected ? <DgiiAnswer {...notice.rejected} className={frame.under} /> : null}
      {failure?.help === "support" ? <SupportLine className={frame.under} /> : failure?.help === "mistake" ? <p className={frame.under}>{t("auth.business_unavailable.body", { supportEmail })}{failure.reference ? <span className="block"><ReferenceCode reference={failure.reference} /></span> : null}</p> : null}
    </div>
    {view.kind === "fields" ? <ul className={frame.missing}>{fieldRows(t, view.errors, invoice, locale).map(row => <li key={row.field}><button type="button" className={FOCUS_RING} onClick={() => onStep(row.step, row.field)}><span><b>{row.label}</b><small><AlertCircle size={15} aria-hidden="true" />{row.reason}</small></span><ChevronRight size={18} aria-hidden="true" /></button></li>)}</ul> : null}
    {view.kind === "issuer" ? <ul className={frame.missing}>{issuerNames(t, view.errors).map(name => <li key={name}><div><AlertCircle size={18} aria-hidden="true" />{name}</div></li>)}</ul> : null}
    {incomeType && incomeType !== 1 ? <div className={frame.income}><InvoiceNote tone="hint">{t(`${FISCAL}income_type`)}: {incomeTypeName(t, incomeType)}</InvoiceNote></div> : null}
    {primary}
    {paper}
  </>;
}

type PrimaryProps = { view: OpenReview; className: string; onPress: () => void; onIssue: (byPointer: boolean) => void; onCheck: () => void; onBusiness: () => void; onComplete: () => void; onRetry: () => void };
/** The one button of Revisar. The states share it, so a press can begin on one and end as a click on another: each records its press, and only Emitir answers the second click of a double click. */
export function ReviewPrimary({ view, className, onPress, onIssue, onCheck, onBusiness, onComplete, onRetry }: PrimaryProps) {
  const { word, t } = useInvoiceWords();
  const busy = view.kind === "issuing" || view.kind === "lost" && view.reading, off = busy || view.kind === "checking" || view.kind === "ready" && !view.tappable;
  const shape = `${primaryButtonClass} min-h-12 ${off ? "cursor-progress! opacity-75" : ""} ${className}`;
  if (view.kind === "certificate" || view.kind === "numbers") return <a className={shape} href={`mailto:${supportEmail}`} onPointerDown={onPress} onClick={event => { if (event.detail > 1) event.preventDefault(); }}><Mail size={18} className="shrink-0" aria-hidden="true" />{t(`${FISCAL}support_write`, { supportEmail })}</a>;
  const [name, act] = view.kind === "fields" ? [t(`${FISCAL}complete`), onComplete] : view.kind === "issuer" ? [word("readiness_settings"), onBusiness] : view.kind === "failed" ? [t("common.retry"), onRetry] : view.kind === "lost" ? [word("check_status"), onCheck] : [t(`${FISCAL}${view.kind === "issuing" ? "issuing" : "submit"}`), null];
  return <button type="button" className={shape} aria-busy={busy || undefined} aria-disabled={off || undefined} onPointerDown={onPress} onClick={event => { if (!act) onIssue(event.detail > 0); else if (event.detail <= 1) act(); }}>{busy ? <Loader2 size={18} className="shrink-0 animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}{name}</button>;
}
