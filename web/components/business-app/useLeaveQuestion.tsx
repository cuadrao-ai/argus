"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useBusiness } from "./BusinessWorkspace";

/**
 * One question for typed work that is not saved. `leave` runs a way out at once, or asks first while the form
 * reports itself dirty and then answers false; the workspace's own ways out (another screen, another Business) ask
 * through the same guard.
 * `onDiscard` closes the form, so a confirmed answer never leaves it open with text nobody guards.
 */
export function useLeaveQuestion(onDiscard: () => void) {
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
  const question = <ConfirmDialog
    isOpen={waiting !== null}
    tone="primary"
    title={t("business.settings.profile_discard_title")}
    description={t("business.settings.profile_discard_detail")}
    confirmLabel={t("business.settings.profile_discard")}
    cancelLabel={t("business.settings.profile_keep_editing")}
    onCancel={() => setWaiting(null)}
    onConfirm={() => { const go = waiting?.proceed; setWaiting(null); setDirty(false); onDiscard(); go?.(); }}
  />;
  return { setDirty, leave, question };
}
