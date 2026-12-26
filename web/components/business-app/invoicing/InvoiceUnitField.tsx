"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Check, ChevronDown } from "lucide-react";
import lines from "@cuadrao/shared/invoice-lines.json";
import { useOverlayLayer } from "@/components/layout/overlayStack";
import { fieldClass, fieldLabelClass } from "@/components/ui/form-field";
import { useInvoiceWords } from "./InvoiceDocument";
import { reveal } from "./focus-field";
import { unitName } from "./invoice-units";
import styles from "./invoice-editor.module.css";

const CODES: readonly number[] = lines.units.codes, COLUMNS = 2;
/** Where each key goes from a place in the list. */
const MOVES: Record<string, (at: number) => number> = {
  ArrowDown: at => at + COLUMNS, ArrowUp: at => at - COLUMNS, ArrowRight: at => at + 1, ArrowLeft: at => at - 1, Home: () => 0, End: () => CODES.length - 1,
};

/** The unit of a product: a field that opens the whole list of units. The focus stays in the field. */
export default function InvoiceUnitField({ id, unit, locked, onChange }: { id: string; unit: number; locked: boolean; onChange: (unit: number) => void }) {
  const { t } = useInvoiceWords(), own = useId();
  const root = useRef<HTMLDivElement>(null), list = useRef<HTMLDivElement>(null);
  /** Where the person is in the open list, and whether the keys brought them there. Null while it is closed. */
  const [at, setAt] = useState<{ index: number; byKeys: boolean } | null>(null);
  const open = at !== null, close = () => setAt(null);
  const show = (byKeys: boolean) => { if (!locked) setAt({ index: Math.max(0, CODES.indexOf(unit)), byKeys }); };
  const choose = (code: number) => { close(); if (!locked) onChange(code); };
  useOverlayLayer({ isOpen: open, overlayId: own, containerRef: root, onEscape: close, onOutsidePointerDown: close });
  useEffect(() => { if (open) reveal(list.current); }, [open]);
  const press = (event: KeyboardEvent) => {
    const move = MOVES[event.key];
    if (!move && event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    if (!at) show(true);
    else if (!move) choose(CODES[at.index]);
    else if (move(at.index) in CODES) setAt({ index: move(at.index), byKeys: true });
  };
  return <div ref={root}>
    <span id={`${own}-label`} className={fieldLabelClass}>{t("business.invoicing.unit")}</span>
    <div className={styles.unit}>
      <div id={id} role="combobox" tabIndex={0} aria-labelledby={`${own}-label`} aria-haspopup="listbox" aria-expanded={open} aria-controls={open ? own : undefined} aria-activedescendant={at ? `${own}-${CODES[at.index]}` : undefined}
        className={fieldClass} onClick={() => { if (open) close(); else show(false); }} onKeyDown={press} onBlur={close}>{unitName(t, unit)}<ChevronDown size={18} aria-hidden="true" /></div>
      {open ? <div ref={list} id={own} role="listbox" aria-labelledby={`${own}-label`} className={`${styles.units} rounded-surface`} onMouseDown={event => event.preventDefault()}>
        {CODES.map((code, index) => <div key={code} id={`${own}-${code}`} role="option" aria-selected={code === unit} data-at={at.byKeys && index === at.index || undefined} className="rounded-item" onClick={() => choose(code)}>{unitName(t, code)}{code === unit ? <Check size={16} aria-hidden="true" /> : null}</div>)}
      </div> : null}
    </div>
  </div>;
}
