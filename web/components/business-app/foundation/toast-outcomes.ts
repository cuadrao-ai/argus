import type { TFunction } from "i18next";
import { reportFailure } from "@/lib/business-reporting-wire";
import { randomId } from "@/lib/random-id";
import { recordGone } from "@/lib/failure-screen";
import { showToast, type ToastInput } from "./toasts";

export const BUSINESS_VISIT_TOAST_SCOPE = "business-visit";

export function recordToastScope(draftId: string, version: number): string {
  return `record:${draftId}:${version}`;
}

export function retryUndo<T>(attempt: (key: string) => Promise<T>): () => Promise<T> {
  let key = randomId();
  return async () => {
    try {
      return await attempt(key);
    } catch (error) {
      if (reportFailure(error, true).kind !== "uncertain") key = randomId();
      throw error;
    }
  };
}

function undoFailure(t: TFunction, scope: string, run: () => void): ToastInput {
  return { kind: "error", text: t("common.undo_failed"), scope, action: { label: t("common.retry"), run } };
}

export function showUndoFailed(t: TFunction, scope: string, run: () => void, replaces?: number): number {
  return showToast({ ...undoFailure(t, scope, run), replaces });
}

type Repeated = "record-delete" | "duplicate-delete" | "view-delete" | "document-restore";
interface RepeatedResult {
  show(input: ToastInput): number | undefined;
  undoFailed(t: TFunction, scope: string, run: () => void): number | undefined;
}

const slots = new Map<Repeated, { id?: number }>();
export function showRepeatedToast(kind: Repeated, input: ToastInput | ((result: RepeatedResult) => ToastInput)): number {
  const active = { id: slots.get(kind)?.id };
  slots.set(kind, active);
  const publish = (next: ToastInput) => {
    const id = showToast({ ...next, replaces: active.id });
    active.id = id;
    // The store can dedupe matching no-action cards across different operations.
    for (const [slot, result] of slots) {
      if (slot !== kind && result.id === id) result.id = undefined;
    }
    return id;
  };
  // A late answer from an older operation cannot replace the latest result.
  const show = (next: ToastInput) => slots.get(kind) === active ? publish(next) : undefined;
  return publish(typeof input === "function" ? input({ show, undoFailed: (t, scope, run) => show(undoFailure(t, scope, run)) }) : input);
}

function problemCode(error: unknown): unknown {
  return (error as { code?: unknown } | null)?.code;
}

export function showPurged(t: TFunction, error: unknown, result?: RepeatedResult): boolean {
  if (problemCode(error) !== "business_document_purged") return false;
  const input = { kind: "info", text: t("business.document_delete.purged_already") } as const;
  if (result) result.show(input);
  else showToast(input);
  return true;
}

export function heldFileBusy(error: unknown): boolean {
  return problemCode(error) === "document_busy";
}

const goneKey = {
  document: "business.review.gone",
  expense: "business.expenses.gone",
  email: "business.email.not_found",
  file: "settings.whatsapp.held.gone",
} as const;

export type GoneAnswer = { error: unknown } | { document: { draft_id: string; deleted?: boolean | null }; draftId: string };

export function showGone(t: TFunction, thing: keyof typeof goneKey, answer: GoneAnswer): boolean {
  const code = "error" in answer ? problemCode(answer.error) : null;
  if (thing === "file" && "error" in answer && heldFileBusy(answer.error)) return false;
  if (!("error" in answer ? recordGone(answer.error) || (thing === "file" && (code === "held_file_already_assigned" || code === "held_file_unavailable"))
    : thing === "document" && answer.document.draft_id === answer.draftId && answer.document.deleted)) return false;
  showToast({ kind: "info", text: t(goneKey[thing]) });
  return true;
}
