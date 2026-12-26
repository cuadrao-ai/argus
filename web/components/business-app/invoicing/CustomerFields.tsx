"use client";

import { useEffect, useRef, useState, type ChangeEvent, type FocusEvent, type InputHTMLAttributes, type Ref } from "react";
import { FormField, useFieldChecks, type FieldRules } from "@/components/ui/FormField";
import { customerInputLimits, type checkCustomerPhone } from "@/lib/business-invoices-api";
import { useInvoiceWords } from "./InvoiceDocument";
import { customerErrors, formatCustomerTaxId, invoicingErrorText } from "./customer-validation";
import styles from "./customers.module.css";

export const CUSTOMER_FIELDS = ["name", "taxId", "phone", "email", "address"] as const;
export type CustomerField = typeof CUSTOMER_FIELDS[number];
export type CustomerValues = Record<CustomerField, string>;
export type PhoneCheck = typeof checkCustomerPhone;

const INPUTS: Partial<Record<CustomerField, Pick<InputHTMLAttributes<HTMLInputElement>, "inputMode"> & { type?: "tel" | "email"; placeholder?: string }>> = {
  taxId: { inputMode: "numeric" },
  phone: { type: "tel", inputMode: "tel", placeholder: "business.settings.profile_placeholder_phone" },
  email: { type: "email", placeholder: "business.invoicing_preview.placeholder_email" },
};
/** The characters a field never takes, and the reason it gives. */
const REFUSED: Partial<Record<CustomerField, { characters: RegExp; reason: string }>> = {
  taxId: { characters: /[^\d-]/g, reason: "tax_id" },
  phone: { characters: /[^\d+() -]/g, reason: "phone_length" },
};
const shapeOf = (key: CustomerField, value: string) => key === "taxId" ? formatCustomerTaxId(value.trim()) : value.trim();

type Options = {
  values: CustomerValues;
  /** The values when the fields opened: one that nobody touched is never checked and never changes. */
  initial: CustomerValues;
  onChange: (key: CustomerField, value: string) => void;
  needsTaxId?: boolean;
  /** The fields that have to be right also when nobody touched them. */
  must?: readonly CustomerField[];
  /** What the server refused in the value a field still holds. */
  reported?: (key: CustomerField) => string | null;
  checkPhone?: PhoneCheck;
};
/** The one customer form, here and inside an invoice: when a field takes its shape, and when it says what is wrong. */
export function useCustomerFields({ values, initial, onChange, needsTaxId = false, must = ["name"], reported, checkPhone }: Options) {
  const { t } = useInvoiceWords();
  const [dropped, setDropped] = useState<CustomerField | null>(null);
  const [phoneAnswer, setPhoneAnswer] = useState<{ phone: string; refused: string | null } | null>(null);
  const asking = useRef<AbortController | null>(null);
  useEffect(() => () => asking.current?.abort(), []);
  const errors = customerErrors(values, needsTaxId);
  const untouched = (key: CustomerField) => values[key] === initial[key];
  const refused = (key: CustomerField) => reported?.(key) ?? (key === "phone" && phoneAnswer?.refused && phoneAnswer.phone === values.phone.trim() ? invoicingErrorText(t, phoneAnswer.refused) : null);
  const rule = (key: CustomerField) => () => refused(key) ?? (errors[key] && (must.includes(key) || !untouched(key)) ? invoicingErrorText(t, errors[key]) : null);
  const rules: FieldRules<CustomerField> = { name: rule("name"), taxId: rule("taxId"), phone: rule("phone"), email: rule("email"), address: rule("address") };
  const checks = useFieldChecks(rules, values);
  const askPhone = async (phone: string) => {
    if (!checkPhone || !phone || phone === phoneAnswer?.phone) return;
    const abort = new AbortController();
    asking.current?.abort(); asking.current = abort;
    try {
      const answer = await checkPhone(phone, abort.signal);
      if (abort.signal.aborted) return;
      const shaped = "phone" in answer ? answer.phone : phone;
      setPhoneAnswer({ phone: shaped, refused: "refused" in answer ? answer.refused : null });
      if (shaped !== phone) onChange("phone", shaped);
    } catch { /* No answer, no message: saving asks the same rule. */ }
  };
  return {
    values,
    needsTaxId,
    /** Grows with each submit that found something to fix. */
    attempt: checks.attempt,
    errorOf: (key: CustomerField) => dropped === key ? invoicingErrorText(t, REFUSED[key]!.reason) : refused(key) ?? checks.errorOf(key),
    change: (key: CustomerField) => (event: ChangeEvent<HTMLInputElement>) => {
      const input = event.currentTarget, typed = input.value, characters = REFUSED[key]?.characters;
      const kept = characters ? typed.replace(characters, "") : typed;
      if (characters && kept !== typed) {
        const cursor = typed.slice(0, input.selectionStart ?? typed.length).replace(characters, "").length;
        input.value = kept; input.setSelectionRange(cursor, cursor);
      }
      setDropped(kept === typed ? null : key);
      if (key === "phone") asking.current?.abort();
      onChange(key, kept);
    },
    leave: (key: CustomerField) => (event: FocusEvent<HTMLInputElement>) => {
      setDropped(null);
      if (event.currentTarget.readOnly || untouched(key)) return;
      const shaped = shapeOf(key, values[key]);
      if (shaped !== values[key]) onChange(key, shaped);
      // A message that opened here would move the button under the finger.
      if (event.relatedTarget instanceof HTMLButtonElement) return;
      checks.blur(key);
      if (key === "phone") void askPhone(shaped);
    },
    /** The values as leaving each field would give them: Enter submits from inside one. */
    shaped: () => Object.fromEntries(CUSTOMER_FIELDS.map(key => [key, untouched(key) ? values[key] : shapeOf(key, values[key])])) as CustomerValues,
    /** Checks every field. False when one is broken. */
    submit: () => { asking.current?.abort(); setDropped(null); return checks.submit(); },
    /** Every message leaves until the next check. */
    reset: () => { setDropped(null); checks.reset(); },
  };
}

/** `idPrefix` tells the form in Clientes from the one inside an invoice. */
export default function CustomerFields({ form, idPrefix = "customer", fields = CUSTOMER_FIELDS, readOnly, nameRef }: { form: ReturnType<typeof useCustomerFields>; idPrefix?: string; fields?: readonly CustomerField[]; readOnly?: boolean; nameRef?: Ref<HTMLInputElement> }) {
  const { word, t } = useInvoiceWords();
  return fields.map(key => {
    const required = key === "name" || key === "taxId" && form.needsTaxId, { type = "text", inputMode, placeholder } = INPUTS[key] ?? {};
    return <FormField key={key} ref={key === "name" ? nameRef : undefined} id={`${idPrefix}-${key}`} type={type} inputMode={inputMode} placeholder={placeholder && t(placeholder)}
      label={<>{word(key === "taxId" && required ? "customer_taxId_required" : `customer_${key}`)}{required ? null : <span className={styles.optional}> · {t("business.home_setup.optional")}</span>}</>}
      value={form.values[key]} required={required} readOnly={readOnly} maxLength={customerInputLimits[key]} autoComplete="off" reserveMessages={[]} alertOnError error={form.errorOf(key)} onChange={form.change(key)} onBlur={form.leave(key)} />;
  });
}
