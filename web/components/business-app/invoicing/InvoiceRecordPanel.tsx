"use client";

import { Fragment, useEffect, useRef, type ReactNode } from "react";
import { Download, FileCode2, Loader2, Share } from "lucide-react";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { countedSend, editableStage, filesHere, type InvoiceIssuer, type InvoiceStage, type SavedInvoice, type SendState } from "@/lib/business-invoices-api";
import { supportEmail } from "@/lib/support-email";
import DossierDocument from "../dossier/DossierDocument";
import { StatusPill, type StatusChipTone } from "../foundation/StatusChip";
import { MenuItem, ReceiptMoreMenu } from "../ReceiptReviewFooter";
import DgiiAnswer from "./DgiiAnswer";
import { useInvoiceWords } from "./InvoiceDocument";
import InvoicePaper from "./InvoicePaper";
import { SupportLine } from "./InvoiceReviewStep";
import InvoiceUnavailableBlocks from "./InvoiceUnavailableBlocks";
import PanelFooter, { PanelButton } from "./PanelFooter";
import { invoiceForEditor } from "./invoice-editor-adapter";
import { paperFromCopy, paperFromDraft } from "./invoice-paper";
import styles from "./invoice-record.module.css";
import { invoiceNumber } from "./invoice-reference";
import { notSentWords } from "./invoice-words";
import type { InvoiceFiles } from "./use-invoice-files";

/** The tone and the word of each stage the server names. The word is for one invoice: the tabs count many and have their own. */
const STAGES: Record<InvoiceStage, [tone: StatusChipTone, word: string]> = {
  draft: ["neutral", "business.invoicing_preview.state_draft"], issued: ["approved", "business.invoicing_preview.state_issued"], processing: ["neutral", "business.invoicing.processing"],
  rejected: ["attention", "business.invoicing_preview.fiscal_rejected"], uncertain: ["caution", "business.invoicing.uncertain_stage"],
};
export function StageBadge({ stage }: { stage: InvoiceStage }) {
  const { t } = useInvoiceWords(), [tone, word] = STAGES[stage];
  return <StatusPill tone={tone} data-stage={stage}>{t(word)}</StatusPill>;
}
/** What a send says beyond its stage. */
const SENDS: Partial<Record<SendState, string[]>> = { sending: ["business.invoicing.issuing"], waiting: ["business.invoicing.waiting"], unknown: ["business.invoicing.unknown", "business.invoicing.unknown_help"], accepted_conditional: ["business.invoicing_preview.fiscal_accepted_observations"] };

type Props = {
  record: SavedInvoice;
  business: string;
  /** The Business as a draft prints it, when somebody knows it. */
  issuer: InvoiceIssuer | null;
  may: { prepare: boolean };
  reads: { reading: boolean; ended: boolean; failed: boolean; checking: boolean; checked: number; check: () => void };
  files: InvoiceFiles | null;
  notes: ReactNode;
  locked: boolean;
  onClose: () => void;
  onEdit: () => void;
};
/** One invoice beside the list: what happened to it, its sheet, and the one thing to do next. */
export default function InvoiceRecordPanel({ record, business, issuer, may, reads, files, notes, locked, onClose, onEdit }: Props) {
  const { word, t } = useInvoiceWords(), { isBelowDesktop: inSheet } = useResponsiveLayout(), say = (...keys: string[]) => keys.map(key => t(key)).join(" ");
  const said = useRef<HTMLElement | null>(null), hold = (node: HTMLElement | null) => { said.current = node; };
  const attempt = record.issuance, sent = countedSend(record), rejected = sent !== null && record.stage === "rejected", number = invoiceNumber(record);
  const send = attempt ? SENDS[attempt.state] : undefined, why = attempt && !sent ? notSentWords(t, attempt.diagnostic) : null;
  // A line that asks to edit or to issue is only for a person who may do it.
  const asks = !may.prepare ? [] : rejected ? [say("business.invoicing.rejected", "business.invoicing.rejected_help")] : why?.ask ? [why.ask] : [];
  const lines = [...(send ? [say(...send)] : why ? [say("business.invoicing.not_issued", "business.invoicing.still_draft"), ...(why.reason ? [why.reason] : [])] : []), ...asks, ...(filesHere(record) === false ? [t("business.invoicing.originals_pending")] : [])];
  const speaks = Boolean(notes || files?.failed || lines.length || sent?.authority_reason || reads.failed || !may.prepare);
  // The focus is on what the invoice says: its lines, or its state alone. When the lines go while they hold it, the state takes it.
  useEffect(() => { const at = document.activeElement; if (!speaks && (!at?.isConnected || at === document.body)) said.current?.focus(); }, [speaks]);

  const FileIcon = files?.share ? Share : Download;
  const button = files ? <PanelButton busy={files.busy} onClick={files.share ?? (() => files.download("pdf"))}>{files.busy ? null : <FileIcon size={18} aria-hidden="true" />}{t(files.share ? "business.invoicing.share_invoice" : "business.invoicing.download_invoice")}</PanelButton>
    : may.prepare && (rejected || !sent && !record.operation) ? <PanelButton blocked={locked} onClick={onEdit}>{word(rejected ? "edit" : "editor_step_review")}</PanelButton>
    : reads.ended || reads.reading && record.stage === "uncertain" ? <PanelButton busy={reads.checking} onClick={reads.check}>{word("check_status")}</PanelButton> : null;
  const more = files ? <ReceiptMoreMenu id="invoice-more" groups={[<Fragment key="files">
    {files.share ? <MenuItem icon={Download} label={t("business.invoicing.download_pdf")} onSelect={() => files.download("pdf")} /> : null}
    <MenuItem icon={FileCode2} label={t("business.invoicing.download_xml")} onSelect={() => files.download("xml")} />
  </Fragment>]} /> : null;

  // While a send can count, the sheet is the copy that went out. A rejected invoice shows what is saved, which the person may have corrected.
  const own = invoiceForEditor(record.data, record.id);
  const paper = sent && !editableStage(record.stage) ? paperFromCopy(sent.representation, own)
    : paperFromDraft(own, { business, seller: sent?.representation.seller ?? issuer, amounts: record, number });
  const title = <>
    {word("invoice")}{number ? <span className="sr-only"> {number}</span> : null}
    <span ref={speaks ? undefined : hold} tabIndex={-1} role="status" className="ml-1.5 flex font-sans tracking-normal outline-none"><StageBadge stage={record.stage} /></span>
  </>;
  // The drawer hides an empty foot, which still tells the notices where the panel is. A bottom sheet would draw its line.
  return <AdaptivePanel title={title} titleClassName="flex items-center gap-2" width="record" modal={false} snaps={["full"]} initialSnap="full" initialFocusRef={said} closeLabel={t("common.close")} onClose={onClose}
    footer={button || !inSheet ? <PanelFooter more={more}>{button}</PanelFooter> : undefined}>
    <div className={inSheet ? styles.sheet : styles.drawer} data-testid="invoice-record">
      {speaks ? <div ref={hold} tabIndex={-1} role="status" className={`${styles.says} max-desktop:bg-white dark:max-desktop:bg-[#1f2225]`}>
        {reads.reading && record.stage !== "issued" ? <Loader2 size={18} className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
        <div>
          {notes}
          {files?.failed ? <p role="alert">{t("business.invoicing.download_failed")}</p> : null}
          {lines.map(line => <p key={`${reads.checked}:${line}`}>{line}</p>)}
          {why?.help === "support" ? <SupportLine /> : why?.help === "mistake" ? <p>{t("auth.business_unavailable.body", { supportEmail })}</p> : null}
          {sent?.authority_reason ? <DgiiAnswer {...sent.authority_reason} className={styles.muted} /> : null}
          {reads.failed ? <p>{t("common.refresh_failed")}</p> : null}
          {may.prepare ? null : <p>{t("business.invoicing.read_only")}</p>}
        </div>
      </div> : null}
      <DossierDocument extra={<InvoiceUnavailableBlocks />}><div className={styles.page}><InvoicePaper paper={paper} /></div></DossierDocument>
    </div>
  </AdaptivePanel>;
}
