"use client";

import { useEffect, useRef } from "react";
import lines from "@cuadrao/shared/invoice-lines.json";
import InvoiceChoice from "./InvoiceChoice";
import { useInvoiceWords } from "./InvoiceDocument";
import InvoiceUnitField from "./InvoiceUnitField";
import { controlId, reveal } from "./focus-field";
import { LINE_KINDS, TAX_CHOICES, linePath, taxChoice, withTax, type InvoiceItem, type LineKind } from "./invoice-preview-model";
import styles from "./invoice-editor.module.css";

type OptionsProps = { id: string; item: InvoiceItem; locked: boolean; error: string | null; onChange: (patch: Partial<InvoiceItem>) => void; onKind: (kind: LineKind) => void };
/** What the chip of a line says: its kind, the unit of a product and its ITBIS. `error` is about the ITBIS. */
export default function InvoiceLineOptions({ id, item, locked, error, onChange, onKind }: OptionsProps) {
  const { word, t } = useInvoiceWords(), opened = useRef<HTMLDivElement>(null), idOf = (field: string) => controlId(linePath(item.id, field));
  useEffect(() => reveal(opened.current), []);
  return <div ref={opened} id={id} className={styles.options}>
    {item.classification ? <InvoiceChoice bare id={idOf("classification")} label={word("kind_ask")} locked={locked} value={item.classification} onChange={onKind} segments={LINE_KINDS.map(kind => ({ key: kind, label: t(`business.invoicing.${kind}`) }))} /> : null}
    {item.classification === "goods" ? <InvoiceUnitField id={idOf("unit")} unit={item.unit ?? lines.units.default} locked={locked} onChange={unit => onChange({ unit })} /> : null}
    <InvoiceChoice id={idOf("tax_treatment")} label={t("business.terms.itbis")} locked={locked} value={taxChoice(item)} error={error} onChange={choice => onChange(withTax(choice))} segments={TAX_CHOICES.map(choice => ({ key: choice, label: choice === "exempt" ? t("business.invoicing.exempt") : `${choice}%` }))} />
  </div>;
}
