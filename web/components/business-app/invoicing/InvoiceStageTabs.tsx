"use client";

import BusinessListTabs from "../foundation/BusinessListTabs";
import { useInvoiceWords } from "./InvoiceDocument";
import { TABS, shownTabs } from "./InvoicesView";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import { matchesInvoice, type InvoiceFilter, type InvoicePreview } from "./invoice-preview-model";
import lists from "./lists.module.css";

/** The tabs that payments and corrections add, each with its piece. */
const LATER = [["outstanding", "payments"], ["paid", "payments"], ["void", "corrections"]] as const;
const CONNECTED: Partial<Record<InvoiceFilter, string>> = TABS;

/** The tabs of the example's list: those of the connected list by its rule, then those of the pieces that show. */
export default function InvoiceStageTabs({ value, invoices, onChange }: { value: InvoiceFilter; invoices: InvoicePreview[]; onChange: (value: InvoiceFilter) => void }) {
  const { word, t } = useInvoiceWords();
  const held = (tab: InvoiceFilter) => invoices.filter(invoice => matchesInvoice(invoice, tab)).length;
  const tabs: InvoiceFilter[] = [...shownTabs(value, held), ...LATER.filter(([, piece]) => invoicePieceShown(piece)).map(([tab]) => tab)];
  const name = (tab: InvoiceFilter) => { const connected = CONNECTED[tab]; return connected ? t(connected) : word(tab); };
  return <div className={lists.tabs}><BusinessListTabs label={word("views")} idPrefix="invoice-stage" controls="invoice-stage-results" value={value} onChange={onChange}
    items={tabs.map(tab => ({ value: tab, label: tab === "all" ? name(tab) : <>{name(tab)} <small>{held(tab)}</small></> }))} /></div>;
}
