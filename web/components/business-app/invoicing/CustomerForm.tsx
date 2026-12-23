"use client";

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { FormField, useFieldChecks, type FieldRules } from "@/components/ui/FormField";
import { customerInputLimits, type CustomerInput } from "@/lib/business-invoices-api";
import { primaryButtonClass } from "../business-ui";
import { useInvoiceWords } from "./InvoiceDocument";
import type { BusinessCustomer } from "./customer-preview-model";
import { customerErrors, invoicingErrorText } from "./customer-validation";
import styles from "./invoicing-preview.module.css";

/** The server's side of a customer form: whether a save runs or cannot run, what it said, and the input it refused. */
export type CustomerConnection = { busy: boolean; blocked: boolean; status: ReactNode; fieldErrors: Record<string, string>; refused: CustomerInput | null };

const KEYS = ["name", "email", "phone", "taxId", "address"] as const;
type FieldKey = typeof KEYS[number];
const serverField = (key: FieldKey) => key === "taxId" ? "tax_id" as const : key;
/** The messages each field keeps room for, so an error never moves the fields under it. */
const RESERVED: Record<FieldKey, readonly string[]> = { name: ["required"], email: ["email"], phone: ["phone_length", "phone_format", "phone_region"], taxId: ["tax_id"], address: [] };

export default function CustomerForm({ id, initial, nameRef, onSave, onDirty, connection }: { id: string; initial: BusinessCustomer; nameRef?: Ref<HTMLInputElement>; onSave: (customer: BusinessCustomer) => void; onDirty?: (dirty: boolean) => void; connection?: CustomerConnection }) {
  const { word, t } = useInvoiceWords();
  const [draft, setDraft] = useState(initial);
  const form = useRef<HTMLFormElement>(null);
  const errors = customerErrors(draft);
  // A value nobody touched goes back as it came: the server keeps an older one that today's rule would refuse.
  const valueOf = (key: FieldKey) => draft[key] === initial[key] ? initial[key] : draft[key].trim();
  const serverErrorOf = (key: FieldKey) => {
    const field = serverField(key);
    const code = connection?.fieldErrors[field];
    return code && connection?.refused?.[field] === valueOf(key) ? invoicingErrorText(t, code) : null;
  };
  const rule = (key: FieldKey) => () => {
    const touched = key === "name" || draft[key] !== initial[key];
    return serverErrorOf(key) ?? (touched && errors[key] ? invoicingErrorText(t, errors[key]) : null);
  };
  const rules: FieldRules<FieldKey> = { name: rule("name"), email: rule("email"), phone: rule("phone"), taxId: rule("taxId"), address: rule("address") };
  const checks = useFieldChecks(rules, draft);
  const dirty = KEYS.some(key => draft[key] !== initial[key]);
  useLayoutEffect(() => { onDirty?.(dirty); return () => onDirty?.(false); }, [dirty, onDirty]);
  useEffect(() => { if (checks.attempt) form.current?.querySelector<HTMLInputElement>('[aria-invalid="true"]')?.focus(); }, [checks.attempt]);
  // The refused save is new each time; the fields are open again by the time this runs.
  useEffect(() => { if (connection?.refused) form.current?.querySelector<HTMLInputElement>('[aria-invalid="true"]')?.focus(); }, [connection?.refused]);
  const refusedFields = connection?.refused ? Object.keys(connection.fieldErrors) : [];
  const saidAtFields = refusedFields.length > 0 && refusedFields.every(field => KEYS.some(key => serverField(key) === field));
  return <form ref={form} id={id} className={styles.formCard} noValidate onSubmit={event => { event.preventDefault(); if (checks.submit()) onSave({ ...draft, ...Object.fromEntries(KEYS.map(key => [key, valueOf(key)])) }); }}>
    {saidAtFields ? null : connection?.status}
    <fieldset className="contents" disabled={connection?.busy || connection?.blocked}>
      {KEYS.map(key => <FormField key={key} ref={key === "name" ? nameRef : undefined} id={`customer-${key}`} label={word(key === "email" ? "customer_email_optional" : `customer_${key}`)} value={draft[key]} type={key === "email" ? "email" : key === "phone" ? "tel" : "text"} inputMode={key === "taxId" ? "numeric" : undefined} required={key === "name"} maxLength={customerInputLimits[key]} autoComplete="off" placeholder={key === "phone" ? t("business.settings.profile_placeholder_phone") : word(`placeholder_${key}`)} error={serverErrorOf(key) ?? checks.errorOf(key)} reserveMessages={RESERVED[key].map(code => invoicingErrorText(t, code))} onBlur={() => checks.blur(key)} onChange={event => setDraft(current => ({ ...current, [key]: event.target.value }))} />)}
    </fieldset>
  </form>;
}

/** The form's one button. It names the form, so a pinned footer can hold it. */
export function CustomerSubmit({ form, connection }: { form: string; connection?: CustomerConnection }) {
  const { word } = useInvoiceWords();
  return <button type="submit" form={form} disabled={connection?.busy || connection?.blocked} className={`${primaryButtonClass} ${styles.customerSubmit}`}>{word("customers_save")}</button>;
}
