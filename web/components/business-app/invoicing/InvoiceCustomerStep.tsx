"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { AlertCircle, Info, Plus } from "lucide-react";
import { fieldNoteClass, fieldNoteTone } from "@/components/ui/form-field";
import CustomerFields, { CUSTOMER_FIELDS, useCustomerFields, type CustomerField, type PhoneCheck } from "./CustomerFields";
import { CustomerMark } from "./CustomerPicker";
import InvoiceCustomerField from "./InvoiceCustomerField";
import { useInvoiceWords } from "./InvoiceDocument";
import { blankCustomer, customerSnapshot, type BusinessCustomer } from "./customer-preview-model";
import { taxIdText } from "./customer-validation";
import type { InvoiceCustomer } from "./invoice-preview-model";
import type { CustomerSearch } from "./use-customer-search";
import formStyles from "./customers.module.css";
import styles from "./invoice-editor.module.css";

const IDENTITY = ["name", "taxId"] as const, CONTACT = ["phone", "email", "address"] as const;
const nobody = customerSnapshot(blankCustomer(""));

type Step = {
  /** The id of the form that «Siguiente» submits from the foot. */
  id: string;
  customer: InvoiceCustomer;
  /** Where the customer lives: `new` joins Clientes with the next save, and `invoice` is only in this invoice. */
  kind: "saved" | "new" | "invoice";
  /** A save runs, so nothing changes. */
  locked: boolean;
  needsTaxId: boolean;
  /** What is wrong with the value that a field still holds. */
  errorOf: (key: "id" | CustomerField) => string | null;
  checkPhone?: PhoneCheck;
  onField: (key: CustomerField, value: string) => void;
  onCustomer: (customer: InvoiceCustomer, isNew: boolean) => void;
  onNext: (customer: InvoiceCustomer) => void;
};

/** Step 1 of Crear factura: a search while nobody is chosen, then the customer's card or its form. */
export default function InvoiceCustomerStep({ customers, search, ...step }: Step & { customers: BusinessCustomer[]; search?: CustomerSearch }) {
  const { id, customer, kind, locked, errorOf, onCustomer, onNext } = step, { word } = useInvoiceWords();
  const [asked, setAsked] = useState(false), [editing, setEditing] = useState(false), [focus, setFocus] = useState<{ on: string } | null>(null);
  const chosen = customer.id !== "", refused = errorOf("id");
  // The form stays until «Siguiente», also when what opened it is already right.
  if (chosen && !editing && (kind === "new" || !customer.name.trim() || CUSTOMER_FIELDS.some(errorOf))) setEditing(true);
  useLayoutEffect(() => { if (focus) document.getElementById(focus.on)?.focus(); }, [focus]);
  const add = (name: string) => { setAsked(false); setFocus({ on: name ? "invoice-taxId" : "invoice-name" }); onCustomer({ ...nobody, id: crypto.randomUUID(), name }, true); };
  const change = () => { setEditing(false); setFocus({ on: "invoice-customer-search" }); onCustomer(nobody, false); };
  if (chosen && editing) return <CustomerDetails {...step} key={customer.id} onPhone={() => setFocus({ on: "invoice-phone" })} />;
  return <form id={id} noValidate onSubmit={event => {
    event.preventDefault();
    if (locked) return;
    if (chosen) onNext(customer);
    else { setAsked(true); setFocus({ on: "invoice-customer-search" }); }
  }}>
    {chosen ? <CustomerCard customer={customer} locked={locked} onChange={change} onEdit={() => { setEditing(true); setFocus({ on: "invoice-name" }); }} />
      : <InvoiceCustomerField customers={customers} search={search} locked={locked} error={asked || refused || errorOf("name") ? word("error_customer") : null} onType={() => setAsked(false)} onChoose={saved => onNext(customerSnapshot(saved))} onAdd={add} />}
    {chosen && refused ? <p role="alert" className={`${fieldNoteClass} ${fieldNoteTone.error}`}><AlertCircle className="mt-[3px] h-4 w-4 shrink-0" aria-hidden="true" />{refused}</p> : null}
  </form>;
}

function CustomerCard({ customer, locked, onChange, onEdit }: { customer: InvoiceCustomer; locked: boolean; onChange: () => void; onEdit: () => void }) {
  const { word, t } = useInvoiceWords(), contact = customer.email || customer.phone || customer.address;
  const action = (label: string, act: () => void) => <button type="button" aria-disabled={locked || undefined} onClick={() => { if (!locked) act(); }}>{label}</button>;
  return <div className={`${styles.card} rounded-surface`}>
    <div><CustomerMark name={customer.name} /><span className={styles.two}><b>{customer.name}</b><small>{taxIdText(t, customer.taxId) || word("customer_no_tax_id")}</small>{contact ? <small>{contact}</small> : null}</span></div>
    <div>{action(word("customer_change"), onChange)}{action(word("edit"), onEdit)}</div>
  </div>;
}

function CustomerDetails({ id, customer, kind, locked, needsTaxId, errorOf, checkPhone, onField, onNext, onPhone }: Step & { onPhone: () => void }) {
  const { word } = useInvoiceWords(), form = useRef<HTMLFormElement>(null);
  const [initial] = useState(customer), [contact, setContact] = useState(false);
  const fields = useCustomerFields({ values: customer, initial, needsTaxId, checkPhone, onChange: onField, reported: errorOf });
  if (!contact && CONTACT.some(key => customer[key] || errorOf(key))) setContact(true);
  useEffect(() => { if (fields.attempt) form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(); }, [fields.attempt]);
  const part = (keys: readonly CustomerField[]) => <CustomerFields form={fields} idPrefix="invoice" fields={keys} readOnly={locked} />;
  return <form ref={form} id={id} noValidate className={formStyles.form} onSubmit={event => { event.preventDefault(); if (!locked && fields.submit()) onNext({ ...customer, ...fields.shaped() }); }}>
    {part(IDENTITY)}
    {contact ? part(CONTACT) : <div className={styles.chips}><button type="button" className={`${styles.chip} rounded-full`} onClick={() => { if (!locked) { setContact(true); onPhone(); } }}><Plus size={15} aria-hidden="true" />{word("customer_contact")}</button></div>}
    {kind === "saved" ? <p className={`${fieldNoteClass} ${fieldNoteTone.hint}`}><Info className="mt-[3px] h-4 w-4 shrink-0" aria-hidden="true" />{word("customers_invoice_snapshot")}</p> : null}
  </form>;
}
