"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { AlertCircle, ChevronDown, Info, Plus } from "lucide-react";
import { useOverlayLayer } from "@/components/layout/overlayStack";
import { fieldClass, fieldLabelClass, fieldNoteClass, fieldNoteTone } from "@/components/ui/form-field";
import { customerInputLimits } from "@/lib/business-invoices-api";
import { quietButtonClass } from "../business-ui";
import { CustomerMark } from "./CustomerPicker";
import { useInvoiceWords } from "./InvoiceDocument";
import type { BusinessCustomer } from "./customer-preview-model";
import { taxIdText } from "./customer-validation";
import { useCustomerSearch, type CustomerSearch } from "./use-customer-search";
import styles from "./invoice-editor.module.css";

const ADD = "add";
type Props = {
  customers: BusinessCustomer[];
  search?: CustomerSearch;
  error: string | null;
  locked: boolean;
  onType: () => void;
  onChoose: (customer: BusinessCustomer) => void;
  onAdd: (name: string) => void;
};
/** Who the invoice is for, while nobody is chosen: it looks among the saved customers and its last row adds one. */
export default function InvoiceCustomerField({ customers, search, error, locked, onType, onChoose, onAdd }: Props) {
  const { word, t } = useInvoiceWords();
  const id = useId(), root = useRef<HTMLDivElement>(null), input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false), [text, setText] = useState(""), [moved, setMoved] = useState<string | null>(null);
  const name = text.trim(), { rows, status, retry } = useCustomerSearch(name, customers, search);
  const choices = [...rows.map(customer => customer.id), ADD], at = moved === null ? -1 : choices.indexOf(moved);
  // Enter takes the first row that fits a text. While the search runs and nobody fits yet it takes nothing, or it would add a customer that is saved already.
  const active = at >= 0 ? at : name && (rows.length || status === "ready") ? 0 : -1;
  useEffect(() => { if (open && moved) document.getElementById(`${id}-${moved}`)?.scrollIntoView?.({ block: "nearest" }); }, [id, open, moved]);
  const show = () => { if (!open && !locked) { setMoved(null); setOpen(true); } };
  const close = () => setOpen(false);
  useOverlayLayer({ isOpen: open, overlayId: id, containerRef: root, onEscape: close, onOutsidePointerDown: close });
  const choose = (index: number) => { if (locked) return; close(); if (rows[index]) onChoose(rows[index]); else onAdd(name); };
  const press = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) show(); else setMoved(choices.at(event.key === "ArrowDown" ? (active + 1) % choices.length : Math.max(active, 0) - 1)!);
    }
    if (event.key === "Enter" && open) { event.preventDefault(); if (active >= 0) choose(active); }
  };
  const row = (index: number) => ({ id: `${id}-${choices[index]}`, role: "option", type: "button", tabIndex: -1, "aria-selected": index === active, onMouseDown: (event: { preventDefault: () => void }) => event.preventDefault(), onClick: () => choose(index) } as const);
  return <div ref={root} className={styles.picker} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) close(); }}>
    <label className={fieldLabelClass} htmlFor="invoice-customer-search">{word("customer")}</label>
    <div className={styles.combo}>
      <input ref={input} id="invoice-customer-search" role="combobox" aria-autocomplete="list" aria-expanded={open} aria-controls={open ? id : undefined} aria-activedescendant={open && active >= 0 ? `${id}-${choices[active]}` : undefined} aria-invalid={error ? true : undefined} aria-describedby={error || !open ? `${id}-note` : undefined}
        className={fieldClass} placeholder={word("customer_find")} autoComplete="off" readOnly={locked} maxLength={customerInputLimits.name} value={text} onFocus={show} onClick={show} onKeyDown={press}
        onChange={event => { setText(event.target.value); setMoved(null); setOpen(true); onType(); }} />
      <ChevronDown size={18} aria-hidden="true" />
    </div>
    {error ? <p id={`${id}-note`} role="alert" className={`${fieldNoteClass} ${fieldNoteTone.error}`}><AlertCircle className="mt-[3px] h-4 w-4 shrink-0" aria-hidden="true" />{error}</p> : null}
    {open ? <div className={`${styles.list} rounded-surface`}>
      {status === "failed" ? <div role="alert" className={styles.said}><p>{t("business.invoicing.load_failed")}</p><button type="button" className={quietButtonClass} onMouseDown={event => event.preventDefault()} onClick={() => { retry(); input.current?.focus(); }}>{t("common.retry")}</button></div> : null}
      <p role="status" className={status === "pending" && !rows.length ? styles.said : "sr-only"}>{status === "pending" ? rows.length ? null : t("common.loading") : status === "ready" && name && !rows.length ? word("customers_no_matches") : null}</p>
      <div id={id} role="listbox" aria-label={word("customer")}>
        {rows.map((customer, index) => <button key={customer.id} {...row(index)} className={styles.choice}>
          <CustomerMark name={customer.name} /><span className={styles.two}><b>{customer.name}</b><small>{taxIdText(t, customer.taxId) || customer.phone || customer.email || word("customer_no_tax_id")}</small></span>
        </button>)}
        <button {...row(rows.length)} className={`${styles.choice} ${styles.add}`}><span><Plus size={20} aria-hidden="true" /></span>{name ? word("customers_add_named", { name }) : word("customers_add")}</button>
      </div>
    </div> : error ? null : <p id={`${id}-note`} className={`${fieldNoteClass} ${fieldNoteTone.hint}`}><Info className="mt-[3px] h-4 w-4 shrink-0" aria-hidden="true" />{word("customers_autofill_hint")}</p>}
  </div>;
}
