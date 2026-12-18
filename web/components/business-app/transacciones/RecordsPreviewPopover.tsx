"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ChevronDown } from "lucide-react";
import { useOverlayLayer } from "@/components/layout/overlayStack";
import styles from "./records-filter-preview.module.css";

export default function RecordsPreviewPopover({ label, currentLabel, icon, count, iconOnly = false, beforeEscape, width = 660, preferredHeight = 320, children }: { beforeEscape?: () => boolean; iconOnly?: boolean; label: string; currentLabel?: string; icon: ReactNode; count?: number; width?: number; preferredHeight?: number; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ left: 16, top: 100, width, maxHeight: 500 });
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  const close = () => setOpen(false);
  const place = useCallback(() => {
    const rect = trigger.current?.getBoundingClientRect();
    if (!rect) return;
    const measuredWidth = Math.min(width, window.innerWidth - 32);
    const top = Math.min(rect.bottom + 8, Math.max(16, window.innerHeight - preferredHeight - 16));
    setPosition({ left: Math.max(16, Math.min(rect.left, window.innerWidth - measuredWidth - 16)), top, width: measuredWidth, maxHeight: window.innerHeight - top - 16 });
  }, [width, preferredHeight]);
  useOverlayLayer({ isOpen: open, overlayId: id, containerRef: panel, onEscape: () => { if (!beforeEscape?.()) close(); }, onOutsidePointerDown: (event) => { if (!trigger.current?.contains(event.target as Node)) close(); } });
  useEffect(() => {
    if (!open) return;
    const opener = trigger.current;
    panel.current?.querySelector<HTMLElement>("button, input")?.focus();
    const reposition = () => place();
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    return () => {
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
      opener?.focus();
    };
  }, [open, place]);
  return <>
    <button ref={trigger} type="button" aria-label={iconOnly ? label : currentLabel ? `${label}: ${currentLabel}` : undefined} data-testid={iconOnly ? "transacciones-view-options" : undefined} aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => { place(); setOpen((value) => !value); }} className={`${styles.trigger} ${styles.filterText}${iconOnly ? ` ${styles.iconTrigger}` : ""}`}>
      {icon}{!iconOnly ? <span className={currentLabel ? "max-w-48 truncate text-[var(--cuadrao-green)]" : undefined}>{currentLabel ?? label}</span> : null}{count ? <span className={styles.count}>{count}</span> : null}{!iconOnly ? <ChevronDown size={16} aria-hidden="true" className={`${styles.chevron} ${open ? styles.chevronOpen : ""}`} /> : null}
    </button>
    {open ? createPortal(<div ref={panel} id={id} role="dialog" aria-label={label} className={styles.popover} style={position}>{children(close)}</div>, document.body) : null}
  </>;
}
