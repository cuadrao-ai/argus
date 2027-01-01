"use client";

import { useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { BusinessDossier } from "@/lib/business-dossier";
import { getChosenGrant } from "@/lib/business-grant";
import { resolveLanguage } from "@/lib/language-features";
import { randomId } from "@/lib/random-id";
import { STALE_PART_WORD } from "@/lib/receipt-part-errors";
import { handTitleFocus } from "../bandeja-order";
import { formatDay, formatMoney } from "../business-format";
import { primaryButtonClass } from "../business-ui";
import { useBusiness } from "../BusinessWorkspace";
import type { ReceiptJump, ReceiptPlace, ReceiptReviewFrameProps } from "../ReceiptReviewFrame";
import { recordWayBack } from "../record-tray";
import { useShownRecord } from "../useShownRecord";
import { RECORD_SAVED, useWorkspaceChanged } from "../workspace-changes";
import DossierDocument, { type DossierFile } from "./DossierDocument";
import type { ReceiptFraming } from "./ReceiptSpotlight";
import { BandejaLabelPill, DossierStatus } from "./DossierHeader";
import { DossierCard } from "./DossierParts";
import { ReadStateDelete } from "./DossierReadFailure";
import { receiptTarget } from "./held-rows";
import styles from "./dossier.module.css";

const words = "business.receipt_documents";
const checkbox = "h-4 w-4 shrink-0 cursor-pointer accent-[#265d47] dark:accent-[#98dcb1]";

type DocumentsFrameInput = {
  file: DossierFile | null; place: ReceiptPlace | null; jump: ReceiptJump | null;
  onDelete?: () => void; confirmBar: ReactNode; blocked: boolean; refresh: () => void;
};

/** The upload has evidence, not editable facts. Only its unanswered indexes are selectable.
 * Its record owns the frame and viewer before and after the list of documents lands. */
export default function useReceiptDocuments(dossier: BusinessDossier | null, framing: ReceiptFraming): ((input: DocumentsFrameInput) => ReceiptReviewFrameProps) | null {
  const { t, i18n } = useTranslation();
  const { source, openPanel, panel } = useBusiness();
  const locale = i18n.resolvedLanguage ?? resolveLanguage({});
  const changed = useWorkspaceChanged();
  const list = dossier?.document_list;
  const listId = dossier?.document_list ? dossier.draft_id : null;
  const shown = useShownRecord(listId ?? "");
  const [owner, setOwner] = useState(listId);
  const [picked, setPicked] = useState<ReadonlySet<number> | null>(null);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const sending = useRef<string | null>(null);
  const replay = useRef<{ body: string; key: string } | null>(null);
  if (owner !== listId) {
    setOwner(listId);
    setPicked(null);
    setSaving(false);
    setFailure(null);
  }
  if (!dossier || !list) return null;
  return ({ file, place, jump, onDelete, confirmBar, blocked, refresh }) => {
    const available = list.documents.filter(row => !row.draft_id).map(row => row.index);
    const selected = available.filter(index => picked ? picked.has(index) : !list.converted);
    const count = selected.length;
    const canCreate = list.create_available && !!source.createDocuments;
    const disabled = saving || blocked;
    const noData = t("business.dossier.row.no_data");
    const name = file?.filename ?? dossier.title ?? t("business.document_delete.unnamed");
    const recordId = panel?.kind === "receipt" ? panel.receiptId : dossier.draft_id;
    const from = panel?.kind === "receipt" || panel?.kind === "draft" ? panel : null;
    const openChild = (draftId: string, made?: string[]) => {
      handTitleFocus(draftId);
      const run = from?.reviewList;
      const reviewList = run && made && run.receiptIds.includes(recordId) ? {
        ...run,
        receiptIds: run.receiptIds.flatMap(id => id === recordId ? made : [id]),
        ...(run.scope === "inbox" && { replacing: recordId }),
      } : run?.receiptIds.includes(draftId) ? run
        : !run && made && made.length > 1 ? { scope: "batch" as const, receiptIds: made } : undefined;
      openPanel({ ...receiptTarget(draftId, { receipt_id: null, draft_id: draftId }), list: from?.list ?? "inbox", ...(reviewList && { reviewList }) });
    };
    const create = async () => {
      if (!source.createDocuments || !canCreate || !count || sending.current === dossier.draft_id || disabled) return;
      const grant = getChosenGrant();
      const { draft_id: id, version } = dossier;
      const body = JSON.stringify([id, version, selected]);
      if (replay.current?.body !== body) replay.current = { body, key: randomId() };
      sending.current = id;
      setSaving(true);
      setFailure(null);
      try {
        const { draft_ids: ids } = await source.createDocuments(id, version, selected, replay.current.key);
        if (getChosenGrant() !== grant) return;
        changed(RECORD_SAVED);
        if (shown(id) && ids.length) openChild(ids[0], ids);
      } catch (error) {
        if (getChosenGrant() !== grant || !shown(id)) return;
        const { code, status } = (error ?? {}) as { code?: string; status?: number };
        const stale = code === "stale_version" || code === "business_draft_not_open";
        setFailure(t(stale ? STALE_PART_WORD : "business.dossier.refused"));
        if (stale) changed(RECORD_SAVED);
        if (stale || status === 401 || status === 403 || status === 404) refresh();
      } finally {
        if (sending.current === id) sending.current = null;
        if (shown(id)) setSaving(false);
      }
    };
    const body = <DossierCard title={t("business.dossier.read_purchases_title")}>
      {canCreate ? <div className="flex min-h-11 items-center justify-between gap-2 border-b border-black/[0.06] text-[13px] dark:border-white/10">
        <label className="flex min-h-11 cursor-pointer items-center gap-3">
          <input type="checkbox" className={checkbox} checked={count === available.length}
            ref={box => { if (box) box.indeterminate = count > 0 && count < available.length; }}
            disabled={disabled} onChange={event => setPicked(new Set(event.target.checked ? available : []))} />
          {t(`${words}.select_all`)}
        </label>
        <span aria-live="polite" className="tabular-nums text-black/55 dark:text-white/65">{t(`${words}.selected`, { count })}</span>
      </div> : null}
      <ul className={`${styles.documentRows} divide-y divide-black/[0.06] dark:divide-white/10`}>
        {list.documents.map(row => {
          const child = row.draft_id;
          const label = row.bandeja_group?.label;
          const merchant = row.merchant || noData;
          return <li key={row.index} className={`${styles.documentRow} flex items-center gap-3 text-[14px] last:rounded-b-surface`}>
            {canCreate ? child ? <span aria-hidden="true" data-checkbox-slot="" className="w-4 shrink-0" />
              : <input aria-label={merchant} className={checkbox} type="checkbox" checked={selected.includes(row.index)}
                  disabled={disabled} onChange={event => {
                    const next = new Set(selected);
                    if (event.target.checked) next.add(row.index); else next.delete(row.index);
                    setPicked(next);
                    framing.onPage(row.page);
                  }} /> : null}
            <button type="button" disabled={disabled} onClick={() => child ? openChild(child) : framing.onPage(row.page)}
              className="flex min-h-14 min-w-0 flex-1 items-center justify-between gap-2 rounded-item py-2 text-left text-[#172b26] dark:text-white">
              <span className="min-w-0">
                <span className="block truncate font-medium" title={merchant}>{merchant}</span>
                <span className="block text-[13px] text-black/55 dark:text-white/65">{formatDay(row.occurred_on, locale) || noData} · {t(`${words}.page`, { page: row.page })}</span>
              </span>
              <span className="flex shrink-0 flex-col items-end gap-1">
                <span className="cuadrao-amount tabular-nums">{formatMoney(row.amount, row.currency, locale) || noData}</span>
                {label ? <BandejaLabelPill label={label} small /> : row.bandeja_group?.group === "eliminados" ? t("business.document_delete.deleted_state") : null}
              </span>
            </button>
          </li>;
        })}
      </ul>
    </DossierCard>;
    const reason = dossier.bandeja_group?.reason;
    return { recordId, back: recordWayBack(from), title: name,
      status: list.converted ? null : <DossierStatus label={dossier.bandeja_group?.label}>
        {reason ? <span className="text-[13px] text-[#56635e] dark:text-white/70">{t(`business.attention_short.${reason}`)}</span> : null}
      </DossierStatus>,
      place: list.converted || saving ? null : place, jump: list.converted ? null : jump,
      tab: "general", onTab: () => {}, tabs: [{ key: "general", content: body }],
      notices: failure ? <p role="alert">{failure}</p> : null,
      documentBelow: true, document: <DossierDocument file={file} framing={framing} />,
      footer: confirmBar ?? (canCreate || onDelete ? <div className="flex items-center justify-between gap-2">
        {onDelete ? <ReadStateDelete onClick={onDelete} disabled={disabled} /> : null}
        {canCreate ? <button type="button" data-review-primary="" className={`${primaryButtonClass} ml-auto`} aria-busy={saving} disabled={!count || disabled} onClick={() => void create()}>
          {count ? t(`${words}.create`, { count }) : t(`${words}.create_none`)}
        </button> : null}
      </div> : null),
    };
  };
}
