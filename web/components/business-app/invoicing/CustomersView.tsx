"use client";

import { useId, type CSSProperties, type ReactNode } from "react";
import { businessDay } from "@/lib/business-day";
import { quietButtonClass } from "../business-ui";
import RecordsSettingsPreview from "../transacciones/RecordsSettingsPreview";
import { recordsColumnSettings } from "../transacciones/records-view-preferences";
import { InvoiceDate, useInvoiceWords } from "./InvoiceDocument";
import InvoicingListHead from "./InvoicingListHead";
import { CustomerMark } from "./CustomerPicker";
import type { CustomerColumnKey, CustomerColumnLayout } from "./customer-columns";
import type { BusinessCustomer } from "./customer-preview-model";
import { useRowFocus } from "./use-row-focus";
import WorkspaceEmptyState from "./WorkspaceEmptyState";
import styles from "./lists.module.css";

/** Something that happened to a customer, on its day. */
export type CustomerMoment = { date: string; detail?: ReactNode };
type MomentKey = Exclude<CustomerColumnKey, "customer" | "created">;
export type CustomerRow = { customer: BusinessCustomer; moments: Partial<Record<MomentKey, CustomerMoment | null>> };

/** A phone card has room for one line about the customer's activity: the first of these the person shows. */
const CARD_ACTIVITY: readonly MomentKey[] = ["next_schedule", "last_activity", "last_invoice", "last_payment"];

type Props = {
  rows: readonly CustomerRow[];
  /** Drawn in place of the rows while they load or after they fail. */
  pending?: ReactNode;
  query: string;
  onQuery: (query: string) => void;
  status: BusinessCustomer["status"];
  onStatus: (status: BusinessCustomer["status"]) => void;
  layout: CustomerColumnLayout;
  onLayout: (layout: CustomerColumnLayout) => void;
  onRestoreLayout: () => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** The button to add a customer; nothing for a person who only reads. */
  create: ReactNode;
  /** The Business has no customer yet, so the message in the middle holds that button. */
  firstEmpty: boolean;
};

export default function CustomersView({ rows, pending, query, onQuery, status, onStatus, layout, onLayout, onRestoreLayout, selectedId, onSelect, create, firstEmpty }: Props) {
  const { word, t } = useInvoiceWords();
  const id = useId();
  const list = useRowFocus(selectedId);
  const columns = recordsColumnSettings(layout).filter(column => column.shown);
  const shown = new Set(columns.map(column => column.key));
  const momentOf = ({ customer, moments }: CustomerRow, key: MomentKey | "created"): CustomerMoment | null => key === "created" ? customer.createdAt ? { date: businessDay(new Date(customer.createdAt)) } : null : moments[key] ?? null;
  const identity = (customer: BusinessCustomer, details?: ReactNode) => <><CustomerMark name={customer.name} /><span className={styles.two}><strong>{customer.name}</strong><small>{customer.email || customer.phone || word("customers_no_contact")}</small>{details}</span></>;
  const cell = (row: CustomerRow, key: CustomerColumnKey) => {
    if (key === "customer") return identity(row.customer);
    const moment = momentOf(row, key);
    return moment ? <span><InvoiceDate date={moment.date} />{moment.detail ? <small>{moment.detail}</small> : null}</span> : "-";
  };
  const card = (row: CustomerRow) => {
    const activity = CARD_ACTIVITY.filter(key => shown.has(key)).map(key => ({ key, moment: momentOf(row, key) })).find(item => item.moment);
    const lines = [
      ...(activity?.moment ? [{ key: activity.key, moment: activity.moment, label: activity.key === "last_activity" ? activity.moment.detail : t(columns.find(column => column.key === activity.key)!.label_key) }] : []),
      ...(shown.has("created") ? [{ key: "created", moment: momentOf(row, "created"), label: word("customers_created") }] : []),
    ];
    const details = lines.map(line => <small key={line.key} className={styles.line}>{line.label} · {line.moment ? <InvoiceDate date={line.moment.date} /> : "-"}</small>);
    return shown.has("customer") ? identity(row.customer, details) : <><CustomerMark name={row.customer.name} /><span className={styles.two}>{details.length ? details : "-"}</span></>;
  };
  return <div data-testid="customers-view">
    <InvoicingListHead list="customers" searchLabel={word("customers_search")} query={query} onQuery={onQuery} create={firstEmpty ? null : create}
      tabs={{ label: word("customers_status"), idPrefix: id, controls: `${id}-results`, value: status, onChange: onStatus, items: (["active", "archived"] as const).map(value => ({ value, label: word(`customers_${value}`) })) }}
      options={firstEmpty ? null : <RecordsSettingsPreview cards value={layout} onChange={onLayout} onRestore={onRestoreLayout} />} />
    <div {...list} id={`${id}-results`} role="tabpanel" aria-labelledby={`${id}-${status}`} className={styles.results}>
      {pending ?? (rows.length ? <div className={styles.frame} style={{ "--row-height": "72px" } as CSSProperties}>
        <table className={styles.table}><thead><tr>{columns.map(column => <th key={column.key} className={column.key === "customer" ? undefined : styles.moment}>{t(column.label_key)}</th>)}</tr></thead><tbody>{rows.map(row => <tr key={row.customer.id} data-row={row.customer.id} data-selected={selectedId === row.customer.id} onClick={() => onSelect(row.customer.id)}>{columns.map(({ key }, index) => <td key={key} className={key === "customer" ? undefined : styles.moment}>{index === 0
          ? <button type="button" className={key === "customer" ? styles.identity : undefined} aria-label={key === "customer" ? undefined : row.customer.name} onClick={event => { event.stopPropagation(); onSelect(row.customer.id); }}>{cell(row, key)}</button>
          : key === "customer" ? <span className={styles.identity}>{cell(row, key)}</span> : cell(row, key)}</td>)}</tr>)}</tbody></table>
        <div className={styles.cards}>{rows.map(row => <button key={row.customer.id} data-row={row.customer.id} type="button" className={styles.card} aria-label={shown.has("customer") ? undefined : row.customer.name} onClick={() => onSelect(row.customer.id)}>{card(row)}</button>)}</div>
      </div> : <WorkspaceEmptyState compact={!firstEmpty} art="customer" title={word(query ? "customers_no_matches" : status === "archived" ? "customers_no_archived" : "customers_empty")} description={query ? word("no_results_help") : status === "archived" ? word("customers_archived_help") : create ? word("customers_empty_help") : undefined} action={query ? <button type="button" className={quietButtonClass} onClick={() => onQuery("")}>{word("clear_search")}</button> : firstEmpty ? create : undefined} />)}
    </div>
  </div>;
}
