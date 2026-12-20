"use client";

import { useRef, useState } from "react";
import { FilePlus2, Unlink } from "lucide-react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { BusinessDossier } from "@/lib/business-dossier";
import { getChosenGrant } from "@/lib/business-grant";
import { documentFamily } from "@/lib/counterparty-term";
import { randomId } from "@/lib/random-id";
import { receiptPartFailure, STALE_PART_WORD } from "@/lib/receipt-part-errors";
import { sentByName } from "@/lib/sent-by";
import { useBusiness } from "../BusinessWorkspace";
import { DeleteFacts, DocumentThumbnail } from "../DocumentDeleteControls";
import { MenuItem } from "../ReceiptReviewFooter";
import { useChannelLabel } from "../business-ui";
import { useShownRecord } from "../useShownRecord";
import { RECORD_SAVED, useWorkspaceChanged } from "../workspace-changes";

export function useReceiptPartActions({ dossier, onProblem }: {
  dossier: BusinessDossier | null; onProblem: (problem: { text: string; retry?: () => void } | null) => void;
}) {
  const { t } = useTranslation();
  const { openReceiptPart, openPanel, source } = useBusiness();
  const changed = useWorkspaceChanged();
  const shown = useShownRecord(dossier?.draft_id ?? "");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const key = useRef<string | null>(null);
  const separate = async () => {
    if (!dossier || !source.separateParts || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    onProblem(null);
    const grant = getChosenGrant();
    try {
      await source.separateParts(dossier.draft_id, key.current ??= randomId());
      if (getChosenGrant() !== grant || !shown(dossier.draft_id)) return;
      key.current = null;
      changed(RECORD_SAVED);
      openPanel({ kind: "inbox" });
    } catch (error) {
      if (getChosenGrant() !== grant || !shown(dossier.draft_id)) return;
      const failure = receiptPartFailure(error);
      if (failure === STALE_PART_WORD) changed(RECORD_SAVED);
      onProblem({
        text: t(failure ? [failure, "business.reception_preview.error"] : "business.reception_preview.error"),
        ...(failure === STALE_PART_WORD ? {} : { retry: () => { if (getChosenGrant() === grant) void separate(); } }),
      });
    } finally {
      inFlight.current = false;
      setBusy(false);
      setConfirm(false);
    }
  };
  return {
    busy, confirm,
    add: () => { if (dossier) openReceiptPart?.(dossier.draft_id); },
    ask: () => { if (dossier?.hand_edits) setConfirm(true); else void separate(); },
    cancel: () => setConfirm(false),
    separate: () => void separate(),
  };
}

type PartActions = ReturnType<typeof useReceiptPartActions>;

export function ReceiptPartActions({ dossier, disabled, actions }: {
  dossier: BusinessDossier; disabled: boolean; actions: PartActions;
}) {
  const { t } = useTranslation();
  return <>
    {dossier.add_part_available ? <MenuItem icon={FilePlus2} label={t("business.intake.add_part")} testId="receipt-add-part" disabled={disabled}
      onSelect={actions.add} /> : null}
    {dossier.separate_available ? <MenuItem icon={Unlink} label={t("business.dossier.parts.separate")} testId="receipt-separate" disabled={disabled || actions.busy}
      onSelect={actions.ask} /> : null}
  </>;
}

export function ReceiptPartConfirmation({ dossier, actions }: { dossier: BusinessDossier; actions: PartActions }) {
  const { t } = useTranslation();
  const channelLabel = useChannelLabel();
  if (!actions.confirm) return null;
  const { facts } = dossier;
  const parts = dossier.parts ?? [];
  const title = dossier.title ?? t("business.document_delete.unnamed");
  return <ConfirmDialog isOpen title={t("business.dossier.parts.separate_title")} description={t("business.dossier.parts.separate_warning")}
      confirmLabel={t("business.dossier.parts.separate")} cancelLabel={t("common.cancel")} isBusy={actions.busy}
      onCancel={actions.cancel} onConfirm={actions.separate}>
      <DeleteFacts withThumbnail={false} target={{
        id: dossier.draft_id, name: title, merchant: facts.counterparty.value,
        family: documentFamily(dossier.document_type), date: facts.occurred_on.value,
        amount: facts.amount.value, currency: facts.currency.value,
        filename: t("business.intake.files_count", { count: parts.length }),
        state: dossier.bandeja_group?.label ? t(`business.bandeja.label.${dossier.bandeja_group.label}`) : null,
      }} />
      <ul className="mt-4 space-y-2">
        {parts.map(part => {
          const source = dossier.sources.find(source => source.kind === "attachment" && source.connection_id === part.receipt_id);
          return <li className="flex items-center gap-3 text-[13px]" key={part.receipt_id}>
            <DocumentThumbnail pdf receipt={{ id: part.receipt_id, preview_media_type: source?.kind === "attachment" ? source.preview_media_type : null }} />
            <div><p className="break-all font-medium">{part.filename ?? t("business.document_delete.unnamed")}</p>
              <p>{channelLabel(part.channel)} · {part.sent_by ? sentByName(t, part.sent_by) : t("business.dossier.row.no_data")}</p>
            </div>
          </li>;
        })}
      </ul>
    </ConfirmDialog>;
}
