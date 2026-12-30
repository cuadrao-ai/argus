"use client";

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from "react";
import type { CustomerInput } from "@/lib/business-invoices-api";
import { useInvoiceWords } from "./InvoiceDocument";
import CustomerFields, { CUSTOMER_FIELDS, useCustomerFields, type CustomerField, type PhoneCheck } from "./CustomerFields";
import type { BusinessCustomer } from "./customer-preview-model";
import { formatCustomerTaxId, invoicingErrorText } from "./customer-validation";
import { PanelButton } from "./PanelFooter";
import styles from "./customers.module.css";

/** The server's side of a customer: whether a save runs or has to wait, what went wrong, and the input it refused. */
export type CustomerConnection = { readOnly: boolean; busy: boolean; blocked: boolean; problem: ReactNode; fieldErrors: Record<string, string>; refused: CustomerInput | null; checkPhone: PhoneCheck };

const serverField = (key: CustomerField) => key === "taxId" ? "tax_id" as const : key;

export default function CustomerForm({ id, initial: saved, nameRef, onSave, onDirty, connection }: { id: string; initial: BusinessCustomer; nameRef?: Ref<HTMLInputElement>; onSave: (customer: BusinessCustomer) => void; onDirty?: (dirty: boolean) => void; connection?: CustomerConnection }) {
  const { t } = useInvoiceWords();
  const initial = { ...saved, taxId: formatCustomerTaxId(saved.taxId) };
  const [draft, setDraft] = useState(initial);
  const form = useRef<HTMLFormElement>(null);
  // A value nobody touched goes back as it came: the server keeps an older one that today's rule would refuse.
  const valueOf = (key: CustomerField) => draft[key] === initial[key] ? saved[key] : draft[key].trim();
  const fields = useCustomerFields({
    // The name that a customer already has is checked only when somebody changes it.
    values: draft, initial, must: initial.name ? [] : ["name"], checkPhone: connection?.checkPhone,
    onChange: (key, value) => setDraft(current => ({ ...current, [key]: value })),
    reported: key => {
      const field = serverField(key), code = connection?.fieldErrors[field];
      return code && connection.refused?.[field] === valueOf(key) ? invoicingErrorText(t, code) : null;
    },
  });
  const dirty = CUSTOMER_FIELDS.some(key => draft[key] !== initial[key]);
  useLayoutEffect(() => { onDirty?.(dirty); return () => onDirty?.(false); }, [dirty, onDirty]);
  // Each failed submit and each refused save is new, so the first field to fix takes the focus again.
  useEffect(() => { if (fields.attempt || connection?.refused) form.current?.querySelector<HTMLInputElement>('[aria-invalid="true"]')?.focus(); }, [fields.attempt, connection?.refused]);
  const refused = connection?.refused ? Object.keys(connection.fieldErrors) : [];
  const saidAtFields = refused.length > 0 && refused.every(field => CUSTOMER_FIELDS.some(key => serverField(key) === field));
  return <form ref={form} id={id} className={styles.form} noValidate onSubmit={event => { event.preventDefault(); if (fields.submit()) onSave({ ...draft, ...Object.fromEntries(CUSTOMER_FIELDS.map(key => [key, valueOf(key)])) }); }}>
    {saidAtFields ? null : connection?.problem}
    <CustomerFields form={fields} nameRef={nameRef} readOnly={connection?.busy || connection?.blocked} />
  </form>;
}

/** The form's one button. It names the form, so a pinned footer can hold it. */
export function CustomerSubmit({ form, connection, className }: { form: string; connection?: CustomerConnection; className?: string }) {
  const { word } = useInvoiceWords();
  return <PanelButton type="submit" form={form} busy={connection?.busy} blocked={connection?.blocked} className={className}>{word("customers_save")}</PanelButton>;
}
