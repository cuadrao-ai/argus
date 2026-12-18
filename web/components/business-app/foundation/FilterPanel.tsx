"use client";

import { Fragment, useCallback, useEffect, useId, useImperativeHandle, useRef, useState, type ReactNode, type Ref } from "react";
import { createPortal } from "react-dom";
import { ArrowLeft, ChevronDown, ChevronRight, ListFilter, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import BottomSheet from "@/components/ui/BottomSheet";
import { useOverlayLayer } from "@/components/layout/overlayStack";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import styles from "../transacciones/records-filter-preview.module.css";

/** One section of a screen's Filtros: its rail row and whether the draft filters on it. */
export type FilterSection<K extends string> = { key: K; label: string; icon: LucideIcon; active: boolean };
/** How the panel was opened: on a phone sheet or the desktop popover, and on which section when an opener names one. */
export type FilterOpening<K extends string> = { phone: boolean; section?: K; close: () => void };
/** Opens the panel from another anchor, such as an applied chip, straight on one section. */
export type FilterPanelHandle<K extends string> = { open: (anchor: HTMLButtonElement, section: K) => void };

const POPOVER_WIDTH = 660;

/**
 * The Filtros trigger and where its editor opens: a popover on desktop, a full sheet below desktop.
 * `height` is the room the screen keeps under the trigger; with less room the popover opens higher.
 */
export function FilterPanel<K extends string>({ count, height, ref, children }: { count: number; height: number; ref?: Ref<FilterPanelHandle<K>>; children: (opening: FilterOpening<K>) => ReactNode }) {
  const { t } = useTranslation();
  const { isBelowDesktop: phone } = useResponsiveLayout();
  const [opened, setOpened] = useState<{ section?: K } | null>(null);
  const open = opened !== null;
  const opener = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState({ left: 16, top: 100, width: POPOVER_WIDTH, maxHeight: 500 });
  const close = () => setOpened(null);
  const place = useCallback(() => {
    const rect = opener.current?.getBoundingClientRect();
    if (!rect) return;
    const width = Math.min(POPOVER_WIDTH, window.innerWidth - 32);
    const top = Math.min(rect.bottom + 8, Math.max(16, window.innerHeight - height - 16));
    setPosition({ left: Math.max(16, Math.min(rect.left, window.innerWidth - width - 16)), top, width, maxHeight: window.innerHeight - top - 16 });
  }, [height]);
  const openFrom = (anchor: HTMLButtonElement, section?: K) => {
    if (opened && opened.section === section && opener.current === anchor) { close(); return; }
    opener.current = anchor; place(); setOpened({ section });
  };
  useImperativeHandle(ref, () => ({ open: openFrom }));
  const id = useId();
  useEffect(() => {
    if (!open || phone) return;
    panel.current?.querySelector<HTMLElement>("button, input")?.focus();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [open, phone, place]);
  useOverlayLayer({ isOpen: open && !phone, overlayId: id, containerRef: panel, onEscape: close, onOutsidePointerDown: (event) => { if (!opener.current?.contains(event.target as Node)) close(); } });
  const wasOpen = useRef(false);
  useEffect(() => { if (wasOpen.current && !open) opener.current?.focus(); wasOpen.current = open; }, [open]);
  const title = t("business.transactions.layout.filters.title");
  const editor = opened ? <Fragment key={opened.section ?? ""}>{children({ phone, section: opened.section, close })}</Fragment> : null;
  return <>
    <button type="button" className={`${styles.trigger} ${styles.filterText}`} aria-haspopup="dialog" aria-expanded={open} aria-controls={open && !phone ? id : undefined} onClick={(event) => openFrom(event.currentTarget)}><ListFilter size={17} aria-hidden="true" /><span>{title}</span>{count > 0 ? <span className={styles.count}>{count}</span> : null}<ChevronDown size={16} aria-hidden="true" className={`${styles.chevron} ${open ? styles.chevronOpen : ""}`} /></button>
    {editor && !phone ? createPortal(<div ref={panel} id={id} role="dialog" aria-label={title} className={styles.popover} style={position}>{editor}</div>, document.body) : editor}
  </>;
}

/**
 * The editor frame every Filtros shares: the section rail with its active dots, the section heading, the phone
 * back button, and Limpiar filtros beside Aplicar. The screen owns its draft and hands over each section's content.
 */
export function FilterFrame<K extends string>({ opening, sections, onSectionChange, canClear, onClear, canApply = true, onApply, children }: {
  opening: FilterOpening<K>;
  sections: readonly FilterSection<K>[];
  onSectionChange?: (section: K) => void;
  canClear: boolean;
  onClear: () => void;
  canApply?: boolean;
  onApply: () => void;
  children: (section: K) => ReactNode;
}) {
  const { t } = useTranslation();
  const { phone, close } = opening;
  const word = (key: string) => t(`business.transactions.layout.filters.${key}`);
  const [current, setCurrent] = useState<K>(opening.section ?? sections[0].key);
  const [choosing, setChoosing] = useState(phone && !opening.section);
  const rail = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const navigated = useRef(false);
  useEffect(() => {
    if (!phone || !navigated.current) return;
    if (choosing) rail.current?.querySelector<HTMLButtonElement>(`[data-group="${current}"]`)?.focus();
    else back.current?.focus();
  }, [phone, choosing, current]);
  const choose = (section: K) => { setCurrent(section); onSectionChange?.(section); };
  const label = sections.find((section) => section.key === current)?.label;
  const body = <div className={phone ? styles.phonePanel : styles.panel}>
    {!phone || choosing ? <div ref={rail} className={styles.rail} role={phone ? undefined : "tablist"} aria-label={word("title")} aria-orientation={phone ? undefined : "vertical"} onKeyDown={(event) => {
      if (phone) return;
      const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
      if (!step && event.key !== "Home" && event.key !== "End") return;
      event.preventDefault();
      const index = sections.findIndex((section) => section.key === current);
      const next = event.key === "Home" ? 0 : event.key === "End" ? sections.length - 1 : (index + step + sections.length) % sections.length;
      choose(sections[next].key);
      event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next]?.focus();
    }}>
      {sections.map(({ key, label: name, icon: Icon, active }) => <button key={key} type="button" data-group={key} role={phone ? undefined : "tab"} tabIndex={phone || current === key ? 0 : -1} aria-selected={phone ? undefined : current === key} className={styles.group} onClick={() => { navigated.current = true; choose(key); setChoosing(false); }}><Icon size={17} aria-hidden="true" /><span>{name}</span>{active ? <span aria-hidden="true" className={styles.count}>•</span> : null}{phone ? <ChevronRight size={16} aria-hidden="true" /> : null}</button>)}
    </div> : null}
    {!phone || !choosing ? <section className={styles.editor} role={phone ? undefined : "tabpanel"} aria-label={label}>
      {phone ? <button ref={back} type="button" className={styles.clear} onClick={() => setChoosing(true)}><ArrowLeft size={18} aria-hidden="true" />{word("back")}</button> : null}
      <h3 className={styles.heading}>{label}</h3>
      {children(current)}
    </section> : null}
  </div>;
  const footer = <div className={phone ? `${styles.footer} ${styles.phoneFooter}` : styles.footer}><button type="button" className={styles.clear} disabled={!canClear} onClick={onClear}>{t("business.transactions.layout.clear")}</button><button type="button" className={styles.apply} disabled={!canApply} onClick={() => { onApply(); close(); }}>{word("apply")}</button></div>;
  return phone ? <BottomSheet isOpen onClose={close} title={word("title")} closeLabel={t("common.close")} snaps={["full"]} initialSnap="full" fullScreen footer={footer}>{body}</BottomSheet> : <>{body}{footer}</>;
}
