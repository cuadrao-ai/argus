"use client";

import { useContext, useLayoutEffect, useRef, type ButtonHTMLAttributes, type ReactNode, type Ref } from "react";
import { Loader2 } from "lucide-react";
import { primaryButtonClass, secondaryButtonClass } from "../business-ui";
import { ReportToastDrawer } from "../foundation/ToastViewport";

/**
 * The foot of an open customer or invoice: «Más» at the left, the buttons at the right. On a phone the buttons share the
 * row. It tells the notices where the panel is, so a notice never covers a button.
 */
export default function PanelFooter({ more, children }: { more?: ReactNode; children: ReactNode }) {
  const footer = useRef<HTMLDivElement>(null);
  const report = useContext(ReportToastDrawer);
  useLayoutEffect(() => {
    report(footer.current?.closest<HTMLElement>('[role="region"],[aria-modal]') ?? null);
    return () => report(null);
  }, [report]);
  return <div ref={footer} data-footer-slot="" className="flex items-center justify-end gap-2 py-1 max-tablet:gap-[13px] max-tablet:pb-0 max-tablet:pt-px max-tablet:[&>:is(a,button)]:min-h-12! max-tablet:[&>:is(a,button)]:flex-1 max-tablet:[&>div>button]:w-11 max-tablet:[&>div>button]:px-0">{more}{children}</div>;
}

type PanelButtonProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "disabled"> & {
  ref?: Ref<HTMLButtonElement>;
  tone?: "primary" | "secondary";
  /** Its own work runs. */
  busy?: boolean;
  /** Something else has to end first. */
  blocked?: boolean;
};
/**
 * A button of a panel. While it waits it ignores a tap but keeps the focus, so it is never `disabled`.
 * The second click of a double click is for the button that was in this place before.
 */
export function PanelButton({ tone = "primary", busy = false, blocked = false, className = "", onClick, children, ...button }: PanelButtonProps) {
  const waits = busy || blocked;
  return <button type="button" {...button} aria-busy={busy || undefined} aria-disabled={waits || undefined} onClick={event => { if (waits || event.detail > 1) event.preventDefault(); else onClick?.(event); }} className={`${tone === "primary" ? primaryButtonClass : secondaryButtonClass} ${waits ? "cursor-default" : ""} ${blocked && !busy ? "opacity-40" : ""} ${className}`}>
    {busy ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}{children}
  </button>;
}
