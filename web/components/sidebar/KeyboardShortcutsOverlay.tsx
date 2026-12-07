"use client";

import { withViewportPortal } from "@/components/ui/withViewportPortal";

import { useEffect, useId, useRef, useState } from "react";
import { Keyboard, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useModalSurface } from "@/components/layout/useModalSurface";
import { workspaceShortcutKeys, workspaceShortcutMatchesQuery } from "@/lib/keyboard-shortcuts";
import { useChatWorkspace } from "@/components/chat/ChatWorkspace";

type KeyboardShortcutsOverlayProps = {
  onClose: () => void;
};

function usesCommandKey(): boolean {
  if (typeof navigator === "undefined") return false;
  return /Mac|iPhone|iPad|iPod/.test(navigator.userAgent);
}

export function KeyboardShortcutsOverlaySurface({
  onClose,
}: KeyboardShortcutsOverlayProps) {
  const overlayId = useId();
  const modalRef = useRef<HTMLDivElement>(null);
  // Reachable from the drawer, so it owns Escape, focus, and system back.
  useModalSurface({ isOpen: true, overlayId, containerRef: modalRef, onDismiss: onClose });
  const { t } = useTranslation();
  const workspaceShortcuts = useChatWorkspace()?.keyboardShortcuts ?? [];
  const [query, setQuery] = useState("");
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const [showCommandKey, setShowCommandKey] = useState(false);

  useEffect(() => {
    setShowCommandKey(usesCommandKey());
    closeButtonRef.current?.focus();
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-[130] flex items-center justify-center bg-black/25 p-4 backdrop-blur-sm dark:bg-black/60">
      <button
        tabIndex={-1}
        type="button"
        className="absolute inset-0 cursor-default"
        onClick={onClose}
        aria-label={t("keyboard_shortcuts.close", "Close keyboard shortcuts")}
      />
      <section
        ref={modalRef}
        className="relative max-h-[calc(100dvh-2rem)] w-full max-w-[860px] overflow-y-auto rounded-[18px] border border-black/10 bg-white p-5 text-black dark:border-white/10 dark:bg-[#1b1d20] dark:text-white md:p-6"
        role="dialog"
        aria-modal="true"
        aria-labelledby="argus-keyboard-shortcuts-title"
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[12px] bg-black/[0.04] dark:bg-white/[0.08]">
              <Keyboard className="h-5 w-5 text-black/65 dark:text-white/70" />
            </div>
            <div>
              <h2
                id="argus-keyboard-shortcuts-title"
                className="font-display text-[18px] font-medium"
              >
                {t("keyboard_shortcuts.title", "Keyboard shortcuts")}
              </h2>
            </div>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            className="-mr-1 -mt-1 rounded-full p-2 text-black/55 hover:bg-black/[0.05] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-black/20 dark:text-white/60 dark:hover:bg-white/[0.08] dark:focus-visible:ring-white/30"
            aria-label={t("keyboard_shortcuts.close", "Close keyboard shortcuts")}
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-5">
          <input type="search" aria-label={t("common.search", "Search")} placeholder={t("common.search", "Search")} value={query} onChange={(event) => setQuery(event.target.value)} className="mb-4 min-h-11 w-full rounded-xl border border-black/15 bg-transparent px-3 text-[16px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--cuadrao-green)] dark:border-white/20" />
          <div className="divide-y divide-black/10 dark:divide-white/10">
            {workspaceShortcuts.filter((shortcut) => workspaceShortcutMatchesQuery(shortcut, showCommandKey, query)).map((shortcut) => <div key={shortcut.id} data-workspace-shortcut={shortcut.id} className="flex min-h-11 items-center justify-between gap-4 py-2 text-[14px]"><span>{shortcut.label}</span><span className="flex shrink-0 gap-1">{workspaceShortcutKeys(shortcut, showCommandKey).map((key) => <kbd key={key} className="rounded-md border border-black/10 bg-black/[0.035] px-2 py-1 text-[12px] dark:border-white/15 dark:bg-white/[0.08]">{key}</kbd>)}</span></div>)}
          </div>
        </div>
      </section>
    </div>
  );
}

export default withViewportPortal(KeyboardShortcutsOverlaySurface);
