"use client";

import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { BusinessCaptureInput } from "@/lib/business-api";
import { factsRevision, type BusinessDossier } from "@/lib/business-dossier";
import { getChosenGrant } from "@/lib/business-grant";
import type { DeleteDocumentTarget } from "../DocumentDeleteControls";
import { useDocumentDelete } from "../DocumentDeleteControls";
import { useReceiptMarksActions } from "../ReceiptMarksCard";
import { useBusiness } from "../BusinessWorkspace";
import { useManualCaptureDialog } from "../ManualCaptureDialog";
import { useReceiptPartActions } from "./ReceiptPartActions";

export function useDossierMoreActions({ dossier, busy, target, initialPreview, onChanged, onProblem, onNoteUnavailable, onNoteSaved }: {
  dossier: BusinessDossier | null;
  busy: boolean;
  target: DeleteDocumentTarget | null;
  initialPreview: boolean;
  onChanged: (dossier: BusinessDossier) => void;
  onNoteUnavailable: () => void;
  onNoteSaved: (dossier: BusinessDossier) => void;
  onProblem: (problem: { text: string; retry?: () => void } | null) => void;
}) {
  const { chosen, source } = useBusiness();
  const { t } = useTranslation();
  // Do not start a live command before the directory has selected its grant.
  const scopeReady = source.mode !== "live" || Boolean(chosen && chosen.grant_id === getChosenGrant());
  const deletion = useDocumentDelete(target, { initialPreview });
  const parts = useReceiptPartActions({ dossier, onProblem });
  const [markBusy, setMarkBusy] = useState(false);
  const [confirmation, setConfirmation] = useState<{ answer: (go: boolean) => void; sale: boolean } | null>(null);
  const retypeInFlight = useRef(false);
  const confirmRetype = async () => {
    if (!dossier || !scopeReady || retypeInFlight.current) return false;
    const sale = dossier.document_type === "venta";
    const clears = sale ? Boolean(dossier.dgii?.income_type || dossier.sale_payment?.form) : Boolean(dossier.dgii?.category || dossier.dgii?.payment_method);
    if (!clears) return true;
    retypeInFlight.current = true;
    return new Promise<boolean>(answer => setConfirmation({ sale, answer }));
  };
  const answerRetype = (go: boolean) => {
    if (!retypeInFlight.current) return;
    retypeInFlight.current = false;
    confirmation?.answer(go);
    setConfirmation(null);
  };
  const [captureOpen, setCaptureOpen] = useState(false);
  const [captureTarget, setCaptureTarget] = useState<BusinessCaptureInput["draft"]>();
  const [captureRevision, setCaptureRevision] = useState<number>();
  const [captureRetained, setCaptureRetained] = useState(false);
  const [capturePending, setCapturePending] = useState(false);
  const marks = useReceiptMarksActions({ dossier, busy: busy || captureRetained, onBusyChange: setMarkBusy, onChanged, onProblem, retype: { confirm: confirmRetype } });
  const startNote = () => {
    if (!dossier) return;
    setCaptureTarget({ draft_id: dossier.draft_id, version: dossier.version });
    setCaptureRevision(factsRevision(dossier));
    setCaptureOpen(true);
  };
  const captureDialog = useManualCaptureDialog({
    isOpen: captureOpen, target: captureTarget, revision: captureRevision,
    onClose: () => setCaptureOpen(false), onPending: setCapturePending, onRetained: setCaptureRetained,
    onUnavailable: onNoteUnavailable,
    onSaved: saved => { setCaptureOpen(false); onNoteSaved(saved); },
  });
  return {
    scopeReady, confirmRetype, deletion, parts, marks, markBusy: markBusy || parts.busy,
    typeConfirmation: confirmation ? {
      description: confirmation.sale ? t("business.dossier.placeholder.type_clears_sale_choices") : t("business.dossier.type_clears_choices", "Changing the type clears the expense type and payment form."),
      cancel: () => answerRetype(false), confirm: () => answerRetype(true),
    } : null,
    captureOpen, setCaptureOpen, captureRetained, capturePending, captureDialog, startNote,
  };
}
