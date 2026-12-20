"use client";

import { useReceiptSource } from "./useReceiptSource";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { FileText, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Tooltip } from "@/components/ui/Tooltip";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { referenceCode } from "@/lib/failure-screen";
import { getChosenGrant } from "@/lib/business-grant";
import { dueDistance } from "@/lib/business-month-close";
import { randomId } from "@/lib/random-id";
import type { ReceiptSummary } from "@/lib/business-api";
import { counterpartyTerm, documentFamily, type RecordFamily } from "@/lib/counterparty-term";
import { useBusiness, type BusinessPanelState } from "./BusinessWorkspace";
import { DOCUMENT_REMOVED, useWorkspaceChanged } from "./workspace-changes";
import { businessDay } from "@/lib/business-day";
import { formatDay, formatMoney } from "./business-format";
import { resolveLanguage } from "@/lib/language-features";
import { secondaryButtonClass, quietButtonClass } from "./business-ui";
import { CONFIRM_ACTION, FOCUS_RING } from "./foundation/presentation";
import { BUSINESS_VISIT_TOAST_SCOPE, retryUndo, showRepeatedToast, showUndoFailed } from "./foundation/toast-outcomes";
import { showToast } from "./foundation/toasts";
import { Unknown } from "./transacciones/transacciones-parts";
import { MenuItem } from "./ReceiptReviewFooter";
import { previewFile } from "./useReceiptSource";
import { loadReceiptPdf } from "./receipt-pdf-renderer";

export type DeleteDocumentTarget = {
  id: string;
  name: string;
  merchant: string | null;
  /** Names the merchant row: Emisor on a purchase, Cliente on a sale. */
  family: RecordFamily | null;
  date: string | null;
  amount: string | null;
  currency: string | null;
  filename: string | null;
  partCount?: number;
  /** The server's Bandeja label in words; null when the server gave the document none. */
  state: string | null;
  accepted?: boolean;
  receipt?: Pick<ReceiptSummary, "id" | "preview_media_type">;
};

export function receiptDeleteTarget(receipt: ReceiptSummary, state: string | null, unnamed: string): DeleteDocumentTarget {
  return { id: receipt.id, name: receipt.title ?? unnamed, merchant: receipt.merchant, family: documentFamily(receipt.document_type), date: receipt.occurred_on, amount: receipt.amount, currency: receipt.currency, filename: receipt.filename, partCount: receipt.part_count, state, accepted: receipt.bandeja_group?.label === "accepted", receipt: previewFile(receipt) };
}

export function documentPurgeDistance(purgeAt: string | null | undefined) {
  if (!purgeAt) return null;
  const deadline = new Date(purgeAt);
  if (!Number.isFinite(deadline.getTime())) return null;
  return dueDistance(businessDay(deadline), businessDay());
}

function ThumbnailPdf({ blob }: { blob: Blob }) {
  const surface = useRef<HTMLCanvasElement>(null);
  const [drawn, setDrawn] = useState(false);
  useEffect(() => {
    const target = surface.current;
    if (!target) return;
    const control = new AbortController();
    void loadReceiptPdf(blob, control.signal).then(async pdf => {
      try {
        await pdf.drawPage(1, target, 1, control.signal);
        if (!control.signal.aborted) setDrawn(true);
      } finally { await pdf.destroy(); }
    }).catch(() => undefined);
    return () => control.abort();
  }, [blob]);
  return <>{!drawn ? <FileText size={24} aria-hidden="true" /> : null}<canvas ref={surface} hidden={!drawn} aria-hidden="true" className="h-full w-full object-contain" /></>;
}

export function DocumentThumbnail({ receipt, pdf = false }: { receipt?: Pick<ReceiptSummary, "id" | "preview_media_type">; pdf?: boolean }) {
  const usePdf = pdf && receipt?.preview_media_type === "application/pdf";
  const { current } = useReceiptSource(usePdf || receipt?.preview_media_type?.startsWith("image/") ? receipt : undefined);
  return <div className="flex h-20 w-16 shrink-0 items-center justify-center overflow-hidden rounded-item border border-black/10 bg-black/[0.03] dark:border-white/10 dark:bg-white/5">
    {current.kind === "ready" ? usePdf ? <ThumbnailPdf key={current.sourceId} blob={current.blob} />
      : <Image unoptimized src={current.url} alt="" width={64} height={80} className="h-full w-full object-contain" /> : <FileText size={24} aria-hidden="true" />}
  </div>;
}

export function DeleteFacts({ target, withState = true, withThumbnail = true }: { target: DeleteDocumentTarget; withState?: boolean; withThumbnail?: boolean }) {
  const { t, i18n } = useTranslation();
  const locale = i18n.resolvedLanguage ?? resolveLanguage({});
  const empty = t("business.dossier.row.no_data");
  const joined = (target.partCount ?? 0) > 1;
  const facts = {
    counterparty: target.merchant || empty,
    date: target.date ? formatDay(target.date, locale) : empty,
    total: formatMoney(target.amount, target.currency, locale) || <Unknown />,
    file: joined ? t("business.intake.files_count", { count: target.partCount }) : target.filename || empty,
    ...(withState && target.state ? { state: target.state } : {}),
  };
  return <div className="mt-4 flex items-start gap-3" role="group" aria-label={target.name} data-testid="document-delete-facts">
    {withThumbnail ? <DocumentThumbnail receipt={target.receipt} pdf={joined} /> : null}
    <dl className="min-w-0 flex-1 space-y-2 text-[14px]">
      {Object.entries(facts).map(([key, value]) => <div key={key} className="flex flex-wrap justify-between gap-x-3"><dt className="text-[#56635e] dark:text-white/70">{key === "counterparty" ? counterpartyTerm(t, target.family) : t(`business.document_delete.fields.${key}`)}</dt><dd className={`min-w-0 break-words text-right ${key === "total" ? "cuadrao-amount tabular-nums" : ""}`}>{value}</dd></div>)}
    </dl>
  </div>;
}

export function useDocumentDelete(target: DeleteDocumentTarget | null, { initialPreview = false, onClose, onView }: { initialPreview?: boolean; onClose?: () => void; onView?: () => void } = {}) {
  const { t } = useTranslation();
  const { source, openPanel } = useBusiness();
  const changed = useWorkspaceChanged();
  const [mode, setMode] = useState<"dialog" | "preview" | null>(initialPreview ? "preview" : null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const request = useRef<{ id: string; key: string } | null>(null);
  const inFlight = useRef(false);
  const close = () => { if (!inFlight.current) { setMode(null); setFailure(null); onClose?.(); } };
  const accepted = target?.accepted === true;
  const description = t(accepted ? "business.document_delete.description_record" : "business.document_delete.description");
  const confirmRecordDelete = (id: string, purgeAt: string | null | undefined, grant: string | null) => {
    const distance = documentPurgeDistance(purgeAt);
    const text = distance?.direction === "future"
      ? t("business.document_delete.record_deleted_in", { count: distance.days })
      : t(distance?.direction === "today" ? "business.document_delete.record_deleted_today" : "business.document_delete.record_deleted");
    const restore = source.restoreDocument;
    const restoreOnce = restore ? retryUndo(key => restore(id, key)) : null;
    let offered: number | undefined;
    const undo = async () => {
      if (!restoreOnce || getChosenGrant() !== grant) return;
      try {
        await restoreOnce();
        if (getChosenGrant() !== grant) return;
        changed(DOCUMENT_REMOVED);
        showToast({ kind: "success", text: t("business.document_delete.restored_in_records") });
      } catch (error) {
        if (getChosenGrant() !== grant) return;
        changed(DOCUMENT_REMOVED);
        if (purgedBefore(error)) showToast({ kind: "info", text: t("business.document_delete.purged_already") });
        else offered = showUndoFailed(t, BUSINESS_VISIT_TOAST_SCOPE, () => void undo(), offered);
      }
    };
    offered = showRepeatedToast("record-delete", { kind: "success", text, ...(restore
      ? { scope: BUSINESS_VISIT_TOAST_SCOPE, action: { label: t("business.transactions.undo"), run: () => void undo() } } : { action: undefined }) });
  };
  const confirm = async () => {
    if (!target || !source.deleteDocument || inFlight.current) return;
    const command = request.current?.id === target.id ? request.current : { id: target.id, key: randomId() };
    request.current = command;
    const grant = getChosenGrant();
    inFlight.current = true;
    setBusy(true);
    setFailure(null);
    try {
      const answer = await source.deleteDocument(command.id, command.key);
      if (getChosenGrant() !== grant) return;
      request.current = null;
      setMode(null);
      onClose?.();
      changed(DOCUMENT_REMOVED);
      openPanel(accepted ? { kind: "transactions", deletedDraftId: command.id } : { kind: "inbox" });
      if (accepted) confirmRecordDelete(command.id, answer.purge_at, grant);
    } catch (error) {
      setFailure(referenceCode(error));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };
  const error = failure ? <>{t("business.document_delete.failed")} <ReferenceCode reference={failure} /></> : null;
  const button = <button type="button" onClick={() => void confirm()} disabled={busy} style={{ backgroundColor: CONFIRM_ACTION }} className={`min-h-11 rounded-full px-4 text-[16px] font-medium text-white disabled:opacity-50 ${FOCUS_RING}`}>{t("common.delete")}</button>;
  const dialog = target && mode === "dialog" ? <ConfirmDialog isOpen title={t("business.document_delete.title")} description={description} confirmLabel={t("common.delete")} cancelLabel={t("common.cancel")} isBusy={busy} onCancel={close} onConfirm={() => void confirm()} error={error} leadingAction={onView ? <button type="button" className={quietButtonClass} disabled={busy} onClick={() => { setMode(null); onView(); }}>{t("business.document_delete.view_document")}</button> : null}><DeleteFacts target={target} /></ConfirmDialog> : null;
  const confirmBar = target && mode === "preview" ? <div data-testid="document-delete-bar" className="flex flex-wrap items-center gap-3">
    <div className="min-w-0 flex-1 text-[14px]"><p className="font-medium">{t("business.document_delete.title")}</p><p className="text-[#56635e] dark:text-white/70">{description}</p>{error ? <p role="alert" className="text-[#9e2f39] dark:text-[#ec9aa0]">{error}</p> : null}</div>
    <button type="button" className={secondaryButtonClass} disabled={busy} onClick={close}>{t("common.cancel")}</button>{button}
  </div> : null;
  return { busy, ask: () => { setFailure(null); setMode("dialog"); }, dialog, confirmBar };
}

export function DeleteDocumentMenuItem({ disabled, onClick }: { disabled?: boolean; onClick: () => void }) {
  const { t } = useTranslation();
  return <MenuItem icon={Trash2} label={t("business.document_delete.menu")} onSelect={onClick} disabled={disabled} danger testId="delete-document-menu" />;
}

/** The server's answer when the document was already purged: the row leaves on the next read. */
function purgedBefore(error: unknown): boolean {
  return typeof error === "object" && error !== null && "code" in error && error.code === "business_document_purged";
}

export function RestoreDocumentButton({ id, target, onRestored, className = secondaryButtonClass }: { id: string; target: BusinessPanelState; onRestored?: () => void; className?: string }) {
  const { t } = useTranslation();
  const { source, openPanel, chosen } = useBusiness();
  const changed = useWorkspaceChanged();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const key = useRef<string | null>(null);
  const inFlight = useRef(false);
  const restore = async () => {
    if (!source.restoreDocument || inFlight.current) return;
    inFlight.current = true;
    key.current ??= randomId();
    setBusy(true);
    setFailure(null);
    try {
      const answer = await source.restoreDocument(id, key.current);
      key.current = null;
      changed(DOCUMENT_REMOVED);
      onRestored?.();
      const accepted = answer.registros_count != null;
      const restoredTarget: BusinessPanelState = accepted && (target.kind === "receipt" || target.kind === "draft")
        ? { ...target, list: "transactions" }
        : target;
      showRepeatedToast("document-restore", {
        kind: "success",
        scope: BUSINESS_VISIT_TOAST_SCOPE,
        text: t(accepted ? "business.document_delete.restored_in_records" : "business.document_delete.restored"),
        action: { label: t("business.document_delete.view"), run: () => openPanel(restoredTarget) },
      });
    } catch (error) {
      if (purgedBefore(error)) {
        key.current = null;
        showToast({ kind: "info", text: t("business.document_delete.purged_already") });
        changed(DOCUMENT_REMOVED);
      } else setFailure(referenceCode(error));
    } finally { inFlight.current = false; setBusy(false); }
  };
  if (!chosen?.capabilities.includes("approve") || !source.restoreDocument) return null;
  return <span className="inline-flex flex-col items-start"><button type="button" className={className} disabled={busy} onClick={() => void restore()}>{t("common.restore")}</button>{failure ? <span role="alert" className="text-[14px] text-[#9e2f39] dark:text-[#ec9aa0]">{t("business.document_delete.restore_failed")} <ReferenceCode reference={failure} /></span> : null}</span>;
}

/** "Eliminar definitivamente" in Eliminados: the owner confirms, the server purges, and there is no undo. */
export function PurgeDocumentButton({ target, className }: { target: DeleteDocumentTarget; className: string }) {
  const { t } = useTranslation();
  const { source, chosen } = useBusiness();
  const changed = useWorkspaceChanged();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const key = useRef<string | null>(null);
  const inFlight = useRef(false);
  const close = () => { if (!inFlight.current) { setOpen(false); setFailure(null); } };
  const purge = async () => {
    if (!source.purgeDocument || inFlight.current) return;
    inFlight.current = true;
    key.current ??= randomId();
    setBusy(true);
    setFailure(null);
    try {
      await source.purgeDocument(target.id, key.current);
      key.current = null;
      setOpen(false);
      changed(DOCUMENT_REMOVED);
      showToast({ kind: "success", text: t("business.document_delete.purged") });
    } catch (error) {
      setFailure(referenceCode(error));
    } finally { inFlight.current = false; setBusy(false); }
  };
  if (!chosen?.capabilities.includes("approve") || !source.purgeDocument) return null;
  return <>
    <Tooltip content={t("business.document_delete.purge")} side="top"><button type="button" data-testid="purge-document" aria-label={t("business.document_delete.purge_label", { name: target.name })} onClick={() => { setFailure(null); setOpen(true); }} className={`${className} rounded-full`}><Trash2 size={17} aria-hidden="true" /></button></Tooltip>
    {open ? <ConfirmDialog isOpen title={t("business.document_delete.purge_title")} description={t("business.document_delete.purge_description")} confirmLabel={t("business.document_delete.purge")} cancelLabel={t("common.cancel")} isBusy={busy} onCancel={close} onConfirm={() => void purge()} error={failure ? <>{t("business.document_delete.purge_failed")} <ReferenceCode reference={failure} /></> : null}><DeleteFacts target={target} withState={false} /></ConfirmDialog> : null}
  </>;
}
