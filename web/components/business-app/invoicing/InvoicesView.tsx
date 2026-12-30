"use client";

import { useEffect, useId, useRef, type CSSProperties, type ReactNode } from "react";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import type { InvoicePage, InvoiceQuery, ListedInvoice } from "@/lib/business-invoices-api";
import { quietButtonClass } from "../business-ui";
import type { Period } from "../business-format";
import RecordsDatePreview from "../transacciones/RecordsDatePreview";
import { RecordsCurrencyPicker } from "../transacciones/RecordsToolbar";
import { DENSITY_ROW_PX, type Density } from "../transacciones/table-density";
import { InvoiceDate, InvoiceMoney, useInvoiceWords } from "./InvoiceDocument";
import InvoiceListSettings from "./InvoiceListSettings";
import { StageBadge } from "./InvoiceRecordPanel";
import InvoiceResultsSummary from "./InvoiceResultsSummary";
import InvoicingListHead from "./InvoicingListHead";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import { draftReference, invoiceNumber } from "./invoice-reference";
import { focusLost, useRowFocus } from "./use-row-focus";
import WorkspaceEmptyState from "./WorkspaceEmptyState";
import styles from "./lists.module.css";

/** The tabs with their words. The server owns which invoices «Por resolver» holds. */
export const TABS = { all: "business.invoicing.all", to_resolve: "business.reception_preview.attention", draft: "business.invoicing.draft", issued: "business.invoicing.issued" } as const;
type InvoiceTab = keyof typeof TABS;
/** «Por resolver» shows only while it holds an invoice, or while it is the tab that is open. */
export const shownTabs = (open: string, held: (tab: InvoiceTab) => number): InvoiceTab[] => (Object.keys(TABS) as InvoiceTab[]).filter(tab => tab !== "to_resolve" || tab === open || held(tab) > 0);
export type InvoiceListQuery = InvoiceQuery & { stage: InvoiceTab };

type Props = {
  /** The last answer of the server: rows and counts. */
  page: InvoicePage | null;
  /** Whether that answer is for the dates on the screen, the only thing the counts follow. */
  counted: boolean;
  /** Drawn in place of the rows while they load or after they fail. */
  pending?: ReactNode;
  query: InvoiceListQuery;
  onQuery: (change: Partial<InvoiceListQuery>) => void;
  period: Period;
  onPeriod: (period: Period) => void;
  density: Density;
  onDensity: (density: Density) => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** The button to create an invoice; nothing for a person who only reads. */
  create: ReactNode;
  /** The Business has no invoice yet, so the message in the middle holds that button, under `setup`. */
  firstEmpty: boolean;
  setup: ReactNode;
  /** Takes the filters away; nothing while there are none. */
  onClear: (() => void) | null;
};

export default function InvoicesView({ page, counted, pending, query, onQuery, period, onPeriod, density, onDensity, selectedId, onSelect, create, firstEmpty, setup, onClear }: Props) {
  const { word, locale, t } = useInvoiceWords();
  const { isBelowTablet: phone } = useResponsiveLayout();
  const id = useId();
  const held = (tab: InvoiceTab) => page?.stage_counts[tab] ?? 0;
  const tabs = shownTabs(query.stage, held);
  const resolving = tabs.includes("to_resolve"), wasResolving = useRef(resolving);
  useEffect(() => {
    // The tab that left had the focus.
    if (wasResolving.current && !resolving && focusLost()) document.getElementById(`${id}-${query.stage}`)?.focus({ preventScroll: true });
    wasResolving.current = resolving;
  });
  const list = useRowFocus(selectedId);
  const inCards = () => list.ref.current !== null && getComputedStyle(list.ref.current).getPropertyValue("--cards").trim() === "1";
  const total = (record: ListedInvoice, inColumn = false) => record.amounts ? <InvoiceMoney amount={record.amounts.total} currency={record.data.currency} numberOnly={inColumn && record.data.currency === "DOP"} /> : "-";
  const row = (record: ListedInvoice) => {
    const { data } = record, number = invoiceNumber(record), name = data.customer_input.name;
    return <tr key={record.id} data-row={record.id} data-selected={selectedId === record.id} onClick={() => onSelect(record.id)}>
      <td><button type="button" aria-label={number ? undefined : draftReference(record, t, locale)} onClick={event => { event.stopPropagation(); onSelect(record.id); }}>{number ?? "-"}</button></td>
      <td title={name || undefined}>{name || "-"}</td>
      <td><InvoiceDate date={data.issued_on} /></td>
      <td>{data.payment_type === "credit" ? <InvoiceDate date={data.due_on} /> : "-"}</td>
      <td className={styles.numeric}>{total(record, true)}</td>
      {invoicePieceShown("balance") ? <td className={styles.numeric}>-</td> : null}
      <td><StageBadge stage={record.stage} /></td>
    </tr>;
  };
  const card = (record: ListedInvoice) => <button key={record.id} data-row={record.id} type="button" className={styles.invoice} onClick={() => onSelect(record.id)}>
    <strong>{record.data.customer_input.name || word("customer_placeholder")}</strong>
    <span className={styles.numeric}>{total(record)}</span>
    <span><StageBadge stage={record.stage} /></span>
    <small><InvoiceDate date={record.data.issued_on} /></small>
  </button>;
  const first = create ? <>{setup}<WorkspaceEmptyState title={word("first_invoice")} description={word("first_invoice_help")} action={create} /></> : <WorkspaceEmptyState title={t("business.invoicing.empty")} />;
  const none = <WorkspaceEmptyState compact title={word("no_results")} description={word("no_results_help")} action={onClear ? <button type="button" className={quietButtonClass} onClick={onClear}>{word("clear_filters")}</button> : undefined} />;
  return <div data-testid="invoices-view">
    <InvoicingListHead list="invoices" searchLabel={word("search")} query={query.search} onQuery={search => onQuery({ search })} create={firstEmpty ? null : create}
      tabs={{ label: word("views"), idPrefix: id, controls: `${id}-results`, value: query.stage, onChange: stage => onQuery({ stage }), items: tabs.map(value => ({ value, label: value === "all" ? t(TABS.all) : <>{t(TABS[value])} <small>{counted ? held(value) : "-"}</small></> })) }}
      // A phone has no place for the dates, so it shows them only while they filter.
      filters={phone && period.key === "all" && !query.currency ? null : <>
        <RecordsDatePreview period={period} value={period} onChange={onPeriod} />
        {query.currency ? <RecordsCurrencyPicker value={query.currency} onChange={currency => onQuery({ currency })} /> : null}
      </>}
      options={firstEmpty ? null : <InvoiceListSettings inCards={inCards} density={density} onDensity={onDensity} sort={query.sort ?? "newest"} sorts={["newest", "oldest"]} onSort={sort => onQuery({ sort })} />} />
    {invoicePieceShown("payments") && !pending && query.stage === "all" && page ? <InvoiceResultsSummary currencies={page.summaries.map(group => ({ currency: group.currency, total: group.billed, settled: group.collected, balance: group.outstanding }))} /> : null}
    <div {...list} id={`${id}-results`} role="tabpanel" aria-labelledby={`${id}-${query.stage}`} className={`${styles.results} ${styles.invoices}`}>
      {pending ?? (page?.items.length ? <div className={styles.frame} style={{ "--row-height": `${DENSITY_ROW_PX[density]}px` } as CSSProperties}>
        <table className={styles.table}><thead><tr>
          <th className={styles.number}>{word("invoice")}</th><th>{word("customer")}</th><th className={styles.day}>{t("business.transactions.columns.fecha")}</th><th className={styles.day}>{word("due_short")}</th><th className={`${styles.day} ${styles.numeric}`}>{t("business.invoicing.total_dop")}</th>
          {invoicePieceShown("balance") ? <th className={`${styles.day} ${styles.numeric}`}>{word("balance")}</th> : null}
          <th className={styles.stage}>{word("status")}</th>
        </tr></thead><tbody>{page.items.map(row)}</tbody></table>
        <div className={styles.cards}>{page.items.map(card)}</div>
      </div> : firstEmpty ? first : none)}
    </div>
  </div>;
}
