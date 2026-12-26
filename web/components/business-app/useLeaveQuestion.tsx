"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useBusiness } from "./BusinessWorkspace";

/** Work that can be kept as a draft. `onSave` gets the way out that waited for the answer. */
export type KeepAsDraft = { title: string; description: string; label: string; onSave: (proceed?: () => void) => void };

/**
 * One question for typed work that is not saved. `leave` runs a way out at once, or asks first while the form
 * reports itself dirty and then answers false; the workspace's own ways out (another screen, another Business) ask
 * through the same guard.
 * `onDiscard` closes the form, so a confirmed answer never leaves it open with text nobody guards.
 * With a `draft` the question has two answers, keep or drop, and every other way out goes back to the form.
 */
export function useLeaveQuestion(onDiscard: () => void, draft?: KeepAsDraft) {
  const { t } = useTranslation();
  const { guardPanel, panel } = useBusiness();
  const [dirty, setGuarded] = useState(false);
  // Read when somebody leaves: the state above is drawn later than the last key.
  const unsaved = useRef(false);
  const setDirty = useCallback((next: boolean) => { unsaved.current = next; setGuarded(next); }, []);
  const [waiting, setWaiting] = useState<{ proceed?: () => void } | null>(null);
  const screen = panel?.kind;
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    const release = guardPanel((next, proceed) => { if (next.kind === screen) proceed(); else setWaiting({ proceed }); });
    return () => { window.removeEventListener("beforeunload", warn); release(); };
  }, [dirty, guardPanel, screen]);
  const leave = useCallback((proceed?: () => void) => { if (unsaved.current) setWaiting({ proceed }); else proceed?.(); return !unsaved.current; }, []);
  const stay = () => setWaiting(null);
  const discard = () => { const go = waiting?.proceed; stay(); setDirty(false); onDiscard(); go?.(); };
  const keepEditing = t("business.settings.profile_keep_editing"), drop = t("business.settings.profile_discard");
  const question = draft ? <ConfirmDialog
    isOpen={waiting !== null}
    tone="primary"
    title={draft.title}
    description={draft.description}
    dismiss={{ label: keepEditing, onDismiss: stay }}
    cancelLabel={drop}
    confirmLabel={draft.label}
    onCancel={discard}
    onConfirm={() => { const go = waiting?.proceed; stay(); draft.onSave(go); }}
  /> : <ConfirmDialog
    isOpen={waiting !== null}
    tone="primary"
    title={t("business.settings.profile_discard_title")}
    description={t("business.settings.profile_discard_detail")}
    confirmLabel={drop}
    cancelLabel={keepEditing}
    onCancel={stay}
    onConfirm={discard}
  />;
  return { setDirty, leave, question };
}
