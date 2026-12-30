"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { businessDay } from "@/lib/business-day";
import { INCOME_TYPES } from "@/lib/business-invoices-api";
import { fieldClass } from "@/components/ui/form-field";
import { formatDay } from "../business-format";
import InvoiceCalendar from "./InvoiceCalendar";
import { useInvoiceWords } from "./InvoiceDocument";
import InvoiceNote from "./InvoiceNote";
import { controlId, focusField, reveal } from "./focus-field";
import type { InvoicePreview } from "./invoice-preview-model";
import { incomeTypeName } from "./invoice-words";
import styles from "./invoice-editor.module.css";

const TEXTS = ["instructions", "notes", "terms"] as const;
/** The details that seldom change, in their order. */
export const TERM_ROWS: readonly string[] = ["issued_on", "income_type", ...TEXTS];

/** What a tap opened. It comes into view. */
export function Opened({ className, children }: { className: string; children: ReactNode }) {
  const opened = useRef<HTMLDivElement>(null);
  useEffect(() => reveal(opened.current), []);
  return <div ref={opened} className={className}>{children}</div>;
}

type RowsProps = {
  invoice: InvoicePreview;
  /** Whether the text «Condiciones» has a row too. */
  terms: boolean;
  /** A save runs, so nothing changes. */
  locked: boolean;
  /** The one row that is open. */
  open: string | null;
  onOpen: (row: string | null) => void;
  errorOf: (field: string) => string | null;
  onDate: (day: string) => void;
  onChange: (change: (invoice: InvoicePreview) => InvoicePreview) => void;
};
/** The quiet rows of step 3: each one says what the invoice holds, and a tap opens what changes it. */
export default function InvoiceTermRows({ invoice, terms, locked, open, onOpen, errorOf, onDate, onChange }: RowsProps) {
  const { word, t, locale } = useInvoiceWords(), { issuedOn, fiscalInput: { income_type } } = invoice, today = businessDay();
  const day = formatDay(issuedOn, locale), income = t("business.invoicing.income_type");
  /** An answer closes its row, and the focus stays on it. */
  const answer = (field: string, change: () => void) => { if (locked) return; change(); focusField(document.getElementById(`${controlId(field)}-row`)); onOpen(null); };
  const row = (field: string, label: string, value: string, body: (describedBy: string | undefined) => ReactNode) => {
    const id = controlId(field), error = errorOf(field), noteId = `${id}-note`, shown = open === field;
    return <div key={field}>
      <button type="button" id={`${id}-row`} aria-expanded={shown} onClick={() => onOpen(shown ? null : field)}><span>{label}</span><span data-empty={value ? undefined : true}>{value || t("business.actions.add")}</span><ChevronDown size={18} aria-hidden="true" /></button>
      {shown ? <Opened className={styles.opened}>{body(error ? noteId : undefined)}{error ? <InvoiceNote id={noteId} tone="error">{error}</InvoiceNote> : null}</Opened> : null}
    </div>;
  };
  return <div className={styles.rows}>
    {row("issued_on", t("business.dossier.row.date"), issuedOn === today ? `${t("business.date_picker.today")}, ${day}` : day, describedBy =>
      <InvoiceCalendar id={controlId("issued_on")} value={issuedOn} max={today} invalid={Boolean(describedBy)} onChoose={chosen => answer("issued_on", () => onDate(chosen))} />)}
    {row("income_type", income, income_type ? incomeTypeName(t, income_type) : "", describedBy =>
      <div id={controlId("income_type")} role="radiogroup" aria-label={income} aria-invalid={describedBy ? true : undefined} aria-describedby={describedBy}>
        {INCOME_TYPES.map(type => {
          const choose = () => onChange(current => ({ ...current, fiscalInput: { ...current.fiscalInput, income_type: type } }));
          // A tap lands on the label and answers. The arrow keys choose on the way, and Enter answers.
          return <label key={type} className={styles.radio} onClick={event => { if (!(event.target instanceof HTMLInputElement)) answer("income_type", choose); }}>
            <input type="radio" name={controlId("income_type")} className="!rounded-full" checked={type === income_type} onChange={choose} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); answer("income_type", choose); } }} />{incomeTypeName(t, type)}
          </label>;
        })}
      </div>)}
    {TEXTS.filter(field => field !== "terms" || terms).map(field => row(field, word(field), invoice[field].trim(), describedBy =>
      <textarea id={controlId(field)} aria-label={word(field)} aria-invalid={describedBy ? true : undefined} aria-describedby={describedBy} className={fieldClass} maxLength={limits.invoice[field]} readOnly={locked} value={invoice[field]} placeholder={word(`placeholder_${field}`)} onChange={event => { const text = event.target.value; onChange(current => ({ ...current, [field]: text })); }} />))}
  </div>;
}
