"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { Plus, Search } from "lucide-react";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { hasOpenOverlay } from "@/components/layout/overlayStack";
import { primaryButtonClass, quietButtonClass } from "../business-ui";
import { useLendListSearch, useSearchInBar } from "../foundation/list-search";
import RecordsSettingsPreview from "../transacciones/RecordsSettingsPreview";
import { recordsColumnSettings } from "../transacciones/records-view-preferences";
import { InvoiceDate, useInvoiceWords } from "./InvoiceDocument";
import { CustomerMark } from "./CustomerPicker";
import type { CustomerColumnKey, CustomerColumnLayout } from "./customer-columns";
import type { BusinessCustomer } from "./customer-preview-model";
import WorkspaceEmptyState from "./WorkspaceEmptyState";
import styles from "./invoicing-preview.module.css";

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
  counts?: Record<BusinessCustomer["status"], number>;
  layout: CustomerColumnLayout;
  onLayout: (layout: CustomerColumnLayout) => void;
  onRestoreLayout: () => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onAdd: () => void;
  addDisabled?: boolean;
};

export default function CustomersView({ rows, pending, query, onQuery, status, onStatus, counts, layout, onLayout, onRestoreLayout, selectedId, onSelect, onAdd, addDisabled }: Props) {
  const { word, t } = useInvoiceWords();
  const search = useRef<HTMLInputElement>(null);
  const searchInBar = useSearchInBar();
  useLendListSearch("customers", searchInBar ? { query, setQuery: onQuery, maxLength: 200 } : null);
  // With the search in the top bar, ⌘K is the bar's.
  useEffect(() => {
    if (searchInBar) return;
    const focus = (event: KeyboardEvent) => { if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k" && !hasOpenOverlay()) { event.preventDefault(); event.stopImmediatePropagation(); search.current?.focus(); } };
    window.addEventListener("keydown", focus, true);
    return () => window.removeEventListener("keydown", focus, true);
  }, [searchInBar]);
  const columns = recordsColumnSettings(layout).filter(column => column.shown);
  const shown = new Set(columns.map(column => column.key));
  const none = !pending && !rows.length;
  const firstEmpty = none && !query && status === "active";
  const add = <button type="button" className={primaryButtonClass} disabled={addDisabled} onClick={onAdd}><Plus size={18} aria-hidden="true" />{word("customers_add")}</button>;
  const momentOf = ({ customer, moments }: CustomerRow, key: MomentKey | "created"): CustomerMoment | null => key === "created" ? customer.createdAt ? { date: customer.createdAt.slice(0, 10) } : null : moments[key] ?? null;
  const identity = (customer: BusinessCustomer, details?: ReactNode) => <><CustomerMark name={customer.name} /><span className={styles.customerIdentity}><strong>{customer.name}</strong><small>{customer.email || customer.taxId || word("customers_no_contact")}</small>{details}</span></>;
  const cell = (row: CustomerRow, key: CustomerColumnKey) => {
    if (key === "customer") return identity(row.customer);
    const moment = momentOf(row, key);
    return moment ? <span><InvoiceDate date={moment.date} />{moment.detail ? <small className={styles.cellDetail}>{moment.detail}</small> : null}</span> : "-";
  };
  const card = (row: CustomerRow) => {
    const activity = CARD_ACTIVITY.filter(key => shown.has(key)).map(key => ({ key, moment: momentOf(row, key) })).find(item => item.moment);
    const lines = [
      ...(activity?.moment ? [{ key: activity.key, moment: activity.moment, label: activity.key === "last_activity" ? activity.moment.detail : t(columns.find(column => column.key === activity.key)!.label_key) }] : []),
      ...(shown.has("created") ? [{ key: "created", moment: momentOf(row, "created"), label: word("customers_created") }] : []),
    ];
    const details = lines.map(line => <small key={line.key}>{line.label} · {line.moment ? <InvoiceDate date={line.moment.date} /> : "-"}</small>);
    return shown.has("customer")
      ? identity(row.customer, details)
      : <span className={styles.customerIdentity}>{details.length ? details : "-"}</span>;
  };
  return <div data-testid="customers-view">
    <div className={`${styles.toolbar} ${styles.customerToolbar}`}>
      {searchInBar ? null : <label className={styles.search}><Search size={17} aria-hidden="true" /><input ref={search} type="search" maxLength={200} aria-label={word("customers_search")} placeholder={word("customers_search")} value={query} onChange={event => onQuery(event.target.value)} /></label>}
      <SegmentedControl label={word("customers_status")} value={status} onChange={onStatus} segments={(["active", "archived"] as const).map(key => ({ key, label: word(`customers_${key}`), count: counts?.[key] }))} />
      {firstEmpty ? null : <><span className={styles.listSettings}><RecordsSettingsPreview cards value={layout} onChange={onLayout} onRestore={onRestoreLayout} /></span><span className={styles.customerAdd}>{add}</span></>}
    </div>
    {pending ? pending : rows.length ? <div className={styles.tableFrame}>
      <table className={`${styles.table} ${styles.customerTable}`}><thead><tr>{columns.map(column => <th key={column.key}>{t(column.label_key)}</th>)}</tr></thead><tbody>{rows.map(row => <tr key={row.customer.id} tabIndex={-1} data-selected={selectedId === row.customer.id} onClick={() => onSelect(row.customer.id)}>{columns.map(({ key }, index) => <td key={key}>{index === 0
        ? <button type="button" className={styles.customerTableIdentity} aria-label={key === "customer" ? undefined : row.customer.name} onClick={event => { event.stopPropagation(); onSelect(row.customer.id); }}>{cell(row, key)}</button>
        : key === "customer" ? <span className={styles.customerTableIdentity}>{cell(row, key)}</span> : cell(row, key)}</td>)}</tr>)}</tbody></table>
      <div className={styles.customerPhone}>{rows.map(row => <button key={row.customer.id} type="button" className={styles.customerRow} aria-label={shown.has("customer") ? undefined : row.customer.name} onClick={() => onSelect(row.customer.id)}>{card(row)}</button>)}</div>
    </div> : <WorkspaceEmptyState compact={!firstEmpty} art="customer" title={word(query ? "customers_no_matches" : status === "archived" ? "customers_no_archived" : "customers_empty")} description={word(query ? "no_results_help" : status === "archived" ? "customers_archived_help" : "customers_empty_help")} action={query ? <button type="button" className={quietButtonClass} onClick={() => onQuery("")}>{word("clear_search")}</button> : firstEmpty ? add : undefined} />}
  </div>;
}
