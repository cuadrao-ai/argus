"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowRightLeft, ReceiptText, UserRound } from "lucide-react";
import { useTranslation } from "react-i18next";
import { personName } from "@/lib/person-name";
import type { BusinessDossier } from "@/lib/business-dossier";
import { useBusiness } from "./BusinessWorkspace";
import { RECORD_SAVED, useWorkspaceChanged } from "./workspace-changes";
import { primaryButtonClass, quietButtonClass, secondaryButtonClass } from "./business-ui";
import { SURFACE_CARD } from "./foundation/surfaces";
import { useShownRecord } from "./useShownRecord";
import { recordToastScope, retryUndo, showUndoFailed } from "./foundation/toast-outcomes";
import { clearToastScope, showToast } from "./foundation/toasts";
import { MenuCheckItem, useCloseMoreMenu } from "./ReceiptReviewFooter";
import { Switch } from "@/components/ui/Switch";

/**
 * What the record is marked as, and the two decisions that are people's:
 * whoever the server lets change the record's facts marks a receipt as
 * personal or takes the mark back (a new revision each way), so the owner
 * can always undo someone else's mark in one tap; a prepare-holder who is not the owner
 * answers whether a personal receipt with a fiscal number goes into the 606,
 * when the server says the caller may. The owner reads that answer; the app never gives it.
 * In Más a third switch says whether the record is a sale, when the server allows that change.
 */
type MarkProblem = { text: string; retry: () => void };
type Retype = { confirm: () => Promise<boolean> };

export function useReceiptMarksActions({ dossier, busy = false, onBusyChange, onChanged, retype, onProblem }: {
  dossier: BusinessDossier | null; busy?: boolean; onBusyChange?: (busy: boolean) => void;
  onChanged: (next: BusinessDossier) => void; retype?: Retype;
  onProblem?: (problem: MarkProblem | null) => void;
}) {
  const { t } = useTranslation();
  const { source } = useBusiness();
  const changed = useWorkspaceChanged();
  const scope = dossier ? recordToastScope(dossier.draft_id, dossier.version) : null;
  const shown = useShownRecord(scope ?? "");
  useEffect(() => {
    if (busy && scope) clearToastScope(scope);
  }, [busy, scope]);
  const [working, setLocalWorking] = useState(false);
  const inFlight = useRef(false);
  const setWorking = (value: boolean) => { setLocalWorking(value); onBusyChange?.(value); };
  const [problem, setProblem] = useState<string | null>(null);
  const [retry, setRetry] = useState<(() => void) | null>(null);
  // The dossier reports failures outside Más, even if the person left the menu while a save was running.
  const clearProblem = () => { if (onProblem) onProblem(null); else setProblem(null); };
  const fail = (text: string, again: () => void) => {
    if (onProblem) onProblem({ text, retry: again });
    else {
      setProblem(text);
      setRetry(() => again);
    }
  };
  const whileWorking = async (command: () => Promise<void>) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setWorking(true);
    try {
      await command();
    } finally {
      inFlight.current = false;
      setWorking(false);
    }
  };
  const run = (call: () => Promise<BusinessDossier>, failure: string) => whileWorking(async () => {
    clearProblem();
    try {
      onChanged(await call());
      changed(RECORD_SAVED);
    } catch {
      fail(failure, () => void run(call, failure));
    }
  });
  const offerUndo = (record: BusinessDossier, text: string, restored: string, call: (key: string) => Promise<BusinessDossier>) => {
    const undoScope = recordToastScope(record.draft_id, record.version);
    const restore = retryUndo(call);
    let offered: number | undefined;
    const undo = () => { if (shown(undoScope)) void whileWorking(async () => {
      try {
        const next = await restore();
        if (!shown(undoScope)) return;
        onChanged(next);
        changed(RECORD_SAVED);
        showToast({ kind: "success", text: restored });
      } catch (error) {
        if (!shown(undoScope)) return;
        if ((error as { code?: unknown } | null)?.code === "business_document_purged") {
          showToast({ kind: "info", text: t("business.document_delete.purged_already") });
        } else offered = showUndoFailed(t, undoScope, undo, offered);
      }
    }); };
    offered = showToast({ kind: "success", text, scope: undoScope, action: { label: t("business.transactions.undo"), run: undo } });
  };
  const disabled = busy || working;
  // Flips first; a refusal rolls the switch back and says so. A done change offers Deshacer.
  const markPersonal = async (next: boolean) => {
    if (!dossier) return;
    clearProblem();
    try {
      const marked = await source.markPersonal(dossier.draft_id, dossier.version, next, crypto.randomUUID());
      onChanged(marked);
      changed(RECORD_SAVED);
      const words = (on: boolean) => t(on ? "business.marks.marked_personal" : "business.marks.unmarked_personal");
      offerUndo(marked, words(next), words(!next), key => source.markPersonal(dossier.draft_id, marked.version, !next, key));
    } catch (error) {
      fail(t("business.marks.mark_failed", "We could not save the change. Try again."), () => void once(markPersonal, next).catch(() => undefined));
      throw error;
    }
  };
  // In Más the two decisions are rows; one change at a time, and the 606 answer flips first like Personal.
  const once = (change: (next: boolean) => Promise<void>, next: boolean) => whileWorking(() => change(next));
  const decide606 = async (next: boolean) => {
    if (!dossier) return;
    clearProblem();
    try {
      onChanged(await source.decideFiscalInclusion(dossier.draft_id, dossier.version, next, crypto.randomUUID()));
      changed(RECORD_SAVED);
    } catch (error) {
      fail(t("business.marks.decide_failed", "We could not save the answer. Try again."), () => void once(decide606, next).catch(() => undefined));
      throw error;
    }
  };
  // The type changes through the one command that owns it; Deshacer sends the other type on the revision this change left.
  const markSale = async (next: boolean, key = crypto.randomUUID()) => {
    clearProblem();
    if (!dossier || !retype) return;
    if (!(await retype.confirm())) return;
    const failed = t("business.marks.mark_failed", "We could not save the change. Try again.");
    const type = (on: boolean) => on ? "venta" as const : "recibo" as const;
    try {
      const typed = await source.setDocumentType(dossier.draft_id, dossier.version, type(next), key);
      onChanged(typed);
      changed(RECORD_SAVED);
      const words = (on: boolean) => t(on ? "business.marks.marked_sale" : "business.marks.marked_purchase");
      offerUndo(typed, words(next), words(!next), key => source.setDocumentType(dossier.draft_id, typed.version, type(!next), key));
    } catch (error) {
      fail(failed, () => void once((value) => markSale(value, key), next).catch(() => undefined));
      throw error;
    }
  };
  return { disabled, run, problem, retry, togglePersonal: (next: boolean) => once(markPersonal, next), toggle606: (next: boolean) => once(decide606, next), toggleSale: (next: boolean) => once(markSale, next) };
}

type MarksActions = ReturnType<typeof useReceiptMarksActions>;

function MarksProblemLine({ actions, bare }: { actions: MarksActions; bare?: boolean }) {
  const { t } = useTranslation();
  const { problem, retry, disabled } = actions;
  return problem ? (
    <p role="alert" data-testid="receipt-marks-problem" className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-[#9e2f39] dark:text-[#ec9aa0] ${bare ? "px-3 py-2" : "mt-3"}`}>
      {problem}
      {retry ? <button type="button" role={bare ? "menuitem" : undefined} disabled={disabled} onClick={retry} className={quietButtonClass}>{t("common.retry", "Retry")}</button> : null}
    </p>
  ) : null;
}

export function ReceiptMarksMenu({ dossier, actions, canRetype, disabled }: {
  dossier: BusinessDossier; actions: MarksActions; canRetype: boolean; disabled: boolean;
}) {
  const { t } = useTranslation();
  const closeMenu = useCloseMoreMenu();
  const canPrepare = dossier.capabilities.includes("prepare");
  const personal = dossier.personal === true;
  const sale = dossier.document_type === "venta";
  return <>
    <MenuCheckItem icon={UserRound} testId="receipt-mark-personal" label={t("business.marks.mark_personal", "Personal")} hint={t("business.marks.personal_help", "It does not count in the Business totals.")} checked={personal} disabled={disabled || !dossier.facts_editable} onChange={actions.togglePersonal} />
    {personal && dossier.fiscal_question_applies === true ? (
      <MenuCheckItem icon={ReceiptText} testId="receipt-606" label={sale ? t("business.marks.include_607") : t("business.marks.include_606", "Include in the 606")} checked={dossier.include_606 === true} disabled={disabled || !canPrepare || !dossier.fiscal_inclusion_available} onChange={actions.toggle606} />
    ) : null}
    {canRetype ? <MenuCheckItem icon={ArrowRightLeft} testId="receipt-mark-sale" label={t("business.intake.type_venta")} hint={sale ? t("business.marks.sale_help_on") : t("business.marks.sale_help_off")} checked={sale} disabled={disabled} onChange={next => { closeMenu(); return actions.toggleSale(next); }} /> : null}
    <MarksProblemLine actions={actions} bare />
  </>;
}

export default function ReceiptMarksCard({ dossier, busy, onBusyChange, onChanged, bare = false, retype, onProblem }: {
  dossier: BusinessDossier; busy?: boolean; onBusyChange?: (busy: boolean) => void;
  onChanged: (next: BusinessDossier) => void; bare?: boolean; retype?: Retype;
  onProblem?: (problem: MarkProblem | null) => void;
}) {
  const { t } = useTranslation();
  const { source, chosen } = useBusiness();
  const actions = useReceiptMarksActions({ dossier, busy, onBusyChange, onChanged, retype, onProblem });
  const { disabled, run, togglePersonal } = actions;
  const canMarkPersonal = dossier.facts_editable === true;
  const owner = !chosen || chosen.role === "owner";
  const personal = dossier.personal === true;
  const inclusion = dossier.include_606 ?? null;
  const answeredBy = dossier.include_606_by ? personName(t, dossier.include_606_by) : "";
  if (bare) return <ReceiptMarksMenu dossier={dossier} actions={actions} canRetype={!!retype} disabled={disabled} />;

  return (
    <div className={SURFACE_CARD} data-testid="receipt-marks-card">
      {canMarkPersonal ? (
        <div className="flex items-center justify-between gap-4 mt-4 border-t border-[#DCE0DA] pt-4 dark:border-white/10">
          <span className="min-w-0">
            <span className="block text-[15px] font-medium text-[#172b26] dark:text-white">{t("business.marks.mark_personal", "Personal")}</span>
            <span className="block text-[13px] text-[#56635e] dark:text-white/70">{t("business.marks.personal_help", "It does not count in the Business totals.")}</span>
          </span>
          <Switch testId="receipt-mark-personal" label={t("business.marks.mark_personal", "Personal")} checked={personal} disabled={disabled} onChange={togglePersonal} />
        </div>
      ) : null}
      {dossier.fiscal_question_applies === true ? (
        <div className="mt-4 border-t border-[#DCE0DA] pt-4 dark:border-white/10" data-testid="receipt-606">
          {inclusion === null && dossier.fiscal_inclusion_available ? (
            <>
              <p className="text-[14px] font-medium text-black dark:text-white">{t("business.marks.question_606", "Include in the 606?")}</p>
              <div className="mt-3 flex gap-2">
                <button type="button" data-testid="receipt-606-yes" disabled={disabled} onClick={() => void run(() => source.decideFiscalInclusion(dossier.draft_id, dossier.version, true, crypto.randomUUID()), t("business.marks.decide_failed", "We could not save the answer. Try again."))} className={primaryButtonClass}>{t("common.yes", "Yes")}</button>
                <button type="button" data-testid="receipt-606-no" disabled={disabled} onClick={() => void run(() => source.decideFiscalInclusion(dossier.draft_id, dossier.version, false, crypto.randomUUID()), t("business.marks.decide_failed", "We could not save the answer. Try again."))} className={secondaryButtonClass}>{t("common.no", "No")}</button>
              </div>
            </>
          ) : (
            <p className="text-[14px] text-black/75 dark:text-white/80" data-testid="receipt-606-state">
              {inclusion === true
                ? (owner ? t("business.marks.included_606", "Included in the 606") : t("business.marks.included_606_by", "Included in the 606 by {{name}}", { name: answeredBy }))
                : inclusion === false
                  ? (owner ? t("business.marks.excluded_606", "Not included in the 606") : t("business.marks.excluded_606_by", "Left out of the 606 by {{name}}", { name: answeredBy }))
                  : t("business.marks.pending_606", "Waiting for the accountant")}
            </p>
          )}
        </div>
      ) : null}
      <MarksProblemLine actions={actions} />
    </div>
  );
}
