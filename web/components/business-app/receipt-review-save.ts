import serverWords from "@cuadrao/shared/records-file-words.json";
import type { TFunction } from "i18next";
import { businessDateMessage } from "@/lib/business-date-errors";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { BusinessDossier, BusinessFactPatch, BusinessMontosReview } from "@/lib/business-dossier";
import type { DgiiDeclaration, DgiiFields, DgiiReview, PurchaseChoice } from "@/lib/business-dgii";
import { recordGone, referenceCode, refusedForGood } from "@/lib/failure-screen";
import { resolveLanguage } from "@/lib/language-features";
import { randomId } from "@/lib/random-id";
import type { BusinessDataSource } from "./business-data";
import type { GoneAnswer } from "./foundation/toast-outcomes";
import { readAfterConflict } from "./dossier/deleted-since";
import { recordForm } from "./dossier/fiscal-rows";
import type { DocumentType, ReviewRow } from "./receipt-fact-rows";

/** A dossier row that saves on its own: a fact, or one of the owner's two 606 choices. */
export type SaveRow = ReviewRow;

/** One edit, by the write that owns its fact. */
export type ReviewChange =
  | { write: "montos"; montos: BusinessMontosReview }
  | { write: "facts"; facts: BusinessFactPatch }
  | { write: "fiscal"; fiscal: Partial<DgiiReview["fiscal"]> }
  | { write: "purchase"; purchase: PurchaseChoice }
  | { write: "income_type"; incomeType: string }
  | { write: "sale_payment"; form: string }
  | { write: "type"; documentType: DocumentType };

export type FailedSave = { state: "failed"; message: string } & (
  | { kind: "named"; reference: null }
  | { kind: "refused" | "permanent" | "lost" | "stale"; reference: string }
);
export type RowSave = { state: "saving" } | FailedSave;

/** What a person has typed into an open row. */
export type RowEdit = { change: ReviewChange; invalid: boolean };
type OpenRow = { edit: RowEdit | null; tried: boolean };

type Attempt = { change: ReviewChange; base?: BusinessDossier; key?: string };
const reasonPaths = new Map(Object.entries(serverWords.reason_paths));

/** Both editors use the record's own words first. A newly refused value can be absent from its saved reasons. */
export function rowSaveFailure(error: unknown, t: TFunction, locale: string, dossier: BusinessDossier, field: string, unconfirmed: string): FailedSave {
  const problem = (error ?? {}) as { code?: string; status?: number; cause?: { code?: string } };
  if (refusedForGood(error)) {
    const refusal = problem.cause && refusedForGood(problem.cause) ? problem.cause : problem;
    const message = t(refusal.code === "email_capture_unavailable" ? "business.email.activate_failed" : "business.lifecycle.errors.business_unavailable");
    return { state: "failed", kind: "permanent", message, reference: referenceCode(refusal) };
  }
  const { code, status } = problem;
  if (status && status >= 400 && status < 500) {
    const path = code && (dossier.reasons?.[code]?.words ?? reasonPaths.get(code));
    const reason = (path && t(path, "")) || businessDateMessage(error, t, locale, field)
      || (code === "fact_required" ? t("business.dossier.field_required", { field })
        : t([`business.dgii.error.${code}`, `business.dossier.blocker.${code}`], { defaultValue: "" }));
    if (reason) return { state: "failed", kind: "named", message: reason, reference: null };
    return { state: "failed", kind: "refused", message: t("business.dossier.placeholder.save_refused", { field }), reference: referenceCode(error) };
  }
  return { state: "failed", kind: "lost", message: unconfirmed, reference: referenceCode(error) };
}

function currentFiscal(dossier: BusinessDossier): DgiiReview["fiscal"] {
  const fiscal = dossier.facts.fiscal;
  return { rnc: fiscal?.rnc.value ?? null, ncf: fiscal?.ecf.value ?? fiscal?.ncf.value ?? null, itbis: fiscal?.itbis.value ?? null };
}

/** The declaration a write goes with: the record's own, or a blank one of its form. One saved for the other form is not the record's. */
function keptDeclaration(dossier: BusinessDossier, fields: DgiiFields | null): DgiiDeclaration | null {
  const form = recordForm(dossier);
  if (dossier.dgii?.form === form) return dossier.dgii;
  if (!fields) return null;
  const blank: DgiiDeclaration = { form };
  for (const field of fields[form]) if (!(field.name in currentFiscal(dossier))) blank[field.name] = null;
  if (form === "606") { blank.actual_refund = false; blank.purchase_activity_id = null; }
  return blank;
}

/** Whether the edit says anything the record does not already say. */
export function changesRecord(dossier: BusinessDossier, change: ReviewChange): boolean {
  if (change.write === "facts") return Object.entries(change.facts).some(([name, next]) => {
    const fact = dossier.facts[name as keyof BusinessFactPatch];
    return fact?.state !== next.state || JSON.stringify(fact.value) !== JSON.stringify(next.value);
  });
  if (change.write === "fiscal") {
    const current = currentFiscal(dossier);
    return Object.entries(change.fiscal).some(([name, next]) => (current[name as keyof typeof current] ?? "") !== (next ?? ""));
  }
  if (change.write === "type") return change.documentType !== dossier.document_type;
  return true;
}

function send(source: BusinessDataSource, dossier: BusinessDossier, change: ReviewChange, fields: DgiiFields | null, key: string): Promise<BusinessDossier> {
  const { draft_id: id, version } = dossier;
  if (change.write === "montos") {
    if (!source.reviewMontos) throw Object.assign(new Error("amount review unavailable"), { code: "fields_unavailable" });
    return source.reviewMontos(id, version, change.montos, key);
  }
  if (change.write === "facts") return source.reviewDraft(id, version, change.facts, key);
  if (change.write === "purchase") return source.reviewPurchase(id, version, change.purchase, key);
  if (change.write === "type") return source.setDocumentType(id, version, change.documentType, key);
  if (change.write === "sale_payment") return source.reviewSalePayment(id, version, change.form, key);
  const declaration = keptDeclaration(dossier, fields);
  if (!declaration) throw Object.assign(new Error("tax fields unavailable"), { code: "fields_unavailable" });
  // The 607 has no write for one answer: the type of income goes with the declaration as it stands.
  if (change.write === "income_type") return source.reviewFiscal(id, version, { fiscal: currentFiscal(dossier), declaration: { ...declaration, income_type: change.incomeType } }, key);
  return source.reviewFiscal(id, version, { fiscal: { ...currentFiscal(dossier), ...change.fiscal }, declaration }, key);
}

/**
 * Saves each edit on its own, one at a time, each on the revision the last one
 * left. A failed row keeps what it needs to try again. A save whose outcome
 * never came back retries with its same key and revision, so the server
 * answers it once. A version conflict loads the current revision and keeps the
 * person's edit. Lost access hands the page to `onLost`.
 */
export function useReviewAutosave({ source, draftId, dossier, fields, label, onSaved, onLost, onGone }: {
  source: BusinessDataSource;
  draftId: string;
  dossier: BusinessDossier | null;
  fields: DgiiFields | null;
  /** The row's name in a failure message. */
  label: (row: SaveRow) => string;
  onSaved: (next: BusinessDossier) => void;
  onLost: (error: unknown) => void;
  onGone: (answer: GoneAnswer) => void;
}) {
  const { t, i18n } = useTranslation();
  const locale = i18n.resolvedLanguage ?? resolveLanguage({});
  const [saves, setSaves] = useState<Partial<Record<SaveRow, RowSave>>>({});
  const attempts = useRef<Partial<Record<SaveRow, Attempt>>>({});
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const latest = useRef(dossier);
  useEffect(() => { latest.current = dossier; }, [dossier]);

  const mark = useCallback((row: SaveRow, save: RowSave | null) => setSaves((current) => {
    const others = Object.entries(current).filter(([name]) => name !== row);
    return Object.fromEntries(save ? [...others, [row, save]] : others);
  }), []);

  const failure = async (row: SaveRow, attempt: Attempt, base: BusinessDossier, key: string, error: unknown): Promise<FailedSave | null> => {
    const { code, status } = (error ?? {}) as { code?: string; status?: number };
    if (code === "fields_unavailable") return { state: "failed", kind: "refused", message: t("business.dgii.load_failed"), reference: referenceCode(error) };
    if (recordGone(error)) { onGone({ error }); return null; }
    if (code === "stale_version") {
      const fresh = await readAfterConflict(source, draftId);
      if (fresh && !("draft_id" in fresh)) { onGone(fresh); return null; }
      if (fresh) { latest.current = fresh; onSaved(fresh); }
      attempts.current[row] = { change: attempt.change };
      return { state: "failed", kind: "stale", message: t("business.dossier.placeholder.save_stale"), reference: referenceCode(error) };
    }
    if (status === 401 || status === 403 || status === 404 || code === "permission_denied") { onLost(error); return null; }
    const field = label(row);
    const unconfirmed = t(base.review_state === "accepted" ? "business.dossier.save_unconfirmed" : "business.dossier.placeholder.save_lost", { field });
    const failed = rowSaveFailure(error, t, locale, base, field, unconfirmed);
    if (failed.kind === "lost") attempts.current[row] = { change: attempt.change, base, key };
    else delete attempts.current[row];
    return failed;
  };

  const run = (row: SaveRow, attempt: Attempt): Promise<boolean> => {
    mark(row, { state: "saving" });
    const task = queue.current.then(async () => {
      const base = attempt.base ?? latest.current;
      if (!base) return false;
      const key = attempt.key ?? randomId();
      try {
        const next = await send(source, base, attempt.change, fields, key);
        latest.current = next;
        delete attempts.current[row];
        onSaved(next);
        mark(row, null);
        return true;
      } catch (error) {
        const failed = await failure(row, attempt, base, key, error);
        mark(row, failed);
        return false;
      }
    });
    queue.current = task;
    return task;
  };

  const save = (row: SaveRow, change: ReviewChange) => {
    const kept = attempts.current[row];
    return run(row, kept && JSON.stringify(kept.change) === JSON.stringify(change) ? kept : { change });
  };
  const retry = (row: SaveRow) => { const attempt = attempts.current[row]; return attempt ? run(row, attempt) : Promise.resolve(false); };
  const clear = (row: SaveRow) => { delete attempts.current[row]; mark(row, null); };
  const states = Object.values(saves);
  return {
    saves,
    save,
    retry,
    clear,
    busy: states.some((item) => item.state === "saving"),
    /** A row whose edit did not land: nothing is approved while the screen shows a value the record does not hold. */
    failed: states.some((item) => item.state === "failed"),
  };
}

/**
 * The rows a person has open. A row saves only when asked; leaving it saves
 * nothing, so `unsaved` names what would be lost.
 */
export function useReviewRows({ dossier, autosave }: { dossier: BusinessDossier | null; autosave: ReturnType<typeof useReviewAutosave> }) {
  const [rows, setRows] = useState<Partial<Record<ReviewRow, OpenRow>>>({});

  const focusRow = (row: ReviewRow, control: string) => requestAnimationFrame(() => {
    const target = document.querySelector<HTMLElement>(`[data-fact="${row}"]`);
    const active = document.activeElement;
    // Saves land late, so the person may already be typing somewhere else.
    if (active && active !== document.body && !target?.contains(active)) return;
    target?.querySelector<HTMLElement>(control)?.focus();
  });
  const close = (row: ReviewRow) => {
    setRows((current) => Object.fromEntries(Object.entries(current).filter(([key]) => key !== row)));
    focusRow(row, "button");
  };
  const open = (row: ReviewRow) => setRows((current) => current[row] ? current : { ...current, [row]: { edit: null, tried: false } });
  const hold = (row: ReviewRow, edit: RowEdit) => setRows((current) => ({ ...current, [row]: { edit, tried: false } }));
  const finish = (row: ReviewRow, saved: Promise<boolean>) => void saved.then((done) => { if (done) close(row); else focusRow(row, "input, select"); });

  const save = (row: ReviewRow) => {
    const edit = rows[row]?.edit;
    if (autosave.saves[row]?.state === "saving") return;
    if (edit?.invalid) { setRows((current) => ({ ...current, [row]: { edit, tried: true } })); return; }
    if (!edit || !dossier || !changesRecord(dossier, edit.change)) { autosave.clear(row); close(row); return; }
    finish(row, autosave.save(row, edit.change));
  };
  const retry = (row: ReviewRow) => finish(row, autosave.retry(row));
  const cancel = (row: ReviewRow) => { autosave.clear(row); close(row); };

  const unsaved = (Object.keys(rows) as ReviewRow[]).filter((row) => {
    const edit = rows[row]?.edit;
    return Boolean(edit && (edit.invalid || !dossier || changesRecord(dossier, edit.change)));
  });
  return { rows, open, hold, save, retry, cancel, clear: () => setRows({}), unsaved };
}
