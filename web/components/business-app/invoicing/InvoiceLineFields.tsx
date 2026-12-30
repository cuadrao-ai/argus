"use client";

import { useState } from "react";
import { ChevronDown, Plus, Trash2, X } from "lucide-react";
import lines from "@cuadrao/shared/invoice-lines.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { FormField } from "@/components/ui/FormField";
import { fieldLabelClass } from "@/components/ui/form-field";
import { secondaryButtonClass, trashButtonClass } from "../business-ui";
import { useInvoiceWords } from "./InvoiceDocument";
import InvoiceLineOptions from "./InvoiceLineOptions";
import InvoiceNote from "./InvoiceNote";
import InvoiceNumberField from "./InvoiceNumberField";
import { controlId, useFocusNext } from "./focus-field";
import { LINE_KINDS, hundredths, linePath, taxChoice, type InvoiceItem, type LineKind } from "./invoice-preview-model";
import { printedUnit, unitName } from "./invoice-units";
import styles from "./invoice-editor.module.css";

type LineProps = {
  item: InvoiceItem;
  /** Its description, or its place in the list while it has none. */
  name: string;
  currency: string;
  /** A save runs, so nothing changes. */
  locked: boolean;
  /** The prices of an old draft hold the ITBIS. */
  included: boolean;
  options: boolean;
  /** Grows each time that somebody asks to go on. */
  attempt: number;
  errorOf: (field: string) => string | null;
  onLeave: (field: string) => void;
  onChange: (patch: Partial<InvoiceItem>) => void;
  onKind: (kind: LineKind) => void;
  onOptions: (open: boolean) => void;
  /** Only with more than one line. */
  onRemove: (() => void) | null;
};
/** The line that a person is writing: what it is, how many and how much. One chip says the rest. */
export default function InvoiceLineFields({ item, name, currency, locked, included, options, attempt, errorOf, onLeave, onChange, onKind, onOptions, onRemove }: LineProps) {
  const { word, t } = useInvoiceWords(), focusOn = useFocusNext();
  const [discounted, setDiscounted] = useState(() => hundredths(item.discount?.trim() || "0") !== 0);
  const idOf = (field: string) => controlId(linePath(item.id, field)), kindId = idOf("classification"), kindError = errorOf("classification");
  const tax = taxChoice(item), unit = printedUnit(item), itbis = t("business.terms.itbis"), exempt = t("business.invoicing.exempt");
  const says = [item.classification && t(`business.invoicing.${item.classification}`), unit !== null && unit !== lines.units.default && unitName(t, unit), tax === "exempt" ? exempt : tax === null ? itbis : `${itbis} ${tax}%`].filter(Boolean).join(" · ");
  const act = (change: () => void) => () => { if (!locked) change(); };
  const number = (field: "quantity" | "price" | "discount") => ({ id: idOf(field), currency, value: item[field] ?? "", readOnly: locked, attempt, error: errorOf(field), onChange: (value: string) => onChange({ [field]: value }), onBlur: () => onLeave(field) });
  return <fieldset id={`invoice-item-${item.id}`} tabIndex={-1} className={styles.line}>
    <legend className="sr-only">{name}</legend>
    <div className={styles.lineFields}>
      <FormField id={idOf("description")} label={word("description")} value={item.description} placeholder={word("item_placeholder")} autoComplete="off" readOnly={locked} maxLength={limits.line.description} reserveMessages={[]} alertOnError error={errorOf("description")} onChange={event => onChange({ description: event.target.value })} onBlur={() => onLeave("description")} />
      <InvoiceNumberField {...number("quantity")} kind="quantity" label={word("quantity")} noteApart={styles.apart} />
      <InvoiceNumberField {...number("price")} kind="amount" label={word(included || tax === "exempt" ? "price" : "price_without_tax")} />
    </div>
    {item.classification ? null : <div className={styles.ask}>
      <span id={`${kindId}-label`} className={`${fieldLabelClass} mb-2`}>{word("kind_ask")}</span>
      <div id={kindId} role="group" aria-labelledby={`${kindId}-label`} aria-describedby={kindError ? `${kindId}-note` : undefined} data-invalid={kindError ? true : undefined} className={styles.picks}>
        {LINE_KINDS.map(kind => <button key={kind} type="button" className={secondaryButtonClass} onClick={act(() => { onKind(kind); focusOn(idOf("chip")); })}>{t(`business.invoicing.${kind}`)}</button>)}
      </div>
      {kindError ? <InvoiceNote id={`${kindId}-note`} tone="error">{kindError}</InvoiceNote> : null}
    </div>}
    <div className={styles.chips}>
      <button type="button" id={idOf("chip")} className={`${styles.chip} rounded-full`} aria-expanded={options} aria-controls={options ? idOf("options") : undefined} onClick={() => onOptions(!options)}>{says}<ChevronDown size={15} aria-hidden="true" /></button>
      {discounted ? null : <button type="button" id={idOf("add_discount")} className={`${styles.chip} rounded-full`} onClick={act(() => { setDiscounted(true); focusOn(idOf("discount")); })}><Plus size={15} aria-hidden="true" />{word("discount")}</button>}
      {onRemove ? <button type="button" className={`${trashButtonClass} ${styles.bin}`} aria-label={t("business.dossier.supporting.unlink_named", { name })} onClick={act(onRemove)}><Trash2 size={18} aria-hidden="true" /></button> : null}
    </div>
    {options ? <InvoiceLineOptions id={idOf("options")} item={item} locked={locked} error={errorOf("tax_treatment")} onChange={onChange} onKind={onKind} /> : null}
    {discounted ? <div className={styles.discount}>
      <InvoiceNumberField {...number("discount")} kind="amount" label={word("discount")} noteApart={styles.apart} />
      <button type="button" className={`${styles.icon} rounded-full`} aria-label={word("discount_remove")} onClick={act(() => { setDiscounted(false); onChange({ discount: "" }); focusOn(idOf("add_discount")); })}><X size={18} aria-hidden="true" /></button>
    </div> : null}
  </fieldset>;
}
