"use client";

import { businessDateMessage } from "@/lib/business-date-errors";
import { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";
import { Plus, Search } from "lucide-react";
import * as api from "@/lib/business-invoices-api";
import type { RecordsCurrency } from "@/lib/business-reports-api";
import { browserAuthGeneration } from "@/lib/browser-auth-generation";
import { refusedForGood } from "@/lib/failure-screen";
import { currencySymbol } from "@/lib/money-entry";
import { supportEmail } from "@/lib/support-email";
import { getChosenGrant, subscribeChosenGrant } from "@/lib/business-grant";
import { resolveLanguage } from "@/lib/language-features";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { primaryButtonClass, quietButtonClass } from "../business-ui";
import { useLeaveQuestion } from "../useLeaveQuestion";
import { useBusiness } from "../BusinessWorkspace";
import DossierDocument from "../dossier/DossierDocument";
import { useLendListSearch, useSearchInBar } from "../foundation/list-search";
import { formatAmount, periodRange, type Period } from "../business-format";
import RecordsDatePreview from "../transacciones/RecordsDatePreview";
import { RecordsCurrencyPicker } from "../transacciones/RecordsToolbar";
import { DEFAULT_DENSITY, DENSITY_ROW_PX, type Density } from "../transacciones/table-density";
import RecordsPaginationControls from "../transacciones/RecordsPaginationControls";
import { INITIAL_PAGINATION, lastValidPage, pageCount, type PaginationState } from "../transacciones/records-pagination";
import InvoiceResultsSummary from "./InvoiceResultsSummary";
import WorkspaceEmptyState from "./WorkspaceEmptyState";
import InvoiceEditor from "./InvoiceEditor";
import InvoiceUnavailableBlocks from "./InvoiceUnavailableBlocks";
import InvoiceSetupCards from "./InvoiceSetupCards";
import SchedulesUnavailable from "./SchedulesUnavailable";
import type { CustomerConnection } from "./CustomerForm";
import CustomerDialog from "./CustomerDialog";
import CustomerTray from "./CustomerTray";
import CustomersView from "./CustomersView";
import { SERVER_CUSTOMER_COLUMNS, customerColumnLayout } from "./customer-columns";
import InvoiceDocument, { InvoiceDate, useInvoiceWords } from "./InvoiceDocument";
import InvoiceListSettings from "./InvoiceListSettings";
import InvoicingPhoneTitle from "./InvoicingPhoneTitle";
import { invoiceReference } from "./invoice-reference";
import { createInvoiceCommandController, type CommandState, type InvoiceCommandController } from "./invoice-command-controller";
import { blankInvoiceDraft, customerForEditor, invoiceForEditor, linkedDraftFromEditor, type CustomerRecord } from "./invoice-editor-adapter";
import type { BusinessCustomer } from "./customer-preview-model";
import type { InvoicePreview } from "./invoice-preview-model";
import styles from "./invoicing-preview.module.css";

type CustomerPanel = CustomerRecord & { version: number | null; editing: boolean };
type PendingInvoiceSave = { id: string | null; version: number | null; base: api.InvoiceDraft; draft: InvoicePreview };
export type InvoiceCapabilities = { prepare: boolean; issue: boolean; download: boolean };
export type InvoiceWorkspaceTransport = Pick<typeof api, "listInvoices" | "listCustomers" | "getInvoice" | "getCustomer" | "saveInvoice" | "saveCustomer" | "prepareInvoice" | "submitInvoice" | "getInvoiceOperation" | "downloadInvoiceArtifact">;
const liveTransport: InvoiceWorkspaceTransport = api;
const scopeKey = (scope: api.InvoiceScope) => JSON.stringify([scope.userId, scope.businessId, scope.grantId]);
/** `currency` is the one the invoice list opens in. */
export default function ConnectedInvoicingWorkspace(props: { scope: api.InvoiceScope; business: string; capabilities: InvoiceCapabilities; currency: RecordsCurrency; transport?: InvoiceWorkspaceTransport }) {
  const scope = useMemo(() => ({ userId: props.scope.userId, businessId: props.scope.businessId, grantId: props.scope.grantId }), [props.scope.userId, props.scope.businessId, props.scope.grantId]);
  return <ConnectedInvoiceCanvas key={scopeKey(scope)} {...props} scope={scope} />;
}
function statusOf(invoice: api.SavedInvoice) {
  const operation = invoice.operation;
  if (!operation) return "draft";
  if (operation.state.submission === "unknown" || operation.state.reconciliation === "conflict") return "uncertain_stage";
  if (operation.state.legal === "ACCEPTED" || operation.state.legal === "ACCEPTED_WITH_OBSERVATIONS") return "issued";
  if (operation.state.legal === "REJECTED") return "rejected";
  if (operation.state.submission === "prepared") return "prepare_state";
  return "processing";
}
/** The filters count many invoices, so their words are plural; three states also have a word for one invoice. */
const ONE_INVOICE: Partial<Record<ReturnType<typeof statusOf>, string>> = { draft: "business.invoicing_preview.state_draft", issued: "business.invoicing_preview.state_issued", rejected: "business.invoicing_preview.fiscal_rejected" };
const statusWord = (state: ReturnType<typeof statusOf>) => ONE_INVOICE[state] ?? `business.invoicing.${state}`;
function InvoiceStatusBadge({ invoice }: { invoice: api.SavedInvoice }) {
  const { t } = useTranslation();
  const state = statusOf(invoice);
  return <span className={styles.badge} data-state={state === "uncertain_stage" ? "uncertain" : state}>{t(statusWord(state))}</span>;
}
function CommandStatus({ state, retry, reload }: { state: CommandState; retry: () => void; reload: () => void }) {
  const { t, i18n } = useTranslation();
  if (state.kind === "idle" || state.kind === "disposed") return null;
  if (state.kind === "pending") return <p role="status">{t("business.invoicing.saving")}</p>;
  if (state.kind === "saved") return <p role="status">{t(`business.invoicing.${state.result.kind === "customer" ? "customer_saved" : "saved"}`)}</p>;
  const reason = state.failure === "invalid" ? businessDateMessage(state.problem, t, i18n.resolvedLanguage ?? resolveLanguage({})) : null;
  const named = reason !== null || (state.failure === "invalid" && Object.keys(state.fieldErrors).length > 0);
  const message = state.failure === "refused" ? t([`business.invoicing.refused_${state.command?.kind ?? "request"}`, "business.invoicing.refused"]) : t(`business.invoicing.${state.failure}`);
  return <div role="alert" className={styles.notice}>
    <p>{reason ?? message}</p>
    {refusedForGood(state.problem) ? <p>{t("auth.business_unavailable.body", { supportEmail })}</p> : null}
    {state.reference && !named ? <ReferenceCode reference={state.reference} /> : null}
    {state.retryable ? <button type="button" className={quietButtonClass} onClick={retry}>{t("business.invoicing.retry")}</button> : state.failure === "conflict" ? <button type="button" className={quietButtonClass} onClick={reload}>{t("business.invoicing.reload")}</button> : null}
  </div>;
}
function ConnectedInvoiceCanvas({ scope, business, capabilities, currency: startCurrency, transport = liveTransport }: { scope: api.InvoiceScope; business: string; capabilities: InvoiceCapabilities; currency: RecordsCurrency; transport?: InvoiceWorkspaceTransport }) {
  const { word, locale, t } = useInvoiceWords();
  const { openPanel } = useBusiness();
  const tabsId = useId();
  const stages = ["all", "draft", "issued", "processing", "rejected", "uncertain"] as const;
  const [generation] = useState(browserAuthGeneration);
  const liveScope = useSyncExternalStore(subscribeChosenGrant, () => `${getChosenGrant()}:${browserAuthGeneration()}`, () => `${scope.grantId}:${generation}`);
  const scopeActive = liveScope === `${scope.grantId}:${generation}`;
  const [section, setSection] = useState<"invoices" | "customers" | "schedules">("invoices");
  // One currency at a time: every list is asked for in one, so its sums never mix two.
  const [query, setQuery] = useState<api.InvoiceQuery & { currency: RecordsCurrency }>({ page: INITIAL_PAGINATION.page, page_size: INITIAL_PAGINATION.pageSize, search: "", stage: "all", sort: "newest", currency: startCurrency });
  const [period, setPeriod] = useState<Period>(periodRange("all"));
  const [density, setDensity] = useState<Density>(DEFAULT_DENSITY);
  const [customerSearch, setCustomerSearch] = useState("");
  const [customerQuery, setCustomerQuery] = useState<Pick<api.InvoiceQuery, "page" | "page_size" | "search"> & { archived: boolean }>({ page: INITIAL_PAGINATION.page, page_size: INITIAL_PAGINATION.pageSize, search: "", archived: false });
  // On a wide screen with bar search, each section lends its own query to the top bar instead of showing a field.
  const searchInBar = useSearchInBar();
  useLendListSearch("invoices", searchInBar && section === "invoices" ? { query: query.search, setQuery: search => setQuery(current => ({ ...current, search, page: 1 })), maxLength: 200 } : null);
  const [invoices, setInvoices] = useState<api.InvoicePage | null>(null);
  const [customers, setCustomers] = useState<api.CustomerPage | null>(null);
  const [pickerStatus, setPickerStatus] = useState<"pending" | "failed" | "ready">("ready");
  const [pickerCustomers, setPickerCustomers] = useState<api.SavedCustomer[]>([]);
  const [loading, setLoading] = useState(true), [loadError, setLoadError] = useState(false), [accessLost, setAccessLost] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState<api.SavedInvoice | null>(null);
  const [editing, setEditing] = useState<{ id: string | null; data: api.InvoiceDraft; version: number | null } | null>(null);
  const [customerPanel, setCustomerPanel] = useState<CustomerPanel | null>(null);
  const [customerLayout, setCustomerLayout] = useState(() => customerColumnLayout(SERVER_CUSTOMER_COLUMNS));
  const [commandState, setCommandState] = useState<CommandState>({ kind: "idle" });
  const [conflictReviewed, setConflictReviewed] = useState(false), [downloadFailed, setDownloadFailed] = useState(false), [issuanceUnavailable, setIssuanceUnavailable] = useState(false);
  const controller = useRef<InvoiceCommandController | null>(null);
  const readAbort = useRef<AbortController | null>(null);
  const [pendingInvoice, setPendingInvoice] = useState<PendingInvoiceSave | null>(null);
  const [createdCustomer, setCreatedCustomer] = useState<{ localId: string; record: api.SavedCustomer } | null>(null);
  const awaiting = useRef(pendingInvoice);
  useEffect(() => { awaiting.current = pendingInvoice; });
  useEffect(() => {
    const openInCustomers = (panel: CustomerPanel) => { setSection("customers"); setCustomerPanel(panel); };
    const commands = createInvoiceCommandController(scope, undefined, { invoice: transport.saveInvoice, customer: transport.saveCustomer, prepare: transport.prepareInvoice, submit: transport.submitInvoice });
    controller.current = commands; setCommandState(commands.getSnapshot());
    const unsubscribe = commands.subscribe(() => {
      const state = commands.getSnapshot(); setCommandState(state);
      if (state.kind === "failed") setConflictReviewed(false);
      if (state.kind === "failed" && state.failure === "unavailable") setIssuanceUnavailable(true);
      if (state.kind === "saved") {
        if (state.result.kind === "invoice") { setPendingInvoice(null); setCreatedCustomer(null); setSelected(state.result.record); setEditing(null); }
        else if (awaiting.current) {
          const pending = awaiting.current, record = state.result.record;
          awaiting.current = null; setPendingInvoice(null); setCreatedCustomer({ localId: pending.draft.customer.id, record });
          queueMicrotask(() => void commands.submit({ kind: "invoice", id: pending.id, key: crypto.randomUUID(), body: { data: linkedDraftFromEditor(pending.draft, pending.base, [], record), expected_version: pending.version } }));
        } else openInCustomers({ ...state.result.record, editing: false });
        setRefresh(value => value + 1);
      }
    });
    const restored = commands.getSnapshot();
    if (restored.kind === "failed" && restored.command?.kind === "invoice") setEditing({ id: restored.command.id, data: restored.command.body.data, version: restored.command.body.expected_version });
    if (restored.kind === "failed" && restored.command?.kind === "customer") {
      const { data, archived, expected_version } = restored.command.body;
      openInCustomers({ id: restored.command.id, version: expected_version, data, archived, editing: true });
    }
    return () => { unsubscribe(); commands.dispose(); readAbort.current?.abort(); };
  }, [scope, transport]);
  useEffect(() => {
    const abort = new AbortController();
    if (!scopeActive || section === "schedules") return () => abort.abort();
    setLoading(true); setLoadError(false);
    // A total that shrank below the asked page moves the query to the last page and stays loading while it reads.
    let moved = false;
    const settle = (asked: { page: number; page_size: number }, total: number, move: (page: number) => void) => { const page = lastValidPage(asked.page, total, asked.page_size); moved = page !== asked.page; if (moved) move(page); return !moved; };
    const load = section === "invoices" ? transport.listInvoices(scope, query, abort.signal).then(value => { if (!abort.signal.aborted && settle(query, value.total, page => setQuery(current => ({ ...current, page })))) setInvoices(value); }) : transport.listCustomers(scope, customerQuery, abort.signal).then(value => { if (!abort.signal.aborted && settle(customerQuery, value.total, page => setCustomerQuery(current => ({ ...current, page })))) setCustomers(value); });
    void load.catch(error => { if (!abort.signal.aborted) { setLoadError(true); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } }).finally(() => { if (!abort.signal.aborted && !moved) setLoading(false); });
    return () => abort.abort();
  }, [scope, scopeActive, transport, query, customerQuery, section, refresh]);
  useEffect(() => {
    const abort = new AbortController();
    if (editing && scopeActive) {
      setPickerStatus("pending"); setPickerCustomers([]);
      void transport.listCustomers(scope, { page: 1, page_size: 25, search: customerSearch }, abort.signal).then(result => { if (!abort.signal.aborted) { setPickerCustomers(result.items); setPickerStatus("ready"); } }).catch(error => { if (!abort.signal.aborted) { setPickerStatus("failed"); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } });
    }
    return () => abort.abort();
  }, [scope, scopeActive, editing, customerSearch, transport, refresh]);
  const blocked = !scopeActive || accessLost || commandState.kind === "disposed" || commandState.kind === "failed" && (commandState.retryable || commandState.failure === "access" || commandState.failure === "storage" || commandState.failure === "conflict" && !conflictReviewed);
  const busy = commandState.kind === "pending";
  const issuanceOff = issuanceUnavailable || invoices?.issuance_available !== true;
  const reload = async () => {
    if (customerPanel?.id) {
      const id = customerPanel.id;
      const abort = new AbortController(); readAbort.current?.abort(); readAbort.current = abort;
      try { const record = await transport.getCustomer(scope, id, abort.signal); if (!abort.signal.aborted) { setCustomerPanel(current => current?.id === id ? { ...record, editing: current.editing } : current); setConflictReviewed(true); } }
      catch (error) { if (!abort.signal.aborted) { setLoadError(true); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } }
      return;
    }
    if (!editing?.id && !selected?.id) { setRefresh(value => value + 1); return; }
    const abort = new AbortController(); readAbort.current?.abort(); readAbort.current = abort;
    try {
      const record = await transport.getInvoice(scope, editing?.id ?? selected!.id, abort.signal);
      if (!abort.signal.aborted) { setSelected(record); if (editing) setEditing(current => current ? { ...current, version: record.version } : null); setConflictReviewed(true); setRefresh(value => value + 1); }
    } catch (error) { if (!abort.signal.aborted) { setLoadError(true); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } }
  };
  const status = <CommandStatus state={commandState} retry={() => void controller.current?.retry()} reload={() => void reload()} />;
  const openInvoice = async (id: string) => {
    const abort = new AbortController(); readAbort.current?.abort(); readAbort.current = abort;
    try { const record = await transport.getInvoice(scope, id, abort.signal); if (!abort.signal.aborted) { setSelected(record); setEditing(null); } }
    catch (error) { if (!abort.signal.aborted) { setLoadError(true); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } }
  };
  const saveDraft = (draft: InvoicePreview, options?: { newCustomer: boolean }) => {
    if (!editing || blocked || busy) return;
    const pending: PendingInvoiceSave = { id: editing.id, version: editing.version, base: editing.data, draft };
    const created = createdCustomer?.localId === draft.customer.id ? createdCustomer.record : null;
    if (!created && options?.newCustomer && draft.customer.name.trim()) {
      awaiting.current = pending; setPendingInvoice(pending);
      void controller.current?.submit({ kind: "customer", id: null, key: crypto.randomUUID(), body: { data: { name: draft.customer.name, email: draft.customer.email, tax_id: draft.customer.taxId, address: draft.customer.address, phone: "", notes: "" }, archived: false, expected_version: null } });
      return;
    }
    void controller.current?.submit({ kind: "invoice", id: pending.id, key: crypto.randomUUID(), body: { data: linkedDraftFromEditor(draft, pending.base, pickerCustomers, created), expected_version: pending.version } });
  };
  const closeEditor = () => { awaiting.current = null; setPendingInvoice(null); setCreatedCustomer(null); setEditing(null); };
  const customerWork = useLeaveQuestion(() => { setCustomerPanel(null); controller.current?.settle(); });
  const submitCustomer = (data: api.CustomerInput, archived: boolean) => {
    if (!customerPanel || blocked || busy) return;
    void controller.current?.submit({ kind: "customer", id: customerPanel.id, key: crypto.randomUUID(), body: { data, archived, expected_version: customerPanel.version } });
  };
  const saveCustomer = (draft: BusinessCustomer) => {
    if (customerPanel) submitCustomer({ name: draft.name, email: draft.email, phone: draft.phone, tax_id: draft.taxId, address: draft.address, notes: customerPanel.data.notes }, customerPanel.archived);
  };
  // A save in flight answers into the panel that sent it, so the panel stays until it does.
  const leaveCustomer = (proceed: () => void) => { if (!busy) customerWork.leave(proceed); };
  const openCustomer = (panel: CustomerPanel) => leaveCustomer(() => { controller.current?.settle(); setCustomerPanel(panel); });
  const download = async (record: api.SavedInvoice, kind: "xml" | "pdf") => {
    setDownloadFailed(false); const abort = new AbortController(); readAbort.current?.abort(); readAbort.current = abort;
    try {
      const blob = await transport.downloadInvoiceArtifact(scope, record, kind, abort.signal);
      if (abort.signal.aborted || getChosenGrant() !== scope.grantId || browserAuthGeneration() !== generation) return;
      const url = URL.createObjectURL(blob), anchor = document.createElement("a"); anchor.href = url; anchor.download = `fiscal.${kind}`; anchor.click(); URL.revokeObjectURL(url);
    } catch (error) { if (!abort.signal.aborted) { setDownloadFailed(true); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } }
  };
  if (!scopeActive || accessLost || commandState.kind === "disposed") return <p role="alert">{t("business.invoicing.access")}</p>;
  if (commandState.kind === "failed" && commandState.failure === "access") return status;
  const count = section === "invoices" ? invoices?.total ?? null : section === "customers" ? customers?.total ?? null : null;
  const page = section === "invoices" ? query.page : customerQuery.page;
  const pageSize = section === "invoices" ? query.page_size : customerQuery.page_size;
  const setPage = (value: number) => section === "invoices" ? setQuery(current => ({ ...current, page: value })) : setCustomerQuery(current => ({ ...current, page: value }));
  const setPageSize = (page_size: PaginationState["pageSize"]) => section === "invoices" ? setQuery(current => ({ ...current, page_size, page: 1 })) : setCustomerQuery(current => ({ ...current, page_size, page: 1 }));
  const pages = count === null ? 1 : pageCount(count, pageSize);
  const invoiceHasFilters = Boolean(query.search || query.currency !== startCurrency || query.date_from || query.date_to);
  const invoiceFirstEmpty = !loading && !loadError && invoices?.total === 0 && query.stage === "all" && !invoiceHasFilters && query.page === 1;
  const editingReference = editing?.id && selected?.id === editing.id ? invoiceReference(selected, t, locale) : "";
  const startCustomer = () => openCustomer({ id: null, version: null, data: blankInvoiceDraft().customer_input, archived: false, editing: true });
  const startInvoice = () => { awaiting.current = null; setPendingInvoice(null); setCreatedCustomer(null); setSelected(null); setEditing({ id: null, version: null, data: blankInvoiceDraft() }); };
  const customerConnection: CustomerConnection = { busy, blocked: blocked || !capabilities.prepare, status, fieldErrors: commandState.kind === "failed" ? commandState.fieldErrors : {}, refused: commandState.kind === "failed" && commandState.command?.kind === "customer" ? commandState.command.body.data : null };
  const invoiceCreate = <button className={primaryButtonClass} disabled={!capabilities.prepare || blocked || busy} onClick={startInvoice}><Plus size={18} />{word("create")}</button>;
  const pendingList = loadError ? <div role="alert"><p>{t("business.invoicing.load_failed")}</p><button className={quietButtonClass} onClick={() => setRefresh(value => value + 1)}>{t("common.retry")}</button></div> : loading ? <p role="status">{t("common.loading")}</p> : null;
  return <section className={styles.workspace} data-testid="connected-invoicing-workspace">
    <InvoicingPhoneTitle />
    <div className={styles.workspaceSwitch}><SegmentedControl label={word("title")} value={section} onChange={next => { if (next !== section) leaveCustomer(() => { setCustomerPanel(null); setSection(next); }); }} segments={[{ key: "invoices", label: word("invoices_tab") }, { key: "customers", label: word("customers_tab") }, { key: "schedules", label: word("schedules_tab") }]} /></div>
    {section === "schedules" ? <SchedulesUnavailable /> : <>
    {editing || customerPanel ? null : status}
    {section === "invoices" ? <div className={styles.stageTabs} role="tablist" aria-label={word("views")}>{stages.map((stage, index) => <button key={stage} id={`${tabsId}-${stage}`} type="button" role="tab" aria-controls={`${tabsId}-results`} tabIndex={query.stage === stage ? 0 : -1} aria-selected={query.stage === stage} onKeyDown={event => { const next = event.key === "Home" ? 0 : event.key === "End" ? stages.length - 1 : event.key === "ArrowRight" ? (index + 1) % stages.length : event.key === "ArrowLeft" ? (index + stages.length - 1) % stages.length : null; if (next === null) return; event.preventDefault(); setQuery(current => ({ ...current, stage: stages[next], page: 1 })); document.getElementById(`${tabsId}-${stages[next]}`)?.focus(); }} onClick={() => setQuery(current => ({ ...current, stage, page: 1 }))}>{t(`business.invoicing.${stage === "uncertain" ? "uncertain_stage" : stage}`)}{stage === "all" ? null : <span>{loading || loadError || !invoices ? "-" : invoices.stage_counts[stage] ?? 0}</span>}</button>)}</div> : null}
    {section === "customers" ? <CustomersView rows={customers?.items.map(record => ({ customer: customerForEditor(record), moments: { last_invoice: record.last_invoice ? { date: record.last_invoice.issued_on, detail: record.last_invoice.number } : null } })) ?? []} pending={pendingList} query={customerQuery.search} onQuery={search => setCustomerQuery(current => ({ ...current, search, page: 1 }))} status={customerQuery.archived ? "archived" : "active"} onStatus={next => setCustomerQuery(current => ({ ...current, archived: next === "archived", page: 1 }))} layout={customerLayout} onLayout={setCustomerLayout} onRestoreLayout={() => setCustomerLayout(customerColumnLayout(SERVER_CUSTOMER_COLUMNS))} selectedId={customerPanel?.id ?? null} onSelect={id => { const record = customers?.items.find(item => item.id === id); if (record && id !== customerPanel?.id) openCustomer({ ...record, editing: false }); }} onAdd={startCustomer} addDisabled={!capabilities.prepare || blocked || busy} /> : <>
    <div className={`${styles.toolbar} ${styles.listToolbar}`}>{searchInBar ? null : <label className={styles.search}><Search size={17} aria-hidden="true" /><input type="search" maxLength={200} aria-label={word("search")} placeholder={word("search")} value={query.search} onChange={event => setQuery(current => ({ ...current, search: event.target.value, page: 1 }))} /></label>}
      <RecordsDatePreview period={period} value={period} onChange={next => { setPeriod(next); setQuery(current => ({ ...current, page: 1, date_from: next.key === "all" ? undefined : next.from, date_to: next.key === "all" ? undefined : next.to ?? undefined })); }} /><RecordsCurrencyPicker value={query.currency} onChange={currency => setQuery(current => ({ ...current, currency, page: 1 }))} />{invoiceFirstEmpty ? null : <><span className={styles.toolbarEnd}>{invoiceCreate}</span><InvoiceListSettings density={density} onDensity={setDensity} sort={query.sort ?? "newest"} sorts={["newest", "oldest"]} onSort={sort => setQuery(current => ({ ...current, sort, page: 1 }))} /></>}
    </div>
    {!pendingList && query.stage === "all" && invoices ? <InvoiceResultsSummary currencies={invoices.summaries.map(group => ({ currency: group.currency, total: group.billed, settled: group.collected, balance: group.outstanding }))} /> : null}
    <div id={`${tabsId}-results`} role="tabpanel" aria-labelledby={`${tabsId}-${query.stage}`}>
    {pendingList ?? (invoices?.items.length === 0 ? <>{invoiceFirstEmpty ? <InvoiceSetupCards disabled={!capabilities.prepare || blocked || busy} onBusiness={() => openPanel({ kind: "business", tab: "datos" })} onCustomer={startCustomer} onInvoice={startInvoice} /> : null}<WorkspaceEmptyState compact={!invoiceFirstEmpty} title={word(invoiceFirstEmpty ? "first_invoice" : "no_results")} description={word(invoiceFirstEmpty ? "first_invoice_help" : "no_results_help")} action={invoiceFirstEmpty ? invoiceCreate : invoiceHasFilters ? <button className={quietButtonClass} onClick={() => { setPeriod(periodRange("all")); setQuery(current => ({ ...current, search: "", currency: startCurrency, date_from: undefined, date_to: undefined, page: 1 })); }}>{word("clear_filters")}</button> : undefined} /></> : <div className={styles.tableFrame} data-density={density} style={{ "--row-height": `${DENSITY_ROW_PX[density]}px` } as CSSProperties}><table className={styles.table}><thead><tr><th>{word("invoice")}</th><th>{word("customer")}</th><th>{word("issue_date")}</th><th>{word("due_date")}</th><th>{word("currency")}</th><th className={styles.numeric}>{word("document_total")}</th><th className={styles.numeric}>{word("balance")}</th><th>{word("status")}</th></tr></thead><tbody>{invoices?.items.map(record => <tr key={record.id} data-selected={selected?.id === record.id && !editing} tabIndex={-1} onClick={() => void openInvoice(record.id)} onKeyDown={event => { if (event.key === "Enter" && event.target === event.currentTarget) void openInvoice(record.id); }}><td><button className={styles.rowLink} onClick={event => { event.stopPropagation(); void openInvoice(record.id); }}>{invoiceReference(record, t, locale)}</button></td><td title={record.data.customer_input.name}>{record.data.customer_input.name || "-"}</td><td><InvoiceDate date={record.data.issued_on} /></td><td><InvoiceDate date={record.data.due_on} /></td><td>{currencySymbol(record.data.currency)}</td><td className={`${styles.numeric} cuadrao-amount tabular-nums`}>{record.amounts ? formatAmount(record.amounts.total, record.data.currency, locale) : "-"}</td><td className={styles.numeric}>-</td><td><InvoiceStatusBadge invoice={record} /></td></tr>)}</tbody></table><div className={styles.phoneList}>{invoices?.items.map(record => <button key={record.id} onClick={() => void openInvoice(record.id)}><strong>{record.data.customer_input.name || word("customer_placeholder")}</strong><span className="cuadrao-amount">{record.amounts ? `${currencySymbol(record.data.currency)} ${formatAmount(record.amounts.total, record.data.currency, locale)}` : "-"}</span><span><InvoiceStatusBadge invoice={record} /></span><small>{word("due_short")} <InvoiceDate date={record.data.due_on} /></small></button>)}</div></div>)}
    </div>
    </>}
    {count !== null && (count > 0 || section === "invoices") && !loading && !loadError ? <RecordsPaginationControls count={count} page={page} pages={pages} pageSize={pageSize} rangeLabel={t(section === "customers" ? "business.invoicing_preview.customers_count" : "business.invoicing_preview.result_count", { from: count ? (page - 1) * pageSize + 1 : 0, to: Math.min(page * pageSize, count), count })} onPageChange={setPage} onPageSizeChange={setPageSize} label={word("pages")} pageSizeLabel={word("page_size")} /> : null}
    </>}
    {editing ? <InvoiceEditor key={editing.id ?? "new"} initial={invoiceForEditor(editing.data, editing.id ?? "new", null, editingReference)} business={business} customers={pickerCustomers.map(customerForEditor)} onAddCustomer={() => undefined} onSave={saveDraft} onClose={closeEditor} connection={{ busy, blocked: blocked || !capabilities.prepare || Boolean(selected?.operation), amounts: selected?.amounts ?? null, savedInput: selected ? invoiceForEditor(selected.data, selected.id, null, invoiceReference(selected, t, locale)) : null, errorInput: commandState.kind === "failed" && commandState.command?.kind === "invoice" ? invoiceForEditor(commandState.command.body.data, editing.id ?? "new", null, editingReference) : commandState.kind === "failed" && commandState.command?.kind === "customer" ? pendingInvoice?.draft ?? null : null, fieldErrors: commandState.kind === "failed" ? commandState.command?.kind === "customer" ? Object.fromEntries(Object.entries(commandState.fieldErrors).map(([field]) => [`customer_input.${field}`, "customer_invalid"])) : commandState.fieldErrors : selected?.field_errors ?? {}, status: <>{status}{pickerStatus === "failed" ? <div role="alert"><p>{t("business.invoicing.load_failed")}</p><button type="button" className={quietButtonClass} onClick={() => setRefresh(value => value + 1)}>{t("common.retry")}</button></div> : null}</>, customerSearchStatus: pickerStatus, onCustomerSearch: setCustomerSearch }} /> : null}
    {customerPanel ? customerPanel.id === null
      ? <CustomerDialog initial={customerForEditor(customerPanel)} onDirty={customerWork.setDirty} onSave={saveCustomer} onClose={() => leaveCustomer(() => setCustomerPanel(null))} connection={customerConnection} />
      : <CustomerTray key={customerPanel.id} customer={customerForEditor(customerPanel)} editing={customerPanel.editing} onEditing={editing => openCustomer({ ...customerPanel, editing })} onDirty={customerWork.setDirty} onSave={saveCustomer} onStatus={next => submitCustomer(customerPanel.data, next === "archived")} onClose={() => leaveCustomer(() => setCustomerPanel(null))} connection={customerConnection} />
      : null}
    {customerWork.question}
    {selected && !editing ? <AdaptivePanel title={selected.operation?.number ?? word("draft_title")} summary={business} width="record" onClose={() => setSelected(null)} closeLabel={t("common.close")}><div className={styles.panelBody}>
      {status}<p>{t(statusWord(statusOf(selected)))}</p>
    </div><DossierDocument><InvoiceDocument invoice={invoiceForEditor(selected.data, selected.id, selected.operation, invoiceReference(selected, t, locale))} business={business} connection={{ amounts: selected.amounts }} /></DossierDocument><div className={styles.panelBody}>
      <InvoiceUnavailableBlocks />
      {!selected.operation ? <><button className={quietButtonClass} disabled={!capabilities.prepare || blocked || busy} onClick={() => setEditing({ id: selected.id, version: selected.version, data: selected.data })}>{word("edit_draft")}</button><button className={primaryButtonClass} disabled={!capabilities.prepare || blocked || busy || issuanceOff || selected.data.currency !== "DOP" || Object.keys(selected.field_errors).length > 0} onClick={() => void controller.current?.submit({ kind: "prepare", id: selected.id, expected_version: selected.version })}>{t("business.invoicing.prepare")}</button>{issuanceOff ? <p>{t("business.invoicing.issuance_unavailable")}</p> : <p>{t("business.invoicing.prepare_warning")}</p>}{selected.data.currency !== "DOP" ? <p>{t("business.invoicing.foreign_save_only")}</p> : Object.keys(selected.field_errors).length ? <p>{t("business.invoicing.prepare_blocked")}</p> : null}</> : <><button className={quietButtonClass} onClick={() => void reload()}>{t("business.invoicing.refresh_state")}</button>{selected.operation.state.submission === "prepared" ? <button className={primaryButtonClass} disabled={!capabilities.issue || blocked || busy || issuanceOff} onClick={() => void controller.current?.submit({ kind: "submit", id: selected.id, operation_id: selected.operation!.id, payload_digest: selected.operation!.payload_digest })}>{t("business.invoicing.submit")}</button> : null}{issuanceOff && selected.operation.state.submission === "prepared" ? <p>{t("business.invoicing.issuance_unavailable")}</p> : null}{(["xml", "pdf"] as const).map(kind => <button className={quietButtonClass} key={kind} disabled={!capabilities.download || selected.operation?.state[kind] !== "available"} onClick={() => void download(selected, kind)}>{word(`official_${kind}`)}</button>)}</>}
      {downloadFailed ? <p role="alert">{t("business.invoicing.download_failed")}</p> : null}
    </div></AdaptivePanel> : null}
  </section>;
}
