"use client";

import { useFloatingLayer } from "@/components/ui/useFloatingLayer";
import CutText from "@/components/ui/CutText";
import { BadgeCheck, Check, ChevronDown, CircleX, History, Link2, Loader2, Pencil, ReceiptText, RotateCcw, SquareSparkles, TriangleAlert, X, type LucideIcon } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { hasOpenOverlay, registerOverlayLayer, unregisterOverlayLayer } from "@/components/layout/overlayStack";
import { Tooltip } from "@/components/ui/Tooltip";
import { useRecordTray } from "../record-tray";
import styles from "./dossier.module.css";

/** What a row's status slot says, by shape and color alone; the words are its tooltip. */
export type RowStatusKind = "ok" | "warn" | "bad" | "link" | "calculated" | "last_choice" | "receipt" | "reading";
export type RowStatus = { kind: RowStatusKind; text: string };

const STATUS_ICON: Record<Exclude<RowStatusKind, "calculated">, LucideIcon> = { ok: BadgeCheck, warn: TriangleAlert, bad: CircleX, link: Link2, last_choice: History, receipt: ReceiptText, reading: SquareSparkles };
const STATUS_TONE: Partial<Record<RowStatusKind, "ok" | "warn" | "bad">> = { ok: "ok", warn: "warn", bad: "bad" };

export function StatusIcon({ status, testId }: { status: RowStatus; testId?: string }) {
  const Icon = status.kind === "calculated" ? null : STATUS_ICON[status.kind];
  return (
    <Tooltip content={status.text} side="top">
      <span tabIndex={0} role="img" aria-label={status.text} data-testid={testId} data-status={status.kind} data-tone={STATUS_TONE[status.kind]} className={styles.icon}>
        {Icon ? <Icon size={16} aria-hidden="true" /> : <span aria-hidden="true" className="text-[13px] leading-4">ƒ</span>}
      </span>
    </Tooltip>
  );
}

/**
 * The dossier's one way back to a value the server gives: a field held apart
 * from its source, or a Subtotal typed over the calculated one. It sits in the
 * status slot and names the value it puts back, as the server states it.
 */
export function RestoreButton({ field, value, onRestore }: { field: string; value: string; onRestore: () => void }) {
  const { t } = useTranslation();
  const label = t("business.dossier.placeholder.restore_inherited", { value });
  return <Tooltip content={label} side="top"><button type="button" aria-label={label} data-restore-inherited={field} className={styles.pen} style={{ opacity: 1, width: 24, height: 24 }} onClick={onRestore}><RotateCcw size={14} aria-hidden="true" /></button></Tooltip>;
}

/** Closes a popover on a press outside it and on Escape, which it claims so the tray stays open. */
export function usePopover(host: RefObject<HTMLElement | null>, open: boolean, close: (escape: boolean) => void) {
  const id = useId();
  const onClose = useRef(close);
  useEffect(() => { onClose.current = close; });
  useEffect(() => {
    if (!open) return undefined;
    const outside = (event: Event) => { if (!host.current?.contains(event.target as Node)) onClose.current(false); };
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      onClose.current(true);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    // Over a sheet or a dialog, only the layer on top gets the key.
    if (hasOpenOverlay()) registerOverlayLayer({ id, containerRef: host, trapFocus: false, onKeyDown: escape });
    else document.addEventListener("keydown", escape, true);
    return () => { unregisterOverlayLayer(id); document.removeEventListener("pointerdown", outside); document.removeEventListener("focusin", outside); document.removeEventListener("keydown", escape, true); };
  }, [host, id, open]);
}

/** One group of rows on the tint: its heading, what sits beside it, and its rows. */
export function DossierCard({ title, aside, children, testId, label, data }: { title: string; aside?: ReactNode; children?: ReactNode; testId?: string; label?: string; data?: DossierRowProps["data"] }) {
  return (
    <section {...data} className={styles.card} aria-label={label ?? title} data-testid={testId}>
      <div className={styles.cardHead}>
        <h3 className={styles.cardTitle}>{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

/** `look="settings"` is Negocio's row: a wide label with its help line, no status slot, and no card around the list. */
export function DossierRows({ children, look }: { children: ReactNode; look?: "settings" }) {
  return <ul className={`${styles.rows} ${look === "settings" ? `${styles.scope} ${styles.settings}` : ""}`}>{children}</ul>;
}

/** How a row edits in place. Absent for a row nobody can edit now. */
export type RowEdit = {
  open: boolean;
  saving: boolean;
  disabled?: boolean;
  /** An edit whose outcome is unknown cannot be dropped. */
  locked: boolean;
  /** Absent for someone who cannot edit the record now. */
  onOpen?: () => void;
  onSave: () => void;
  onCancel: () => void;
  /** The row's field while it is open. */
  editor: ReactNode;
};

export type DossierRowProps = {
  /** The row's key, as `data-fact`. */
  row: string;
  label: string;
  /** A line under the label that says what the fact is for. */
  help?: string;
  /** Text, or text with a second line. An empty value reads `empty`, or "Sin dato". */
  value: ReactNode;
  empty?: string;
  /** In the action slot of a row that edits somewhere else. */
  action?: ReactNode;
  /** A setting with no value of its own: the label and its help take the value's place, beside the control in `action`. */
  wide?: boolean;
  status?: RowStatus | null;
  statusAction?: ReactNode;
  look?: "text" | "number" | "mono";
  total?: boolean;
  /** The value wraps: it holds more than one line. */
  wrap?: boolean;
  edit?: RowEdit;
  /** Under the value: a save that failed, or an action the value offers. */
  below?: ReactNode;
  /** A problem jumped here: `n` restarts the wash on every jump. */
  flash?: number;
  attention?: boolean;
  match?: string;
  testId?: string;
  /** Facts about the row for whoever reads the page's markup. */
  data?: { [attribute: `data-${string}`]: string | undefined };
};

/**
 * One fact as a row of the grid: label, status slot, value, action slot. The
 * value opens its own field in the same box. The pencil shows on hover and on
 * focus, and always on touch. The check or Enter saves; the X or Escape cancels.
 * A save that lands closes the field on the new value and says nothing more.
 */
export function DossierRow({ row, label, help, value, empty: emptyText, action, wide, status, statusAction, look = "text", total, wrap, edit, below, flash, attention, match, testId, data }: DossierRowProps) {
  const { t } = useTranslation();
  const [wash, setWash] = useState({ mark: flash, done: false });
  if (wash.mark !== flash) setWash({ mark: flash, done: false });

  const item = useRef<HTMLLIElement>(null);
  const editing = edit?.open === true;
  useEffect(() => {
    if (editing) item.current?.querySelector<HTMLElement>("[data-row-open] :is(input, select, textarea)")?.focus();
  }, [editing]);
  useEffect(() => {
    if (!flash) return;
    item.current?.scrollIntoView?.({ block: "center" });
    item.current?.querySelector<HTMLElement>("button, input, select")?.focus({ preventScroll: true });
  }, [flash]);
  const empty = value === null || value === undefined || value === "";
  // An amount carries the mark Ocultar montos blurs.
  const shape = `${styles.value} ${look === "number" ? `${styles.num} cuadrao-amount` : look === "mono" ? styles.mono : ""}`;
  const shown = empty ? emptyText ?? t("business.dossier.row.no_data") : value;
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    // The calendar owns its keys, and the portal of a phone's sheet bubbles here too.
    if (!edit || (event.target as Element).closest('[data-testid="date-picker-month"]')) return;
    if (event.key === "Escape") {
      event.stopPropagation();
      if (!edit.locked && !edit.saving) edit.onCancel();
    } else if (event.key === "Enter" && (event.target instanceof HTMLInputElement || event.target instanceof HTMLSelectElement)) {
      event.preventDefault();
      if (!edit.disabled && !edit.saving) edit.onSave();
    }
  };
  const save = t("common.save", "Save");
  const cancel = t("common.cancel", "Cancel");
  const pencil = edit?.onOpen ? <button type="button" aria-label={`${t("business.dossier.edit", "Edit details")} · ${label}`} className={styles.pen} onClick={edit.onOpen}><Pencil size={15} aria-hidden="true" /></button> : null;
  return (
    <li ref={item} {...data} data-testid={testId} data-fact={row} data-attention={attention ? "true" : undefined} data-flash={flash && !wash.done ? (flash % 2 ? "a" : "b") : undefined} onAnimationEnd={(event) => {
      if (event.target === event.currentTarget && event.animationName.includes("dossierFlash")) setWash({ mark: flash, done: true });
    }} data-match={match} data-wide={wide || undefined} className={`${styles.row} ${total ? styles.total : ""}`}>
      <span data-row-label="" className={styles.label}>{label}{help ? <span data-row-help="" className={styles.help}>{help}</span> : null}</span>
      <span className={styles.slot}>{status ? <StatusIcon status={status} testId={`row-status-${row}`} /> : statusAction}</span>
      {wide ? null : editing ? <div data-row-open="" className={styles.field} onKeyDown={onKeyDown}>{edit.editor}</div>
        : edit?.onOpen ? <button type="button" data-row-value="" data-empty={empty || undefined} data-wrap={wrap || undefined} className={shape} onClick={edit.onOpen}>{shown}</button>
        : typeof shown === "string" && !wrap && look !== "number" ? <CutText wrapOnTouch text={shown} data-row-value="" data-empty={empty || undefined} className={shape} />
        : <span data-row-value="" data-empty={empty || undefined} data-wrap={wrap || undefined} className={shape}>{shown}</span>}
      <span className={styles.actions}>
        {editing ? <>
          <Tooltip content={save} side="top">
            <button type="button" aria-label={`${save} · ${label}`} aria-busy={edit.saving} disabled={edit.saving || edit.disabled} className={`${styles.act} ${styles.actSave}`} onClick={edit.onSave}>
              {edit.saving ? <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : <Check size={16} aria-hidden="true" />}
            </button>
          </Tooltip>
          <Tooltip content={cancel} side="top">
            <button type="button" aria-label={`${cancel} · ${label}`} disabled={edit.saving || edit.locked} className={styles.act} onClick={edit.onCancel}><X size={16} aria-hidden="true" /></button>
          </Tooltip>
        </> : action ?? pencil}
      </span>
      {below ? <div className={styles.below}>{below}</div> : null}
    </li>
  );
}

/** One choice of a pick row: its stored value, its words, and the mark a suggested one carries. */
export type PickOption = { value: string; label: string; status?: RowStatus | null };
/** How a row picks from a list. A pick saves at once: the row has no field, no check and no X. */
export type RowPick = {
  /** The stored value the row shows; empty when it shows none. */
  value: string;
  options: readonly PickOption[];
  onPick: (value: string) => void;
  saving: boolean;
  disabled: boolean;
};

/**
 * The open list of a pick: every option, the stored one checked. It takes the
 * focus as it opens, and the arrow keys walk it. Escape and Tab leave it.
 */
export function PickList({ label, value, options, anchor, withinTab, onChoose, onLeave }: { label: string; value: string; options: readonly PickOption[]; anchor: RefObject<HTMLElement | null>; withinTab?: boolean; onChoose: (value: string) => void; onLeave: (key: "Escape" | "Tab") => void }) {
  const list = useRef<HTMLUListElement>(null);
  useFloatingLayer(true, anchor, list, withinTab
    ? { side: "up", width: "anchor", withinTab, gap: -4, onHidden: () => onLeave("Tab") }
    : { align: "end", gap: 4, onHidden: () => onLeave("Tab") });
  useEffect(() => {
    (list.current?.querySelector<HTMLElement>('[aria-selected="true"]') ?? list.current?.querySelector<HTMLElement>('[role="option"]'))?.focus();
  }, []);
  const walk = (event: KeyboardEvent<HTMLUListElement>) => {
    const found = [...event.currentTarget.querySelectorAll<HTMLElement>('[role="option"]')];
    const at = found.indexOf(document.activeElement as HTMLElement);
    const moves: Record<string, number | undefined> = { ArrowDown: Math.min(found.length - 1, at + 1), ArrowUp: Math.max(0, at - 1), Home: 0, End: found.length - 1 };
    const next = moves[event.key];
    if (next !== undefined) { event.preventDefault(); found[next]?.focus(); }
    else if (event.key === "Escape" || event.key === "Tab") onLeave(event.key);
  };
  return (
    <ul ref={list} popover="manual" data-floating-layer="" role="listbox" aria-label={label} className={styles.list} onKeyDown={walk}>
      {options.map((option) => (
        <li key={option.value} role="presentation">
          <button type="button" role="option" aria-selected={option.value === value} data-value={option.value} className={styles.option} onClick={() => onChoose(option.value)}>
            <span className={styles.optionCheck}>{option.value === value ? <Check size={16} aria-hidden="true" /> : null}</span>
            <span className="min-w-0">{option.label}</span>
            {option.status ? <OptionMark status={option.status} /> : null}
          </button>
        </li>
      ))}
    </ul>
  );
}

/**
 * One fact picked from a list, in the row grid: label, status slot, then the
 * value and its chevron as one button over the value and action slots. The
 * list opens over the form, above the row when there is room, and moves nothing.
 */
export function DossierPickRow({ row, label, help, value, empty, status, pick, below, data }: Pick<DossierRowProps, "row" | "label" | "help" | "empty" | "status" | "below" | "data"> & { value: string; pick: RowPick }) {
  const { t } = useTranslation();
  const item = useRef<HTMLLIElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  usePopover(item, open, () => setOpen(false));
  const toggle = () => setOpen((value) => !value);
  const choose = (next: string) => {
    setOpen(false);
    trigger.current?.focus();
    if (next !== pick.value) pick.onPick(next);
  };
  // Escape hands the focus back to the row; usePopover closes the list. Tab closes it and moves on.
  const leave = (key: "Escape" | "Tab") => { if (key === "Escape") trigger.current?.focus(); else setOpen(false); };
  const chevron = <ChevronDown size={16} aria-hidden="true" />;
  return (
    <li ref={item} {...data} data-fact={row} className={styles.row}>
      <span data-row-label="" className={styles.label}>{label}{help ? <span data-row-help="" className={styles.help}>{help}</span> : null}</span>
      <span className={styles.slot}>{status ? <StatusIcon status={status} testId={`row-status-${row}`} /> : null}</span>
      <button ref={trigger} type="button" className={styles.pick} aria-label={`${label}: ${value || (empty ?? t("business.dossier.row.no_data"))}`} aria-haspopup="listbox" aria-expanded={open} aria-busy={pick.saving || undefined} disabled={pick.disabled} onClick={pick.saving ? undefined : toggle}>
        <span data-row-value="" data-empty={!value || undefined} className={styles.pickText}>{value || (empty ?? t("business.dossier.row.no_data"))}</span>
        <span className={styles.pickAction}>
          {pick.saving ? <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : chevron}
        </span>
      </button>
      {open ? <PickList label={label} value={pick.value} options={pick.options} anchor={trigger} withinTab onChoose={choose} onLeave={leave} /> : null}
      {below ? <div className={styles.below}>{below}</div> : null}
    </li>
  );
}

/** The mark of a suggested option: the status slot's icon, named, with no tooltip of its own inside the option. */
function OptionMark({ status }: { status: RowStatus }) {
  const Icon = status.kind === "calculated" ? null : STATUS_ICON[status.kind];
  return <span role="img" aria-label={status.text} data-status={status.kind} className={styles.icon}>{Icon ? <Icon size={16} aria-hidden="true" /> : null}</span>;
}

/** A state with no frame of its own (loading, a load error, the end of a run): the dossier drawer pads nothing, so this keeps it off the edges. */
export function DossierBare({ children }: { children: ReactNode }) {
  return useRecordTray() ? <div className="p-5">{children}</div> : <>{children}</>;
}
