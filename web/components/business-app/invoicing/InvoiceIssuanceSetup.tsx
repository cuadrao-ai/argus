"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Check, ShieldCheck, Hash, Building2, ArrowUpRight } from "lucide-react";
import { useTranslation } from "react-i18next";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { fieldClass, fieldLabelClass } from "@/components/ui/form-field";
import { primaryButtonClass, quietButtonClass } from "../business-ui";
import * as api from "@/lib/business-invoices-api";
import { invoiceProblemKey } from "./invoice-problems";
import { InvoiceDate } from "./InvoiceDocument";
import styles from "./invoicing-preview.module.css";
import ui from "./invoice-issuance.module.css";

export type SetupTransport = Pick<typeof api, "saveInvoicingSetup"|"installInvoiceCertificate"|"addNumberRange">;
type SetupSection = "business" | "certificate" | "ranges";
export default function InvoiceIssuanceSetup({ scope, setup, onClose, onProfile, refresh, transport }: {
  scope:api.InvoiceScope; setup:api.InvoicingSetup; onClose:()=>void; onProfile:()=>void;
  refresh: (signal:AbortSignal)=>Promise<void>; transport:SetupTransport;
}) {
  const { t } = useTranslation();
  const words = (key:string) => t(`business.invoicing.${key}`);
  const [section,setSection] = useState<SetupSection>("business");
  const [busy,setBusy] = useState(false), [feedback,setFeedback] = useState<string|null>(null);
  const active = useRef<AbortController|null>(null);
  useEffect(() => () => active.current?.abort(), []);
  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.current || !setup.permissions.configure) return;
    const form = event.currentTarget, fields = new FormData(form);
    const value = (key:string) => String(fields.get(key) ?? "").trim();
    const abort = new AbortController(); active.current = abort;
    setBusy(true); setFeedback(null);
    try {
      if (section === "certificate") {
        const file = fields.get("file"), password = fields.get("password");
        if (!(file instanceof File) || typeof password !== "string") return;
        await transport.installInvoiceCertificate(scope, file, password, abort.signal);
        form.reset();
      } else if (section === "ranges") {
        await transport.addNumberRange(scope, {kind:value("kind") as api.NumberRangeInput["kind"],authorization_number:value("authorization_number"),first_number:value("first_number"),last_number:value("last_number"),expires_on:value("expires_on") || null}, abort.signal);
        form.reset();
      } else {
        await transport.saveInvoicingSetup(scope, {branch:value("branch"), income_type:Number(value("income_type")) as api.SetupInput["income_type"], payment_type:value("payment_type") as api.SetupInput["payment_type"]}, abort.signal);
      }
      await refresh(abort.signal);
      if (!abort.signal.aborted) setFeedback("saved");
    } catch(error) { if (!abort.signal.aborted) setFeedback(error instanceof api.InvoiceProblem ? invoiceProblemKey(error.code) ?? "setup_failed" : "setup_failed"); }
    finally { if (!abort.signal.aborted) setBusy(false); active.current = null; }
  }
  return <AdaptivePanel title={words("setup_title")} summary={setup.profile.legal_name || ""} width="record" onClose={onClose} dismissible={!busy} closeLabel={t("common.close")}>
    <div className={styles.panelBody}>
      <div className={ui.sectionTabs}>{(["business","certificate","ranges"] as const).map((key,i) => {
        const Icon=[Building2,ShieldCheck,Hash][i];
        return <button key={key} type="button" disabled={busy} aria-pressed={section===key} className={quietButtonClass} onClick={() => {setSection(key);setFeedback(null);}}><Icon size={16}/>{words(`setup_${key}`)}</button>;
      })}</div>
      {section==="business" ? <div className={`${ui.card} rounded-surface`}>
        <strong>{setup.profile.legal_name || setup.profile.trade_name}</strong>
        <span>{setup.profile.rnc}</span><span>{setup.profile.address}</span><span>{words(setup.email_configured ? "business_email_configured" : "business_email_missing")}</span>
        <button type="button" className={quietButtonClass} onClick={onProfile}>{words("open_business_profile")} <ArrowUpRight size={15}/></button>
      </div> : null}
      {section==="certificate" && !setup.certificate ? <p className={styles.muted}>{words("no_certificate")}</p>:null}
      {section==="certificate" && setup.certificate ? <p className={styles.notice}><ShieldCheck size={17}/> {words("certificate_until")} <InvoiceDate date={setup.certificate.expires_on}/></p> : null}
      {section==="ranges" && !setup.ranges.length ? <p className={styles.muted}>{words("no_ranges")}</p>:null}
      {section==="ranges" ? <ul className={ui.rangeList}>{setup.ranges.map(range=><li key={range.id} className="rounded-item"><strong>{range.first_number} … {range.last_number}</strong><span>{t("business.invoicing.remaining_numbers",{count:range.remaining})}</span>{range.next_number ? <span>{words("range_next")}: {range.next_number}</span> : null}{range.expires_on ? <small>{words("range_expiry")}: <InvoiceDate date={range.expires_on}/></small> : null}</li>)}</ul> : null}
      {setup.permissions.configure ? <form key={section} className={ui.setupFields} onSubmit={save} onChange={()=>setFeedback(null)}>
        <fieldset className="contents" disabled={busy}>
          {section==="business" ? <>
            <label className={fieldLabelClass}>{words("branch")}<input className={fieldClass} name="branch" defaultValue={setup.profile.branch || ""}/></label>
            <label className={fieldLabelClass}>{words("income_type")}<select className={fieldClass} name="income_type" defaultValue={setup.defaults.income_type}>{[1,2,3,4,5,6].map(i=><option key={i} value={i}>{words(`income_${i}`)}</option>)}</select></label>
            <label className={fieldLabelClass}>{words("payment_type")}<select className={fieldClass} name="payment_type" defaultValue={setup.defaults.payment_type}>{["cash","credit"].map(v=><option key={v} value={v}>{words(v)}</option>)}</select></label>
          </> : section==="certificate" ? <>
            <label className={fieldLabelClass}>{words("certificate_file")}<input className={fieldClass} name="file" required type="file" accept=".p12,.pfx"/></label>
            <label className={fieldLabelClass}>{words("certificate_password")}<input className={fieldClass} name="password" required type="password" autoComplete="new-password"/></label>
          </> : <>
            <label className={fieldLabelClass}>{t("business.invoicing_preview.document_type")}<select className={fieldClass} name="kind">{["E31","E32"].map(k=><option key={k} value={k}>{t(`business.invoicing_preview.document_${k}`)}</option>)}</select></label>
            {(["authorization_number","first_number","last_number","expires_on"] as const).map(k=><label className={fieldLabelClass} key={k}>{words(k)}<input className={fieldClass} name={k} required={k!=="expires_on"} type={k==="expires_on"?"date":"text"}/></label>)}
          </>}
          <button type="submit" className={primaryButtonClass}>{busy ? words("saving") : section==="ranges" ? words("add_range") : t("common.save")}</button>
        </fieldset>
        {feedback==="saved"?<p role="status" className={ui.feedback}><Check size={16}/>{words("saved")}</p>:feedback?<p role="alert" className={styles.error}>{words(feedback)}</p>:null}
      </form> : null}
    </div>
  </AdaptivePanel>;
}
