"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, Plus } from "lucide-react";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { useFieldChecks, type FieldRules } from "@/components/ui/FormField";
import { secondaryButtonClass } from "../business-ui";
import { InvoiceAmount, useInvoiceWords } from "./InvoiceDocument";
import InvoiceLineFields from "./InvoiceLineFields";
import InvoiceNote from "./InvoiceNote";
import { controlId, focusInvalid, useFocusNext } from "./focus-field";
import { LINE_FIELDS, hundredths, lineErrors, linePath, newLine, taxChoice, type InvoiceItem, type LineKind } from "./invoice-preview-model";
import { printedUnit, quantityText } from "./invoice-units";
import { LINE_LIMITS, capital, fieldReason } from "./invoice-words";
import styles from "./invoice-editor.module.css";

type StepProps = {
  /** The id of the form that «Siguiente» submits from the foot. */
  id: string;
  items: readonly InvoiceItem[];
  currency: string;
  /** The line whose fields show. Each of the others is one row. */
  open: string;
  /** A save runs, so nothing changes. */
  locked: boolean;
  /** The prices of an old draft hold the ITBIS. */
  included: boolean;
  /** What a line is worth before its ITBIS. Null while nobody knows. */
  netOf: (item: InvoiceItem) => number | string | null;
  /** What it was worth the last time that it showed, while nobody knows what it is worth now. */
  netBefore?: (item: InvoiceItem) => string | null;
  /** What is wrong with the value that a field still holds, by the name that the server gives to it. */
  reported: (path: string) => string | null;
  onOpen: (id: string) => void;
  onItems: (change: (items: InvoiceItem[]) => InvoiceItem[]) => void;
  onKind: (kind: LineKind) => void;
  onNext: () => void;
};

/** Step 2 of Crear factura: one line at a time, and the finished ones folded. */
export default function InvoiceLinesStep({ id, items, currency, open, locked, included, netOf, netBefore, reported, onOpen, onItems, onKind, onNext }: StepProps) {
  const { word, t, locale } = useInvoiceWords(), form = useRef<HTMLFormElement>(null), focusOn = useFocusNext();
  const refused = (line: string, field: string) => reported(linePath(line, field)) ?? (field === "tax_treatment" ? reported(linePath(line, "tax")) : null);
  const values: Record<string, string> = {}, rules: FieldRules<string> = {};
  for (const item of items) for (const field of LINE_FIELDS) {
    const path = linePath(item.id, field);
    values[path] = { ...item, tax_treatment: item.taxTreatment }[field] ?? "";
    rules[path] = () => {
      // The ITBIS answers for its rate too, as it does for what the server reports.
      const reasons = lineErrors(item), from = field === "tax_treatment" && !reasons.tax_treatment ? "tax" : field, reason = reasons[from];
      return refused(item.id, field) ?? (reason ? fieldReason(t, linePath(item.id, from), reason, locale) : null);
    };
  }
  const checks = useFieldChecks(rules, values);
  const errorOf = (line: string, field: string) => refused(line, field) ?? checks.errorOf(linePath(line, field));
  const isWrong = (line: string, field: string) => rules[linePath(line, field)](values) !== null;
  /** The ITBIS is the one answer that only the options show. */
  const [options, setOptions] = useState(() => errorOf(open, "tax_treatment") !== null);
  useEffect(() => { if (checks.attempt) focusInvalid(form.current); }, [checks.attempt]);
  const show = (line: string, focus: string) => { setOptions(errorOf(line, "tax_treatment") !== null); onOpen(line); focusOn(focus); };
  /** Whether every line is complete. The first one that is not opens on what it misses. */
  const complete = () => {
    if (checks.submit()) return true;
    const wrong = items.find(item => LINE_FIELDS.some(field => isWrong(item.id, field)))!;
    setOptions(isWrong(wrong.id, "tax_treatment") || wrong.id === open && options);
    onOpen(wrong.id);
    return false;
  };
  const change = (line: string, patch: Partial<InvoiceItem>) => onItems(current => current.map(item => item.id === line ? { ...item, ...patch } : item));
  const add = () => {
    if (locked || !complete()) return;
    const last = items.at(-1), line = newLine(crypto.randomUUID(), last?.classification, last && taxChoice(last));
    onItems(current => [...current, line]); show(line.id, controlId(linePath(line.id, "description")));
  };
  const remove = (index: number) => {
    const gone = items[index].id, next = items[index === 0 ? 1 : index - 1].id;
    onItems(current => current.filter(item => item.id !== gone)); show(next, `invoice-item-${next}`);
  };
  const wrong = reported("items"), full = items.length >= limits.invoice.lines;
  return <form ref={form} id={id} noValidate onSubmit={event => { event.preventDefault(); if (!locked && complete()) onNext(); }}>
    <div>
      {items.map((item, index) => {
        const name = item.description.trim() || word("item_unnamed", { number: index + 1 });
        if (item.id !== open) return <FoldedLine key={item.id} item={item} name={item.description.trim() ? name : capital(name)} currency={currency} net={netOf(item)} was={netBefore?.(item) ?? null} onOpen={() => show(item.id, controlId(linePath(item.id, "description")))} />;
        return <InvoiceLineFields key={item.id} item={item} name={name} currency={currency} locked={locked} included={included} options={options} attempt={checks.attempt} errorOf={field => errorOf(item.id, field)} onLeave={field => checks.blur(linePath(item.id, field))}
          onChange={patch => change(item.id, patch)} onKind={kind => { if (locked) return; change(item.id, { classification: kind }); onKind(kind); }} onOptions={setOptions} onRemove={items.length > 1 ? () => remove(index) : null} />;
      })}
    </div>
    {wrong ? <InvoiceNote tone="error">{wrong}</InvoiceNote> : null}
    <button type="button" className={`${secondaryButtonClass} ${styles.another}`} disabled={full} aria-describedby={full ? `${id}-note` : undefined} onClick={add}><Plus size={18} aria-hidden="true" />{word("add_item")}</button>
    {full ? <InvoiceNote id={`${id}-note`} tone="hint">{word("error_items", LINE_LIMITS)}</InvoiceNote> : null}
  </form>;
}

function FoldedLine({ item, name, currency, net, was, onOpen }: { item: InvoiceItem; name: string; currency: string; net: number | string | null; was: string | null; onOpen: () => void }) {
  const { word, t } = useInvoiceWords();
  return <button type="button" className={styles.folded} aria-expanded={false} onClick={onOpen}>
    <span className={styles.two}><b><span className="sr-only">{word("edit")} </span>{name}</b><small>{quantityText(t, item.quantity, printedUnit(item))} × <InvoiceAmount amount={hundredths(item.price)} currency={currency} numberOnly /></small></span>
    <span className="text-right"><InvoiceAmount amount={net} was={was} currency={currency} numberOnly /></span><ChevronDown size={18} aria-hidden="true" />
  </button>;
}
