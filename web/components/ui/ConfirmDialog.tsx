"use client";

import { withViewportPortal } from "@/components/ui/withViewportPortal";

import { useId, useRef, useCallback, useEffect, type ReactNode } from "react";
import { X } from "lucide-react";
import { useModalSurface } from "@/components/layout/useModalSurface";
import { KeyboardShortcutKeycap } from "@/components/keyboard/KeyboardShortcutKeycap";
import { CONFIRM_ACTION, FOCUS_RING } from "@/components/business-app/foundation/presentation";

type ConfirmDialogProps = {
  isOpen: boolean;
  title: string;
  description: ReactNode;
  detailed?: boolean;
  confirmLabel: string;
  cancelLabel: string;
  isBusy?: boolean;
  showKeyboardHints?: boolean;
  /** `danger` for a delete; `primary` for a full stop that removes nothing, such as closing a month. */
  tone?: "danger" | "primary";
  /** The confirm failed: says so inside the alert, and the confirm button tries again. */
  error?: ReactNode;
  children?: ReactNode;
  leadingAction?: ReactNode;
  /** The outlined button is an answer of its own: the X, Escape, a tap outside and system back run this instead of it. */
  dismiss?: { label: string; onDismiss: () => void };
  onCancel: () => void;
  onConfirm: () => void;
};

type ConfirmDialogKeyboardAction = "cancel" | "confirm" | "none";

export function confirmDialogKeyboardAction({
  key,
  isBusy,
  showKeyboardHints,
  targetIsButton,
}: {
  key: string;
  isBusy: boolean;
  showKeyboardHints: boolean;
  targetIsButton: boolean;
}): ConfirmDialogKeyboardAction {
  if (key === "Escape") return "cancel";
  if (
    key === "Enter" &&
    showKeyboardHints &&
    !isBusy &&
    !targetIsButton
  ) {
    return "confirm";
  }
  return "none";
}

function ConfirmDialogSurface({
  isOpen,
  title,
  description,
  detailed = false,
  confirmLabel,
  cancelLabel,
  isBusy = false,
  showKeyboardHints = false,
  tone = "danger",
  error = null,
  children,
  leadingAction,
  dismiss,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  const overlayId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const dismissRef = useRef<HTMLButtonElement>(null);
  const goBack = dismiss?.onDismiss ?? onCancel;
  const confirmLock = useRef(false);
  const sawBusy = useRef(false);
  useEffect(() => {
    if (!isOpen) {
      confirmLock.current = false;
      sawBusy.current = false;
      return;
    }
    if (isBusy) sawBusy.current = true;
    if (!isBusy && (sawBusy.current || error)) {
      sawBusy.current = false;
      confirmLock.current = false;
    }
  }, [error, isBusy, isOpen]);
  const confirmOnce = useCallback(() => {
    if (confirmLock.current || isBusy) return;
    confirmLock.current = true;
    onConfirm();
  }, [isBusy, onConfirm]);
  // A confirmation is the topmost surface wherever it opens, so it registers
  // for Escape, for focus, and for system back: without the last one, hardware
  // back closed the drawer underneath and took the confirmation with it.
  const handleKeyDown = useCallback(
    (event: KeyboardEvent) => {
      const action = confirmDialogKeyboardAction({
        key: event.key,
        isBusy,
        showKeyboardHints,
        targetIsButton:
          event.target instanceof Element &&
          Boolean(event.target.closest("button")),
      });
      if (action === "cancel") {
        event.preventDefault();
        event.stopPropagation();
        goBack();
        return;
      }
      if (action === "confirm") {
        event.preventDefault();
        event.stopPropagation();
        confirmOnce();
      }
    },
    [confirmOnce, goBack, isBusy, showKeyboardHints],
  );

  useModalSurface({
    isOpen,
    overlayId,
    containerRef: panelRef,
    initialFocusRef: dismiss ? dismissRef : cancelRef,
    onDismiss: goBack,
    // `onCancel` refuses while the delete is in flight, and refusing inside the
    // dismissal is too late: the entry is claimed by then, so the dialog stayed
    // open owning an id it had spent and no later press could close it.
    canDismiss: () => !isBusy,
    // Confirm owns Enter as well as Escape, so it takes the whole keydown. The
    // registry still only offers it while this dialog is the topmost layer.
    onKeyDown: handleKeyDown,
  });

  if (!isOpen) return null;
  const Description = detailed ? "div" : "p";

  return (
    <div className="fixed inset-0 z-[130] flex items-center justify-center bg-black/40 p-4 dark:bg-black/60">
      <button
        tabIndex={-1}
        type="button"
        className="absolute inset-0"
        aria-label={dismiss?.label ?? cancelLabel}
        onClick={goBack}
      />
      <div
        ref={panelRef}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="argus-confirm-title"
        aria-describedby="argus-confirm-description"
        className={`relative w-full rounded-surface border bg-white p-5 dark:border-white/10 dark:bg-[#1f2225] ${detailed ? "max-w-[350px] border-[#DCE0DA] text-[#172b26] tablet:max-w-[440px] tablet:p-6 dark:text-white" : `max-w-sm border-black/10 ${dismiss ? "tablet:max-w-[440px]" : ""}`}`}
      >
        {dismiss ? (
          <button ref={dismissRef} type="button" aria-label={dismiss.label} disabled={isBusy} onClick={goBack} className={`absolute right-2 top-2 flex size-11 items-center justify-center rounded-full text-black/60 hover:bg-black/5 hover:text-black disabled:opacity-50 dark:text-white/60 dark:hover:bg-white/10 dark:hover:text-white ${FOCUS_RING}`}>
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        ) : null}
        <h2
          id="argus-confirm-title"
          className={`font-display font-medium ${detailed ? "text-[21px] leading-7" : `text-[17px] tracking-tight text-black dark:text-white ${dismiss ? "pr-10" : ""}`}`}
        >
          {title}
        </h2>
        {children}
        <Description
          id="argus-confirm-description"
          className={detailed ? "mt-4" : "mt-2 text-[13px] leading-relaxed text-black/55 dark:text-white/55"}
        >
          {description}
        </Description>
        {error ? (
          <p role="alert" data-testid="confirm-dialog-error" className="mt-3 text-[13px] leading-relaxed text-[#9e2f39] dark:text-[#ec9aa0]">
            {error}
          </p>
        ) : null}
        <div className={detailed ? "mt-4 flex justify-end gap-3 max-tablet:[&>button]:flex-1 [&>button]:px-5" : `mt-5 flex flex-wrap justify-end gap-2 ${dismiss ? "max-tablet:flex-col-reverse max-tablet:[&>button]:min-h-12" : ""}`}>
          {leadingAction ? <div className="mr-auto">{leadingAction}</div> : null}
          <button
            ref={cancelRef}
            type="button"
            onClick={onCancel}
            disabled={isBusy}
            className={`min-h-11 rounded-full border px-4 text-[16px] font-medium hover:bg-black/5 disabled:opacity-50 ${FOCUS_RING} ${detailed ? "border-[#7d8a84]/60 dark:border-white/20" : "border-black/10 text-black dark:border-[var(--segment-thumb-border)]"} dark:text-white dark:hover:bg-white/5`}
          >
            <span className="inline-flex items-center gap-2">
              {cancelLabel}
              {showKeyboardHints && (
                <KeyboardShortcutKeycap className="!h-6 !min-w-0 !rounded-mark !px-2">
                  Esc
                </KeyboardShortcutKeycap>
              )}
            </span>
          </button>
          <button
            type="button"
            onClick={confirmOnce}
            disabled={isBusy}
            data-testid="confirm-dialog-confirm"
            aria-busy={isBusy || undefined}
            style={tone === "danger" ? { backgroundColor: CONFIRM_ACTION } : undefined}
            className={`min-h-11 rounded-full px-4 text-[16px] font-medium ${tone === "danger" ? "text-white" : "bg-[var(--cuadrao-green)] text-[var(--cuadrao-cream)]"} hover:opacity-90 disabled:opacity-50 ${FOCUS_RING}`}
          >
            <span className="inline-flex items-center gap-2">
              {confirmLabel}
              {showKeyboardHints && (
                <KeyboardShortcutKeycap className="!h-6 !min-w-0 !rounded-mark !bg-white/15 !px-2 !text-white">
                  ↵
                </KeyboardShortcutKeycap>
              )}
            </span>
          </button>
        </div>
      </div>
    </div>
  );
}

export const ConfirmDialog = withViewportPortal(ConfirmDialogSurface);
