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

export function showUndoFailed(t: TFunction, scope: string, run: () => void, replaces?: number): number {
  return showToast({ kind: "error", text: t("common.undo_failed"), scope, action: { label: t("common.retry"), run }, replaces });
}

type Repeated = "record-delete" | "duplicate-delete" | "view-delete" | "document-restore";
const previous = new Map<Repeated, number>();
export function showRepeatedToast(kind: Repeated, input: ToastInput): number {
  const id = showToast({ ...input, replaces: previous.get(kind) });
  previous.set(kind, id);
  return id;
}

const goneKey = {
  document: "business.review.gone",
  expense: "business.expenses.gone",
  email: "business.email.not_found",
  file: "settings.whatsapp.held.gone",
} as const;

export type GoneAnswer = { error: unknown } | { document: { draft_id: string; deleted?: boolean | null }; draftId: string };

export function showGone(t: TFunction, thing: keyof typeof goneKey, answer: GoneAnswer): boolean {
  const code = "error" in answer ? (answer.error as { code?: unknown } | null)?.code : null;
  if (thing === "file" && code === "document_busy") return false;
  if (!("error" in answer ? recordGone(answer.error) || (thing === "file" && (code === "held_file_already_assigned" || code === "held_file_unavailable"))
    : thing === "document" && answer.document.draft_id === answer.draftId && answer.document.deleted)) return false;
  showToast({ kind: "info", text: t(goneKey[thing]) });
  return true;
}
