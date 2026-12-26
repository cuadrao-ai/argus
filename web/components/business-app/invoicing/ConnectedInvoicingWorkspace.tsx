"use client";

import { businessDateMessage } from "@/lib/business-date-errors";
import { useEffect, useEffectEvent, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import * as api from "@/lib/business-invoices-api";
import type { RecordsCurrency } from "@/lib/business-reports-api";
import { browserAuthGeneration } from "@/lib/browser-auth-generation";
import { refusedForGood } from "@/lib/failure-screen";
import { supportEmail } from "@/lib/support-email";
import { getChosenGrant, subscribeChosenGrant } from "@/lib/business-grant";
import { resolveLanguage } from "@/lib/language-features";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { canManageBusiness, quietButtonClass } from "../business-ui";
import { useLeaveQuestion } from "../useLeaveQuestion";
import { useBusiness } from "../BusinessWorkspace";
import { retryUndo } from "../foundation/toast-outcomes";
import { showToast } from "../foundation/toasts";
import { periodRange, type Period } from "../business-format";
import { DEFAULT_DENSITY, type Density } from "../transacciones/table-density";
import RecordsPaginationControls from "../transacciones/RecordsPaginationControls";
import { INITIAL_PAGINATION, lastValidPage, pageCount, type PaginationState } from "../transacciones/records-pagination";
import InvoiceEditor, { type SaveOptions } from "./InvoiceEditor";
import InvoiceSetupCards from "./InvoiceSetupCards";
import InvoicesView, { type InvoiceListQuery } from "./InvoicesView";
import SchedulesUnavailable from "./SchedulesUnavailable";
import type { CustomerConnection } from "./CustomerForm";
import CustomerDialog from "./CustomerDialog";
import CustomerTray from "./CustomerTray";
import CustomersView from "./CustomersView";
import { SERVER_CUSTOMER_COLUMNS, customerColumnLayout } from "./customer-columns";
import { customerArchived, customerRestored, customerSaved } from "./customer-notices";
import { useInvoiceWords } from "./InvoiceDocument";
import InvoiceRecordPanel from "./InvoiceRecordPanel";
import InvoicingHead, { CreateButton } from "./InvoicingHead";
import { invoiceReference } from "./invoice-reference";
import { createInvoiceCommandController, type CommandState, type InvoiceCommandController } from "./invoice-command-controller";
import { customerForEditor, draftFromEditor, invoiceForEditor, linkedDraftFromEditor, newInvoiceDraft, type CustomerRecord } from "./invoice-editor-adapter";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import { refusalOf } from "./invoice-words";
import { useInvoiceReads, type Clock, type ReadsSession } from "./use-invoice-reads";
import { useInvoiceReview } from "./use-invoice-review";
import { rowsWhileSearching, useListSearch } from "./use-list-search";
import type { BusinessCustomer } from "./customer-preview-model";
import type { InvoicePreview } from "./invoice-preview-model";
import styles from "./invoicing-preview.module.css";

type CustomerPanel = CustomerRecord & { version: number | null; editing: boolean };
type CustomerListQuery = Pick<api.InvoiceQuery, "page" | "page_size" | "search"> & { archived: boolean };
type PendingInvoiceSave = { id: string | null; version: number | null; base: api.InvoiceDraft; draft: InvoicePreview };
/** `row`: the invoice as the list held it. `whole`: the same version with the amount of each line, once it arrives. */
type Editing = { id: string | null; data: api.InvoiceDraft; version: number | null; row: api.ListedInvoice | null; whole: api.SavedInvoice | null; opened: number; adopted: number };
/** `prepare` is the permission the server asks for to save, review and issue. */
export type InvoiceCapabilities = { prepare: boolean; download: boolean };
const CALLS = ["listInvoices", "listCustomers", "getInvoice", "getCustomer", "saveInvoice", "saveCustomer", "checkCustomerPhone", "reviewInvoice", "issueInvoice", "reconcileInvoice", "previewAmounts", "getInvoiceIssuer", "downloadInvoiceArtifact"] as const;
export type InvoiceWorkspaceTransport = Pick<typeof api, typeof CALLS[number]>;
const liveTransport: InvoiceWorkspaceTransport = api;
function watched(transport: InvoiceWorkspaceTransport, onOff: () => void) {
  const watch = (call: (...args: never[]) => Promise<unknown>) => (...args: never[]) => call(...args).catch(error => { if (refusalOf(error) === "off") onOff(); throw error; });
  return Object.fromEntries(CALLS.map(name => [name, watch(transport[name])])) as InvoiceWorkspaceTransport;
}
const scopeKey = (scope: api.InvoiceScope) => JSON.stringify([scope.userId, scope.businessId, scope.grantId]);
/** `currency` is the one the invoice list opens in while the person can choose it. */
export default function ConnectedInvoicingWorkspace(props: { scope: api.InvoiceScope; business: string; capabilities: InvoiceCapabilities; currency: RecordsCurrency; transport?: InvoiceWorkspaceTransport; clock?: Clock }) {
  const scope = useMemo(() => ({ userId: props.scope.userId, businessId: props.scope.businessId, grantId: props.scope.grantId }), [props.scope.userId, props.scope.businessId, props.scope.grantId]);
  return <ConnectedInvoiceCanvas key={scopeKey(scope)} {...props} scope={scope} />;
}
/** What went wrong with a save. The button says that one runs, and a notice says that one is done. */
function CommandFailed({ state, retry, reload }: { state: Extract<CommandState, { kind: "failed" }>; retry: () => void; reload: () => void }) {
  const { t, i18n } = useTranslation();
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
function ConnectedInvoiceCanvas({ scope, business, capabilities, currency, transport: given = liveTransport, clock }: { scope: api.InvoiceScope; business: string; capabilities: InvoiceCapabilities; currency: RecordsCurrency; transport?: InvoiceWorkspaceTransport; clock?: Clock }) {
  const { word, locale, t } = useInvoiceWords();
  const { openPanel, reload: readOffer, chosen } = useBusiness();
  // Facturación switched off while the page is open: the page reads its offer again, once.
  const [off, setOff] = useState(false), readOfferAgain = useEffectEvent(readOffer);
  useEffect(() => { if (off) readOfferAgain(); }, [off]);
  const transport = useMemo(() => watched(given, () => setOff(true)), [given]);
  const [generation] = useState(browserAuthGeneration);
  const liveScope = useSyncExternalStore(subscribeChosenGrant, () => `${getChosenGrant()}:${browserAuthGeneration()}`, () => `${scope.grantId}:${generation}`);
  const scopeActive = liveScope === `${scope.grantId}:${generation}`;
  const [section, setSection] = useState<"invoices" | "customers" | "schedules">("invoices");
  // With no choice of currency the list asks for every one.
  const startCurrency = invoicePieceShown("currency") ? currency : undefined;
  const [query, setQuery] = useState<InvoiceListQuery>({ page: INITIAL_PAGINATION.page, page_size: INITIAL_PAGINATION.pageSize, search: "", stage: "all", sort: "newest", currency: startCurrency });
  const [period, setPeriod] = useState<Period>(periodRange("all"));
  const [density, setDensity] = useState<Density>(DEFAULT_DENSITY);
  const [customerSearch, setCustomerSearch] = useState("");
  const [customerQuery, setCustomerQuery] = useState<CustomerListQuery>({ page: INITIAL_PAGINATION.page, page_size: INITIAL_PAGINATION.pageSize, search: "", archived: false });
  const [invoices, setInvoices] = useState<api.InvoicePage | null>(null);
  const [customers, setCustomers] = useState<api.CustomerPage | null>(null);
  const [pickerStatus, setPickerStatus] = useState<"pending" | "failed" | "ready">("ready");
  const [pickerCustomers, setPickerCustomers] = useState<api.SavedCustomer[]>([]);
  // The question each list on screen answers. A list that is read again for the same question keeps its rows meanwhile.
  const [answered, setAnswered] = useState<{ invoices?: InvoiceListQuery; customers?: CustomerListQuery }>({});
  const ask = useListSearch();
  const [loadError, setLoadError] = useState(false), [accessLost, setAccessLost] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState<api.SavedInvoice | null>(null);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [session, setSession] = useState<(ReadsSession & { alreadySent: boolean }) | null>(null);
  const [customerPanel, setCustomerPanel] = useState<CustomerPanel | null>(null);
  const [customerLayout, setCustomerLayout] = useState(() => customerColumnLayout(SERVER_CUSTOMER_COLUMNS));
  const [commandState, setCommandState] = useState<CommandState>({ kind: "idle" });
  // `downloadFailed`: the invoice whose file did not come.
  const [conflictReviewed, setConflictReviewed] = useState(false), [downloadFailed, setDownloadFailed] = useState<string | null>(null);
  const controller = useRef<InvoiceCommandController | null>(null);
  const readAbort = useRef<AbortController | null>(null), fileAborts = useRef(new Map<string, AbortController>());
  // `reviewing`: the save in flight comes before a review. `stale`: the list is older than the open draft. `leave`: where the person goes when the draft is saved.
  const work = useRef<{ reviewing: boolean; stale: boolean; openings: number; leave?: () => void }>({ reviewing: false, stale: false, openings: 0 });
  const flow = useRef<{ start: (record: api.SavedInvoice) => void; clear: () => void; open: (id: string, alreadySent: boolean) => void }>(null);
  const [pendingInvoice, setPendingInvoice] = useState<PendingInvoiceSave | null>(null);
  const [createdCustomer, setCreatedCustomer] = useState<{ localId: string; record: api.SavedCustomer } | null>(null);
  const awaiting = useRef(pendingInvoice);
  useEffect(() => { awaiting.current = pendingInvoice; });
  const followStage = (record: api.SavedInvoice) => {
    const had = selected?.id === record.id ? selected : invoices?.items.find(item => item.id === record.id);
    if (record.stage !== had?.stage) setRefresh(value => value + 1);
  };
  const reviewer = useInvoiceReview({
    review: (id, version, signal) => transport.reviewInvoice(scope, id, version, signal),
    issue: (id, version, digest, signal) => transport.issueInvoice(scope, id, version, digest, signal),
    read: (id, signal) => transport.getInvoice(scope, id, signal),
    onSent: record => { setSelected(record); setEditing(null); setSession({ id: record.id, origin: "issue", alreadySent: false }); setRefresh(value => value + 1); },
    // The row keeps why the last send did not go out, so the draft says it when it opens again.
    onKept: record => { followStage(record); setSelected(record); setInvoices(current => current && { ...current, items: current.items.map(item => item.id === record.id ? record : item) }); },
    onRead: record => { followStage(record); work.current.stale = true; setSelected(record); setEditing(current => current && { ...current, data: record.data, version: record.version, adopted: current.adopted + 1 }); },
    onRefused: (refusal, record) => {
      if (refusal === "access") setAccessLost(true);
      else if (refusal === "sent") flow.current?.open(record.id, true);
      // Totals from an older calculation: the same data is saved once more, and the review follows.
      else if (refusal === "totals") { work.current.reviewing = true; void controller.current?.submit({ kind: "invoice", id: record.id, key: crypto.randomUUID(), body: { data: record.data, expected_version: record.version } }); }
    },
  }, clock);
  // Once the screen says that access is lost, nothing here asks again.
  const closed = !scopeActive || accessLost;
  useEffect(() => { if (closed) flow.current?.clear(); }, [closed]);
  // Only a person who may issue asks the service, and only for the invoice that is open.
  const reads = useInvoiceReads({
    session: !closed && capabilities.prepare && selected && !editing && session?.id === selected.id ? session : null, record: selected, clock,
    read: (id, signal) => transport.reconcileInvoice(scope, id, signal),
    onRecord: record => { followStage(record); setSelected(current => current?.id === record.id ? record : current); },
    onRefused: error => { if (refusalOf(error) === "access") setAccessLost(true); },
  });
  const customerDone = useEffectEvent((record: api.SavedCustomer) => {
    const before = customerPanel;
    setSection("customers");
    if (record.archived && !before?.archived) {
      const restore = retryUndo(key => transport.saveCustomer(scope, record.id, key, { data: record.data, archived: false, expected_version: record.version }));
      setCustomerPanel(null);
      customerArchived(t, async () => {
        if (getChosenGrant() !== scope.grantId) return;
        const restored = await restore();
        setCustomerPanel(current => current?.id === restored.id ? { ...restored, editing: false } : current);
        setRefresh(value => value + 1);
      });
      return;
    }
    setCustomerPanel({ ...record, editing: false });
    // A new customer shows in the list, whatever the list was looking for.
    if (!before?.id) setCustomerQuery(current => ({ ...current, archived: false, search: "", page: 1 }));
    if (before?.archived) customerRestored(t); else customerSaved(t);
  });
  const draftSaved = useEffectEvent(() => {
    showToast({ kind: "success", text: word("draft_saved") });
    const { leave } = work.current; work.current.leave = undefined; leave?.();
  });
  useEffect(() => {
    const openInCustomers = (panel: CustomerPanel) => { setSection("customers"); setCustomerPanel(panel); }, files = fileAborts.current;
    const commands = createInvoiceCommandController(scope, undefined, { invoice: transport.saveInvoice, customer: transport.saveCustomer });
    controller.current = commands; setCommandState(commands.getSnapshot());
    const unsubscribe = commands.subscribe(() => {
      const state = commands.getSnapshot(); setCommandState(state);
      if (state.kind === "failed") {
        setConflictReviewed(false); work.current.leave = undefined;
        // The invoice went out from another tab or by another person: its record takes the place of the draft.
        const sent = state.command?.kind === "invoice" && refusalOf(state.problem) === "sent" ? state.command.id : null;
        if (sent || work.current.reviewing) { work.current.reviewing = !sent && state.retryable; flow.current?.clear(); }
        if (sent) { commands.settle(); flow.current?.open(sent, true); }
      }
      if (state.kind === "saved") {
        if (state.result.kind === "invoice") {
          const record = state.result.record;
          setPendingInvoice(null); setCreatedCustomer(null);
          if (work.current.reviewing) { work.current.reviewing = false; work.current.stale = true; setSelected(record); setEditing(current => current && { ...current, id: record.id, data: record.data, version: record.version, adopted: current.adopted + 1 }); commands.settle(); flow.current?.start(record); return; }
          setSelected(null); setEditing(null); flow.current?.clear(); draftSaved();
        } else if (awaiting.current) {
          const pending = awaiting.current, record = state.result.record;
          awaiting.current = null; setPendingInvoice(null); setCreatedCustomer({ localId: pending.draft.customer.id, record });
          queueMicrotask(() => void commands.submit({ kind: "invoice", id: pending.id, key: crypto.randomUUID(), body: { data: linkedDraftFromEditor(pending.draft, pending.base, [], record), expected_version: pending.version } }));
        } else customerDone(state.result.record);
        commands.settle();
        setRefresh(value => value + 1);
      }
    });
    const restored = commands.getSnapshot();
    if (restored.kind === "failed" && restored.command?.kind === "invoice") setEditing({ id: restored.command.id, data: restored.command.body.data, version: restored.command.body.expected_version, row: null, whole: null, opened: 0, adopted: 0 });
    if (restored.kind === "failed" && restored.command?.kind === "customer") {
      const { data, archived, expected_version } = restored.command.body;
      openInCustomers({ id: restored.command.id, version: expected_version, data, archived: false, editing: !archived });
    }
    return () => { unsubscribe(); commands.dispose(); readAbort.current?.abort(); files.forEach(abort => abort.abort()); files.clear(); };
  }, [scope, transport]);
  useEffect(() => {
    const abort = new AbortController();
    if (!scopeActive || section === "schedules") return () => abort.abort();
    setLoadError(false); if (section === "invoices") work.current.stale = false;
    // A total that shrank below the asked page asks for the last page instead.
    const settle = (asked: { page: number; page_size: number }, total: number, move: (page: number) => void) => { const page = lastValidPage(asked.page, total, asked.page_size); if (page !== asked.page) move(page); return page === asked.page; };
    const load = section === "invoices" ? ask("invoices", query.search, abort.signal, signal => transport.listInvoices(scope, query, signal)).then(value => {
      if (abort.signal.aborted) return;
      // «Por resolver» leaves with its last invoice.
      if (query.stage === "to_resolve" && !value.stage_counts.to_resolve) setQuery(current => ({ ...current, stage: "all", page: 1 }));
      else if (settle(query, value.total, page => setQuery(current => ({ ...current, page })))) { setInvoices(value); setAnswered(current => ({ ...current, invoices: query })); }
    }) : ask("customers", customerQuery.search, abort.signal, signal => transport.listCustomers(scope, customerQuery, signal)).then(value => { if (!abort.signal.aborted && settle(customerQuery, value.total, page => setCustomerQuery(current => ({ ...current, page })))) { setCustomers(value); setAnswered(current => ({ ...current, customers: customerQuery })); } });
    void load.catch(error => { if (!abort.signal.aborted) { setLoadError(true); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } });
    return () => abort.abort();
  }, [scope, scopeActive, transport, query, customerQuery, section, refresh, ask]);
  // Revisar asks for no customers.
  const picking = editing !== null && reviewer.view.kind === "idle";
  useEffect(() => {
    const abort = new AbortController();
    if (picking && scopeActive) {
      setPickerStatus("pending"); setPickerCustomers([]);
      void transport.listCustomers(scope, { page: 1, page_size: 25, search: customerSearch }, abort.signal).then(result => { if (!abort.signal.aborted) { setPickerCustomers(result.items); setPickerStatus("ready"); } }).catch(error => { if (!abort.signal.aborted) { setPickerStatus("failed"); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } });
    }
    return () => abort.abort();
  }, [scope, scopeActive, picking, customerSearch, transport, refresh]);
  const blocked = closed || commandState.kind === "disposed" || commandState.kind === "failed" && (commandState.retryable || commandState.failure === "access" || commandState.failure === "storage" || commandState.failure === "conflict" && !conflictReviewed);
  const busy = commandState.kind === "pending";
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
  const status = commandState.kind === "failed" ? <CommandFailed state={commandState} retry={() => void controller.current?.retry()} reload={() => void reload()} /> : null;
  const saveDraft = (draft: InvoicePreview, options?: SaveOptions) => {
    if (!editing || blocked || busy) return;
    work.current.leave = options?.proceed;
    const pending: PendingInvoiceSave = { id: editing.id, version: editing.version, base: editing.data, draft };
    const created = createdCustomer?.localId === draft.customer.id ? createdCustomer.record : null;
    if (!created && options?.newCustomer && draft.customer.name.trim()) {
      awaiting.current = pending; setPendingInvoice(pending);
      void controller.current?.submit({ kind: "customer", id: null, key: crypto.randomUUID(), body: { data: { name: draft.customer.name, email: draft.customer.email, tax_id: draft.customer.taxId, address: draft.customer.address, phone: draft.customer.phone, notes: "" }, archived: false, expected_version: null } });
      return;
    }
    void controller.current?.submit({ kind: "invoice", id: pending.id, key: crypto.randomUUID(), body: { data: linkedDraftFromEditor(draft, pending.base, pickerCustomers, created), expected_version: pending.version } });
  };
  const whole = selected && editing?.id === selected.id ? selected : editing?.whole ?? null, saved = whole ?? editing?.row ?? null;
  const savedInput = saved ? invoiceForEditor(saved.data, saved.id) : null;
  /** Revisar reviews only a saved version. */
  const review = (draft: InvoicePreview, options: { newCustomer: boolean }) => {
    if (!editing || blocked || busy) return;
    if (reviewer.view.kind === "conflict") void reviewer.reload();
    else if (saved && !options.newCustomer && JSON.stringify(draft) === JSON.stringify(savedInput)) void reviewer.start(saved);
    else { reviewer.awaitSave(); work.current.reviewing = true; saveDraft(draft, options); }
  };
  const closeEditor = () => {
    const doubted = reviewer.view.kind === "lost" || reviewer.tapUnanswered;
    readAbort.current?.abort(); awaiting.current = null; work.current.reviewing = false; reviewer.clear(); setPendingInvoice(null); setCreatedCustomer(null); setEditing(null);
    // A draft has no other panel. After a send that got no answer nobody here knows what the draft is, so the list says it.
    if (doubted || selected?.stage === "draft") setSelected(null);
    if (doubted || work.current.stale) setRefresh(value => value + 1);
  };
  // An editor opens with no review, and an invoice that was still loading never takes its place.
  const edit = (row: api.ListedInvoice | null) => { readAbort.current?.abort(); reviewer.clear(); work.current.openings += 1; setEditing({ id: row?.id ?? null, version: row?.version ?? null, data: row?.data ?? newInvoiceDraft(), row, whole: null, opened: work.current.openings, adopted: 0 }); };
  /** A saved draft opens on Revisar for a person who may prepare it. Everyone else reads it. */
  const opensToEdit = (record: api.ListedInvoice) => capabilities.prepare && !blocked && !busy && record.stage === "draft" && !record.operation;
  const openInvoice = async (id: string, alreadySent = false) => {
    const abort = new AbortController(); readAbort.current?.abort(); readAbort.current = abort;
    try {
      const record = await transport.getInvoice(scope, id, abort.signal);
      if (abort.signal.aborted) return;
      followStage(record); setSelected(record); setDownloadFailed(null);
      if (!alreadySent && opensToEdit(record)) { edit(record); void reviewer.open(record); }
      else { setEditing(null); setSession({ id, origin: "list", alreadySent }); }
    }
    catch (error) {
      if (abort.signal.aborted) return;
      setLoadError(true);
      if (alreadySent) { setEditing(null); setSelected(null); }
      if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true);
    }
  };
  const openRow = (id: string) => {
    const row = invoices?.items.find(item => item.id === id);
    if (!row || !opensToEdit(row)) { void openInvoice(id); return; }
    // The list holds the draft, so nothing waits. The whole invoice brings the amount of each line, and the review says what is wrong.
    setSelected(null); setDownloadFailed(null); edit(row); void reviewer.open(row);
    const abort = new AbortController(); readAbort.current = abort;
    void transport.getInvoice(scope, id, abort.signal).then(answer => { if (!abort.signal.aborted) setEditing(current => current?.id === id && current.version === answer.version ? { ...current, whole: answer } : current); }, () => undefined);
  };
  useEffect(() => { flow.current = { start: reviewer.start, clear: reviewer.clear, open: openInvoice }; });
  const customerWork = useLeaveQuestion(() => { setCustomerPanel(current => current?.id ? { ...current, editing: false } : null); controller.current?.settle(); });
  const submitCustomer = async (data: api.CustomerInput, archived: boolean) => {
    if (customerPanel && !blocked && !busy) await controller.current?.submit({ kind: "customer", id: customerPanel.id, key: crypto.randomUUID(), body: { data, archived, expected_version: customerPanel.version } });
  };
  const saveCustomer = (draft: BusinessCustomer) => {
    if (customerPanel) void submitCustomer({ name: draft.name, email: draft.email, phone: draft.phone, tax_id: draft.taxId, address: draft.address, notes: customerPanel.data.notes }, customerPanel.archived);
  };
  // A save in flight answers into the panel that sent it, so the panel stays until it does.
  const leaveCustomer = (proceed: () => void) => { if (!busy) customerWork.leave(proceed); };
  const openCustomer = (panel: CustomerPanel) => leaveCustomer(() => { controller.current?.settle(); setCustomerPanel(panel); });
  const closeCustomer = () => { if (!busy && customerWork.leave()) setCustomerPanel(null); };
  const download = async (record: api.SavedInvoice, number: string, kind: "xml" | "pdf") => {
    const file = `${record.id}:${kind}`, abort = new AbortController();
    setDownloadFailed(null); fileAborts.current.get(file)?.abort(); fileAborts.current.set(file, abort);
    try {
      const blob = await transport.downloadInvoiceArtifact(scope, record.id, kind, abort.signal);
      if (abort.signal.aborted || getChosenGrant() !== scope.grantId || browserAuthGeneration() !== generation) return;
      const url = URL.createObjectURL(blob), anchor = document.createElement("a"); anchor.href = url; anchor.download = `${number}.${kind}`; anchor.click(); URL.revokeObjectURL(url);
    } catch (error) { if (!abort.signal.aborted) { setDownloadFailed(record.id); if (error instanceof api.InvoiceProblem && [401, 403].includes(error.status)) setAccessLost(true); } }
    finally { if (fileAborts.current.get(file) === abort) fileAborts.current.delete(file); }
  };
  if (closed || commandState.kind === "disposed") return <p role="alert">{t("business.invoicing.access")}</p>;
  if (commandState.kind === "failed" && commandState.failure === "access") return status;
  const count = section === "invoices" ? invoices?.total ?? null : section === "customers" ? customers?.total ?? null : null;
  const rowsOf = section === "invoices" ? rowsWhileSearching(query, answered.invoices) : rowsWhileSearching(customerQuery, answered.customers);
  const page = (rowsOf ?? (section === "invoices" ? query : customerQuery)).page;
  const pageSize = section === "invoices" ? query.page_size : customerQuery.page_size;
  const setPage = (value: number) => section === "invoices" ? setQuery(current => ({ ...current, page: value })) : setCustomerQuery(current => ({ ...current, page: value }));
  const setPageSize = (page_size: PaginationState["pageSize"]) => section === "invoices" ? setQuery(current => ({ ...current, page_size, page: 1 })) : setCustomerQuery(current => ({ ...current, page_size, page: 1 }));
  const pages = count === null ? 1 : pageCount(count, pageSize);
  const loading = section !== "schedules" && !rowsOf && answered[section] !== (section === "invoices" ? query : customerQuery);
  // The counts are for the dates, so another tab, search or page keeps them.
  const counted = !loadError && answered.invoices !== undefined && answered.invoices.date_from === query.date_from && answered.invoices.date_to === query.date_to;
  const changeQuery = (change: Partial<InvoiceListQuery>) => setQuery(current => ({ ...current, ...change, page: 1 }));
  const choosePeriod = (next: Period) => { setPeriod(next); changeQuery(next.key === "all" ? { date_from: undefined, date_to: undefined } : { date_from: next.from, date_to: next.to ?? undefined }); };
  const invoiceHasFilters = Boolean(query.search || query.currency !== startCurrency || query.date_from || query.date_to);
  const invoiceFirstEmpty = !loading && !loadError && invoices?.total === 0 && query.stage === "all" && !invoiceHasFilters && query.page === 1;
  const alreadySent = session?.alreadySent === true && session.id === selected?.id && !api.editableStage(selected.stage);
  const fileFailed = downloadFailed !== null && downloadFailed === selected?.id;
  const startCustomer = () => openCustomer({ id: null, version: null, data: newInvoiceDraft().customer_input, archived: false, editing: true });
  const startInvoice = () => { awaiting.current = null; setPendingInvoice(null); setCreatedCustomer(null); setSelected(null); edit(null); };
  const customerFirstEmpty = !loading && !loadError && customers?.total === 0 && !customerQuery.archived && !customerQuery.search && customerQuery.page === 1;
  const customerCreate = capabilities.prepare ? <CreateButton disabled={blocked} onClick={startCustomer}>{word("customers_add")}</CreateButton> : null;
  const customerConnection: CustomerConnection = { readOnly: !capabilities.prepare, busy, blocked, problem: status, checkPhone: transport.checkCustomerPhone, fieldErrors: commandState.kind === "failed" ? commandState.fieldErrors : {}, refused: commandState.kind === "failed" && commandState.command?.kind === "customer" ? commandState.command.body.data : null };
  const invoiceCreate = capabilities.prepare ? <CreateButton disabled={blocked || busy} onClick={startInvoice}>{word("create")}</CreateButton> : null;
  const create = section === "customers" ? !customerFirstEmpty && customerCreate : section === "invoices" && !invoiceFirstEmpty && invoiceCreate;
  const pendingList = loadError ? <div role="alert"><p>{t("business.invoicing.load_failed")}</p><button className={quietButtonClass} onClick={() => setRefresh(value => value + 1)}>{t("common.retry")}</button></div> : loading ? <p role="status">{t("common.loading")}</p> : null;
  return <section className={styles.workspace} data-testid="connected-invoicing-workspace">
    <InvoicingHead sections={invoicePieceShown("schedules") ? ["invoices", "customers", "schedules"] : ["invoices", "customers"]} value={section} onChange={next => leaveCustomer(() => { setCustomerPanel(null); setSection(next); })} create={create} />
    {section === "schedules" ? <SchedulesUnavailable /> : <>
    {editing || customerPanel ? null : status}
    {section === "customers" ? <CustomersView rows={customers?.items.map(record => ({ customer: customerForEditor(record), moments: { last_invoice: record.last_invoice ? { date: record.last_invoice.issued_on, detail: record.last_invoice.number } : null } })) ?? []} pending={pendingList} query={customerQuery.search} onQuery={search => setCustomerQuery(current => ({ ...current, search, page: 1 }))} status={customerQuery.archived ? "archived" : "active"} onStatus={next => setCustomerQuery(current => ({ ...current, archived: next === "archived", page: 1 }))} layout={customerLayout} onLayout={setCustomerLayout} onRestoreLayout={() => setCustomerLayout(customerColumnLayout(SERVER_CUSTOMER_COLUMNS))} selectedId={customerPanel?.id ?? null} onSelect={id => { const record = customers?.items.find(item => item.id === id); if (record && id !== customerPanel?.id) openCustomer({ ...record, editing: false }); }} create={customerCreate} firstEmpty={customerFirstEmpty} />
      : <InvoicesView page={invoices} counted={counted} pending={pendingList} query={query} onQuery={changeQuery}
        period={period} onPeriod={choosePeriod} density={density} onDensity={setDensity}
        selectedId={editing ? editing.id : selected?.id ?? null} onSelect={openRow}
        create={invoiceCreate} firstEmpty={invoiceFirstEmpty}
        setup={<InvoiceSetupCards disabled={blocked || busy} onBusiness={() => openPanel({ kind: "business", tab: "datos" })} onCustomer={startCustomer} onInvoice={startInvoice} />}
        onClear={invoiceHasFilters ? () => { choosePeriod(periodRange("all")); changeQuery({ search: "", currency: startCurrency }); } : null} />}
    {count && !loading && !loadError ? <RecordsPaginationControls count={count} page={page} pages={pages} pageSize={pageSize} rangeLabel={t(section === "customers" ? "business.invoicing_preview.customers_count" : "business.invoicing_preview.result_count", { from: (page - 1) * pageSize + 1, to: Math.min(page * pageSize, count), count })} onPageChange={setPage} onPageSizeChange={setPageSize} label={word("pages")} pageSizeLabel={word("page_size")} /> : null}
    </>}
    {editing ? <InvoiceEditor key={editing.opened} initial={invoiceForEditor(editing.data, editing.id ?? "new")} business={business} customers={pickerCustomers.map(customerForEditor)} onAddCustomer={() => undefined} onSave={saveDraft} onClose={closeEditor} connection={{ busy, blocked: blocked || !capabilities.prepare || Boolean(saved?.operation), checkPhone: transport.checkCustomerPhone, amounts: whole ?? (saved && { amounts: saved.amounts, line_amounts: [] }), askIssuer: signal => transport.getInvoiceIssuer(scope, signal), askAmounts: (draft, signal) => transport.previewAmounts(scope, draftFromEditor(draft, editing.data, []), signal), clock, adopted: editing.adopted, review: reviewer.view, canManage: canManageBusiness(chosen), onReview: review, onLeaveReview: reviewer.leave, onPress: reviewer.press, onIssue: byPointer => void reviewer.issue(byPointer), onCheck: reviewer.check, onBusiness: () => openPanel({ kind: "business", tab: "datos" }), savedInput, errorInput: commandState.kind === "failed" && commandState.command?.kind === "invoice" ? invoiceForEditor(commandState.command.body.data, editing.id ?? "new") : commandState.kind === "failed" && commandState.command?.kind === "customer" ? pendingInvoice?.draft ?? null : null, fieldErrors: commandState.kind === "failed" ? commandState.command?.kind === "customer" ? Object.fromEntries(Object.entries(commandState.fieldErrors).map(([field, reason]) => [`customer_input.${field}`, reason])) : commandState.fieldErrors : { ...saved?.field_errors, ...reviewer.fieldErrors }, status: <>{status}{pickerStatus === "failed" ? <div role="alert"><p>{t("business.invoicing.load_failed")}</p><button type="button" className={quietButtonClass} onClick={() => setRefresh(value => value + 1)}>{t("common.retry")}</button></div> : null}</>, customerSearchStatus: pickerStatus, onCustomerSearch: setCustomerSearch }} /> : null}
    {customerPanel ? customerPanel.id === null
      ? <CustomerDialog initial={customerForEditor(customerPanel)} onDirty={customerWork.setDirty} onSave={saveCustomer} onClose={closeCustomer} connection={customerConnection} />
      : <CustomerTray key={customerPanel.id} customer={customerForEditor(customerPanel)} editing={customerPanel.editing} onEditing={editing => { customerWork.setDirty(false); openCustomer({ ...customerPanel, editing }); }} onDirty={customerWork.setDirty} onSave={saveCustomer} onStatus={next => submitCustomer(customerPanel.data, next === "archived")} onClose={closeCustomer} connection={customerConnection} />
      : null}
    {customerWork.question}
    {selected && !editing ? <InvoiceRecordPanel record={selected} reference={invoiceReference(selected, t, locale)} business={business} may={capabilities} reads={reads} locked={blocked || busy}
      notes={commandState.kind !== "idle" || alreadySent || fileFailed ? <>{status}{alreadySent ? <p>{t("business.invoicing.already_sent")}</p> : null}{fileFailed ? <p role="alert">{t("business.invoicing.download_failed")}</p> : null}</> : null}
      onClose={() => setSelected(null)} onEdit={() => edit(selected)} onReview={() => { edit(selected); void reviewer.open(selected); }} onDownload={(number, kind) => void download(selected, number, kind)} /> : null}
  </section>;
}
