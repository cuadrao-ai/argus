"use client";

import { useCallback, useEffect, useEffectEvent, useMemo, useReducer, useState, type ReactNode } from "react";
import { AlertCircle, CircleAlert, Clock3, RotateCcw } from "lucide-react";
import { useTranslation } from "react-i18next";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { classifyFailure, recordGone, referenceCode, refusedForGood } from "@/lib/failure-screen";
import { receiptNavigationActions, receiptPlace } from "./BusinessReviewShortcuts";
import ReceiptSeenBoundary from "./ReceiptSeenBoundary";
import ReceiptReadingControl from "./ReceiptReadingControl";
import ReceiptDossierReview, { DossierReview, type ReadingView } from "./ReceiptDossierReview";
import ReceiptHistory from "./ReceiptHistory";
import ReceiptReadNotice from "./ReceiptReadNotice";
import DossierReadFields from "./dossier/DossierReadFields";
import DossierReadFailure, { ReadStateDelete } from "./dossier/DossierReadFailure";
import { rebindAndPrepare } from "./receipt-rebind";
import { useReceiptReadFollow } from "./receipt-read-follow";
import type { DossierTab } from "./dossier-attention";
import DossierDetails from "./dossier/DossierDetails";
import DossierDocument, { preloadImageViewer } from "./dossier/DossierDocument";
import { DossierStatus } from "./dossier/DossierHeader";
import { DossierBare } from "./dossier/DossierParts";
import { receiptTarget, rowRecord, useHeldRows } from "./dossier/held-rows";
import { showGone } from "./foundation/toast-outcomes";
import { preloadReceiptPreview } from "./useReceiptSource";
import { DossierLoading, useDossierTab } from "./ReceiptReviewFrame";
import { RestoreDocumentButton, receiptDeleteTarget } from "./DocumentDeleteControls";
import { SURFACE_CARD } from "./foundation/surfaces";
import { handTitleFocus } from "./bandeja-order";
import { receiptReviewAccess } from "./receipt-review-access";
import { recordWayBack } from "./record-tray";
import { useShownRecord } from "./useShownRecord";
import type { BusinessExpenseDetail, ReceiptDetail } from "@/lib/business-api";
import { useBusiness, type DossierDetailsCard } from "./BusinessWorkspace";
import { useBusinessCache } from "./read-cache-context";
import { useWorkspaceChangeCount, useWorkspaceChanged } from "./workspace-changes";
import { useBusinessConsent } from "./business-consent-context";
import { canAddRecords, primaryButtonClass, quietButtonClass, secondaryButtonClass } from "./business-ui";
import { expensePanel } from "./business-expense-target";

function readingNow(receipt: ReceiptDetail | null): boolean {
  return receipt?.bandeja?.leyendo === true && receipt.attention !== "read_budget_day" && receipt.attention !== "read_budget_month";
}

/** What the open record shows: the last read that landed, and the reference of a load that failed after it. */
type ReadView = { detail: ReceiptDetail | null; readLanded: boolean; failure: string | null };
type ReadEvent = { landed: ReceiptDetail } | { failure: string | null; refused?: boolean };
type RecoveryAction = { key: string; label: string; run: () => void | Promise<void>; testId?: string; icon?: typeof RotateCcw };

function readView(previous: ReadView, event: ReadEvent): ReadView {
  if ("failure" in event) return { ...previous, detail: event.refused ? null : previous.detail, failure: event.failure };
  const detail = event.landed;
  const sameReceipt = previous.detail?.id === detail.id;
  const readLanded = Boolean(sameReceipt && detail.draft_id && (
    readingNow(previous.detail) || (previous.readLanded && previous.detail?.draft_id === detail.draft_id)
  ));
  // The record a read brought is newer than any load error, so every read that lands takes the error away here.
  return { detail, readLanded, failure: null };
}

/** A record that did not load: the shared retry line and its reference. */
function LoadFailure({ reference, onRetry }: { reference: string; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <DossierBare><section className={SURFACE_CARD} data-testid="receipt-load-error">
      <p role="alert" className="flex items-start gap-2 text-[15px] leading-[22px] text-[#9e2f39] dark:text-[#ec9aa0]">
        <CircleAlert className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
        {t("common.refresh_failed", "We couldn't update.")}
      </p>
      <div className="mt-1 text-[#9e2f39] dark:text-[#ec9aa0]"><ReferenceCode reference={reference} /></div>
      <button type="button" className={`${secondaryButtonClass} mt-4`} onClick={onRetry}>
        {t("common.retry", "Retry")}
      </button>
    </section></DossierBare>
  );
}

function ReceiptEntry({ receiptId, detailsCard }: { receiptId: string; detailsCard?: DossierDetailsCard }) {
  const { t } = useTranslation();
  const { source, openPanel, revision, panel, actions, chosen, records, userId } = useBusiness();
  const changed = useWorkspaceChanged();
  const recordChanged = useWorkspaceChangeCount("record");
  const origin = panel?.kind === "receipt" || panel?.kind === "draft" ? panel : null;
  const reviewList = origin?.reviewList;
  const receiptIds = reviewList?.receiptIds ?? [];
  const consent = useBusinessConsent();
  const cache = useBusinessCache(source);
  const [{ detail, readLanded, failure }, setView] = useReducer(readView, null, () => ({ detail: cache.kept<ReceiptDetail>(["receipt", receiptId]) ?? null, readLanded: false, failure: null }));
  useEffect(() => { if (detail) cache.put(["receipt", detail.id], detail); }, [cache, detail]);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState<"prepare" | "rebind" | "refresh" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [unprepared, setUnprepared] = useState(false);
  const [readFrameShown, setReadFrameShown] = useState(false);
  const tabs = useDossierTab(detailsCard);
  // A prepared row opens its dossier straight from the list's own row: its draft, version and seen cursor are what the
  // receipt read would only repeat. The row is the one held when the record opened; the dossier owns the record after.
  const heldRows = useHeldRows();
  const [openedRow] = useState(() => heldRows().get(receiptId));
  const opened = rowRecord(openedRow);
  const listed = useMemo(() => rowRecord(heldRows().get(receiptId)), [heldRows, receiptId]);
  const direct = opened !== null && !unprepared;
  const canDelete = detail?.delete_available === true && chosen?.capabilities.includes("approve") === true && !!source.deleteDocument;
  const deleteTarget = canDelete && detail ? receiptDeleteTarget(detail, detail.bandeja_group?.label ? t(`business.bandeja.label.${detail.bandeja_group.label}`) : null, t("business.document_delete.unnamed")) : null;
  const retainReceipt = useCallback(() => setUnprepared(true), []);
  const shown = useShownRecord(receiptId);
  // A receipt that is gone closes onto its list, so a dead link never leaves a panel whose Reintentar cannot work.
  const loadFailed = (error: unknown, quiet = false) => {
    const gone = recordGone(error);
    const kind = classifyFailure(error);
    const refused = kind === "session_ended" || kind === "closed" || kind === "removed" || kind === "business_closed" || refusedForGood(error);
    if (quiet && !gone && !refused) return false;
    cache.forget(["receipt", receiptId]);
    if (!gone) {
      setView({ failure: referenceCode(error), refused });
      return refused;
    }
    openPanel({ kind: recordWayBack(origin).list });
    showGone(t, "document", { error });
    return true;
  };
  const onLoadFailed = useEffectEvent(loadFailed);
  // Backend state only: the receipt is being read when the server's Bandeja flag says so, never from the status.
  const waitingForAi = readingNow(detail);
  const { begin, stalled: readStalled } = useReceiptReadFollow({
    source,
    receiptId,
    pending: !direct && waitingForAi,
    retryOnCheck: !direct && detail !== null && failure !== null,
    records,
    onFailed: loadFailed,
    onRead: (next) => {
      setView({ landed: next });
      if (!readingNow(next)) setUnprepared(false);
    },
  });
  // The original is asked for beside the dossier, not after it.
  useEffect(() => {
    if (!direct || !openedRow) return;
    preloadImageViewer();
    void preloadReceiptPreview(source, userId, chosen, openedRow);
  }, [direct, openedRow, source, userId, chosen]);
  useEffect(() => {
    if (direct) return;
    let cancelled = false;
    const controller = new AbortController();
    const read = begin();
    source
      .receipt(receiptId, controller.signal)
      .then((next) => {
        if (cancelled || !read.lands()) return;
        setView({ landed: next });
      })
      .catch((error: unknown) => {
        if (!cancelled && !read.stale() && onLoadFailed(error)) read.lands();
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [receiptId, source, revision, recordChanged, attempt, begin, direct]);

  const canPrepare = detail ? receiptReviewAccess(detail).canPrepare : false;

  const retry = () => { setView({ failure: null }); setAttempt((value) => value + 1); };
  if (opened && direct) {
    const record = listed?.draftId === opened.draftId ? listed : opened;
    return <DossierReview tabs={tabs} detailsCard={detailsCard} draftId={opened.draftId} onUnprepared={retainReceipt} receipt={{ id: receiptId, activity: record.activity, draftVersion: record.version }} />;
  }
  const openDraft = unprepared ? null : detail?.draft_id ?? null;
  if (detail && !openDraft && !readFrameShown) setReadFrameShown(true);
  // A failed reread is not a new record: keep its own last answer.
  if (failure !== null && !detail) return <LoadFailure reference={failure} onRetry={retry} />;
  if (!detail) return <DossierReview tabs={tabs} detailsCard={detailsCard} draftId={null} loadingReceiptId={receiptId} onUnprepared={retainReceipt} />;
  const uploadAnother = canAddRecords(chosen) ? actions.create.find((action) => action.id === "upload_receipt") : null;
  const notice = failure === null ? null : (
    <div role="alert" data-testid="receipt-refetch-failed" className="text-[15px] leading-[22px] text-[#9e2f39] dark:text-[#ec9aa0]">
      <p className="flex items-start gap-2"><CircleAlert className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />{t("common.refresh_failed", "We couldn't update.")}</p>
      <div className="flex flex-wrap items-center gap-x-3">
        <ReferenceCode reference={failure} />
        <button type="button" className={quietButtonClass} onClick={retry}>{t("common.retry", "Retry")}</button>
      </div>
    </div>
  );
  if (openDraft && !readFrameShown) return <DossierReview tabs={tabs} detailsCard={detailsCard} readLanded={readLanded} draftId={openDraft} onUnprepared={retainReceipt} receipt={{ id: detail.id, activity: detail.activity, draftVersion: detail.version }} notice={notice} />;
  const openReceipt = (id: string) => {
    handTitleFocus(id);
    openPanel({ ...receiptTarget(id, heldRows().get(id)), ...(reviewList ? { list: origin?.list, reviewList } : {}) });
  };
  const position = receiptPlace(receiptId, receiptIds);
  const moves = busy ? {} : receiptNavigationActions(receiptId, receiptIds, openReceipt);
  const place = position ? { ...position, previous: moves.previous, next: moves.next } : null;
  const needsAttention = detail.status === "needs_attention";
  const reason = detail.attention;
  const replaceUnreadable = reason === "unreadable" || reason === "not_a_receipt";
  const held = needsAttention && reason === "read_budget_day";
  const cannotRead = detail.bandeja_group?.label === "cant_read";
  const failed = needsAttention && (cannotRead || replaceUnreadable || reason === "read_deadline_passed") ? reason : null;
  const readBoard = waitingForAi || held || (cannotRead && Boolean(failed));
  const footer = (deletion: Parameters<ReadingView["frame"]>[0], primary?: ReactNode) => {
    if (deletion.confirmBar) return deletion.confirmBar;
    const disabled = busy !== null || deletion.busy;
    // With no draft the only document action is its deletion, so the footer names it; a menu would hold one row.
    const documentAction = canDelete
      ? <ReadStateDelete onClick={deletion.ask} disabled={disabled} />
      : detail.restore_available
        ? <RestoreDocumentButton id={detail.draft_id ?? detail.id} target={{ kind: "receipt", receiptId: detail.id, list: "inbox" }} />
        : null;
    if (!documentAction && !primary) return null;
    return <div className="flex flex-wrap items-center gap-2">
      {documentAction}
      {primary ? <div className="ml-auto">{primary}</div> : null}
    </div>;
  };
  const incompleteBridge = unprepared || (detail.status === "review_ready" && !detail.enterable);
  const frame = (children: ReactNode, primary?: ReactNode) => <DossierReview
    tabs={tabs} detailsCard={detailsCard} readLanded={readLanded} draftId={openDraft}
    onUnprepared={retainReceipt} receipt={{ id: detail.id, activity: detail.activity, draftVersion: detail.version }} notice={notice}
    reading={{
      target: deleteTarget,
      frame: (deletion, jumpList, acceptFailures, framing) => ({
        moves,
        frame: {
          recordId: receiptId,
          back: recordWayBack(origin, detail.status === "confirmed"),
          title: detail.title ?? t("business.document_delete.unnamed"),
          status: <DossierStatus label={detail.bandeja_group?.label} deleted={Boolean(detail.deleted)} />,
          place, notices: notice ? <>{notice}{acceptFailures}</> : acceptFailures,
          jump: place ? { title: origin?.list === "transactions" ? t("business.nav.transactions", "Transactions") : t("business.nav.inbox", "Inbox"), rows: jumpList.rows, onOpen: jumpList.load, onPick: busy ? () => {} : openReceipt } : null,
          tab: tabs.tab, onTab: tabs.setTab,
          tabs: [
            { key: "general", content: children },
            { key: "detalles", content: <DossierDetails detailsCard={detailsCard} receipt={detail} /> },
            ...(readBoard || readLanded ? [{ key: "historial" as const, content: <ReceiptHistory history={[]} accounts={[]} origin={detail} /> }] : []),
          ],
          document: <DossierDocument file={detail} reading={waitingForAi} framing={detail.preview_media_type === "application/pdf" ? framing : undefined} />,
          footer: footer(deletion, primary),
        },
        seen: detail.activity?.completion_cursor && !held && !waitingForAi && !openDraft ? <ReceiptSeenBoundary receipt={detail} hydrated={!incompleteBridge} /> : null,
      }),
    }}
  />;
  if (!readBoard && (detail.activity?.state === "saved_unread" || detail.activity?.state === "reading")) return frame(<><ReceiptReadingControl /><ReceiptReadNotice receipt={detail} preparable={false} /></>);

  const prepare = async () => {
    if (!consent.accepted) {
      consent.reopen();
      return;
    }
    setBusy("prepare");
    setProblem(null);
    try {
      await source.prepareReceipt(detail.id);
      const read = begin();
      const next = await source.receipt(detail.id);
      if (read.lands()) setView({ landed: next });
      setUnprepared(false);
      changed(["lists"]);
    } catch (error) {
      setProblem(
        (error as { code?: string }).code === "whatsapp_receipt_reading_off"
          ? t("business.review.reading_off")
          : t("business.review.prepare_failed", "We couldn't start preparation. Your receipt is saved. Try again."),
      );
    } finally {
      setBusy(null);
    }
  };

  const rebind = async () => {
    if (!consent.accepted) {
      consent.reopen();
      return;
    }
    setBusy("rebind");
    setProblem(null);
    // The bind's answers count as one read that began here: a read sent before the bind never lands over them.
    const read = begin();
    try {
      await rebindAndPrepare(source, detail.id, (next) => { if (read.lands()) setView({ landed: next }); });
      setUnprepared(false);
      changed(["lists"]);
    } catch {
      setProblem(t("business.review.rebind_failed", "We couldn't bind this receipt to your access. Check your permission and try again."));
    } finally {
      setBusy(null);
    }
  };

  const refresh = async () => {
    const asked = receiptId;
    setBusy("refresh");
    const read = begin();
    try {
      const next = await source.receipt(detail.id);
      if (!shown(asked) || !read.lands()) return;
      setView({ landed: next });
      setUnprepared(false);
    } catch (error) {
      if (shown(asked) && !read.stale() && loadFailed(error)) read.lands();
    } finally {
      setBusy(null);
    }
  };

  // Moving a link is the owner's alone: the server refuses a grant without `assign_owner`.
  const canRebind = needsAttention && detail.error_code === "business_record_not_found" && chosen?.permissions?.includes("assign_owner") === true;
  const canRetry = needsAttention && detail.preparable && canPrepare;
  const duplicateId = needsAttention ? detail.duplicate_of : null;
  const recovery: RecoveryAction[] = [];
  if (canRebind) recovery.push({ key: "rebind", label: t("business.review.rebind"), run: rebind, testId: "receipt-rebind" });
  if (canRetry) recovery.push({ key: "retry", label: t("business.review.retry"), run: prepare, icon: RotateCcw });
  if (duplicateId) recovery.push({
    key: "original", label: t("business.review.see_original"), testId: "receipt-duplicate-original",
    run: () => openPanel({ kind: "receipt", receiptId: duplicateId }),
  });
  if (needsAttention && uploadAnother && (replaceUnreadable || (cannotRead && !detail.preparable))) {
    recovery.push({ key: "upload", label: t("business.file_read.upload_another"), run: uploadAnother.run });
  }
  const recoveryButton = ({ key, label, run, testId, icon: Icon }: RecoveryAction, className: string) => (
    <button key={key} type="button" data-testid={testId} disabled={busy !== null} className={className} onClick={() => void run()}>
      {Icon ? <Icon className="h-4 w-4" aria-hidden="true" /> : null}{label}
    </button>
  );
  const [firstRecovery, ...otherRecovery] = recovery;
  const primary = firstRecovery ? recoveryButton(firstRecovery, primaryButtonClass) : null;
  const recoveryDetails = <>
    {canRebind ? <p className="mt-2 text-[13px] text-black/55 dark:text-white/55">{t("business.review.rebind_note")}</p> : null}
    {otherRecovery.length ? <div className={`mt-3 flex flex-wrap gap-2${failed ? " justify-center" : ""}`}>{otherRecovery.map((action) => recoveryButton(action, secondaryButtonClass))}</div> : null}
  </>;
  const bridgeNotice = incompleteBridge ? <div className={`${SURFACE_CARD} text-[14px] text-black/70 dark:text-white/70`}><p role="alert">{t("business.dossier.missing_draft", "The prepared record isn't available yet. Check the current receipt before continuing.")}</p><button type="button" disabled={busy !== null} className={`${secondaryButtonClass} mt-3`} onClick={() => void refresh()}>{t("business.dossier.refresh", "Check current record")}</button></div> : null;
  const recoveryProblem = problem ? <p role="alert" className="flex items-start gap-2 text-[15px] leading-[22px] text-[#9e2f39] dark:text-[#ec9aa0]"><CircleAlert className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />{problem}</p> : null;

  if (held) {
    return frame(<>
        <p role="status" className="flex items-center gap-3 rounded-item bg-[var(--d-hair)] px-4 py-3.5 text-[14px] leading-5 text-[var(--d-soft)]">
          <Clock3 size={18} className="shrink-0" aria-hidden="true" />{t("business.file_read.held_day")}
        </p>
        {bridgeNotice}
        {recoveryDetails}
        {recoveryProblem}
        <DossierReadFields wait="held" />
      </>, primary);
  }
  if (waitingForAi) {
    return frame(
        <DossierReadFields wait="reading">
          {readStalled ? (
            <div role="status" data-testid="receipt-read-stalled" className="text-[15px] leading-[22px] text-[#56635e] dark:text-white/70">
              <p>{t("business.review.poll_stopped", "Still reading. Check the current record to see the latest state.")}</p>
              <button type="button" disabled={busy !== null} className={`${secondaryButtonClass} mt-3`} onClick={() => void refresh()}>{t("business.dossier.refresh", "Check current record")}</button>
            </div>
          ) : null}
          {detail.activity?.state === "reading" ? <ReceiptReadingControl /> : null}
        </DossierReadFields>,
      );
  }
  if (failed) {
    return frame(
        <>{bridgeNotice}<DossierReadFailure reason={failed} problem={problem}>{recoveryDetails}</DossierReadFailure></>,
        primary,
      );
  }
  return frame(
        <>
          {detail.email_original ? <div role="note" data-testid="receipt-email-original" className={`${SURFACE_CARD} text-[14px] text-black/70 dark:text-white/70`}><p>{t("business.review.email_original", "This is the email itself. Its attachment is the receipt to review.")}</p></div> : null}
          {bridgeNotice}
          {needsAttention ? (
            <div role="alert" data-testid="receipt-attention" className={`${SURFACE_CARD} text-[14px] text-black/75 dark:text-white/75`}>
              <p className="flex gap-2.5">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-[#d66d75]" aria-hidden="true" />
                <span>{t(`business.attention_short.${detail.attention}`)}</span>
              </p>
              {recoveryDetails}
            </div>
          ) : null}
          <ReceiptReadNotice receipt={detail} preparable={detail.preparable && canPrepare} />
          {recoveryProblem}

          {canPrepare ? null : <p className="text-[13px] text-black/65 dark:text-white/65">{t("business.dossier.read_only", "Your permission allows viewing this record.")}</p>}
        </>,
        primary,
      );
}

/**
 * A saved record opened by its own id (a Registros row, a month's document, an `?expense=` link) opens the dossier
 * of the receipt or draft behind it. One with neither has no dossier, so it closes onto Registros.
 */
function ExpenseEntry({ expenseId, detailsCard }: { expenseId: string; detailsCard?: DossierDetailsCard }) {
  const { t } = useTranslation();
  const { source, openPanel } = useBusiness();
  const [failure, setFailure] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  // The tab the person tapped while this id resolved; the record it opens takes it.
  const [picked, setPicked] = useState<DossierTab | null>(null);
  const gone = (error: unknown) => {
    openPanel({ kind: "transactions" });
    showGone(t, "expense", { error });
  };
  const onLoaded = useEffectEvent((expense: BusinessExpenseDetail) => {
    const target = expensePanel(expense);
    if (target.kind === "expense") openPanel({ kind: "transactions" });
    else openPanel({ ...target, ...(detailsCard ? { detailsCard } : {}), ...(picked ? { dossierTab: picked } : {}) });
  });
  // A record that is gone closes onto Registros, so a dead link never leaves a panel whose Reintentar cannot work.
  const onLoadFailed = useEffectEvent((error: unknown) => {
    if (recordGone(error)) gone(error);
    else setFailure(referenceCode(error));
  });
  // The read keys on the record, not on the workspace's revision or its navigation callback.
  useEffect(() => {
    let active = true;
    source.expense(expenseId).then(
      (expense) => { if (active) onLoaded(expense); },
      (error: unknown) => { if (active) onLoadFailed(error); },
    );
    return () => {
      active = false;
    };
  }, [expenseId, source, attempt]);
  if (failure !== null) return <LoadFailure reference={failure} onRetry={() => { setFailure(null); setAttempt((value) => value + 1); }} />;
  return <DossierLoading recordId={expenseId} back={recordWayBack({ kind: "expense", expenseId })} picked={picked} onTab={setPicked} />;
}

/** The one dossier, whatever a record was opened by: its receipt, its draft, or its own id. */
export default function ReceiptReviewPanel({ target, detailsCard }: { detailsCard?: DossierDetailsCard; target: { kind: "receipt" | "draft" | "expense"; id: string } }) {
  if (target.kind === "draft") return <ReceiptDossierReview key={target.id} detailsCard={detailsCard} draftId={target.id} />;
  if (target.kind === "expense") return <ExpenseEntry key={target.id} detailsCard={detailsCard} expenseId={target.id} />;
  return <ReceiptEntry key={target.id} detailsCard={detailsCard} receiptId={target.id} />;
}
