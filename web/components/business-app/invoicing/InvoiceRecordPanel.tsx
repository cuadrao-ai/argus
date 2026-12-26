"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { Download, Loader2 } from "lucide-react";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { countedSend, editableStage, type InvoiceStage, type SavedInvoice } from "@/lib/business-invoices-api";
import { supportEmail } from "@/lib/support-email";
import { primaryButtonClass, secondaryButtonClass } from "../business-ui";
import DossierDocument from "../dossier/DossierDocument";
import { StatusPill, type StatusChipTone } from "../foundation/StatusChip";
import InvoiceDocument, { useInvoiceWords } from "./InvoiceDocument";
import InvoiceUnavailableBlocks from "./InvoiceUnavailableBlocks";
import { SupportLine } from "./InvoiceReviewStep";
import { invoiceForEditor, printedInvoice } from "./invoice-editor-adapter";
import { notSentWords } from "./invoice-words";
import styles from "./invoicing-preview.module.css";

/** The tone and the word of each stage the server names. The word is for one invoice: the tabs count many and have their own. */
const STAGES: Record<InvoiceStage, [tone: StatusChipTone, word: string]> = {
  draft: ["neutral", "business.invoicing_preview.state_draft"], issued: ["approved", "business.invoicing_preview.state_issued"], processing: ["neutral", "business.invoicing.processing"],
  rejected: ["attention", "business.invoicing_preview.fiscal_rejected"], uncertain: ["caution", "business.invoicing.uncertain_stage"],
};
export function StageBadge({ stage }: { stage: InvoiceStage }) {
  const { t } = useInvoiceWords(), [tone, word] = STAGES[stage];
  return <StatusPill tone={tone} data-stage={stage}>{t(word)}</StatusPill>;
}

export default function InvoiceRecordPanel({ record, reference, business, may, reads, notes, locked, onClose, onEdit, onReview, onDownload }: {
  record: SavedInvoice; reference: string; business: string; may: { prepare: boolean; download: boolean }; notes: ReactNode; locked: boolean;
  reads: { reading: boolean; ended: boolean; failed: boolean; checking: boolean; checked: number; check: () => void };
  onClose: () => void; onEdit: () => void; onReview: () => void; onDownload: (number: string, kind: "xml" | "pdf") => void;
}) {
  const { word, t } = useInvoiceWords();
  const said = useRef<HTMLElement | null>(null), hold = (node: HTMLElement | null) => { said.current = node; };
  const attempt = record.issuance, state = attempt?.state ?? null, sent = countedSend(record), rejected = sent !== null && record.stage === "rejected";
  const files = sent && record.stage === "issued" ? sent.artifacts_ready : null;
  const why = attempt && !sent ? notSentWords(t, attempt.diagnostic) : null, answer = sent?.authority_reason ?? null;
  // A line that asks to edit or to issue is only for a person who may do it.
  const asks = !may.prepare ? [] : rejected ? [t("business.invoicing.rejected_help")] : why?.ask ? [why.ask] : [];
  const lines = [
    ...(state === "sending" ? [t("business.invoicing.issuing")] : state === "waiting" ? [t("business.invoicing.waiting")] : state === "unknown" ? [t("business.invoicing.unknown_help")] : state === "accepted_conditional" ? [word("fiscal_accepted_observations")] : why?.lines ?? []),
    ...asks, ...(files === false ? [t("business.invoicing.originals_pending")] : []),
  ];
  const more = Boolean(notes || lines.length || answer || reads.failed || !may.prepare);
  // The focus is on what the invoice says: its lines, or its state alone. When the lines go while they hold it, the state takes it.
  useEffect(() => { const at = document.activeElement; if (!more && (!at?.isConnected || at === document.body)) said.current?.focus(); }, [more]);
  const actions = !sent ? may.prepare && !record.operation ? <><button type="button" className={secondaryButtonClass} disabled={locked} onClick={onEdit}>{word("edit_draft")}</button><button type="button" className={primaryButtonClass} disabled={locked} onClick={onReview}>{word("editor_step_review")}</button></> : null
    : rejected ? may.prepare ? <button type="button" className={primaryButtonClass} disabled={locked} onClick={onEdit}>{word("edit")}</button> : null
    : files ? may.download ? (["xml", "pdf"] as const).map(kind => <button type="button" className={secondaryButtonClass} key={kind} onClick={() => onDownload(sent.number, kind)}><Download size={17} aria-hidden="true" />{word(`official_${kind}`)}</button>) : null
    // While it asks, the button is off with `aria-disabled`: a disabled button drops the keyboard focus.
    : reads.ended ? <button type="button" className={`${secondaryButtonClass} aria-disabled:opacity-40`} aria-disabled={reads.checking || undefined} onClick={reads.check}>{word("check_status")}</button> : null;
  // While a send can count, the document is the copy that went out. A rejected invoice shows what is saved, which the person may have corrected.
  const base = invoiceForEditor(record.data, record.id, null, reference), printed = sent && !editableStage(record.stage) ? printedInvoice(base, sent.representation) : null;
  return <AdaptivePanel title={sent?.number ?? record.operation?.number ?? word("draft_title")} summary={<span ref={more ? undefined : hold} tabIndex={-1} role="status"><StageBadge stage={record.stage} /></span>} width="record" snaps={["full"]} initialSnap="full" initialFocusRef={said} onClose={onClose} closeLabel={t("common.close")} footer={actions ? <div className="flex flex-wrap justify-end gap-2 max-desktop:[&>button]:flex-1">{actions}</div> : undefined}>
    <div className={styles.record} data-testid="invoice-record">
      {more ? <div ref={hold} tabIndex={-1} role="status" className={styles.recordState}>
        {notes}
        {lines.map((line, index) => <p key={`${reads.checked}:${line}`} className="flex items-start gap-2">{index === 0 && (reads.reading || reads.checking) ? <Loader2 className="mt-[3px] h-4 w-4 shrink-0 animate-spin text-[var(--cuadrao-green)] motion-reduce:animate-none" aria-hidden="true" /> : null}<span>{line}</span></p>)}
        {why?.help === "support" ? <SupportLine /> : why?.help === "mistake" ? <p>{t("auth.business_unavailable.body", { supportEmail })}</p> : null}
        {answer ? <div className={styles.dgiiAnswer}><p>{t("business.invoicing.dgii_code", { code: answer.code })}</p>{answer.message ? <p>{answer.message}</p> : null}</div> : null}
        {state === "unknown" && reads.ended ? <SupportLine /> : null}
        {reads.failed ? <p>{t("common.refresh_failed")}</p> : null}
        {may.prepare ? null : <p>{t("business.invoicing.read_only")}</p>}
      </div> : null}
      <DossierDocument><InvoiceDocument invoice={printed?.invoice ?? base} business={business} connection={printed?.connection ?? { amounts: record.amounts, lines: record.line_amounts, seller: sent?.representation.seller }} /></DossierDocument>
      <InvoiceUnavailableBlocks />
    </div>
  </AdaptivePanel>;
}
