"use client";

import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { classifyFailure, recordGone, referenceCode, refusedForGood } from "@/lib/failure-screen";
import { supportEmail } from "@/lib/support-email";
import { ReceiptShortcutRegistration, receiptNavigationActions, receiptPlace } from "./BusinessReviewShortcuts";
import ReceiptSeenBoundary from "./ReceiptSeenBoundary";
import type { ReceiptDetail } from "@/lib/business-api";

import { useCallback, useEffect, useEffectEvent, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { CircleAlert, Loader2, RotateCcw, StickyNote } from "lucide-react";
import { useTranslation } from "react-i18next";
import { readReviewNote, type BusinessDossier, type ListoGap } from "@/lib/business-dossier";
import { documentFamily } from "@/lib/counterparty-term";
import type { DgiiFields } from "@/lib/business-dgii";
import FiscalDeclarationEditor from "./FiscalDeclarationEditor";
import DossierDetails from "./dossier/DossierDetails";
import useReceiptDocuments from "./dossier/ReceiptDocuments";
import type { ReceiptFraming } from "./dossier/ReceiptSpotlight";
import DossierDocument from "./dossier/DossierDocument";
import ReceiptPartNotice from "./dossier/ReceiptPartNotice";
import { ReceiptPartActions, ReceiptPartConfirmation } from "./dossier/ReceiptPartActions";
import { useDossierMoreActions } from "./dossier/useDossierMoreActions";
import { receiptPartFailure, STALE_PART_WORD } from "@/lib/receipt-part-errors";
import { useReadLanding } from "./dossier/DossierReadFields";
import { DossierStatus } from "./dossier/DossierHeader";
import { DossierBare, type RowEdit } from "./dossier/DossierParts";
import { recordForm } from "./dossier/fiscal-rows";
import { useJumpRows } from "./dossier/jump-rows";
import { readDossier, useNeighborPrefetch, useReadEpoch } from "./dossier/dossier-reads";
import { acceptInBackground, acceptStillOut, forgetBackgroundAccept, useAcceptOut } from "./dossier/background-accepts";
import { clearToastScope } from "./foundation/toasts";
import { recordToastScope, showGone } from "./foundation/toast-outcomes";
import { deletedSince } from "./dossier/deleted-since";
import { useAcceptFailureNotice } from "./dossier/AcceptFailures";
import { receiptTarget, useHeldRows } from "./dossier/held-rows";
import { approvalRefusalGaps, businessTypedNotesAvailable, duplicateRecordId, type BusinessApprovalOptions } from "@/lib/business-api";
import { randomId } from "@/lib/random-id";
import { recordWayBack, settledRecordList, useRecordTray } from "./record-tray";
import { useDossierAnnotations } from "./dossier/useDossierAnnotations";
import { useBusiness, type DossierDetailsCard } from "./BusinessWorkspace";
import { useBusinessCache } from "./read-cache-context";
import { DOCUMENT_REMOVED, RECORD_SAVED, useWorkspaceChanged } from "./workspace-changes";

const DGII_FIELDS = ["dgii-fields"];

/** The dossier to show once a read lands: a write made while it was out is newer, and fiscal typing outlives a new version. */
export function newerDossier(shown: BusinessDossier | null, read: BusinessDossier, editingFiscal: boolean): BusinessDossier {
  if (!shown) return read;
  return shown.version > read.version || (editingFiscal && shown.version !== read.version) ? shown : read;
}
import ReceiptSourcePreview from "./ReceiptSourcePreview";
import { receiptFilePurpose } from "./useReceiptSource";
import { ReceiptDuplicateCompare, useDuplicateCompare } from "./ReceiptDuplicateCompare";
import ReceiptMessages from "./ReceiptMessages";
import ReceiptRecordFacts, { kindWaits, type RowFlash } from "./ReceiptRecordFacts";
import { useAmountsPreview } from "./useAmountsPreview";
import ReceiptFactEditor from "./ReceiptFactEditor";
import ReceiptOwnerChoices, { shownSuggestions, type ChoicePick, type ChoicesView, type ReportChoice } from "./ReceiptOwnerChoices";
import ReceiptRowSave from "./ReceiptRowSave";
import ReceiptReviewDone from "./ReceiptReviewDone";
import { isMontosRow, READ_FACT_ROWS, type ReviewRow } from "./receipt-fact-rows";
import { changesRecord, useReviewAutosave, useReviewRows, type SaveRow } from "./receipt-review-save";
import { dossierProblems, dossierRowLabel, type DossierProblem } from "./dossier-attention";
import ReceiptReviewQuestions from "./ReceiptReviewQuestions";
import ReceiptHistory from "./ReceiptHistory";
import ReceiptDocumentType from "./ReceiptDocumentType";
import { ReceiptMarksMenu, SALE_ROW } from "./ReceiptMarksCard";
import ReceiptReviewFrame, { DossierLoading, useDossierTab, type DossierTabs, type ReceiptReviewFrameProps } from "./ReceiptReviewFrame";
import { DeleteDocumentMenuItem, RestoreDocumentButton, type DeleteDocumentTarget } from "./DocumentDeleteControls";
import ReceiptReviewFooter, { KEY_HINT_CLASS, MenuItem, ReceiptMoreMenu, usePrimaryKeys, type MoreMenuHandle } from "./ReceiptReviewFooter";
import { formatMoney, UNKNOWN_VALUE } from "./business-format";
import { recordsCurrencySchema } from "@/lib/business-reports-api";
import { bandejaReceipts, handTitleFocus } from "./bandeja-order";
import { primaryButtonClass, quietButtonClass, secondaryButtonClass } from "./business-ui";
import { SURFACE_CARD } from "./foundation/surfaces";
import { useShownRecord } from "./useShownRecord";
import { ContentFade } from "./business-skeletons";
import { resolveLanguage } from "@/lib/language-features";
import { OpenRecordMissingReasons } from "./transacciones/RecordMissingReason";

/** The values a form row offers the original message to mark: its own data-match list. */
function rowValues(target: EventTarget): string[] {
  const match = target instanceof Element ? target.closest<HTMLElement>("[data-match]")?.dataset.match : undefined;
  return match ? JSON.parse(match) as string[] : [];
}

type Operation = { kind: "idle" | "approving" } | { kind: "uncertain"; version: number };
type Problem = { text: string; reference?: string; permanent?: boolean; retry?: () => void };
type ApprovalRequest = { next: boolean; acceptGaps?: readonly ListoGap[] };
type ApprovalSend = { next: boolean } & BusinessApprovalOptions;
/** The gap list the owner is reviewing for this draft revision. */
type ApprovalCheck = {
  dossier: BusinessDossier;
  origin: "dossier" | "refusal";
  next: boolean;
  gaps: readonly ListoGap[];
  confirmable: readonly ListoGap[];
};

export function approvalLine(canApprove: boolean, canPrepare: boolean): "prepare_only" | null {
  return !canApprove && canPrepare ? "prepare_only" : null;
}

/** The purchases a read showed on one receipt, what this record covers of its total, and the settle action once the record is recorded. */
export function ReceiptReadPurchases({ dossier, busy, onSettle }: { dossier: BusinessDossier; busy?: boolean; onSettle?: () => void }) {
  const { t, i18n } = useTranslation();
  const purchases = dossier.read_purchases ?? [];
  if (!purchases.length) return null;
  const unrecorded = dossier.unrecorded_purchases ?? purchases.length;
  const recorded = dossier.review_state === "accepted" && dossier.facts.amount.state === "known";
  const currency = dossier.facts.currency.state === "known" ? dossier.facts.currency.value : null;
  const locale = i18n.resolvedLanguage ?? resolveLanguage({});
  const money = (amount: string, own: string | null = currency) => formatMoney(amount, own, locale) || UNKNOWN_VALUE;
  const note = !recorded
    ? t("business.dossier.read_purchases_note", "The read showed more than one purchase. Complete this record with one of them; the rest stay here as evidence.")
    : unrecorded > 0 && dossier.read_total
      ? t("business.dossier.read_remainder", "Recorded {{recorded}} of a total of {{total}}. {{count}} purchases on this receipt are still unrecorded.", { recorded: money(dossier.facts.amount.state === "known" ? dossier.facts.amount.value : "0"), total: money(dossier.read_total), count: unrecorded })
      : unrecorded > 0
        ? t("business.dossier.read_unrecorded", "{{count}} purchases on this receipt are still unrecorded.", { count: unrecorded })
        : t("business.dossier.read_settled", "The rest of this receipt is settled.");
  return (
    <div className={SURFACE_CARD} data-testid="dossier-read-purchases">
      <h3 className="text-[14px] font-medium text-black dark:text-white">{t("business.dossier.read_purchases_title", "Purchases read on this receipt")}</h3>
      <p className="mb-3 mt-1 text-[13px] text-black/55 dark:text-white/55" data-testid="dossier-read-remainder">{note}</p>
      <ul className="divide-y divide-black/[0.05] dark:divide-white/[0.05]">
        {purchases.map((purchase) => (
          <li key={purchase.index} className="flex items-baseline justify-between gap-3 py-2 text-[14px]">
            <span className="min-w-0 truncate text-black/80 dark:text-white/80">{purchase.merchant ?? t("business.dossier.read_purchase", "Purchase {{index}}", { index: purchase.index })}{purchase.occurred_on ? ` · ${purchase.occurred_on}` : ""}</span>
            <span className="cuadrao-amount shrink-0 tabular-nums text-black dark:text-white">{purchase.amount ? money(purchase.amount, purchase.currency) : t("business.dossier.unknown_amount", "Amount unknown")}</span>
          </li>
        ))}
      </ul>
      {recorded && unrecorded > 0 && onSettle ? <button type="button" data-testid="dossier-settle-remainder" className={`${secondaryButtonClass} mt-3`} disabled={busy} onClick={onSettle}>{t("business.dossier.settle_remainder", "The rest is already handled")}</button> : null}
    </div>
  );
}

type DossierReviewProps = { detailsCard?: DossierDetailsCard; draftId: string; readLanded?: boolean; onUnprepared?: () => void; receipt?: Pick<ReceiptDetail, "id" | "activity"> & { draftVersion: number }; notice?: ReactNode };

/** The dossier of a record opened by its draft, which owns the record's open tab. */
export default function ReceiptDossierReview(props: DossierReviewProps) {
  return <DossierReview {...props} tabs={useDossierTab(props.detailsCard)} />;
}

/** A receipt's reading view supplies the frame while no prepared record has
 * landed. The dossier controller owns the file, jump card and confirmation
 * through that transition. */
export type ReadingView = {
  target: DeleteDocumentTarget | null;
  frame: (deletion: ReturnType<typeof useDossierMoreActions>["deletion"], jump: ReturnType<typeof useJumpRows>, notices: ReactNode, framing: ReceiptFraming) => {
    frame: ReceiptReviewFrameProps;
    moves: ReturnType<typeof receiptNavigationActions>;
    seen?: ReactNode;
  };
};

/** The one record controller, through reading and review. */
export function DossierReview({ detailsCard, draftId: preparedDraftId, loadingReceiptId, onUnprepared, receipt: upload, notice, readLanded, reading, tabs: { tab, picked, setTab } }: Omit<DossierReviewProps, "draftId"> & { draftId: string | null; loadingReceiptId?: string; tabs: DossierTabs; reading?: ReadingView }) {
  const draftId = preparedDraftId ?? "";
  const { t } = useTranslation();
  const primaryKeys = usePrimaryKeys();
  const { source, records, openPanel, guardPanel, panel, panelNow, chosen, savedPart } = useBusiness();
  const changed = useWorkspaceChanged();
  const origin = panel?.kind === "receipt" || panel?.kind === "draft" ? panel : null;
  const reviewList = origin?.reviewList;
  const receiptIds = reviewList?.receiptIds ?? [];
  const cache = useBusinessCache(source);
  const [dossier, setDossier] = useState<BusinessDossier | null>(() => preparedDraftId ? cache.kept<BusinessDossier>(["dossier", preparedDraftId]) ?? null : null);
  if (dossier && dossier.draft_id !== draftId) setDossier(null);
  // A read's page belongs to the upload, before the reader can say how many documents it holds.
  // An already-read list opened directly still starts at its first listed page.
  const firstPage = reading ? 1 : dossier?.document_list ? dossier.document_list.documents[0]?.page ?? 1 : null;
  const [documentPage, setDocumentPage] = useState<number | null>(firstPage);
  if (documentPage === null && firstPage !== null) setDocumentPage(firstPage);
  const framing = { page: documentPage ?? firstPage ?? 1, onPage: setDocumentPage };
  const documentListFrame = useReceiptDocuments(dossier, framing);
  const toastScope = dossier ? recordToastScope(dossier.draft_id, dossier.version) : null;
  useEffect(() => () => { if (toastScope) clearToastScope(toastScope); }, [toastScope]);
  useEffect(() => { if (dossier) cache.put(["dossier", dossier.draft_id], dossier); }, [cache, dossier]);
  const landing = useReadLanding(readLanded ? dossier?.draft_id ?? null : null);
  const canDelete = dossier?.delete_available === true && !!source.deleteDocument &&
    (Boolean(dossier.document_list) || chosen?.capabilities.includes("approve") === true);
  const title = dossier?.title ?? t("business.document_delete.unnamed");
  const files = dossier?.supporting_files ?? [];
  const attachments = dossier?.sources.filter(item => item.kind === "attachment").filter(item => dossier.retained_source_ids.includes(item.id) && !files.some(file => file.source_id === item.id)) ?? [];
  const original = attachments.find(item => item.connection_id === dossier?.original_connection_id);
  const [unavailable, setUnavailable] = useState(false);
  const [operation, setOperation] = useState<Operation>({ kind: "idle" });
  const [problem, setProblem] = useState<Problem | null>(null);
  const [fields, setFields] = useState<DgiiFields | null>(() => cache.kept<DgiiFields>(DGII_FIELDS) ?? null);
  const [fieldsFailed, setFieldsFailed] = useState(false);
  const [fieldsAttempt, setFieldsAttempt] = useState(0);
  const tray = useRecordTray();
  const [pickedFile, pickFile] = useState<string | null | undefined>(detailsCard === "support" ? undefined : null);
  const [pageFile, setPageFile] = useState(pickedFile);
  if (pageFile !== pickedFile) {
    setPageFile(pickedFile);
    setDocumentPage(1);
  }
  const [entry, setEntry] = useState({ panel, visit: 0 });
  if (entry.panel !== panel) {
    const settledList = settledRecordList(entry.panel, panel);
    setEntry({ panel, visit: entry.visit + (settledList ? 0 : 1) });
    if (!settledList && detailsCard === "support") pickFile(undefined);
  }
  const [flash, setFlash] = useState<RowFlash | null>(null);
  const [checking, setChecking] = useState<"refresh" | "keep_edits" | null>(null);
  const [noteDirty, setNoteDirty] = useState(false);
  const [settling, setSettling] = useState(false);
  const [duplicateBusy, setDuplicateBusy] = useState(false);
  const duplicateCompare = useDuplicateCompare(dossier);
  const [advancing, setAdvancing] = useState(false);
  const [finished, setFinished] = useState(false);
  const [fiscalBusy, setFiscalBusy] = useState(false);
  const [fiscalDirty, setFiscalDirty] = useState(false);
  const pendingFiscalEdits = useRef(false);
  const trackFiscalEdits = useCallback((dirty: boolean) => {
    pendingFiscalEdits.current = dirty;
    setFiscalDirty(dirty);
  }, []);
  const [duplicate, setDuplicate] = useState<{ recordId: string | null } | null>(null);
  const [highlight, setHighlight] = useState<string[]>([]);
  const [approvalCheck, setApprovalCheck] = useState<ApprovalCheck | null>(null);
  const acceptButton = useRef<HTMLButtonElement>(null);
  const more = useRef<MoreMenuHandle>(null);
  const restoreAcceptFocus = useRef(false);
  useEffect(() => {
    if (!approvalCheck && !checking && restoreAcceptFocus.current) {
      restoreAcceptFocus.current = false;
      acceptButton.current?.focus();
    }
  }, [approvalCheck, checking]);
  const [leaving, setLeaving] = useState<{ proceed: () => void } | null>(null);
  const releaseGuard = useRef<(() => void) | null>(null);
  const inFlight = useRef(false);
  // Reuse the key only when the approval request is the same.
  const approvalKey = useRef<{ body: string; key: string } | null>(null);

  const shown = useShownRecord(draftId);
  // A draft that is gone closes onto its list, so a dead link never leaves a panel whose Reintentar cannot work.
  const dropGone = (close: boolean) => {
    cache.forget(["dossier", draftId]);
    changed(DOCUMENT_REMOVED);
    if (!close) return;
    releaseGuard.current?.();
    openPanel({ kind: recordWayBack(origin).list });
  };
  const gone = (answer: Parameters<typeof showGone>[2]) => {
    const current = shown(draftId);
    dropGone(current);
    if (current) showGone(t, "document", answer);
  };
  const [readAttempt, retryDossier] = useState(0);
  const dossierReadOwed = useRef<string | null>(null);
  useEffect(() => {
    if (!preparedDraftId || dossierReadOwed.current !== preparedDraftId) return;
    dossierReadOwed.current = null;
    retryDossier(value => value + 1);
  }, [preparedDraftId, records.listChecks]);
  // A quiet reread can fail without withdrawing the view the person holds.
  const loadFailed = (error: unknown, quiet = false) => {
    if (recordGone(error)) return gone({ error });
    cache.forget(["dossier", draftId]);
    const { code } = (error ?? {}) as { code?: string };
    const kind = classifyFailure(error);
    const refused = kind === "session_ended" || kind === "closed" || kind === "removed" || kind === "business_closed" || code === "permission_denied" || refusedForGood(error);
    if (quiet && !refused && preparedDraftId && (dossier || reading)) {
      dossierReadOwed.current = preparedDraftId;
      return;
    }
    setProblem({ text: refused ? t("business.dossier.unavailable", "This record isn't available with your current access.") : t("common.refresh_failed", "We couldn't update."), reference: referenceCode(error), permanent: refusedForGood(error) });
    setUnavailable(refused);
    setDossier(null);
  };
  const onLoadFailed = useEffectEvent((error: unknown) => loadFailed(error, true));
  const epoch = useReadEpoch();
  const partVersion = savedPart?.draft_id === draftId ? savedPart.version : undefined;
  // An open joins a read of this record already out, as when a prefetch of it has not answered yet.
  const read = useEffectEvent(() => readDossier(source, draftId, epoch));
  useEffect(() => {
    if (!preparedDraftId) return;
    dossierReadOwed.current = null;
    let cancelled = false;
    read().then((next) => { if (!cancelled) setDossier((shown) => newerDossier(shown, next, pendingFiscalEdits.current)); }).catch((error: unknown) => {
      if (cancelled) return;
      if ((error as { code?: string }).code === "draft_not_prepared") {
        if (onUnprepared) onUnprepared();
        else setProblem({ text: t("business.dossier.missing_draft", "The prepared record isn't available yet. Check the current receipt before continuing.") });
      } else {
        onLoadFailed(error);
      }
    });
    return () => { cancelled = true; };
  }, [preparedDraftId, onUnprepared, partVersion, source, t, readAttempt]);

  const hasDraft = preparedDraftId !== null;
  useEffect(() => {
    if (!hasDraft) return;
    let live = true;
    const keep = cache.begin<DgiiFields>(DGII_FIELDS);
    source.dgiiFields().then((value) => { keep(value); if (live) { setFields(value); setFieldsFailed(false); } }).catch(() => { if (live) setFieldsFailed(true); });
    return () => { live = false; };
  }, [hasDraft, fieldsAttempt, source, cache]);

  const rowName = (row: SaveRow) => dossierRowLabel(t, row, dossier);
  const autosave = useReviewAutosave({
    source, draftId, dossier, fields, label: rowName,
    onSaved: (next) => { setDossier(next); changed(RECORD_SAVED); },
    onLost: (error) => {
      setProblem({ text: t("business.dossier.unavailable"), reference: referenceCode(error), permanent: refusedForGood(error) });
      cache.forget(["dossier", draftId]);
      setDossier(null);
      setUnavailable(true);
    },
    onGone: gone,
  });

  const rows = useReviewRows({ dossier, autosave });
  const amountsPreview = useAmountsPreview(dossier, rows.rows, source.previewAmounts);
  const dirty = rows.unsaved.length > 0;
  const editing = dirty || fiscalDirty || noteDirty;
  const [annotationBusy, setAnnotationBusy] = useState(false);
  const refreshing = checking === "refresh";

  // An approval Aceptar y siguiente sent from this record is still out: nothing here may accept or edit it again, so
  // every write's guard below includes it.
  const acceptOut = useAcceptOut(draftId);
  const busy = annotationBusy || duplicateBusy || autosave.busy || refreshing || operation.kind === "approving" || acceptOut;
  const moreActions = useDossierMoreActions({
    dossier, busy: busy || editing || fiscalBusy, onChanged: setDossier, onProblem: setProblem, initialPreview: origin?.confirmDelete === true,
    onNoteUnavailable: () => { setUnavailable(true); setDossier(null); },
    onNoteSaved: (saved) => { setDossier(saved); setUnavailable(false); changed(["lists", "notes", "record"]); },
    target: canDelete && dossier ? {
      id: draftId,
      name: title,
      merchant: dossier.facts.counterparty.value,
      family: documentFamily(dossier.document_type),
      date: dossier.facts.occurred_on.value,
      amount: dossier.facts.amount.value,
      currency: dossier.facts.currency.value,
      filename: dossier.origin?.filename ?? null,
      partCount: dossier.parts?.length,
      state: dossier.bandeja_group?.label ? t(`business.bandeja.label.${dossier.bandeja_group.label}`) : null,
      accepted: dossier.review_state === "accepted",
      receipt: original ? { id: original.connection_id, preview_media_type: original.preview_media_type } : undefined,
    } : dossier ? null : reading?.target ?? null,
  });
  const {
    deletion, parts: partActions, marks, markBusy, typeConfirmation, confirmRetype, scopeReady,
    captureOpen, setCaptureOpen, captureRetained, capturePending, captureDialog, startNote,
  } = moreActions;
  const holdsEdits = editing || captureRetained;
  const annotationBlocked = markBusy || dirty || fiscalDirty || fiscalBusy || autosave.busy || autosave.failed || duplicateBusy || checking !== null || capturePending || captureOpen || settling || deletion.busy || operation.kind !== "idle" || acceptOut;
  const annotations = useDossierAnnotations(dossier, annotationBlocked, setAnnotationBusy, setDossier, loadFailed,
    error => setProblem({ text: t("business.dossier.supporting.restore_error"), reference: referenceCode(error) }));
  const jumpList = useJumpRows(receiptIds);
  const heldRows = useHeldRows();
  // A created document has a row and a seen cursor of its own, never the shared upload's.
  const childRow = dossier?.document_origin ? heldRows().get(draftId) : undefined;
  const receipt = upload ?? (dossier?.document_origin || dossier?.document_list && receiptIds.includes(draftId)
    ? { id: draftId, activity: childRow?.activity, draftVersion: childRow?.bandeja_group?.version ?? dossier.version }
    : undefined);
  useNeighborPrefetch(receipt?.id, receiptIds, dossier !== null);
  // Open, this record's own dossier says where it stands, so the line about its approval goes.
  useEffect(() => { if (preparedDraftId) forgetBackgroundAccept(preparedDraftId); }, [preparedDraftId, acceptOut]);
  const acceptFailures = useAcceptFailureNotice(preparedDraftId);

  const receiptId = receipt?.id;
  useEffect(() => {
    if (!holdsEdits && !annotationBusy) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    const release = guardPanel((next, proceed) => {
      const same = next.kind === "draft" ? next.draftId === draftId : next.kind === "receipt" && next.receiptId === receiptId;
      if (annotationBusy) return;
      if (same) proceed();
      else setLeaving({ proceed });
    });
    releaseGuard.current = release;
    return () => { window.removeEventListener("beforeunload", warn); release(); };
  }, [annotationBusy, draftId, guardPanel, holdsEdits, receiptId]);

  const settle = async () => {
    if (!dossier || settling || inFlight.current) return;
    setSettling(true);
    setProblem(null);
    try {
      setDossier(await source.settleRemainder(draftId, dossier.version, randomId()));
      changed(RECORD_SAVED);
    } catch (error) {
      setProblem({ text: t("business.dossier.settle_failed", "The rest could not be marked as handled. Check the current record before trying again."), reference: referenceCode(error) });
    } finally {
      setSettling(false);
    }
  };

  const [readingAgain, setReadingAgain] = useState(false);
  const readAgain = async (receiptId: string) => {
    const asked = draftId;
    setReadingAgain(true);
    setProblem(null);
    try {
      await source.prepareReceipt(receiptId);
      changed(RECORD_SAVED);
      const next = await source.dossier(asked);
      if (shown(asked)) setDossier(next);
    } catch (error) {
      if (shown(asked)) setProblem({ text: t("business.review.prepare_failed"), reference: referenceCode(error) });
    } finally {
      setReadingAgain(false);
    }
  };
  const refresh = async ({ keepEdits = false } = {}) => {
    const asked = draftId;
    setChecking(keepEdits ? "keep_edits" : "refresh");
    try {
      const next = await source.dossier(draftId);
      if (!shown(asked)) return;
      if (keepEdits) {
        // A new version remounts the fiscal form. Keep any input started during the read.
        if (pendingFiscalEdits.current) return;
        setDossier((current) => current === dossier ? next : current);
        return next;
      }
      setDossier(next);
      setUnavailable(false);
      if (operation.kind !== "uncertain") { setProblem(null); setDuplicate(null); rows.clear(); }
      else if (next.approval_result?.status === "recorded" || next.approval_result?.status === "failed") { setOperation({ kind: "idle" }); rows.clear(); setProblem(null); }
    } catch (error) {
      if (shown(asked) && !keepEdits) loadFailed(error);
    } finally { setChecking(null); }
  };

  // The approval answered while its record was open again: the record shows what the server now says.
  const acceptWasOut = useRef(acceptOut);
  const acceptAnswered = useEffectEvent(() => { void refresh(); });
  useEffect(() => {
    if (acceptWasOut.current && !acceptOut) acceptAnswered();
    acceptWasOut.current = acceptOut;
  }, [acceptOut]);

  const approvalHeld = () => !dossier?.approval_action || annotationBusy || inFlight.current || duplicateBusy || fiscalBusy || holdsEdits || autosave.busy || autosave.failed || operation.kind !== "idle" || acceptOut;
  const approvalBody = (request: ApprovalSend, current: BusinessDossier) => {
    const approval = current.approval_action!;
    const options = { acceptGaps: request.acceptGaps, suggestions: request.suggestions };
    return { approval, options, body: JSON.stringify({ draftId, version: current.version, action: approval, ...options }) };
  };

  const approveRecord = async (request: ApprovalSend): Promise<BusinessDossier | null> => {
    if (!dossier || approvalHeld()) return null;
    inFlight.current = true;
    setOperation({ kind: "approving" });
    setProblem(null);
    setDuplicate(null);
    try {
      const previous = approvalKey.current;
      const { approval, options, body } = approvalBody(request, dossier);
      const sent = previous?.body === body ? previous : { body, key: randomId() };
      approvalKey.current = sent;
      const next = await source.approveDraft(draftId, dossier.version, sent.key, approval, options);
      setDossier(next);
      setOperation(next.approval_result?.status === "outcome_unknown" ? { kind: "uncertain", version: dossier.version } : { kind: "idle" });
      changed(RECORD_SAVED);
      return next;
    } catch (error) {
      const deleted = await deletedSince(source, draftId, error);
      if (deleted) { gone(deleted); return null; }
      const { code, status } = error as { code?: string; status?: number };
      const refusedGaps = approvalRefusalGaps(error);
      const reference = referenceCode(error);
      if (receiptPartFailure(error) === STALE_PART_WORD || code === "suggestion_stale") {
        setOperation({ kind: "idle" });
        setProblem({ text: t("business.dossier.stale", "This record changed. Open the current revision and review it before taking another action."), reference });
        setDossier(null);
        changed(["record", "lists"]);
      } else if (status === 401 || status === 403 || status === 404 || code === "permission_denied") {
        setOperation({ kind: "idle" });
        setProblem({ text: t("business.dossier.unavailable", "This record isn't available with your current access."), reference });
        setDossier(null);
        setUnavailable(true);
      } else if (code === "duplicate_comprobante") {
        setOperation({ kind: "idle" });
        setDuplicate({ recordId: duplicateRecordId(error) });
      } else if (refusedGaps) {
        approvalKey.current = null;
        setOperation({ kind: "idle" });
        setApprovalCheck({ dossier, origin: "refusal", next: request.next, ...refusedGaps });
      } else if (status && status >= 400 && status < 500) {
        setOperation({ kind: "idle" });
        setProblem({ text: t(`business.dgii.error.${code}`, "") || t(`business.dossier.blocker.${code}`, "") || t("business.dossier.refused", "This action could not be completed. Check the current record before trying again."), reference });
      } else {
        setOperation({ kind: "uncertain", version: dossier.version });
        setProblem({ text: t("business.dossier.outcome_unknown", "The action's outcome isn't known yet. Check the saved status before taking another action."), reference });
      }
      return null;
    } finally { inFlight.current = false; }
  };

  const pageOpen = useRef(true);
  useEffect(() => {
    pageOpen.current = true;
    return () => { pageOpen.current = false; };
  }, []);

  const isSibling = (id: string) => Boolean(dossier?.document_origin?.siblings.some(row => row.draft_id === id));
  const targetFor = (id: string, sibling = isSibling(id), held = heldRows()) => receiptTarget(id,
    sibling ? { receipt_id: null, draft_id: id } : held.get(id));
  const openReceipt = (id: string, sibling?: boolean) => {
    handTitleFocus(id);
    const run = reviewList?.receiptIds.includes(id) ? reviewList : undefined;
    openPanel({ ...targetFor(id, sibling), ...(origin?.list || sibling ? { list: origin?.list ?? "inbox" } : {}), ...(run && { reviewList: run }) });
  };

  /**
   * The receipt row after this one in the list on screen that still waits: in the Bandeja the change check keeps, not
   * an email's own document, and not being accepted from here or accepted before the change check says so.
   */
  const nextWaiting = (): string | null => {
    if (!receipt || !reviewList) return null;
    const held = heldRows();
    const waiting = records.inbox ? new Set(bandejaReceipts(records.inbox).map((item) => item.id)) : null;
    const originalStillListed = reviewList.replacing && waiting?.has(reviewList.replacing);
    const after = reviewList.receiptIds.slice(reviewList.receiptIds.indexOf(receipt.id) + 1);
    return after.find(id => {
      const row = held.get(id);
      // The create answer names drafts before the next check can list them. A later list still owns which rows wait.
      const unseenSibling = !row && isSibling(id) && (reviewList.scope === "batch" || originalStillListed);
      if (!(waiting ? waiting.has(id) || unseenSibling : !row?.email_original)) return false;
      const target = targetFor(id, undefined, held);
      const draft = target.kind === "draft" ? target.draftId : row?.bandeja_group?.draft_id;
      return !acceptStillOut(draft) && !(draft && cache.kept<BusinessDossier>(["dossier", draft])?.review_state === "accepted");
    }) ?? null;
  };

  const approveAndNext = async (request: ApprovalSend) => {
    // Only a record opened from a list moves on: the list is where the next one comes from.
    if (!receipt || !reviewList || !dossier || approvalHeld()) return;
    const next = nextWaiting();
    if (next) {
      // The next record opens now; the approval finishes on its own, and the lists show what the server answers.
      const { approval, options } = approvalBody(request, dossier);
      const version = dossier.version;
      acceptInBackground({ draftId, receiptId: dossier.document_origin ? null : receipt.id, title }, () => source.approveDraft(draftId, version, randomId(), approval, options), (recorded, goneHere) => {
        if (goneHere) {
          const now = panelNow();
          return dropGone(now.kind === "receipt" ? now.receiptId === next : now.kind === "draft" && now.draftId === next);
        }
        changed(RECORD_SAVED);
        if (recorded) cache.put(["dossier", draftId], recorded);
      }, (error) => deletedSince(source, draftId, error), t);
      openReceipt(next);
      return;
    }
    setAdvancing(true);
    try {
      const approved = await approveRecord(request);
      if (approved?.approval_result?.status !== "recorded" || !pageOpen.current) return;
      if (records.inbox && !bandejaReceipts(records.inbox).some((item) => item.id !== receipt.id)) setFinished(true);
      else openPanel(recordWayBack(origin).target);
    } finally {
      setAdvancing(false);
    }
  };

  const captureRecovery = businessTypedNotesAvailable(records.workspace) && captureRetained && !captureOpen ? <button type="button" className={`${secondaryButtonClass} mb-4`} disabled={dirty || fiscalDirty || noteDirty} onClick={() => setCaptureOpen(true)}>{capturePending ? t("business.capture.reopen", "Reopen unconfirmed note") : t("business.capture.reopen_retained", "Reopen retained note")}</button> : null;
  const leavingDialog = leaving ? <ConfirmDialog
    isOpen
    tone="primary"
    title={t("business.settings.profile_discard_title", "Discard your changes?")}
    description={t("business.settings.profile_discard_detail", "Changes in this section haven't been saved.")}
    confirmLabel={t("business.settings.profile_discard", "Discard changes")}
    cancelLabel={t("business.settings.profile_keep_editing", "Keep editing")}
    onCancel={() => {
      setLeaving(null);
      requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-tab-panel="${tab}"] :is([data-row-open] :is(input, select), [data-testid="dossier-note"] textarea)`)?.focus());
    }}
    onConfirm={() => { releaseGuard.current?.(); setLeaving(null); leaving.proceed(); }}
  /> : null;
  if (unavailable || !dossier && problem) return (<><DossierBare>
    {captureRecovery}
    <section className={SURFACE_CARD} data-testid="receipt-load-error">
      <p role="alert" className="flex items-start gap-2 text-[15px] leading-[22px] text-[#9e2f39] dark:text-[#ec9aa0]"><CircleAlert className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />{problem?.text ?? t("business.dossier.unavailable", "This record isn't available with your current access.")}</p>
      {problem?.permanent ? <p>{t("auth.business_unavailable.body", { supportEmail })}</p> : null}
      {problem?.reference ? <div className="mt-1 text-[#9e2f39] dark:text-[#ec9aa0]"><ReferenceCode reference={problem.reference} /></div> : null}
      {!problem?.permanent ? <button type="button" disabled={checking !== null} onClick={() => void refresh()} className={`${secondaryButtonClass} mt-4`}>{t("common.retry", "Retry")}</button> : null}
    </section></DossierBare>{captureDialog}{leavingDialog}</>
  );
  if (!dossier && reading) {
    const view = reading.frame(deletion, jumpList, acceptFailures, framing);
    return <><ContentFade><>
      <ReceiptShortcutRegistration actions={view.moves} />
      <ReceiptReviewFrame {...view.frame} />
      {deletion.dialog}
      {view.seen}
    </></ContentFade>{captureDialog}{leavingDialog}</>;
  }
  if (!dossier) return <><DossierLoading recordId={loadingReceiptId ?? upload?.id ?? draftId} back={recordWayBack(origin)} picked={picked} onTab={setTab}>{captureRecovery}</DossierLoading>{captureDialog}{leavingDialog}</>;
  if (finished) return <DossierBare><ReceiptReviewDone onBack={() => openPanel({ kind: "inbox" })} /></DossierBare>;

  const accounts = dossier.accounts;
  const approval = dossier.approval_result?.status === "recorded" ? dossier.approval_result : null;
  const recorded = dossier.review_state === "accepted";
  // The server names the approve action; without one there is nothing this screen may approve.
  const supportedKind = Boolean(dossier.approval_action);
  const settled = !dossier.deleted && !annotationBusy && !duplicateBusy && !capturePending && !captureOpen && !fiscalBusy && !markBusy && !settling && !deletion.busy && operation.kind === "idle" && dossier.approval_result?.status !== "outcome_unknown";
  const mutable = settled && !fiscalDirty && !refreshing && !acceptOut;
  const canPrepare = dossier.capabilities.includes("prepare");
  const canApprove = dossier.capabilities.includes("approve");
  const line = approvalLine(canApprove, canPrepare);
  const viewableFiles = annotations.readFile ? files.filter(file => dossier.retained_source_ids.includes(file.source_id) && receiptFilePurpose(chosen, file.preview_media_type)) : [];
  const viewed = pickedFile === undefined ? viewableFiles[0] : viewableFiles.find(file => file.source_id === pickedFile);
  const saveHolds = autosave.busy || autosave.failed || holdsEdits;
  const reviewing = dossier.review_state === "open" && !dossier.deleted;
  const canReviewApproval = reviewing && mutable && !saveHolds && checking === null;
  const approvable = supportedKind && dossier.approval_available;
  // Two joined files have one read. The file that carries it says how it stands until it is the record's,
  // and until then nothing accepts the record: no button and no shortcut.
  const newPart = dossier.parts?.find(part => part.read_state !== "read");
  const canRequestApproval = canReviewApproval && !newPart && (approvable || Boolean(dossier.listo_gaps?.length));
  const problems = dossierProblems(dossier, t);
  /** A problem's way to its fix: Parece repetido opens Comparar; a wrong type opens Más on Venta where the form draws no Tipo row; any other switches to its tab and washes its row. */
  const goProblem = (problem: Pick<DossierProblem, "tab" | "row" | "compare">) => {
    // Comparar waits while the form holds an edit: the compare view could neither save nor drop it.
    if (problem.compare) { if (!(busy || holdsEdits || capturePending || captureOpen)) duplicateCompare.open(problem.compare); return; }
    if (problem.row === "document_type" && !kindWaits(dossier)) { more.current?.open(SALE_ROW); return; }
    setTab(problem.tab);
    if (problem.row) setFlash((current) => ({ row: problem.row as ReviewRow, n: (current?.n ?? 0) + 1 }));
  };

  // A sale answers its 607 here. Approval needs no 606 data, so a recorded purchase keeps these choices. A purchase the 606 never lists has none.
  const sale = recordForm(dossier) === "607";
  const answersEditable = sale ? dossier.payment_split_editable === true : dossier.declaration_editable === true;
  const showsChoices = sale || (!dossier.sin_comprobante && !dossier.kept_off_606 && (answersEditable || dossier.dgii?.form === "606"));
  const choicesView: ChoicesView | null = showsChoices ? { dossier, fields, failed: fieldsFailed, readOnly: !answersEditable } : null;
  const approve = ({ next, acceptGaps }: ApprovalRequest) => {
    const request = { next, acceptGaps, suggestions: choicesView ? shownSuggestions(choicesView) : undefined };
    if (next) void approveAndNext(request);
    else void approveRecord(request);
  };
  const requestApproval = (next = false) => {
    if (!canApprove || !canRequestApproval) return;
    const gaps = dossier.listo_gaps ?? [];
    if (gaps.length) setApprovalCheck({ dossier, origin: "dossier", next, gaps, confirmable: dossier.confirmable ?? [] });
    else approve({ next });
  };
  // The next record opens under the pointer in the frame of the click, so a double click's second click would accept a
  // record the person never saw. Only the first click of a run accepts.
  const acceptClick = (event: MouseEvent, accept: () => void) => { if (event.detail <= 1) accept(); };
  const currentCheck = approvalCheck?.dossier === dossier && canApprove && canReviewApproval ? approvalCheck : null;
  const everyGapConfirmable = currentCheck?.gaps.every((gap) => currentCheck.confirmable.includes(gap));
  const canAcceptGaps = approvable && everyGapConfirmable;
  const closeApprovalCheck = (restoreFocus = false) => {
    restoreAcceptFocus.current = restoreFocus;
    setApprovalCheck(null);
    // The standing can change without a new draft version, such as when a sender is verified.
    if (currentCheck && (currentCheck.origin === "refusal" || !canAcceptGaps)) return refresh({ keepEdits: true });
    return dossier;
  };
  const confirmApproval = (check: ApprovalCheck) => {
    setApprovalCheck(null);
    if (canAcceptGaps && currentCheck === check) approve({ next: check.next, acceptGaps: check.gaps });
  };
  const unsavedNames = [...rows.unsaved.map(rowName), ...(fiscalDirty ? [t("business.dossier.tab.fiscal")] : []), ...(noteDirty ? [t("business.dossier.note.title")] : []), ...(captureRetained ? [t("business.capture.text", "Original note")] : [])];
  const reason = unsavedNames.length ? t("business.dossier.placeholder.save_first", { fields: unsavedNames.join(", "), defaultValue: "Save or cancel {{fields}} to approve." })
    : autosave.failed && !busy ? t("business.dossier.blocker_unsaved", "A change didn't save. Save it again to approve.")
    : null;
  const reviewNote = readReviewNote(dossier.review_note);
  const reasonId = `approve-reason-${dossier.draft_id}`;
  const approvalLabel = t("business.dossier.approve_action");

  const canMove = settled && !autosave.busy && !advancing && !settling;
  const moves = canMove && receipt ? receiptNavigationActions(receipt.id, receiptIds, openReceipt) : {};
  const position = receipt ? receiptPlace(receipt.id, receiptIds) : null;
  const place = position ? { ...position, previous: moves.previous, next: moves.next } : null;
  const jump = position ? { title: origin?.list === "transactions" ? t("business.nav.transactions", "Transactions") : t("business.nav.inbox", "Inbox"), rows: jumpList.rows, onOpen: jumpList.load, onPick: canMove ? openReceipt : () => {} } : null;
  const originalFile = original ? { id: original.connection_id, filename: dossier.origin?.filename ?? null, preview_media_type: original.preview_media_type, channel: dossier.origin?.channel, email_delivery_ids: original.email_delivery_ids } : null;
  const seen = receipt ? <ReceiptSeenBoundary receipt={receipt} hydrated={dossier.draft_id === draftId && dossier.version === receipt.draftVersion} /> : null;
  if (dossier.document_list && documentListFrame) return <><ContentFade><>
    {!dossier.document_list.converted ? <ReceiptShortcutRegistration actions={moves} /> : null}
    <ReceiptReviewFrame {...documentListFrame({ file: originalFile, place, jump, onDelete: canDelete ? deletion.ask : undefined,
      confirmBar: deletion.confirmBar, blocked: busy || deletion.busy, refresh: () => void refresh() })} />
    {deletion.dialog}
    {seen}
  </></ContentFade>{captureDialog}{leavingDialog}</>;
  // "Aceptar y siguiente" needs a next one: the last document of a run, and a record opened with no list, have the one verb.
  const hasNext = position !== null && position.index < position.total;
  // Accepting the last of a run leaves the run; with no list there is nowhere to move on to, so the record stays open.
  const leavesRun = Boolean(receipt && reviewList);
  const fiscalFacts = dossier.facts.fiscal;
  const fiscalEdit: Record<"rnc" | "fiscal_number" | "itbis", { name: "rnc" | "ncf" | "itbis"; value: string }> = {
    rnc: { name: "rnc", value: fiscalFacts?.rnc.value ?? "" },
    fiscal_number: { name: "ncf", value: fiscalFacts?.ecf.value ?? fiscalFacts?.ncf.value ?? "" },
    itbis: { name: "itbis", value: fiscalFacts?.itbis.value ?? "" },
  };
  const mayEdit = (row: ReviewRow) => {
    if (row === "category" || row === "payment_method" || row === "income_type" || row === "sale_payment") return answersEditable;
    return dossier.editable_fields?.includes(row) === true && (row !== "document_type" || dossier.document_type_editable === true)
      && (!isMontosRow(row) || Boolean(source.reviewMontos));
  };
  const rowEdit = (row: ReviewRow, editor?: ReactNode): RowEdit => {
    const open = rows.rows[row];
    const edit = open?.edit;
    const facts = edit?.change.write === "facts" ? edit.change.facts : edit?.change.write === "montos" ? { net_amount: edit.change.montos.net_amount, legal_tip: edit.change.montos.legal_tip, discount: edit.change.montos.discount } : row === "net_amount" && dossier.net_amount?.amount != null ? { net_amount: { state: "known" as const, value: dossier.net_amount.amount } } : {};
    const fiscal = row === "rnc" || row === "fiscal_number" || row === "itbis" ? fiscalEdit[row] : null;
    const typed = edit?.change.write === "fiscal" && fiscal ? edit.change.fiscal[fiscal.name] ?? "" : fiscal?.value;
    const save = autosave.saves[row];
    const saving = save?.state === "saving";
    return {
      open: Boolean(open),
      saving,
      locked: save?.state === "failed" && save.kind === "lost",
      onOpen: mayEdit(row) && mutable ? () => rows.open(row) : undefined,
      disabled: !mayEdit(row) || !mutable,
      onSave: () => { if (!mayEdit(row) || !mutable) return; if (edit?.change.write === "type" && !saving && changesRecord(dossier, edit.change)) void confirmRetype().then((go) => { if (go) rows.save(row); }); else rows.save(row); },
      onCancel: () => rows.cancel(row),
      editor: editor ?? (
        <ReceiptFactEditor
          field={row}
          tried={open?.tried === true}
          facts={dossier.facts}
          patch={facts}
          fiscal={typed}
          documentType={edit?.change.write === "type" ? edit.change.documentType : dossier.document_type}
          uploadYear={dossier.upload_year ?? null}
          yearSuggestion={dossier.year_suggestion ?? null}
          accounts={accounts}
          disabled={!mutable || saving}
          onChange={(patch, invalid) => rows.hold(row, { change: isMontosRow(row) ? { write: "montos", montos: { [row]: patch[row] } } : { write: "facts", facts: { ...facts, ...patch } }, invalid: row === "amount" && !patch.amount ? edit?.invalid ?? false : invalid })}
          onFiscalChange={(value, invalid) => { if (fiscal) rows.hold(row, { change: { write: "fiscal", fiscal: { [fiscal.name]: value || null } }, invalid }); }}
          onDocumentTypeChange={(documentType) => rows.hold(row, { change: { write: "type", documentType }, invalid: false })}
        />
      ),
    };
  };
  // A pick saves at once, so its row never opens: a failed save keeps its own way back.
  const choicePick = (choice: ReportChoice): ChoicePick => ({
    onPick: (value) => void autosave.save(choice, choice === "income_type" ? { write: "income_type", incomeType: value } : choice === "sale_payment" ? { write: "sale_payment", form: value } : { write: "purchase", purchase: { [choice]: value } }),
    saving: autosave.saves[choice]?.state === "saving",
    disabled: !mayEdit(choice) || !mutable,
  });
  const failedSave = (row: ReviewRow) => { const save = autosave.saves[row]; return save?.state === "failed" ? save : undefined; };
  const rowNote = (row: ReviewRow) => <ReceiptRowSave save={failedSave(row)} onRetry={() => rows.retry(row)} />;
  const choiceNote = (choice: ReportChoice) => <ReceiptRowSave save={failedSave(choice)} onRetry={() => void autosave.retry(choice)} onCancel={() => autosave.clear(choice)} />;
  const head = {
    recordId: receipt?.id ?? draftId,
    back: recordWayBack(origin, recorded),
    title,
    // The server's Bandeja label and its reasons: the list and its dossier say the same thing. An accepted record has no pill.
    status: <DossierStatus
      key={currentCheck ? "accept" : "review"}
      label={recorded ? null : dossier.bandeja_group?.label}
      deleted={Boolean(dossier.deleted)}
      problems={currentCheck?.origin === "refusal" ? dossierProblems({ ...dossier, listo_gaps: currentCheck.gaps }, t) : problems}
      approval={currentCheck ? {
        close: closeApprovalCheck,
        accept: canAcceptGaps ? () => confirmApproval(currentCheck) : undefined,
      } : undefined}
      onProblem={async problem => {
        if (!currentCheck) return goProblem(problem);
        const latest = await closeApprovalCheck();
        const target = latest && dossierProblems(latest, t).find(item =>
          item.reason === problem.reason && (!problem.row || item.row === problem.row));
        goProblem(target ?? problem);
      }}
    >{dossier.bill_mark ? <span data-testid="bill-mark" className="text-[13px] leading-[18px] text-[#56635e] dark:text-white/70">{dossier.bill_mark}</span> : null}</DossierStatus>,
  };
  if (!recorded && duplicateCompare.candidate) return (<><ContentFade>
    {captureRecovery}
    <ReceiptDuplicateCompare
      dossier={dossier}
      candidate={duplicateCompare.candidate}
      busy={busy || holdsEdits || capturePending || captureOpen}
      onBack={duplicateCompare.back}
      onBusyChange={setDuplicateBusy}
      onChanged={(next) => { setDossier(next); duplicateCompare.settled(); changed(RECORD_SAVED); }}
      onDeleted={() => { changed(DOCUMENT_REMOVED); openPanel({ kind: "inbox" }); }}
      head={{ ...head, status: <DossierStatus label={dossier.bandeja_group?.label} /> }}
    />
  </ContentFade>{captureDialog}{leavingDialog}</>);
  // An unsettled action keeps its way out in view, not only behind Más.
  const unsettled = !approval && (dossier.approval_result?.status === "failed" || operation.kind === "uncertain" || dossier.approval_result?.status === "outcome_unknown" || dossier.review_state === "accepting");
  // What an action or a refetch answered is the record's, not General's: the footer acts from every tab.
  const notices = newPart || notice || acceptFailures || problem || duplicate || unsettled ? <>
    {notice}
    <ReceiptPartNotice part={newPart} />
    {acceptFailures}
    {problem ? <div role="alert" data-testid="dossier-problem" className="text-[15px] leading-[22px] text-[#9e2f39] dark:text-[#ec9aa0]"><p className="flex items-start gap-2"><CircleAlert className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />{problem.text}</p>{problem.reference ? <ReferenceCode reference={problem.reference} /> : null}{problem.retry ? <button type="button" className={quietButtonClass} disabled={!scopeReady || busy || holdsEdits || fiscalBusy || markBusy || deletion.busy} onClick={problem.retry}>{t("common.retry")}</button> : null}</div> : null}
    {duplicate ? <div role="alert" data-testid="dossier-duplicate" className={SURFACE_CARD}><p className="text-[15px] leading-[22px] text-[#172b26] dark:text-white">{t("business.dossier.duplicate_recorded", "You already recorded this fiscal receipt.")}</p>{duplicate.recordId ? <button type="button" className={`${secondaryButtonClass} mt-3`} onClick={() => openPanel(receiptTarget(duplicate.recordId!, { receipt_id: null, draft_id: duplicate.recordId }))}>{t("business.dossier.see_recorded", "See the recorded one")}</button> : null}</div> : null}
    {unsettled ? <div className={SURFACE_CARD}>
      {dossier.approval_result?.status === "failed" ? <p role="alert" className="text-[13px] text-black/70 dark:text-white/70">{t("business.dossier.approval_failed", "Approval did not finish. Check the current record before another action.")}</p> : null}
      {operation.kind === "uncertain" || dossier.approval_result?.status === "outcome_unknown" || dossier.review_state === "accepting" ? <p role="status" className="mt-3 text-[13px] text-black/70 first:mt-0 dark:text-white/70">{t("business.dossier.outcome_unknown", "The action's outcome isn't known yet. Check the saved status before taking another action.")}</p> : null}
      <button type="button" disabled={busy || checking !== null || holdsEdits} onClick={() => void refresh()} className={`${secondaryButtonClass} mt-4`}><RotateCcw className="h-4 w-4" aria-hidden="true" />{t("business.dossier.refresh", "Check current record")}</button>
    </div> : null}
  </> : null;
  const noSource = !attachments.length && !dossier.sources.some((item) => item.kind === "message" || item.kind === "agent_proposal");
  const supporting = attachments.filter(item => item !== original && !dossier.parts?.some(part => part.receipt_id === item.connection_id));
  const { onUnlink } = annotations;
  const removeFile = onUnlink && (async (sourceId: string) => {
    await onUnlink(sourceId);
    pickFile(current => (current === undefined ? viewed?.source_id : current) === sourceId ? null : current);
  });
  const acceptAria = reason ? reasonId : undefined;
  const accepting = <><Loader2 className="h-[18px] w-[18px] animate-spin motion-reduce:animate-none" aria-hidden="true" />{t("business.dossier.approving", "Approving…")}</>;
  return (<><ContentFade><>
    <ReceiptShortcutRegistration actions={{
      ...(canApprove && canRequestApproval && !Object.keys(rows.rows).length ? { approve: () => requestApproval(), approve_next: () => requestApproval(leavesRun) } : {}),
      ...moves,
      ...(mutable && READ_FACT_ROWS.some(mayEdit) ? { edit: () => {
        const focused = document.activeElement?.closest<HTMLElement>("[data-fact]")?.dataset.fact;
        const row = READ_FACT_ROWS.find((key) => key === focused && mayEdit(key)) ?? READ_FACT_ROWS.find(mayEdit);
        if (!row) return;
        const control = document.querySelector<HTMLInputElement | HTMLSelectElement>(`[data-testid="edit-${row}"] input, [data-testid="edit-${row}"] select`);
        setTab("general");
        if (control) control.focus();
        else rows.open(row);
      } } : {}),
    }} />
    <ReceiptReviewFrame
      {...head}
      place={place}
      jump={jump}
      tab={tab}
      onTab={setTab}
      notices={notices}
      tabs={[
        // An accepted record lists its reasons at the top of General, and some name no row: the tab counts only what an accept waits on.
        { key: "general", count: recorded ? 0 : problems.filter((problem) => problem.tab === "general").length, content: <>
          {captureRecovery}
          <OpenRecordMissingReasons missing={dossier.missing} reasons={dossier.reasons} />
          {/* The row in focus or under the pointer marks its value where the message says it verbatim. */}
          <div
            ref={landing}
            className={readLanded ? "contents [&_li[data-fact]]:rounded-item" : "contents"}
            onFocus={(event) => setHighlight(rowValues(event.target))}
            onMouseOver={(event) => setHighlight(rowValues(event.target))}
            onMouseLeave={() => setHighlight([])}
            onAnimationEnd={({ target }) => {
              if (!(target instanceof HTMLElement) || !target.dataset.flash) return;
              setFlash((current) => current?.row === target.dataset.fact ? null : current);
            }}
            onBlur={() => setHighlight([])}
          >
            <ReceiptRecordFacts dossier={dossier} accounts={accounts} problems={problems} flash={flash} choices={choicesView ? <ReceiptOwnerChoices {...choicesView} pick={choicePick} note={choiceNote} onReload={() => setFieldsAttempt((value) => value + 1)} /> : undefined} typeRow={dossier.document_type ? <ReceiptDocumentType dossier={dossier} edit={rowEdit("document_type")} note={rowNote("document_type")} flash={flash?.row === "document_type" ? flash.n : undefined} /> : undefined} review={{
              amountsPreview,
              restoreSubtotal: mayEdit("net_amount") && mutable ? () => void autosave.save("net_amount", { write: "montos", montos: { net_amount: { state: "unknown", value: null } } }) : undefined,
              edit: rowEdit,
              note: rowNote,
              noReceipt: {
                onMark: mayEdit("receipt_state") && mutable ? (marked) => void autosave.save("receipt_state", { write: "facts", facts: { receipt_state: marked ? { state: "known", value: "no_receipt" } : { state: "unknown", value: null } } }) : undefined,
                busy: autosave.busy,
                note: <ReceiptRowSave save={failedSave("receipt_state")} onRetry={() => void autosave.retry("receipt_state")} onCancel={() => autosave.clear("receipt_state")} />,
              },
              currency: {
                pick: mayEdit("currency") && mutable ? { options: recordsCurrencySchema.options, onPick: (value) => void autosave.save("currency", { write: "facts", facts: { currency: { state: "known", value } } }), saving: autosave.saves.currency?.state === "saving" } : undefined,
                note: failedSave("currency") ? <ReceiptRowSave save={failedSave("currency")} onRetry={() => void autosave.retry("currency")} onCancel={() => autosave.clear("currency")} /> : null,
              },
            }} />
          </div>
          <ReceiptReviewQuestions questions={dossier.questions} />
          <ReceiptReadPurchases dossier={dossier} busy={settling || busy} onSettle={canApprove ? settle : undefined} />
        </> },
        { key: "fiscal", content: <FiscalDeclarationEditor key={`${dossier.draft_id}-${dossier.version}`} dossier={dossier} fields={fields} disabled={busy || dirty || capturePending || captureOpen || markBusy || settling || deletion.busy} reviewFiscal={source.reviewFiscal} previewLinks={source.previewAmounts} montosCalculated={amountsPreview?.dgii_calculated} onBusy={setFiscalBusy} onDirty={trackFiscalEdits} onChanged={(value) => { setDossier(value); changed(RECORD_SAVED); }} /> },
        { key: "detalles", content: <DossierDetails entryVisit={entry.visit} dossier={dossier} detailsCard={detailsCard} selectedSupportingSourceId={viewed?.source_id} receiptLimits={records.workspace?.receipt_limits} busy={annotationBusy || annotationBlocked}
          onSaveNote={annotations.onSaveNote} onNoteDirty={setNoteDirty} onAppend={annotations.onAppend} onUnlink={removeFile} onRestore={annotations.onRestore}
          viewableFiles={viewableFiles} onViewFile={sourceId => { pickFile(sourceId); if (!tray || tray.narrow) setTab("documento"); }} /> },
        { key: "historial", content: <ReceiptHistory documentOrigin={dossier.document_origin} onParent={id => openPanel({ kind: "draft", draftId: id, list: "inbox" })} origin={dossier.origin} supportingFiles={files} documentType={dossier.document_type} history={dossier.history} accounts={accounts} sources={dossier.sources} approval={dossier.approval_result} dgiiFields={fields} salePaymentForms={dossier.sale_payment?.options} /> },
      ]}
      document={
        <DossierDocument
          parts={dossier.parts?.map(part => {
            const attachment = attachments.find(file => file.connection_id === part.receipt_id);
            return { reading: part.read_state === "reading", file: {
              id: part.receipt_id, filename: part.filename, channel: part.channel,
              preview_media_type: attachment?.preview_media_type ?? null, email_delivery_ids: attachment?.email_delivery_ids,
            } };
          })}
          readSupport={annotations.readFile}
          supporting={viewableFiles}
          selected={viewed}
          onPick={pickFile}
          file={originalFile}
          framing={reading && !viewed && originalFile?.preview_media_type === "application/pdf" && (dossier.parts?.length ?? 0) <= 1 ? framing : undefined}
          documentOrigin={dossier.document_origin}
          onSibling={id => openReceipt(id, true)}
          extra={supporting.length || !noSource && !original || dossier.sources.some((item) => item.kind !== "attachment") ? <>
            {supporting.map((attachment) => <ReceiptSourcePreview key={attachment.id} initialExpanded detail={{ id: attachment.connection_id, filename: attachment.filename, preview_media_type: attachment.preview_media_type, received_at: attachment.received_at, channel: attachment.channel, email_delivery_ids: attachment.email_delivery_ids }} />)}
            <ReceiptMessages sources={dossier.sources} highlight={highlight} />
          </> : undefined}
        >
          {/* A message is the original; only a record with nothing at all says so, quietly. */}
          {noSource ? <p data-testid="receipt-no-source" className="m-auto text-[14px] text-[#56635e] dark:text-white/70">{dossier.facts.receipt_state.state === "known" && dossier.facts.receipt_state.value === "no_receipt" ? t("business.dossier.no_receipt", "No receipt was supplied.") : t("business.dossier.no_attachment", "No receipt file is attached to this record.")}</p> : null}
        </DossierDocument>
      }
      footer={deletion.confirmBar ?? <ReceiptReviewFooter
        reviewNote={reviewNote}
        status={recorded ? null
          : !canApprove ? line ? <p>{t("business.dossier.prepare_only", "Your permission allows preparing this record. A person with approval permission must approve it.")}</p> : null
          : reason ? <p id={reasonId} data-testid="approve-reason">{reason}</p>
          : null}
        more={<ReceiptMoreMenu ref={more} groups={[
            businessTypedNotesAvailable(records.workspace) && reviewing && canPrepare && mutable && !noteDirty && !Object.keys(rows.rows).length ? <MenuItem key="note" icon={StickyNote} label={t("business.capture.add_note", "Add note")} disabled={!scopeReady} onSelect={startNote} /> : null,
            dossier.add_part_available || dossier.separate_available ? <ReceiptPartActions key={`parts-${dossier.draft_id}`} dossier={dossier} actions={partActions} disabled={!scopeReady || busy || holdsEdits || fiscalBusy || deletion.busy || markBusy} /> : null,
            <ReceiptMarksMenu key="marks" dossier={dossier} actions={marks} disabled={!scopeReady || busy || holdsEdits || fiscalBusy || markBusy || deletion.busy} canRetype={mayEdit("document_type")} />,
            canDelete ? <DeleteDocumentMenuItem key="delete" disabled={!scopeReady || busy || holdsEdits || fiscalBusy || markBusy || deletion.busy} onClick={deletion.ask} /> : null,
          ]} />}
        actions={<>
          {dossier.restore_available ? <RestoreDocumentButton id={draftId} onRestored={() => void refresh()} target={{ ...receiptTarget(draftId, { receipt_id: upload?.id ?? null, draft_id: draftId }), list: "inbox" }} /> : null}
          {newPart?.retry_available ? <button type="button" data-testid="receipt-part-retry" data-review-primary="" aria-busy={readingAgain} className={`${primaryButtonClass} whitespace-nowrap`} disabled={busy || readingAgain || holdsEdits || fiscalBusy || deletion.busy} onClick={() => void readAgain(newPart.receipt_id)}><RotateCcw className="h-4 w-4" aria-hidden="true" />{t("business.review.retry")}</button> : null}
          {!recorded && !dossier.deleted && canApprove && !newPart ? hasNext ? <>
            <button type="button" ref={acceptButton} aria-busy={operation.kind === "approving" && !advancing} className={`${secondaryButtonClass} whitespace-nowrap`} aria-describedby={acceptAria} disabled={!canRequestApproval} onClick={(event) => acceptClick(event, () => requestApproval())}>{operation.kind === "approving" && !advancing ? accepting : approvalLabel}</button>
            <button type="button" data-review-primary="" aria-busy={operation.kind === "approving" && advancing} className={`${primaryButtonClass} ${KEY_HINT_CLASS} whitespace-nowrap`} data-keys={primaryKeys} aria-describedby={acceptAria} aria-keyshortcuts="Meta+Enter Control+Enter" disabled={!canRequestApproval} onClick={(event) => acceptClick(event, () => requestApproval(true))}>{operation.kind === "approving" && advancing ? accepting : t("business.dossier.approve_next", "Approve and next")}</button>
          </> : (
            <button type="button" ref={acceptButton} data-review-primary="" aria-busy={operation.kind === "approving"} className={`${primaryButtonClass} ${KEY_HINT_CLASS} whitespace-nowrap`} data-keys={primaryKeys} aria-describedby={acceptAria} aria-keyshortcuts="Meta+Enter Control+Enter" disabled={!canRequestApproval} onClick={(event) => acceptClick(event, () => requestApproval(leavesRun))}>{operation.kind === "approving" ? accepting : approvalLabel}</button>
          ) : null}
        </>}
      />}
    />
    {deletion.dialog}
    <ReceiptPartConfirmation dossier={dossier} actions={partActions} />
    {typeConfirmation ? <ConfirmDialog
      isOpen
      tone="primary"
      title={t("business.dossier.type_label", "Type")}
      description={typeConfirmation.description}
      confirmLabel={t("common.save", "Save")}
      cancelLabel={t("common.cancel", "Cancel")}
      onCancel={typeConfirmation.cancel}
      onConfirm={typeConfirmation.confirm}
    /> : null}
    {seen}
  </></ContentFade>
    {/* Every branch returns a fragment holding the keyed note dialog, so a denied save that hides the record keeps the typed text. */}
    {captureDialog}
    {leavingDialog}
  </>
  );
}
