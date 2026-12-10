"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { FileCheck2, Mail, RefreshCw, Printer, Download } from "lucide-react";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import * as api from "@/lib/business-invoices-api";
import { fieldClass, fieldLabelClass } from "@/components/ui/form-field";
import type { InvoicePaper } from "@/lib/invoice-representation";
import { primaryButtonClass, quietButtonClass } from "../business-ui";
import { invoiceReference } from "./invoice-reference";
import { invoiceStatusKey } from "./invoice-live-state";
import { invoiceProblemKey } from "./invoice-problems";
import { invoiceForEditor } from "./invoice-editor-adapter";
import InvoiceDocument, { printInvoiceDocument } from "./InvoiceDocument";
import InvoiceUnavailableBlocks from "./InvoiceUnavailableBlocks";
import styles from "./invoicing-preview.module.css";
import ui from "./invoice-issuance.module.css";

export type IssuanceTransport = Pick<typeof api,"reviewSavedInvoice"|"issueReviewedInvoice"|"reconcileInvoice"|"deliverInvoice"|"fetchArchivedInvoice">;
export default function InvoiceIssuePanel({scope, invoice, business,setup,prepare,download,blocked,transport,onEdit,onClose,onSaved,status,onAccessLost}:{
  scope:api.InvoiceScope;invoice:api.SavedInvoice;business:string;setup:api.InvoicingSetup|null;prepare:boolean;download:boolean;blocked:boolean;
  transport:IssuanceTransport;onEdit:()=>void;onClose:()=>void;onSaved:(record:api.SavedInvoice)=>void;status:ReactNode;onAccessLost:()=>void;
}) {
  const {t,i18n} = useTranslation();
  const words=(key:string)=>t(`business.invoicing.${key}`), preview=(key:string)=>t(`business.invoicing_preview.${key}`);
  const [review,setReview]=useState<api.SavedInvoiceReview|null>(null);
  const [feedback,setFeedback]=useState<string|null>(null), [busy,setBusy]=useState(false), [unknown,setUnknown]=useState(false);
  const [refCode,setRefCode]=useState<string|undefined>();
  const [paper,setPaper]=useState<InvoicePaper>("letter");
  const [mail,setMail]=useState(false), [email,setEmail]=useState(invoice.data.delivery.to || invoice.data.customer_input.email);
  const request=useRef<AbortController|null>(null);
  useEffect(()=>()=>request.current?.abort(),[]);
  const issue=invoice.issuance, editable=!issue && !invoice.operation;
  const approved=!!issue?.artifacts_ready, allowed=Boolean(setup?.permissions.issue && setup.dispatch_available);
  const representation=issue?.representation ?? review?.representation ?? null;
  const reference=invoiceReference(invoice,t,i18n.language);
  async function run(action:(signal:AbortSignal)=>Promise<void>, issueIntent=false) {
    if(request.current) return;
    const abort=new AbortController();request.current=abort;setBusy(true);setFeedback(null);setRefCode(undefined);
    try { await action(abort.signal); }
    catch(error) {
      if(abort.signal.aborted) return;
      if(error instanceof api.InvoiceProblem) setRefCode(error.requestId);
      if(error instanceof api.InvoiceScopeChanged || error instanceof api.InvoiceProblem && error.status===401) {onAccessLost();return;}
      if(issueIntent) {
        setReview(null);
        if(!(error instanceof api.InvoiceProblem) || error.status>=500) {setUnknown(true);setFeedback("send_unconfirmed");return;}
      }
      const key=error instanceof api.InvoiceProblem ? invoiceProblemKey(error.code) : null;
      setFeedback(key ?? (error instanceof api.InvoiceProblem && error.status===409 ? "review_changed" : error instanceof api.InvoiceProblem && error.status===422 ? "prepare_blocked" : "action_failed"));
    } finally {if(!abort.signal.aborted)setBusy(false);request.current=null;}
  }
  const reviewDraft=()=>run(async signal=>{const result=await transport.reviewSavedInvoice(scope,invoice.id,invoice.version,signal);if(!signal.aborted)setReview(result);});
  const send=()=>{if(!review || !allowed || unknown) return; void run(async signal=>{const result=await transport.issueReviewedInvoice(scope,invoice.id,invoice.version,review.digest,signal);if(!signal.aborted){setReview(null);onSaved(result);}},true);};
  const refresh=()=>run(async signal=>{const result=await transport.reconcileInvoice(scope,invoice.id,signal);if(!signal.aborted){onSaved(result);setUnknown(false);}});
  const artifact=(kind:"xml"|"pdf")=>run(async signal=>{const blob=await transport.fetchArchivedInvoice(scope,invoice.id,kind,signal);if(signal.aborted)return;const url=URL.createObjectURL(blob);const a=document.createElement("a");a.href=url;a.download=`${issue?.number}.${kind}`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
  return <AdaptivePanel title={review ? words("review_title") : reference} summary={business} width="record" onClose={onClose} dismissible={!busy} closeLabel={t("common.close")}>
    <div className={styles.panelBody}>
      {status}<p className={styles.badge}>{words(invoiceStatusKey(invoice))}</p>
      {issue?.diagnostic ? <p className={styles.notice}>{words(invoiceProblemKey(issue.diagnostic) ?? "diagnostic_unknown")}</p> : null}
      <InvoiceDocument invoice={invoiceForEditor(invoice.data,invoice.id,invoice.operation,reference)} business={business} connection={{amounts:invoice.amounts}} representation={representation ?? undefined} format={paper}/>
      {representation?.income_type ? <p className={styles.muted}>{words("income_type")}: {words(`income_${representation.income_type}`)}</p> : null}
      <div className={ui.actionArea} aria-busy={busy}>
        {review ? <>
          <p className={styles.notice}>{words("review_confirm")}</p>
          <div className={ui.actions}><button type="button" className={primaryButtonClass} disabled={!allowed || blocked || busy} onClick={send}>{words("submit")}</button><button type="button" className={quietButtonClass} disabled={busy} onClick={()=>setReview(null)}>{t("common.cancel")}</button></div>
        </> : editable && !unknown ? <>
          <div className={ui.actions}>
            {prepare ? <button type="button" className={quietButtonClass} disabled={blocked || busy} onClick={onEdit}>{preview("edit_draft")}</button> : null}
            {setup?.permissions.issue ? <button type="button" className={primaryButtonClass} disabled={!allowed || blocked || busy} onClick={()=>void reviewDraft()}><FileCheck2 size={16}/>{words("review_button")}</button> : null}
          </div>
          {setup?.permissions.issue && !allowed ? <p className={styles.muted}>{words("issuance_unavailable")}</p> : null}
          {Object.keys(invoice.field_errors).length ? <p className={styles.muted}>{words("prepare_blocked")}</p> : null}
        </> : !approved && (issue && issue.state!=="rejected" || unknown) ? <div><button className={quietButtonClass} type="button" disabled={busy} onClick={()=>void refresh()}><RefreshCw size={16}/>{words("refresh_state")}</button></div> : null}
        {approved && download ? <div className={ui.actions}>
          {(["xml","pdf"] as const).map(k=><button key={k} className={quietButtonClass} disabled={busy} onClick={()=>void artifact(k)}><Download size={16}/>{preview(`official_${k}`)}</button>)}
          <label className={fieldLabelClass}>{words("paper_size")}<select value={paper} className={fieldClass} onChange={e=>setPaper(e.target.value as InvoicePaper)}>{(["letter","thermal80","thermal58"] as const).map(k=><option key={k} value={k}>{words(`paper_${k}`)}</option>)}</select></label>
          <button className={quietButtonClass} onClick={event=>{if(!printInvoiceDocument(reference,()=>void artifact("pdf"),event.currentTarget.closest('[role="dialog"]')))setFeedback("print_failed");}}><Printer size={16}/>{preview("pdf")}</button>
        </div> : null}
        {approved && download && setup?.permissions.issue ? mail ? <form className={ui.setupFields} onSubmit={event=>{event.preventDefault();void run(async signal=>{await transport.deliverInvoice(scope,invoice.id,email,signal);if(!signal.aborted){setMail(false);setFeedback("delivery_recorded");}});}}><p className={styles.muted}>{words("local_mail_help")}</p><label className={fieldLabelClass}>{preview("email_to")}<input type="email" required autoComplete="off" value={email} onChange={e=>setEmail(e.target.value)} className={fieldClass}/></label><div className={ui.actions}><button type="submit" className={primaryButtonClass} disabled={busy}>{t("common.send")}</button><button type="button" className={quietButtonClass} disabled={busy} onClick={()=>setMail(false)}>{t("common.cancel")}</button></div></form> : <button type="button" className={quietButtonClass} onClick={()=>setMail(true)}><Mail size={16}/>{words("deliver_email")}</button> : null}
        {feedback ? <p role={feedback==="delivery_recorded"?"status":"alert"}>{feedback==="print_failed"?preview("print_blocked"):words(feedback)}</p>:null}
        {refCode?<ReferenceCode reference={refCode}/>:null}
        <InvoiceUnavailableBlocks delivery={approved}/>
      </div>
    </div>
  </AdaptivePanel>;
}
