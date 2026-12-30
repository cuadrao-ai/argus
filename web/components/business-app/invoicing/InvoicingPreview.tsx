"use client";

import { useEffect, useReducer, useRef, useState, useSyncExternalStore, type CSSProperties } from "react";
import { ArrowDown, BriefcaseBusiness, FilePenLine, Search, UserPlus, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import type { RecordsCurrency } from "@/lib/business-reports-api";
import { currencySymbol } from "@/lib/money-entry";
import { useBusiness } from "../BusinessWorkspace";
import { useLendListSearch, useSearchInBar } from "../foundation/list-search";
import { quietButtonClass } from "../business-ui";
import { useLeaveQuestion } from "../useLeaveQuestion";
import { businessDay } from "@/lib/business-day";
import { formatBusinessName, periodRange, type Period } from "../business-format";
import { RecordsCurrencyPicker } from "../transacciones/RecordsToolbar";
import { DEFAULT_DENSITY, DENSITY_ROW_PX, type Density } from "../transacciones/table-density";
import RecordsDatePreview from "../transacciones/RecordsDatePreview";
import RecordsPaginationControls from "../transacciones/RecordsPaginationControls";
import { INITIAL_PAGINATION, lastValidPage, pageCount, type PaginationState } from "../transacciones/records-pagination";
import { InvoiceDate, InvoiceMoney, useInvoiceWords } from "./invoice-display";
import InvoiceDocument from "./InvoiceDocument";
import InvoiceEditor, { type ShellInvoiceEditor } from "./InvoiceEditor";
import InvoiceEmailPreview from "./InvoiceEmailPreview";
import InvoiceDossier, { type InvoiceDossierView } from "./InvoiceDossier";
import { validDraft, type InvoicePreview } from "./invoice-draft";
import { invoiceAmounts, invoiceLineAmounts, invoiceSettlement, invoicePreviewSeed, invoiceReducer, invoiceState, matchesInvoice, newInvoice, type InvoiceFilter } from "./invoice-preview-model";
import CustomersView from "./CustomersView";
import CustomerActivity, { sampleCustomerRow } from "./CustomerActivity";
import CustomerDialog from "./CustomerDialog";
import CustomerTray from "./CustomerTray";
import { SAMPLE_CUSTOMER_COLUMNS, customerColumnLayout } from "./customer-columns";
import { customerArchived, customerRestored, customerSaved } from "./customer-notices";
import { blankCustomer, matchesCustomer, type BusinessCustomer } from "./business-customer";
import { customerReducer, seedCustomers } from "./customer-preview-model";
import InvoiceListSettings from "./InvoiceListSettings";
import InvoiceStageTabs from "./InvoiceStageTabs";
import InvoicingHead, { CreateButton } from "./InvoicingHead";
import InvoiceResultsSummary from "./InvoiceResultsSummary";
import { summarizeInvoiceResults } from "./invoice-results-summary";
import WorkspaceEmptyState, { invoiceEmptyKind } from "./WorkspaceEmptyState";
import SchedulesView from "./SchedulesView";
import ScheduleDossier from "./ScheduleDossier";
import { scheduleReducer, type InvoiceSchedule } from "./schedule-preview-model";
import styles from "./invoicing-preview.module.css";

const sessionInvoices = new Map<string, { invoices: InvoicePreview[]; customers: BusinessCustomer[]; schedules: InvoiceSchedule[] }>();
const subscribeLocation = (notify: () => void) => { window.addEventListener("popstate", notify); return () => window.removeEventListener("popstate", notify); };
const locationSnapshot = () => new URLSearchParams(window.location.search).get("invoicePreview") ?? "";
const serverLocation = () => "";
/** The editor of the full invoicing shell adds up with the shell's own sums and shows the shell's own papers. */
const EDITOR_SHELL: ShellInvoiceEditor = {
  lineNet: item => { const amounts = invoiceLineAmounts(item); return amounts && amounts.subtotal - amounts.discount; },
  total: invoice => invoiceAmounts(invoice)?.total ?? null,
  Paper: InvoiceDocument, EmailPreview: InvoiceEmailPreview,
};

/** `currency` is the one the list opens in. */
export default function InvoicingPreview({ currency }: { currency: RecordsCurrency }) {
  const { t } = useTranslation();
  const { chosen } = useBusiness();
  const variant = useSyncExternalStore(subscribeLocation, locationSnapshot, serverLocation);
  const scope = `${chosen?.space_id ?? "own"}:${variant}`;
  return <InvoiceWorkspace key={scope} scope={scope} variant={variant} startCurrency={currency} business={formatBusinessName(chosen?.name, t("business.overview.title", "My business"))} />;
}

function InvoiceWorkspace({ scope, business, variant, startCurrency }: { scope: string; business: string; variant: string; startCurrency: RecordsCurrency }) {
  const { word, locale, t } = useInvoiceWords();
  const { isBelowTablet: phone } = useResponsiveLayout();
  const { openPanel } = useBusiness();
  const [invoices, dispatch] = useReducer(invoiceReducer, scope, key => sessionInvoices.get(key)?.invoices ?? invoicePreviewSeed(variant, word("fixture_correction_reason")).map(invoice => ({ ...invoice, items: invoice.items.map(item => ({ ...item, description: word("sample_item") })) })));
  const [customers, dispatchCustomer] = useReducer(customerReducer, scope, key => sessionInvoices.get(key)?.customers ?? seedCustomers(invoices));
  const [schedules, dispatchSchedule] = useReducer(scheduleReducer, scope, key => sessionInvoices.get(key)?.schedules ?? []);
  const [section, setSection] = useState<"invoices" | "customers" | "schedules">("invoices");
  const [schedulePanel, setSchedulePanel] = useState<{ id: string } | { draft: InvoiceSchedule } | null>(null);
  const [customerPanel, setCustomerPanel] = useState<{ id: string; editing: boolean } | { draft: BusinessCustomer } | null>(null);
  const [customerQuery, setCustomerQuery] = useState("");
  const [customerStatus, setCustomerStatus] = useState<BusinessCustomer["status"]>("active");
  const [customerLayout, setCustomerLayout] = useState(() => customerColumnLayout(SAMPLE_CUSTOMER_COLUMNS));
  const [editing, setEditing] = useState<InvoicePreview | null>(null);
  const [invoicePanel, setInvoicePanel] = useState<{ id: string; view: InvoiceDossierView } | null>(null);
  const selectedId = invoicePanel?.id ?? null;
  const work = useLeaveQuestion(() => { setCustomerPanel(open => open && "id" in open ? { ...open, editing: false } : null); setInvoicePanel(open => open && { ...open, view: "detail" }); });
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<InvoiceFilter>("all");
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [currency, setCurrency] = useState(startCurrency);
  const [period, setPeriod] = useState<Period>(() => periodRange("all"));
  const [page, setPage] = useState(1);
  const [size, setSize] = useState<PaginationState["pageSize"]>(INITIAL_PAGINATION.pageSize);
  const [density, setDensity] = useState<Density>(DEFAULT_DENSITY);
  const [sort, setSort] = useState<"newest" | "oldest" | "customer">("newest");
  const search = useRef<HTMLInputElement>(null);
  const searchInBar = useSearchInBar();
  useLendListSearch("invoices", searchInBar && section === "invoices" && invoices.length > 0 ? { query, setQuery: next => { setQuery(next); setPage(1); } } : null);
  useEffect(() => { sessionInvoices.set(scope, { invoices, customers, schedules }); }, [scope, invoices, customers, schedules]);
  // With the search in the top bar, ⌘K is the bar's.
  useEffect(() => {
    if (searchInBar) return;
    const focusSearch = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k" && section === "invoices" && !editing && !selectedId && !customerPanel) { event.preventDefault(); event.stopImmediatePropagation(); search.current?.focus(); }
    };
    window.addEventListener("keydown", focusSearch, true);
    return () => window.removeEventListener("keydown", focusSearch, true);
  }, [editing, selectedId, section, customerPanel, searchInBar]);
  const choose = (value: InvoiceFilter) => { setFilter(value); setOverdueOnly(false); setPage(1); };
  // One currency at a time: the list, the stage counts and the summary never mix two.
  const listed = invoices.filter(invoice => invoice.currency === currency && (period.key === "all" || (invoice.issuedOn >= period.from && (!period.to || invoice.issuedOn <= period.to))));
  const normalize = (value: string) => value.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase(locale);
  const results = listed.filter(invoice => matchesInvoice(invoice, overdueOnly && filter === "outstanding" ? "overdue" : filter) && normalize(`${invoice.reference} ${invoice.customer.name} ${invoice.notes}`).includes(normalize(query))).sort((a, b) => sort === "customer" ? a.customer.name.localeCompare(b.customer.name, locale) || a.id.localeCompare(b.id) : (sort === "newest" ? b.issuedOn.localeCompare(a.issuedOn) : a.issuedOn.localeCompare(b.issuedOn)) || a.id.localeCompare(b.id));
  const pages = pageCount(results.length, size);
  const shownPage = lastValidPage(page, results.length, size);
  const rows = results.slice((shownPage - 1) * size, shownPage * size);
  const emptyKind = invoiceEmptyKind(invoices.length, invoices.filter(invoice => matchesInvoice(invoice, filter)).length, results.length);
  const summary = summarizeInvoiceResults(results, currency, filter);
  const selected = invoices.find(invoice => invoice.id === selectedId);
  const customerTray = customerPanel && "id" in customerPanel ? customerPanel : null;
  const customerSelected = customers.find(customer => customer.id === customerTray?.id);
  const customerRows = section === "customers" ? customers.filter(customer => customer.status === customerStatus && matchesCustomer(customer, customerQuery)).sort((a, b) => a.name.localeCompare(b.name, locale)).map(customer => sampleCustomerRow({ customer, invoices, schedules }, word)) : [];
  const scheduleSelected = schedulePanel && ("draft" in schedulePanel ? schedulePanel.draft : schedules.find(schedule => schedule.id === schedulePanel.id));
  const addCustomer = () => work.leave(() => { setInvoicePanel(null); setCustomerPanel({ draft: blankCustomer(crypto.randomUUID()) }); });
  const openCustomer = (id: string) => { if (id !== customerTray?.id) work.leave(() => { setInvoicePanel(null); setCustomerPanel({ id, editing: false }); }); };
  const openInvoice = (id: string) => { if (id !== selectedId) work.leave(() => { setCustomerPanel(null); setInvoicePanel({ id, view: "detail" }); }); };
  const saveCustomer = (customer: BusinessCustomer) => {
    if (!customers.some(saved => saved.id === customer.id)) { setCustomerStatus("active"); setCustomerQuery(""); }
    dispatchCustomer({ type: "save", customer }); setSection("customers"); setCustomerPanel({ id: customer.id, editing: false }); customerSaved(t);
  };
  const closeCustomer = () => { if (work.leave()) setCustomerPanel(null); };
  const setCustomerArchived = (id: string, status: BusinessCustomer["status"]) => {
    dispatchCustomer({ type: "status", id, status });
    if (status === "active") { customerRestored(t); return; }
    setCustomerPanel(null);
    customerArchived(t, async () => dispatchCustomer({ type: "status", id, status: "active" }));
  };
  const customerFirstEmpty = !customers.length && customerStatus === "active" && !customerQuery;
  const customerCreate = <CreateButton onClick={addCustomer}>{word("customers_add")}</CreateButton>;
  const create = () => work.leave(() => { setCustomerPanel(null); setInvoicePanel(null); setEditing(newInvoice(crypto.randomUUID(), `M-${String(invoices.length + 1).padStart(3, "0")}`)); });
  const invoiceCreate = <CreateButton onClick={create}>{word("create")}</CreateButton>;
  const setupCards = [
    { key: "setup_business", icon: BriefcaseBusiness, action: () => openPanel({ kind: "business", tab: "datos" }) },
    { key: "setup_customer", icon: UserPlus, action: addCustomer },
    { key: "setup_invoice", icon: FilePenLine, action: create },
  ];
  const createSchedule = () => {
    const template = invoices.find(invoice => invoice.issuance === "draft" && validDraft(invoice) && customers.some(customer => customer.id === invoice.customer.id && customer.status === "active")) ?? newInvoice(crypto.randomUUID(), "");
    setSchedulePanel({ draft: { id: crypto.randomUUID(), name: "", customerId: template.customer.id, template: structuredClone(template), frequency: "monthly", anchorDate: businessDay(), status: "active", mode: "draft" } });
  };
  return <section className={styles.workspace} data-testid="invoicing-preview">
    <InvoicingHead sections={["invoices", "customers", "schedules"]} value={section} disabled={!!editing || !!schedulePanel} onChange={value => work.leave(() => { setCustomerPanel(null); setInvoicePanel(null); setSection(value); })} create={section === "customers" ? !customerFirstEmpty && customerCreate : section === "invoices" && invoices.length > 0 && invoiceCreate} />
    {section === "schedules" ? <SchedulesView panelOpen={!!schedulePanel} schedules={schedules} customers={customers} onCreate={createSchedule} onSelect={id => setSchedulePanel({ id })} onStatus={(id, status) => dispatchSchedule({ type: "status", id, status })} /> : section === "customers" ? <CustomersView rows={customerRows} query={customerQuery} onQuery={setCustomerQuery} status={customerStatus} onStatus={setCustomerStatus} layout={customerLayout} onLayout={setCustomerLayout} onRestoreLayout={() => setCustomerLayout(customerColumnLayout(SAMPLE_CUSTOMER_COLUMNS))} selectedId={customerTray?.id ?? null} onSelect={openCustomer} create={customerCreate} firstEmpty={customerFirstEmpty} /> : <>
    <InvoiceStageTabs value={filter} invoices={listed} onChange={choose} />
    <div role="tabpanel" id="invoice-stage-results" aria-labelledby={`invoice-stage-${filter}`} tabIndex={0}>
    {invoices.length ? <>
    <div className={styles.toolbar}>
      {searchInBar ? null : <label className={styles.search}><Search size={17} aria-hidden="true" /><input ref={search} type="search" value={query} placeholder={word("search")} aria-label={word("search")} onChange={event => { setQuery(event.target.value); setPage(1); }} /></label>}
      <RecordsDatePreview period={period} value={period} onChange={value => { setPeriod(value); setPage(1); }} />
      <RecordsCurrencyPicker value={currency} onChange={value => { setCurrency(value); setPage(1); }} />
      <div className={styles.toolbarEnd}>
        {phone ? null : invoiceCreate}
        <InvoiceListSettings density={density} onDensity={setDensity} sort={sort} sorts={["newest", "oldest", "customer"]} onSort={value => { setSort(value); setPage(1); }} />
      </div>
    </div>
    {filter === "outstanding" ? <div className={styles.chips}><button aria-pressed={overdueOnly} onClick={() => { setOverdueOnly(!overdueOnly); setPage(1); }}>{word("overdue")} <span>{listed.filter(invoice => matchesInvoice(invoice, "overdue")).length}</span>{overdueOnly ? <X size={14} aria-hidden="true" /> : null}</button></div> : null}
    {filter === "all" ? <InvoiceResultsSummary key={summary.currencies.map(group => group.currency).join(",")} currencies={summary.currencies} /> : null}
    <div className={styles.tableFrame} data-density={density} style={{ "--row-height": `${DENSITY_ROW_PX[density]}px` } as CSSProperties}>
      <table className={styles.table}><thead><tr><th>{word("invoice")}</th><th><button onClick={() => { setSort("customer"); setPage(1); }}>{word("customer")}{sort === "customer" ? <ArrowDown size={13} /> : null}</button></th><th><button onClick={() => { setSort(sort === "newest" ? "oldest" : "newest"); setPage(1); }}>{word("issue_date")}{sort !== "customer" ? <ArrowDown size={13} className={sort === "oldest" ? "rotate-180" : ""} /> : null}</button></th><th>{word("due_date")}</th><th>{word("currency")}</th><th className={styles.numeric}>{word("document_total")}</th><th className={styles.numeric}>{word("balance")}</th><th>{word("status")}</th></tr></thead><tbody>{rows.map(invoice => { const amount = invoiceSettlement(invoice); return <tr key={invoice.id} data-selected={selectedId === invoice.id} tabIndex={-1} onClick={() => openInvoice(invoice.id)} onKeyDown={event => { if (event.key === "Enter" && event.target === event.currentTarget) openInvoice(invoice.id); }}><td><button className={styles.rowLink} onClick={() => openInvoice(invoice.id)}>{invoice.reference}</button></td><td title={invoice.customer.name}>{invoice.customer.name || "-"}</td><td><InvoiceDate date={invoice.issuedOn} /></td><td><InvoiceDate date={invoice.dueOn} /></td><td>{currencySymbol(invoice.currency)}</td><td className={styles.numeric}>{amount ? <InvoiceMoney numberOnly amount={amount.total} currency={invoice.currency} /> : "-"}</td><td className={styles.numeric}>{invoice.issuance === "issued" && amount ? <InvoiceMoney numberOnly amount={amount.balance} currency={invoice.currency} /> : "-"}</td><td><span className={styles.badge} data-state={invoiceState(invoice)}>{word(`state_${invoiceState(invoice)}`)}</span></td></tr>; })}</tbody></table>
      <div className={styles.phoneList}>{rows.map(invoice => { const amount = invoiceSettlement(invoice); return <button key={invoice.id} onClick={() => openInvoice(invoice.id)}><strong>{invoice.customer.name || word("customer_placeholder")}</strong><span>{amount ? <InvoiceMoney amount={amount.total} currency={invoice.currency} /> : "-"}</span><span><span className={styles.badge} data-state={invoiceState(invoice)}>{word(`state_${invoiceState(invoice)}`)}</span></span><small>{word("due_short")} <InvoiceDate date={invoice.dueOn} /></small></button>; })}</div>
      {!rows.length ? <WorkspaceEmptyState compact art="invoice" title={word(emptyKind === "stage" ? `empty_stage_${filter}` : "no_results")} description={word(emptyKind === "stage" ? `empty_stage_${filter}_help` : "no_results_help")} action={emptyKind === "filtered" && (query || overdueOnly || currency !== startCurrency || period.key !== "all") ? <button className={quietButtonClass} onClick={() => { setQuery(""); setCurrency(startCurrency); setOverdueOnly(false); setPage(1); setPeriod(periodRange("all")); }}>{word("clear_filters")}</button> : undefined} /> : null}
    </div>
      <RecordsPaginationControls count={results.length} page={shownPage} pages={pages} pageSize={size} rangeLabel={word("result_count", { from: results.length ? (shownPage - 1) * size + 1 : 0, to: Math.min(shownPage * size, results.length), count: results.length })} onPageChange={setPage} onPageSizeChange={value => { setSize(value); setPage(1); }} label={word("pages")} pageSizeLabel={word("page_size")} />
    </> : <>
      {filter === "all" ? <div className={styles.setupCards}>
        {setupCards.map(({ key, icon: Icon, action }) => <button key={key} type="button" className={styles.setupCard} onClick={action}>
          <Icon size={21} aria-hidden="true" />
          <strong>{word(key)}</strong>
          <span>{word(`${key}_help`)}</span>
        </button>)}
      </div> : null}
      <WorkspaceEmptyState title={word("first_invoice")} description={word("first_invoice_help")} action={invoiceCreate} />
    </>}
    </div>
    </>}
    {customerPanel && "draft" in customerPanel ? <CustomerDialog initial={customerPanel.draft} onDirty={work.setDirty} onSave={saveCustomer} onClose={closeCustomer} /> : null}
    {customerSelected && customerTray ? <CustomerTray key={customerSelected.id} customer={customerSelected} editing={customerTray.editing} onEditing={editing => { work.setDirty(false); setCustomerPanel({ id: customerSelected.id, editing }); }} onDirty={work.setDirty} onSave={saveCustomer} onStatus={status => setCustomerArchived(customerSelected.id, status)} onClose={closeCustomer}>
      <CustomerActivity customer={customerSelected} invoices={invoices} schedules={schedules} onSchedule={id => { setCustomerPanel(null); setSection("schedules"); setSchedulePanel({ id }); }} onInvoice={openInvoice} />
    </CustomerTray> : null}
    {work.question}
    {scheduleSelected ? <ScheduleDossier key={scheduleSelected.id} initial={scheduleSelected} isNew={!!schedulePanel && "draft" in schedulePanel} customers={customers} invoices={invoices} onAddCustomer={customer => dispatchCustomer({ type: "save", customer })} onClose={() => setSchedulePanel(null)} onSave={schedule => { dispatchSchedule({ type: "save", schedule }); setSchedulePanel(null); }} /> : null}
    {editing ? <InvoiceEditor shell={EDITOR_SHELL} initial={editing} customers={customers} onAddCustomer={customer => dispatchCustomer({ type: "save", customer })} business={business} onClose={() => setEditing(null)} onSave={(invoice, options) => { dispatch({ type: "save", invoice }); setEditing(null); if (options?.proceed) options.proceed(); else setInvoicePanel({ id: invoice.id, view: "detail" }); }} /> : null}
    {selected && invoicePanel ? <InvoiceDossier key={selected.id} invoice={selected} business={business} view={invoicePanel.view} onView={view => setInvoicePanel({ id: selected.id, view })} onDirty={work.setDirty} leave={work.leave} dispatch={dispatch} onClose={() => setInvoicePanel(null)} onEdit={() => { setEditing(selected); setInvoicePanel(null); }} /> : null}
  </section>;
}
