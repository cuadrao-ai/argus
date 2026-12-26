"use client";

import type { ButtonHTMLAttributes, ReactNode } from "react";
import { Plus } from "lucide-react";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { primaryButtonClass } from "../business-ui";
import { useInvoiceWords } from "./InvoiceDocument";
import styles from "./lists.module.css";

type Section = "invoices" | "customers" | "schedules";
/** What stands above every list of Facturación. On a phone it holds the page's name and the button to create; from the tablet stop up the top bar has the name and each list its button. */
export default function InvoicingHead({ sections, value, onChange, disabled, create }: { sections: readonly Section[]; value: Section; onChange: (section: Section) => void; disabled?: boolean; create?: ReactNode }) {
  const { word } = useInvoiceWords();
  const { isBelowTablet: phone } = useResponsiveLayout();
  return <>
    {phone ? <div className={styles.title}><h2 className="font-display text-[26px] font-medium leading-tight tracking-tight text-black dark:text-white">{word("title")}</h2>{create}</div> : null}
    <div className={styles.switch}><SegmentedControl label={word("title")} value={value} disabled={disabled} fill={phone} onChange={next => { if (next !== value) onChange(next); }} segments={sections.map(key => ({ key, label: word(`${key}_tab`) }))} /></div>
  </>;
}

export function CreateButton({ children, ...button }: ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button type="button" {...button} className={primaryButtonClass}><Plus size={18} aria-hidden="true" />{children}</button>;
}
