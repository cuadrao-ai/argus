"use client";

import { businessDay } from "@/lib/business-day";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUpRight, Check, Download, Mail, Link2, Plus } from "lucide-react";
import emailAddress from "@cuadrao/shared/email-address.json";
import { emailAddressValid } from "@/lib/email-address";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { FormField, useFieldChecks } from "@/components/ui/FormField";
import { primaryButtonClass, quietButtonClass, secondaryButtonClass } from "../business-ui";
import DossierDocument from "../dossier/DossierDocument";
import { ToolbarPicker } from "../transacciones/RecordsToolbar";
import InvoiceDocument, { InvoiceDate, InvoiceMoney, printInvoiceDocument, useInvoiceWords } from "./InvoiceDocument";
import InvoiceCorrectionForm, { InvoiceCorrectionHistory } from "./InvoiceCorrections";
import InvoiceDateField from "./InvoiceDateField";
import PanelFooter, { PanelButton } from "./PanelFooter";
import SampleInvoiceBadge from "./SampleInvoiceBadge";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import { hundredths, invoiceSettlement, invoiceStage, isInvoiceVoid, validIsoDate, type InvoiceCommand, type InvoicePayment, type InvoicePreview } from "./invoice-preview-model";
import record from "./invoice-record.module.css";
import styles from "./invoicing-preview.module.css";

export type InvoiceDossierView = "detail" | "customer" | "delivery" | "payment" | "correction";

/** What each of these pieces adds to the open invoice. With all of them hidden it is the state, the document and one button, as on the connected screen. */
const ADDED = ["balance", "payments", "corrections", "delivery"] as const;

/** `leave` runs a way out, asking first while the open form holds typed work; a save goes back by `onView` alone. */
export default function InvoiceDossier({ invoice, business, view, onView, onDirty, leave, dispatch, onClose, onEdit }: { invoice: InvoicePreview; business: string; view: InvoiceDossierView; onView: (view: InvoiceDossierView) => void; onDirty: (dirty: boolean) => void; leave: (proceed: () => void) => void; dispatch: (action: InvoiceCommand) => void; onClose: () => void; onEdit: () => void }) {
  const { word, t } = useInvoiceWords(), { isBelowDesktop: inSheet } = useResponsiveLayout();
  const amount = invoiceSettlement(invoice);
  const [printError, setPrintError] = useState(false);
  const [balance, payments, corrections, delivery] = ADDED.map(invoicePieceShown), detail = view === "detail";
  const print = () => setPrintError(!printInvoiceDocument(invoice.reference));
  const blocked = printError ? <p role="alert" className={styles.error}>{word("print_blocked")}</p> : null;
  const title = detail ? <>{word("invoice")}<span className="sr-only"> {invoice.reference}</span><span className="ml-1.5 flex font-sans tracking-normal"><SampleInvoiceBadge invoice={invoice} /></span></> : word(view === "customer" ? "customer_preview" : view === "payment" ? "record_payment" : view === "correction" ? "correct_invoice" : "prepare_delivery");
  // The connected panel's buttons: a draft goes to Revisar, an issued invoice gives its file. The sample's file is its printed document.
  const button = !detail ? null : invoice.issuance === "draft" ? <PanelButton onClick={onEdit}>{word("editor_step_review")}</PanelButton>
    : invoiceStage(invoice) === "issued" ? <PanelButton onClick={print}><Download size={18} aria-hidden="true" />{t("business.invoicing.download_invoice")}</PanelButton> : null;
  return <AdaptivePanel title={title} titleClassName={detail ? "flex items-center gap-2" : undefined} summary={detail ? undefined : `${invoice.customer.name || word("customer_placeholder")} · ${business}`} width="record" modal={false} snaps={["full"]} initialSnap="full" closeLabel={t("common.close")} onClose={() => leave(onClose)} onBack={detail ? undefined : () => leave(() => onView("detail"))} backLabel={word("back_invoice")}
    footer={detail && (button || !inSheet) ? <PanelFooter>{button}</PanelFooter> : undefined}>
    {view === "customer" ? <><div className={styles.panelBody}><p className={styles.muted}>{word("customer_notice")}</p></div><DossierDocument><InvoiceDocument invoice={invoice} business={business} /><button className={secondaryButtonClass} onClick={print}><Download size={17} />{word("pdf")}</button>{blocked}</DossierDocument></> : null}
    {view === "delivery" ? <Delivery invoice={invoice} onDirty={onDirty} onPrepare={preparation => { dispatch({ type: "prepare", id: invoice.id, preparation }); onView("detail"); }} /> : null}
    {view === "payment" ? <Payment invoice={invoice} onDirty={onDirty} onSave={payment => { dispatch({ type: "pay", id: invoice.id, payment }); onView("detail"); }} /> : null}
    {view === "correction" ? <InvoiceCorrectionForm invoice={invoice} onDirty={onDirty} onSave={correction => { dispatch({ type: "correct", id: invoice.id, correction }); onView("detail"); }} /> : null}
    {detail ? <div className={inSheet ? record.sheet : record.drawer}>
      {balance || payments || corrections || delivery ? <div className={styles.panelBody}>
        {balance ? <div className={styles.balance}><span>{word(invoice.issuance === "issued" ? amount && amount.balance < 0 ? "credit_balance" : "balance" : "document_total")}</span><strong>{amount ? <InvoiceMoney amount={invoice.issuance === "issued" ? Math.abs(amount.balance) : amount.total} currency={invoice.currency} /> : "-"}</strong></div> : null}
        <dl className={styles.facts}>{balance ? <div><dt>{word("original_total")}</dt><dd>{amount ? <InvoiceMoney amount={amount.total} currency={invoice.currency} /> : "-"}</dd></div> : null}{payments && invoice.issuance === "issued" ? <div><dt>{word("collected")}</dt><dd>{amount ? <InvoiceMoney amount={amount.paid} currency={invoice.currency} /> : "-"}</dd></div> : null}{corrections && amount && (amount.credited > 0 || amount.debited > 0) ? <><div><dt>{word("confirmed_credits")}</dt><dd><InvoiceMoney amount={amount.credited} currency={invoice.currency} /></dd></div><div><dt>{word("confirmed_debits")}</dt><dd><InvoiceMoney amount={amount.debited} currency={invoice.currency} /></dd></div><div><dt>{word("adjusted_total")}</dt><dd><InvoiceMoney amount={amount.total + amount.debited - amount.credited} currency={invoice.currency} /></dd></div></> : null}<div><dt>{t("business.comprobante_type.title")}</dt><dd>{t(`business.comprobante_type.${invoice.documentType}`)}</dd></div><div><dt>{word("fiscal_status")}</dt><dd>{word(`fiscal_${invoice.fiscal.status}`)}</dd></div><div><dt>{word("due_date")}</dt><dd><InvoiceDate date={invoice.dueOn} /></dd></div><div><dt>{word("issuance")}</dt><dd>{word(`issuance_${invoice.issuance}`)}</dd></div>{delivery ? <div><dt>{word("delivery")}</dt><dd>{word(`delivery_${invoice.delivery}`)}</dd></div> : null}</dl>
        {delivery ? <div className={styles.actions}><button className={secondaryButtonClass} onClick={() => onView("customer")}><ArrowUpRight size={17} />{word("customer_preview")}</button></div> : null}
        {invoice.issuance === "uncertain" ? <div className={styles.notice}><strong>{word("uncertain")}</strong><p>{word("uncertain_help")}</p><button className={secondaryButtonClass} disabled>{word("check_status")}</button><p className={styles.muted}>{word("status_dependency")}</p></div> : invoice.issuance === "draft" ? null : <div className={styles.actions}>{delivery ? <button className={secondaryButtonClass} onClick={() => onView("delivery")}><Mail size={17} />{word(invoice.delivery === "failed" ? "review_delivery" : "prepare_delivery")}</button> : null}{payments && amount && amount.balance > 0 && !isInvoiceVoid(invoice) ? <button className={primaryButtonClass} onClick={() => onView("payment")}><Plus size={17} />{word("record_payment")}</button> : null}</div>}
        {corrections && invoice.issuance === "issued" && !isInvoiceVoid(invoice) ? <button className={quietButtonClass} onClick={() => onView("correction")} disabled={invoice.corrections.some(correction => correction.attempts.at(-1)?.status === "pending")}>{word("correct_invoice")}</button> : null}
        {corrections ? <InvoiceCorrectionHistory invoice={invoice} dispatch={dispatch} /> : null}
        <section className={styles.footer}><h3>{word("official_evidence")}</h3><p className={styles.muted}>{word("evidence_unavailable")}</p><dl className={styles.facts}>{(["xml", "pdf", "verification"] as const).map(kind => <div key={kind}><dt>{word(`official_${kind}`)}</dt><dd>{word("not_available")}</dd></div>)}</dl></section>
        {delivery && invoice.delivery === "failed" ? <p className={styles.notice}>{word("delivery_help")}</p> : null}
        {payments ? <section><h3>{word("payments")}</h3>{invoice.payments.length ? <ul className={styles.paymentList}>{invoice.payments.map(payment => <li key={payment.id}><span><Check size={16} /><span>{word(`method_${payment.method}`)}<small><InvoiceDate date={payment.date} />{payment.reference ? ` · ${payment.reference}` : ""}</small></span></span><InvoiceMoney amount={payment.amount} currency={payment.currency} /></li>)}</ul> : <p className={styles.muted}>{word("no_payments")}</p>}</section> : null}
        <details className={styles.history}><summary>{word("timeline")}</summary><p>{word("draft_saved")}</p>{invoice.issuance === "issued" ? <p>{word("issuance_issued")}</p> : null}{delivery && invoice.delivery === "prepared" ? <p>{word("delivery_prepared")}</p> : null}{payments ? invoice.payments.map(payment => <p key={payment.id}><InvoiceDate date={payment.date} /> · {word("payment_recorded")} <InvoiceMoney amount={payment.amount} currency={payment.currency} /></p>) : null}</details>
      </div> : null}
      <DossierDocument><div className={record.page}><InvoiceDocument invoice={invoice} business={business} /></div>{blocked}</DossierDocument>
    </div> : null}
  </AdaptivePanel>;
}

function Payment({ invoice, onDirty, onSave }: { invoice: InvoicePreview; onDirty: (dirty: boolean) => void; onSave: (payment: InvoicePayment) => void }) {
  const { word } = useInvoiceWords();
  const [amount, setAmount] = useState("");
  const [today] = useState(businessDay);
  const [date, setDate] = useState(today);
  const [method, setMethod] = useState<InvoicePayment["method"]>("transfer");
  const [reference, setReference] = useState("");
  const dirty = amount !== "" || date !== today || method !== "transfer" || reference !== "";
  useLayoutEffect(() => { onDirty(dirty); return () => onDirty(false); }, [dirty, onDirty]);
  const form = useRef<HTMLFormElement>(null);
  const balance = invoiceSettlement(invoice)?.balance ?? 0;
  const minor = hundredths(amount);
  const checks = useFieldChecks({ amount: () => minor !== null && minor > 0 && minor <= balance ? null : word("error_payment_amount"), date: () => validIsoDate(date) && date <= businessDay() ? null : word("error_payment_date") }, { amount, date });
  useEffect(() => { if (checks.attempt) form.current?.querySelector<HTMLInputElement>('[aria-invalid="true"]')?.focus(); }, [checks.attempt]);
  return <form ref={form} noValidate className={styles.panelBody} onSubmit={event => { event.preventDefault(); if (checks.submit() && minor !== null) onSave({ id: crypto.randomUUID(), amount: minor, date, currency: invoice.currency, method, reference: reference.trim() }); }}>
    <p>{word("balance")}: <InvoiceMoney amount={balance} currency={invoice.currency} /></p>
    <FormField id="invoice-payment-amount" label={`${word("amount")} · ${invoice.currency}`} value={amount} inputMode="decimal" maxLength={10} placeholder="0.00" error={checks.errorOf("amount")} reserveMessages={[word("error_payment_amount")]} onBlur={() => checks.blur("amount")} onChange={event => setAmount(event.target.value)} />
    <InvoiceDateField id="invoice-payment-date" label={word("payment_date")} value={date} error={checks.errorOf("date")} onBlur={() => checks.blur("date")} onChange={setDate} />
    <ToolbarPicker label={word("method")} value={word(`method_${method}`)}>{close => (["transfer", "cash", "other"] as const).map(value => <button type="button" key={value} className={styles.option} onClick={() => { setMethod(value); close(); }}>{word(`method_${value}`)}</button>)}</ToolbarPicker>
    <FormField id="invoice-payment-reference" label={word("payment_reference")} maxLength={100} value={reference} reserveMessages={[]} placeholder={word("reference_placeholder")} onChange={event => setReference(event.target.value)} />
    <p className={styles.muted}>{word("payment_help")}</p>
    <div className={styles.footer}><button type="submit" className={`${primaryButtonClass} ${styles.formSubmit}`}>{word("record_payment")}</button></div>
  </form>;
}

function Delivery({ invoice, onDirty, onPrepare }: { invoice: InvoicePreview; onDirty: (dirty: boolean) => void; onPrepare: (preparation: NonNullable<InvoicePreview["deliveryPreparation"]>) => void }) {
  const { word } = useInvoiceWords();
  const saved = { channel: invoice.deliveryPreparation?.channel ?? "email", email: invoice.deliveryPreparation?.email ?? invoice.customer.email };
  const [channel, setChannel] = useState(saved.channel);
  const [email, setEmail] = useState(saved.email);
  const dirty = channel !== saved.channel || email !== saved.email;
  useLayoutEffect(() => { onDirty(dirty); return () => onDirty(false); }, [dirty, onDirty]);
  const form = useRef<HTMLFormElement>(null);
  const checks = useFieldChecks({ email: () => channel === "link" || emailAddressValid(email) ? null : word("error_email") }, { email });
  useEffect(() => { if (checks.attempt) form.current?.querySelector<HTMLInputElement>('[aria-invalid="true"]')?.focus(); }, [checks.attempt]);
  return <form ref={form} noValidate className={styles.panelBody} onSubmit={event => { event.preventDefault(); if (checks.submit()) onPrepare({ channel, email: email.trim() }); }}>
    <SegmentedControl label={word("delivery")} value={channel} onChange={setChannel} fill segments={[{ key: "email", label: word("email"), icon: Mail }, { key: "link", label: word("link"), icon: Link2 }]} />
    {channel === "email" ? <FormField id="invoice-recipient" label={word("recipient")} required type="email" maxLength={emailAddress.max_length} value={email} error={checks.errorOf("email")} reserveMessages={[word("error_email")]} onBlur={() => checks.blur("email")} onChange={event => setEmail(event.target.value)} /> : <div className={styles.notice}><Link2 size={22} /><p>{word("link_help")}</p></div>}
    <p>{word("delivery_preview", { name: invoice.customer.name, reference: invoice.reference })}</p><p className={styles.muted}>{word("delivery_local")}</p>
    <div className={styles.footer}><button className={`${primaryButtonClass} ${styles.formSubmit}`} type="submit">{word("save_delivery")}</button></div>
  </form>;
}
