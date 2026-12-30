"use client";

import { useEffect, useRef, useState } from "react";
import { formatDay } from "../business-format";
import CustomerFields, { useCustomerFields } from "./CustomerFields";
import InvoiceCalendar from "./InvoiceCalendar";
import InvoiceChoice from "./InvoiceChoice";
import { useInvoiceWords } from "./InvoiceDocument";
import InvoiceTermRows, { Opened, TERM_ROWS } from "./InvoiceTermRows";
import { customerErrors, customerPath, domesticTaxIdKind } from "./customer-validation";
import { controlId, focusField, focusInvalid } from "./focus-field";
import { DUE_DAYS, dueAnswer, dueDate, type Due } from "./invoice-due-date";
import { termsErrors, type InvoicePreview } from "./invoice-preview-model";
import { fieldReason } from "./invoice-words";
import styles from "./invoice-editor.module.css";

const TAX_ID = customerPath("taxId"), OTHER = "other";
const TYPES = ["E32", "E31"] as const, PAYMENTS = ["cash", "credit"] as const, PRICES = ["excluded", "included"] as const;

type StepProps = {
  /** The id of the form that «Siguiente» submits from the foot. */
  id: string;
  invoice: InvoicePreview;
  /** The practice example, where the text «Condiciones» always has its row. */
  example: boolean;
  /** A save runs, so nothing changes. */
  locked: boolean;
  /** The invoice needs its customer's number: its type says it, or the server. */
  needsTaxId: boolean;
  /** The field that the person comes for, by the name that the server gives to it. */
  field: string | null;
  /** What is wrong with the value that a field still holds. */
  reported: (path: string) => string | null;
  onChange: (change: (invoice: InvoicePreview) => InvoicePreview) => void;
  onNext: (invoice: InvoicePreview) => void;
};

/** Step 3 of Crear factura: the type of invoice, how it is paid, and the details that seldom change. */
export default function InvoiceTermsStep({ id, invoice, example, locked, needsTaxId, field, reported, onChange, onNext }: StepProps) {
  const { t, locale } = useInvoiceWords(), form = useRef<HTMLFormElement>(null);
  const { documentType: type, customer, fiscalInput, issuedOn, dueOn } = invoice, credit = fiscalInput.payment_type === "credit";
  // A question that is here because of what the invoice held stays until the person leaves.
  const [start] = useState({ type, customer, needsTaxId, named: reported(TAX_ID) !== null, included: fiscalInput.tax_inclusion !== "excluded", terms: example || invoice.terms.trim() !== "" });
  const [due, setDue] = useState(() => dueAnswer(invoice));
  const [open, setOpen] = useState(() => TERM_ROWS.find(row => row === field) ?? TERM_ROWS.find(reported) ?? null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => { if (attempt) focusInvalid(form.current); }, [attempt]);

  // The server spoke of the type that the invoice had.
  const same = type === start.type, asksTaxId = same && start.named || type === "E31" && domesticTaxIdKind(start.customer.taxId) === null;
  const buyer = useCustomerFields({ values: customer, initial: start.customer, needsTaxId: type === "E31" || same && start.needsTaxId, must: asksTaxId ? ["taxId"] : [], reported: key => key === "taxId" ? reported(TAX_ID) : null, onChange: (key, value) => onChange(current => ({ ...current, customer: { ...current.customer, [key]: value } })) });
  const errors = termsErrors(invoice), questions = ["payment_type", ...credit ? ["due_on"] : [], "tax_inclusion", ...TERM_ROWS];
  const reasonOf = (name: string) => reported(name) ?? (errors[name] ? fieldReason(t, name, errors[name], locale) : null);
  // A due date before the date of the invoice comes from a change in another row, so it says so at once. So does a text that the printed note has no room for.
  const atOnce = (reason?: string) => reason === "due_date" || reason?.startsWith("provider_combined_max_");
  const errorOf = (name: string) => attempt || reported(name) || atOnce(errors[name]) ? reasonOf(name) : null;

  const chooseType = (next: InvoicePreview["documentType"]) => {
    if (next === type) return;
    buyer.reset();
    // A number that is not whole leaves with the question that asked for it.
    onChange(current => ({ ...current, documentType: next, customer: next === "E32" && customerErrors(current.customer).taxId ? { ...current.customer, taxId: start.customer.taxId } : current.customer }));
  };
  /** The full invoicing shell reads a due date on every invoice, so there one that is paid at once is due on its own date. */
  const dueOf = (next: Pick<InvoicePreview, "issuedOn" | "fiscalInput">, answer: Due) => example && next.fiscalInput.payment_type !== "credit" ? next.issuedOn : dueDate(next, answer);
  /** The due date follows every change of what it comes from. */
  const change = (patch: Partial<Pick<InvoicePreview, "issuedOn" | "fiscalInput">>, answer: Due = due) => { setDue(answer); onChange(current => { const next = { ...current, ...patch }; return { ...next, dueOn: dueOf(next, answer) }; }); };
  const chooseDue = (key: string) => {
    if (key !== OTHER) { setOpen(null); change({}, Number(key)); return; }
    if (typeof due === "number" || !due) change({}, dueOn || issuedOn);
    setOpen(open === "due_on" && typeof due === "string" ? null : "due_on");
  };
  const submit = () => {
    const whole = buyer.submit(), wrong = questions.filter(reasonOf);
    if (whole && !wrong.length) { onNext({ ...invoice, customer: { ...customer, ...buyer.shaped() }, dueOn: dueOf(invoice, due) }); return; }
    setOpen(wrong.find(name => TERM_ROWS.includes(name)) ?? open);
    setAttempt(attempt + 1);
  };
  return <form ref={form} id={id} noValidate className={styles.terms} onSubmit={event => { event.preventDefault(); if (!locked) submit(); }}>
    <div>
      <InvoiceChoice id={controlId("document_type")} label={t("business.comprobante_type.title")} locked={locked} value={type} note={t(`business.invoicing.type_${type}_help`)} onChange={chooseType} segments={TYPES.map(key => ({ key, label: t(`business.invoicing.type_${key}`) }))} />
      {asksTaxId ? <div className={styles.buyer}><CustomerFields form={buyer} idPrefix="invoice" fields={["taxId"]} readOnly={locked} /></div> : null}
    </div>
    <InvoiceChoice id={controlId("payment_type")} label={t("business.dossier.section.payment")} locked={locked} value={fiscalInput.payment_type} error={errorOf("payment_type")} onChange={payment_type => change({ fiscalInput: { ...fiscalInput, payment_type } })} segments={PAYMENTS.map(key => ({ key, label: t(`business.invoicing.${key}`) }))} />
    {credit ? <div className={styles.due}>
      <InvoiceChoice id={controlId("due_on")} label={t("business.invoicing.due_in")} locked={locked} value={typeof due === "number" ? String(due) : due && OTHER} error={errorOf("due_on")} note={dueOn && t("business.invoicing.due_on", { date: formatDay(dueOn, locale) })} onChange={chooseDue}
        segments={[...DUE_DAYS.map(days => ({ key: String(days), label: t("business.invoicing.due_days", { days }) })), { key: OTHER, label: t("business.invoicing.due_other") }]} />
      {open === "due_on" ? <Opened className={styles.month}><InvoiceCalendar value={dueOn} min={issuedOn} onChoose={day => { if (locked) return; focusField(document.getElementById(controlId("due_on"))); setOpen(null); change({}, day); }} /></Opened> : null}
    </div> : null}
    {start.included ? <InvoiceChoice id={controlId("tax_inclusion")} label={t("business.invoicing.tax_inclusion")} locked={locked} value={fiscalInput.tax_inclusion} error={errorOf("tax_inclusion")} note={fiscalInput.tax_inclusion === "included" && t("business.invoicing.included_help")} onChange={tax_inclusion => change({ fiscalInput: { ...fiscalInput, tax_inclusion } })} segments={PRICES.map(key => ({ key, label: t(`business.invoicing.${key}`) }))} /> : null}
    <InvoiceTermRows invoice={invoice} terms={start.terms} locked={locked} open={open} onOpen={setOpen} errorOf={errorOf} onDate={issuedOn => change({ issuedOn })} onChange={onChange} />
  </form>;
}
