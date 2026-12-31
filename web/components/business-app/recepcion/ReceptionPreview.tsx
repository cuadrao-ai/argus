"use client";

import { ListFilterToolbar } from "../foundation/ListFilterToolbar";
import { EmptyState } from "../foundation/EmptyState";
import { ARRIVALS, type KeptArrivals } from "./kept-arrivals";
import BusinessListTabs from "../foundation/BusinessListTabs";
import GuideCard from "../foundation/GuideCard";

import { useEffect, useEffectEvent, useRef, useState, useSyncExternalStore, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";
import { sentByName } from "@/lib/sent-by";
import { Check } from "lucide-react";
import { STALE_PART_WORD, receiptPartFailure } from "@/lib/receipt-part-errors";
import { randomId } from "@/lib/random-id";
import { resolveLanguage } from "@/lib/language-features";
import { supportEmail } from "@/lib/support-email";
import { businessReceiptPartsAvailable, type ReceiptSummary } from "@/lib/business-api";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { PullToRefresh } from "@/components/ui/PullToRefresh";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { useReceivingChannels } from "../business-context";
import { RECEPTION_VIEW_PARAM, useBusiness } from "../BusinessWorkspace";
import { RECORD_SAVED, useWorkspaceChanged } from "../workspace-changes";
import { followedReceipts } from "../BusinessReviewShortcuts";
import ReceiptReadingControl from "../ReceiptReadingControl";
import { loadFailure, type LoadFailure } from "../bandeja-sources";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import ReceptionApprovalFailure from "./ReceptionApprovalFailure";
import ReceptionBulkBar from "./ReceptionBulkBar";
import { useListosApproval } from "./useListosApproval";
import type { ListoTarget } from "./reception-approval";
import ReceptionAddMenu from "./ReceptionAddMenu";
import { useListArrivals } from "../foundation/list-arrivals";
import { useIndexedListSearch } from "../foundation/useIndexedListSearch";
import { useListFollow } from "../list-follow";
import { useBusinessCache } from "../read-cache-context";
import { barSearchAvailable, useLendListSearch } from "../foundation/list-search";
import ReceptionFilters, { ReceptionFilterChips } from "./ReceptionFilters";
import { emptyReceptionFilters, receptionFilterMatches, receptionArrivedInPeriod, type SenderOption, type ReceptionFiltersValue } from "./reception-filters";
import ReceptionEmptyState from "./ReceptionEmptyState";
import { canAddRecords, quietButtonClass } from "../business-ui";
import { listoItem, receptionDocumentTitle, receptionMatches, receptionRows, admitReceptionRows, receptionRowKey as rowKey, receptionIndexMatches, receptionSentBy, receptionTarget, rowDeleteTarget, rowLabel, type ReceptionRow, type ReceptionView } from "./reception-model";
import { bandejaAttentionCount, bandejaListoCount } from "../inbox-count";
import ReceptionArrivalRow, { ReceptionPendingRow } from "./ReceptionArrivalRow";
import ReceptionDeletedRow, { DeletedColumns } from "./ReceptionDeletedRow";
import { useDeletedNotes } from "./useDeletedNotes";
import { useDocumentDelete } from "../DocumentDeleteControls";
import { useDelayedPending } from "../business-skeletons";
import { ReceptionSearch, ReceptionSettings } from "./ReceptionControls";
import ReceptionColumnsHeading from "./ReceptionColumnsHeading";
import { shownReceptionColumns, useReceptionPreferences } from "./reception-columns";
import { periodRange, type Period } from "../business-format";
import RecordsDatePreview from "../transacciones/RecordsDatePreview";
import RecordsPaginationControls from "../transacciones/RecordsPaginationControls";
import { INITIAL_PAGINATION, type PaginationState } from "../transacciones/records-pagination";
import { previewAmountColumnSize } from "../transacciones/records-row-preview";
import { DENSITY_ROW_PX } from "../transacciones/table-density";
import { receptionGrid } from "./reception-grid";
import styles from "./reception.module.css";

const VIEWS: ReceptionView[] = ["all", "attention", "listos", "eliminados"];
const VIEW_CHANGE = "reception-view-change";
const readView = (): ReceptionView => {
  const value = new URLSearchParams(window.location.search).get(RECEPTION_VIEW_PARAM);
  return VIEWS.find(view => view === value) ?? "all";
};
const subscribeView = (notify: () => void) => {
  window.addEventListener("popstate", notify);
  window.addEventListener(VIEW_CHANGE, notify);
  return () => { window.removeEventListener("popstate", notify); window.removeEventListener(VIEW_CHANGE, notify); };
};
// Replace, like the workspace's own panel address: a tab is not a history step.
function writeView(view: ReceptionView) {
  const url = new URL(window.location.href);
  if (url.searchParams.get(RECEPTION_VIEW_PARAM) === view) return;
  url.searchParams.set(RECEPTION_VIEW_PARAM, view);
  window.history.replaceState(null, "", url);
  window.dispatchEvent(new Event(VIEW_CHANGE));
}
/** Each tab's word, under `business.reception_preview`. */
const VIEW_WORD: Record<ReceptionView, string> = { all: "all", attention: "attention", listos: "placeholder.listos", eliminados: "eliminados" };
type ArrivalLoad = { scope: string; source: ReturnType<typeof useBusiness>["source"]; items: ReceiptSummary[]; failure: LoadFailure | null };
/** Kept rows stand without a read once a change check answered after they were read and the version it holds is still theirs. */
export function keptRowsStand(kept: KeptArrivals, lists: { listChecks?: number; listVersion?: string | null }): boolean {
  return (lists.listChecks ?? 0) > kept.checks && kept.version !== null && kept.version === (lists.listVersion ?? null);
}


type ReturnPosition = { scope: string; filters: ReceptionFiltersValue; query: string; page: number; pageSize: PaginationState["pageSize"]; period: Period; admittedIds: string[] | null; selectedIds: string[] };
// Only the immediate dossier return uses this in-memory snapshot. Reload never restores it.
const dossierReturns = new WeakMap<object, ReturnPosition>();

/** One screen: the source decides whether the rows are the server's or sample data, and nothing else differs. */
export default function ReceptionPreview() {
  const { chosen } = useBusiness();
  return <ReceptionWorkspace key={`${chosen?.space_id ?? "own"}:${chosen?.grant_id ?? chosen?.role ?? "unknown"}`} />;
}

function ReceptionWorkspace() {
  const { t, i18n } = useTranslation();
  const emailAvailable = useReceivingChannels().email.available;
  const locale = resolveLanguage({ device: i18n.resolvedLanguage ?? i18n.language });
  const word = (key: string) => t(`business.reception_preview.${key}`);
  const { source, userId, records, chosen, panel, openPanel, followReceiptList, revision, refresh, reload, retrySources } = useBusiness();
  const changed = useWorkspaceChanged();
  const { isBelowTablet: phone } = useResponsiveLayout();
  const scope = `${chosen?.space_id ?? "own"}:${chosen?.grant_id ?? chosen?.role ?? "unknown"}`;
  const [returnPosition] = useState(() => { const saved = dossierReturns.get(source); return saved?.scope === scope ? saved : undefined; });
  useEffect(() => { if (panel.kind === "inbox") dossierReturns.delete(source); }, [source, panel.kind]);
  const cache = useBusinessCache(source);
  const [mount] = useState(() => {
    const kept = cache.kept<KeptArrivals>(ARRIVALS);
    return { kept, source, revision, holds: kept !== undefined && keptRowsStand(kept, records) };
  });
  const [loaded, setLoaded] = useState<ArrivalLoad | null>(() => mount.kept ? { scope, source, items: mount.kept.items, failure: null } : null);
  const [attempt, setAttempt] = useState(0);
  const checksAnswered = useEffectEvent(() => records.listChecks ?? 0);
  const view = useSyncExternalStore<ReceptionView>(subscribeView, readView, () => "all");
  useEffect(() => { if (panel.kind === "inbox" && panel.view === "eliminados") writeView("eliminados"); }, [panel]);
  const [deleting, setDeleting] = useState<ReceptionRow | null>(null);
  const deletedNotes = useDeletedNotes(view === "eliminados");
  const deletingLabel = deleting ? rowLabel(deleting) : null;
  const deletion = useDocumentDelete(deleting && deleting.kind !== "email" ? rowDeleteTarget(deleting, deletingLabel ? t(`business.bandeja.label.${deletingLabel}`) : null, t("business.document_delete.unnamed")) : null, {
    onClose: () => setDeleting(null),
    onView: () => { if (deleting) { const target = receptionTarget(deleting); if (target.kind === "receipt" || target.kind === "draft") navigateFrom({ ...target, confirmDelete: true }); } setDeleting(null); },
  });
  const [filters, setFilters] = useState(() => returnPosition?.filters ?? emptyReceptionFilters());
  const [page, setPage] = useState(returnPosition?.page ?? 1);
  const [pageSize, setPageSize] = useState<PaginationState["pageSize"]>(returnPosition?.pageSize ?? INITIAL_PAGINATION.pageSize);
  const [period, setPeriod] = useState<Period>(() => returnPosition?.period ?? periodRange("all"));
  const [admittedIds, setAdmittedIds] = useState<string[] | null>(returnPosition?.admittedIds ?? null);
  useEffect(() => {
    const notes = deletedNotes.items;
    if (!notes) return;
    setAdmittedIds(current => current === null ? current : [...new Set([...current, ...notes.map(note => `note:${note.draft_id}`)])]);
  }, [deletedNotes.items]);
  const [selectedIds, setSelectedIds] = useState<string[]>(returnPosition?.selectedIds ?? []);
  const list = useRef<HTMLDivElement>(null);
  const chooseTab = (next: ReceptionView) => { writeView(next); setSelectedIds([]); setPage(1); };
  const applyFilters = (next: ReceptionFiltersValue) => { setFilters(next); setSelectedIds([]); setPage(1); };
  const [query, setQuery] = useState(returnPosition?.query ?? "");
  const queryText = query.trim();
  const search = useIndexedListSearch(source, "bandeja", query, records.listVersion, revision);
  const searchFailure = search.failure;
  const [preferences, setPreferences] = useReceptionPreferences();
  const { begin, owed } = useListFollow(records);
  useEffect(() => {
    if (mount.holds && source === mount.source && revision === mount.revision && attempt === 0) return;
    let current = true;
    const controller = new AbortController();
    const asked = begin();
    const keep = cache.begin<KeptArrivals>(ARRIVALS);
    const checks = checksAnswered();
    const request = source.receiptPage ? source.receiptPage("all", controller.signal) : source.receipts("all").then(items => ({ items, version: null }));
    void request.then(page => {
      if (!current || !asked.lands(page.version ?? null)) return;
      keep({ items: page.items, version: page.version ?? null, checks });
      setLoaded({ scope, source, items: page.items, failure: null });
    }, error => {
      if (current) setLoaded(previous => ({ scope, source, items: previous?.scope === scope && previous.source === source ? previous.items : [], failure: loadFailure(error) }));
    });
    return () => { current = false; controller.abort(); };
  }, [source, scope, revision, attempt, begin, cache, mount]);
  const arrivals = loaded?.scope === scope && loaded.source === source ? loaded : null;
  const followLists = useEffectEvent(() => { if (arrivals && !arrivals.failure && owed()) setAttempt(value => value + 1); });
  useEffect(() => { followLists(); }, [records.listChanges, records.listVersion, arrivals]);
  const arrivalsDown = !!arrivals?.failure;
  const sourcesDown = (["notes", "emails"] as const).filter(key => { const failure = key === "notes" ? records.notesFailure : records.emailsFailure; return failure && !failure.refused; });
  const askAgain = useEffectEvent(() => { if (arrivalsDown) setAttempt(value => value + 1); if (sourcesDown.length) retrySources(sourcesDown); });
  const askArrivalsAgain = useEffectEvent(() => { if (arrivalsDown) setAttempt(value => value + 1); });
  // A healthy list re-reads only when its content changed; a failed one asks again on every answered check, also one that brought nothing, and when the connection returns.
  useEffect(() => { askArrivalsAgain(); }, [records.inbox, records.listChecks]);
  useEffect(() => {
    window.addEventListener("online", askAgain);
    return () => window.removeEventListener("online", askAgain);
  }, []);
  const pending = search.pending || !arrivals || records.notes === null || records.emails === null || (view === "eliminados" && deletedNotes.items === null);
  const failed = !!searchFailure || !!arrivals?.failure || records.error || !!records.notesFailure || !!records.emailsFailure || (view === "eliminados" && !!deletedNotes.failure);
  const heldSourcesFailure = (!!records.notesFailure || !!records.emailsFailure)
    && (!records.notesFailure || records.notes !== null && !records.notesFailure.refused)
    && (!records.emailsFailure || records.emails !== null && !records.emailsFailure.refused)
    && !searchFailure && !arrivals?.failure && !records.error && !deletedNotes.failure;
  const hidesRows = failed && !heldSourcesFailure;
  // The first page's wait: the screen is its own layout, with placeholder rows shown after the shared delay.
  const waiting = pending && !hidesRows;
  const placeholdersShown = useDelayedPending(waiting);
  const reference = searchFailure?.reference ?? deletedNotes.failure?.reference ?? arrivals?.failure?.reference ?? records.notesFailure?.reference ?? records.emailsFailure?.reference ?? null;
  const retryableSources = (["notes", "emails"] as const).filter(key => {
    const failure = key === "notes" ? records.notesFailure : records.emailsFailure;
    return failure && !failure.refused && !failure.offline;
  });
  const retryableArrivals = arrivals?.failure && !arrivals.failure.offline;
  const retryableSearch = searchFailure && !searchFailure.refused && !searchFailure.offline;
  const canRetry = retryableSearch || retryableArrivals || records.error || retryableSources.length > 0 || !!deletedNotes.failure;
  const onlySourcesFailed = !searchFailure && !arrivals?.failure && !records.error && (!!records.notesFailure || !!records.emailsFailure);
  const sourcesLine = records.notesFailure && records.emailsFailure ? "failed_notes_emails" : records.notesFailure ? "failed_notes" : "failed_emails";
  const emailUnavailable = !canRetry && records.emailsFailure?.refused;
  const latestRows = receptionRows(arrivals?.items ?? [], [...(records.notes ?? []), ...(deletedNotes.items ?? [])], records.emails ?? []);
  const latestIds = latestRows.map(rowKey);
  const admissionKey = latestIds.join("|");
  const { fresh, hold, arrived } = useListArrivals(list);
  const rowsToAdmit = useEffectEvent(() => latestRows);
  // Ordinary arrivals go on top. Creating a document family fills the original's slot instead.
  useEffect(() => {
    if (pending || hidesRows) return;
    const latest = admissionKey ? admissionKey.split("|") : [];
    if (admittedIds === null) { setAdmittedIds(latest); return; }
    const restored = new Set((deletedNotes.items ?? []).map(note => `note:${note.draft_id}`));
    const landed = latest.filter(id => !admittedIds.includes(id) && !restored.has(id));
    if (!landed.length) return;
    hold();
    arrived(landed);
    const listed = rowsToAdmit();
    setAdmittedIds(current => current === null ? current : admitReceptionRows(current, landed, listed));
  }, [pending, hidesRows, admittedIds, admissionKey, deletedNotes.items, hold, arrived]);
  const byId = new Map(latestRows.map(row => [`${row.kind}:${row.id}`, row]));
  const rows = (admittedIds ?? latestIds).map(id => byId.get(id)).filter((row): row is ReceptionRow => !!row);
  const senders = [...new Map(rows.flatMap((row): [string, SenderOption][] => { const sender = receptionSentBy(row); return sender ? [[sender.id, { id: sender.id, name: sentByName(t, sender) }]] : []; })).values()].sort((a, b) => a.name.localeCompare(b.name, locale));
  // An Eliminados row shows no channel, sender or arrival date, so the tab has none of those controls and only search narrows it.
  const searchOnly = view === "eliminados";
  const matched = rows.filter(row => receptionMatches(row, view) && (searchOnly || (receptionFilterMatches(row, filters) && receptionArrivedInPeriod(row, period))) && receptionIndexMatches(row, search.ids));
  const pages = Math.max(1, Math.ceil(matched.length / pageSize));
  const currentPage = Math.min(page, pages);
  const shown = matched.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const amountSize = previewAmountColumnSize(matched.flatMap(row => row.kind === "receipt" && row.receipt.amount != null && row.receipt.currency ? [{ amount: row.receipt.amount, currency: row.receipt.currency }] : []), locale);
  const choosingListos = view === "listos" && chosen?.capabilities.includes("approve") === true;
  // The column is the server's: it exists while the server joins files, and each row's box is the server's answer for that row.
  const choosingParts = view === "attention" && businessReceiptPartsAvailable(records.workspace);
  const selectable = choosingListos || choosingParts;
  const columns = shownReceptionColumns(preferences);
  // Receipts opened from the Bandeja follow the list as the server last answered it.
  const listedReceipts = matched.flatMap(row => row.kind === "receipt" ? [row.id] : []).join("|");
  const reviewList = panel.kind === "receipt" || panel.kind === "draft" ? panel.reviewList : undefined;
  const openedFrom = reviewList?.scope === "inbox" ? reviewList : undefined;
  const openReceipt = panel.kind === "receipt" ? panel.receiptId : panel.kind === "draft" ? panel.draftId : null;
  useEffect(() => {
    if (pending || failed || !openedFrom) return;
    const listed = listedReceipts ? listedReceipts.split("|") : [];
    if (openedFrom.replacing && listed.includes(openedFrom.replacing)) return;
    const followed = followedReceipts(openReceipt, openedFrom.receiptIds, listed);
    if (openedFrom.replacing || followed.join("|") !== openedFrom.receiptIds.join("|")) followReceiptList(followed);
  }, [pending, failed, openedFrom, openReceipt, listedReceipts, followReceiptList]);
  const navigateFrom = (next: Parameters<typeof openPanel>[0]) => {
    dossierReturns.set(source, { scope, filters, query, page: currentPage, pageSize, period, admittedIds, selectedIds });
    openPanel(next.kind === "receipt" || next.kind === "draft"
      ? { ...next, reviewList: { scope: "inbox", receiptIds: listedReceipts ? listedReceipts.split("|") : [] } }
      : next);
  };
  const titleOf = (row: ReceptionRow) => receptionDocumentTitle(row, { untitled: t("business.document_delete.unnamed"), pending: word("intake_pending"), exception: word("intake_exception"), text: word("text_intake") });
  const target = (row: ReceptionRow): ListoTarget[] => { const item = listoItem(row); return item ? [{ ...item, rowId: rowKey(row), title: titleOf(row) }] : []; };
  // A row that stops being Listos leaves the count and comes back if it returns; a poll never touches `selectedIds`.
  const selected = choosingListos ? rows.filter(row => selectedIds.includes(rowKey(row))).flatMap(target) : [];
  const joinId = (row: ReceptionRow) => row.kind === "receipt" && row.receipt.join_available ? row.receipt.bandeja_group?.draft_id ?? null : null;
  const selectedParts = choosingParts ? rows.filter(row => selectedIds.includes(rowKey(row))).map(joinId).filter((id): id is string => !!id) : [];
  const selectionCount = selected.length + selectedParts.length;
  const joining = useRef(false);
  const [joinProblem, setJoinProblem] = useState<{ scope: string; word: string } | null>(null);
  const joinParts = async () => {
    if (joining.current || selectedParts.length !== 2 || !source.joinParts) return;
    joining.current = true;
    setJoinProblem(null);
    try {
      await source.joinParts(selectedParts, randomId());
      setSelectedIds([]);
      changed(RECORD_SAVED);
    } catch (error) {
      const failure = receiptPartFailure(error);
      setJoinProblem({ scope, word: failure ?? "business.reception_preview.error" });
      if (failure === STALE_PART_WORD) {
        setSelectedIds([]);
        changed(RECORD_SAVED);
      }
    } finally {
      joining.current = false;
    }
  };
  const pageListos = choosingListos ? shown.flatMap(target) : [];
  const allListos = choosingListos ? matched.flatMap(target) : [];
  const allSelected = pageListos.length > 0 && pageListos.every(row => selectedIds.includes(row.rowId));
  const approval = useListosApproval({
    send: source.approveListos,
    approved: () => changed(RECORD_SAVED),
    select: setSelectedIds,
    settled: () => requestAnimationFrame(() => list.current?.focus({ preventScroll: true })),
  });
  const counts = { attention: bandejaAttentionCount(records), listos: bandejaListoCount(records), eliminados: records.receiptActivity?.bandeja_eliminados_count };
  const unseenIds = new Set(rows.filter(row => row.kind === "receipt" && row.receipt.activity?.unread === true && row.receipt.bandeja?.leyendo !== true).map(rowKey));
  const reviewNext = canAddRecords(chosen) && !chosen?.capabilities.includes("approve") ? rows.find(row => row.kind === "receipt" && row.receipt.bandeja?.por_revisar === true) : undefined;
  const retry = () => {
    if (retryableSearch) search.retry();
    if (deletedNotes.failure) deletedNotes.retry();
    if (retryableArrivals) setAttempt(value => value + 1);
    if (records.error) reload();
    if (retryableSources.length) retrySources(retryableSources);
  };
  const clear = () => { if (!searchOnly) { applyFilters(emptyReceptionFilters()); setPeriod(periodRange("all")); } searchQuery(""); };
  const narrowed = !!queryText || (!searchOnly && (period.key !== "all" || filters.channels.length > 0 || filters.senders.length > 0));
  const empty = narrowed ? { kind: "filtered" as const, title: word("empty"), body: word("empty_help"), action: { label: word("clear"), run: clear } }
    : view === "eliminados" ? { kind: "done" as const, title: t("business.document_delete.empty_title"), body: t("business.document_delete.empty_body") }
    : view === "attention" ? { kind: "done" as const, title: word("empty_attention"), body: word("empty_attention_help") }
    : view === "listos" ? { kind: "done" as const, title: word("empty_listos"), body: word("empty_listos_help") }
    : { kind: "first_run" as const, title: word("empty_start"), body: word(emailAvailable ? "empty_start_help" : "empty_start_upload_help") };
  const searchQuery = (next: string) => { if (next.trim() !== queryText) search.reset(); setSelectedIds([]); setPage(1); setQuery(next); };
  // A wide screen keeps Agregar in the top bar; with the bar's search on, it also searches from there, scoped to
  // Bandeja, through the query this list lends. A phone keeps both.
  const barTools = !phone;
  const searchInBar = barTools && barSearchAvailable;
  const guide = (key: string) => t(`business.guide_cards.bandeja_intro.${key}`);
  useLendListSearch("inbox", { query, setQuery: searchQuery, inBar: searchInBar });
  return <PullToRefresh onRefresh={refresh}>
    <section className={styles.workspace} aria-label={t("business.inbox.title")} data-testid="reception-preview" data-selectable={selectable} data-status={columns.includes("status")} data-density={preferences.density} data-columns={columns.join(" ")} style={{ ...receptionGrid(preferences, { select: selectable }, amountSize.width), "--row-height": `${DENSITY_ROW_PX[preferences.density]}px` } as CSSProperties}>
      {phone ? <div className={styles.phoneHeading} data-surface-block="heading"><h2 className="font-display">{t("business.inbox.title")}</h2></div> : null}
      {source.mode === "live" && userId && chosen ? (
        <GuideCard cardId="bandeja-intro" pending={waiting} title={guide("title")}
          points={[
            { label: guide("upload.label"), body: guide("upload.body") },
            { label: guide("review.label"), body: guide("review.body") },
            { label: guide("pending.label"), body: guide("pending.body") },
          ]}
        />
      ) : null}
      <div className={styles.topline} data-surface-block="tabs">
        <BusinessListTabs label={word("views")} idPrefix="reception-tab" controls="reception-list" value={view} onChange={chooseTab} items={VIEWS.map(value => ({ value, label: <>{word(VIEW_WORD[value])}{value !== "all" ? <span className={styles.count} data-testid={`reception-count-${value}`}>{pending || hidesRows ? "-" : counts[value] ?? "-"}</span> : null}</> }))} />
      </div>
      <ListFilterToolbar controlsClassName={styles.toolbar} selecting={selectionCount > 0} chips={searchOnly ? null : <ReceptionFilterChips value={filters} senders={senders} onChange={applyFilters} />}>
        {searchInBar ? null : <ReceptionSearch value={query} onChange={searchQuery} />}
        {searchOnly ? <p className={`${styles.toolbarHelp} text-[#56635e] dark:text-white/70`} data-testid="deleted-list-help">{t("business.document_delete.list_help")}</p> : <>
          <div role="group" aria-label={word("arrival_date")}><RecordsDatePreview period={period} value={period} title={word("arrival_date")} onChange={next => { setSelectedIds([]); setPage(1); setPeriod(next); }} /></div>
          <ReceptionFilters key={scope} senders={senders} value={filters} onChange={applyFilters} />
          <div className={styles.bulkSlot}>{selectionCount ? <ReceptionBulkBar count={selectionCount} approve={choosingListos ? () => approval.ask(selected) : undefined} join={selectedParts.length === 2 ? () => void joinParts() : undefined} clear={() => setSelectedIds([])} /> : null}</div>
        </>}
        {(query && !searchInBar) || (!searchOnly && period.key !== "all") ? <button className={quietButtonClass} onClick={clear}>{word("clear")}</button> : null}
        <div className={styles.tools}>{reviewNext && !searchOnly ? <button type="button" data-testid="business-primary-review" className={`${styles.quietAction} rounded-full`} onClick={() => navigateFrom(receptionTarget(reviewNext))}>{t("business.inbox.review_receipts")}</button> : null}{allListos.length && !selected.length ? <button type="button" data-testid="reception-approve-all" className={`${styles.quietAction} rounded-full`} onClick={() => approval.ask(allListos)}><Check size={16} aria-hidden="true" />{word("placeholder.approve_all")}</button> : null}<ReceptionAddMenu key={scope} addInBar={barTools} />{searchOnly ? <span className={styles.settingsSlot} aria-hidden="true" /> : <ReceptionSettings value={preferences} onChange={setPreferences} />}</div>
      </ListFilterToolbar>
      <ReceiptReadingControl pending={waiting} />
      {choosingParts && joinProblem?.scope === scope ? <p className={styles.error} role="alert">{t([joinProblem.word, "business.reception_preview.error"])}</p> : null}
      {approval.failed.length ? <ReceptionApprovalFailure failed={approval.failed} attempted={approval.attempted} onRetry={approval.retry} onDismiss={approval.dismiss} /> : null}
      {failed ? <div className={styles.error} role="alert"><p>{onlySourcesFailed ? t(`business.inbox.${sourcesLine}`) : word("error")}{emailUnavailable ? <> {t("auth.business_unavailable.body", { supportEmail })}</> : null}{reference ? <span className="ml-2 inline-flex align-middle"><ReferenceCode reference={reference} /></span> : null}</p>{canRetry ? <button className={quietButtonClass} onClick={retry}>{t("common.retry")}</button> : null}</div> : null}
      <div ref={list} id="reception-list" role="tabpanel" aria-labelledby={`reception-tab-${view}`} tabIndex={0} className={styles.list} data-surface-block="list">
        {view === "eliminados" ? <DeletedColumns /> : <ReceptionColumnsHeading preferences={preferences}>{!selectable ? null : pageListos.length ? <label className={styles.checkbox}><input type="checkbox" checked={allSelected} aria-label={word("select_page")} ref={node => { if (node) node.indeterminate = selected.length > 0 && !allSelected; }} onChange={() => setSelectedIds(allSelected ? [] : pageListos.map(row => row.rowId))} /></label> : <span className={styles.checkbox} />}</ReceptionColumnsHeading>}
        {waiting ? <ul role="status" aria-label={word("loading")} aria-busy="true" data-testid="reception-pending" style={{ visibility: placeholdersShown ? "visible" : "hidden" }}>
          {[0, 1, 2, 3, 4].map(index => <ReceptionPendingRow key={index} index={index} preferences={preferences} selectable={selectable} />)}
        </ul> : <ul aria-label={word("list_label")}>
          {/* The server says what can be deleted. A Listos row offers it only in its review menu. */}
          {shown.map(row => view === "eliminados" ? <ReceptionDeletedRow key={`${row.kind}-${row.id}`} row={row} title={titleOf(row)} openPanel={navigateFrom} /> : <ReceptionArrivalRow key={`${row.kind}-${row.id}`} row={row} rowKey={rowKey(row)} arrived={fresh.has(rowKey(row))} onDelete={(row.kind === "receipt" ? row.receipt.delete_available && row.receipt.bandeja_group?.group !== "listo" : row.kind === "note" && row.note.delete_available && row.note.bandeja_group?.group !== "listo") && chosen?.capabilities.includes("approve") && source.deleteDocument ? () => { setDeleting(row); deletion.ask(); } : undefined} panel={panel} openPanel={navigateFrom} preferences={preferences} selectable={selectable} checkable={choosingListos ? listoItem(row) !== null : choosingParts && joinId(row) !== null} checkDisabled={choosingParts && selectedParts.length === 2 && !selectedIds.includes(rowKey(row))} checked={selectedIds.includes(rowKey(row))} unseen={unseenIds.has(rowKey(row))} onCheck={() => setSelectedIds(current => current.includes(rowKey(row)) ? current.filter(id => id !== rowKey(row)) : choosingParts && selectedParts.length === 2 ? current : [...current, rowKey(row)])} />)}
        </ul>}
        {!pending && !failed && !shown.length ? empty.kind === "filtered" ? <EmptyState {...empty} testId="reception-empty" /> : <ReceptionEmptyState {...empty} /> : null}
      </div>
      {!hidesRows ? <RecordsPaginationControls loading={waiting} shown={placeholdersShown} count={matched.length} page={currentPage} pages={pages} pageSize={pageSize} rangeLabel={t("business.reception_preview.document_range", { from: matched.length ? (currentPage - 1) * pageSize + 1 : 0, to: Math.min(currentPage * pageSize, matched.length), count: matched.length })} label={word("pagination")} pageSizeLabel={word("page_size")} onPageChange={next => { setSelectedIds([]); setPage(next); }} onPageSizeChange={size => { setSelectedIds([]); setPageSize(size); setPage(1); }} /> : null}
      {(view !== "eliminados" && records.notesTruncated) ? <p className={styles.historyNote}>{t("business.inbox.notes_latest")}</p> : null}
      {deletion.dialog}
      <ConfirmDialog isOpen={approval.asking !== null} tone="primary" isBusy={approval.busy} title={t("business.reception_preview.placeholder.approve_confirm", { count: approval.asking?.length ?? 0 })} description={t("business.reception_preview.placeholder.approve_confirm_help", { count: approval.asking?.length ?? 0 })} confirmLabel={t("business.dossier.approve_action")} cancelLabel={t("common.cancel")} onCancel={approval.cancel} onConfirm={approval.confirm} />
    </section>
  </PullToRefresh>;
}

