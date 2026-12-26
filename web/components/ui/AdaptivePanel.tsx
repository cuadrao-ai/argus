"use client";

import { withViewportPortal } from "@/components/ui/withViewportPortal";

import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { ChevronLeft, Maximize2, Minimize2, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { useModalSurface } from "@/components/layout/useModalSurface";
import { FOCUSABLE_SELECTOR, focusableWithin, focusByTab, nextFocusIndex } from "@/components/layout/overlayFocus";
import { hasOpenOverlay } from "@/components/layout/overlayStack";
import BottomSheet, { type SheetSnap } from "@/components/ui/BottomSheet";
import { FOCUS_RING } from "@/components/business-app/foundation/presentation";
import { useSheetStack } from "@/components/ui/sheetStack";
import styles from "./adaptive-panel.module.css";

/**
 * The one sheet: for anything done while the page stays in view (a form, a
 * picker, a list, a record's details). Below the desktop stop it is a bottom
 * sheet that rests at its snap points. From the desktop stop it is a side
 * drawer on the right, between 320px and 40% of the screen, that lies over the
 * page without moving it; a record beside its list is a wider, non-modal tray.
 * A full stop (delete, close a month) is not a sheet: it is a ConfirmDialog.
 *
 * Owning the header matters as much as owning the shape. It is what lets a
 * child panel offer a back row instead of a close, so opening Appearance from
 * Preferences returns you to Preferences rather than dismissing everything.
 */

export type AdaptivePanelWidth = "sm" | "md" | "lg" | "record" | "dossier";

type PanelExpansion = { expanded: boolean; onToggle: () => void; expandLabel: string; collapseLabel: string };

type DrawerBounds = { preferred: number; min: number; maxVw: number };

/**
 * The drawer's preferred width and its bounds. A record holds its receipt
 * image and its fields in one column beside a list that needs only its rows,
 * so it may take half the screen; everything else stays under 40%. A dossier
 * (an incoming item: its form beside its original) may take most of the page;
 * its owner makes what the drawer covers inert.
 */
const DRAWER_WIDTH: Record<AdaptivePanelWidth, DrawerBounds> = {
  sm: { preferred: 360, min: 320, maxVw: 40 },
  md: { preferred: 420, min: 320, maxVw: 40 },
  lg: { preferred: 560, min: 320, maxVw: 40 },
  record: { preferred: 640, min: 420, maxVw: 50 },
  dossier: { preferred: 1040, min: 640, maxVw: 80 },
};

export default function AdaptivePanel({
  title,
  titleIcon,
  summary,
  headerSize = "default",
  onClose,
  onBack,
  backLabel,
  headerBack,
  closeLabel,
  dismissible = true,
  stackDismissal = "back",
  modal = true,
  width = "sm",
  snaps = ["half", "full"],
  initialSnap,
  sheetMinHeight,
  footer,
  returnFocusRef,
  initialFocusRef,
  expansion,
  titleId: titleIdProp,
  titleClassName,
  headerActions,
  bare = false,
  children,
}: {
  title: ReactNode;
  /**
   * No header bar: only a close X at the top right, and the title kept for assistive technology. The content
   * carries its own visible heading (the setup guide's centered ring and title).
   */
  bare?: boolean;
  /** The title's element id, for a record whose own page labels itself by it. */
  titleId?: string;
  titleClassName?: string;
  /** Controls before the close button, such as a record's previous and next. */
  headerActions?: ReactNode;
  /** A small mark before the title, such as a channel's logo; decorative, the title names the panel. */
  titleIcon?: ReactNode;
  /** One line under the title; on a phone it is what the peek snap shows. */
  summary?: ReactNode;
  headerSize?: "default" | "large";
  onClose: () => void;
  /** Present on a child panel; returns to the parent instead of dismissing. */
  onBack?: () => void;
  backLabel?: string;
  /** On the bottom sheet only: one step back, before the title. */
  headerBack?: { label: string; onBack: () => void };
  stackDismissal?: "back" | "close";
  closeLabel: string;
  dismissible?: boolean;
  /**
   * False for a record beside its list: no overlay, no focus trap, and the
   * page stays usable. A click on the page beside it, Escape and its close
   * control still close it. Only the side drawer has this mode; a bottom
   * sheet is always modal.
   */
  modal?: boolean;
  width?: AdaptivePanelWidth;
  expansion?: PanelExpansion;
  /** The bottom sheet's snap points on a phone. */
  snaps?: readonly SheetSnap[];
  initialSnap?: SheetSnap;
  sheetMinHeight?: number;
  footer?: ReactNode;
  /** Where focus lands on close when the opener has gone with the parent. */
  returnFocusRef?: React.RefObject<HTMLElement | null>;
  /**
   * Where focus lands on open, for a panel whose first job is typing.
   *
   * Both presentations otherwise start on the close control, so a panel that
   * marked a field `autoFocus` lost it: the attribute runs during commit and
   * the surface's own focus effect moves focus afterwards.
   */
  initialFocusRef?: React.RefObject<HTMLElement | null>;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const { isBelowDesktop } = useResponsiveLayout();
  const overlayId = useId();
  const generatedTitleId = useId();
  const titleId = titleIdProp ?? generatedTitleId;
  const panelRef = useRef<HTMLDivElement>(null);
  const stackBackLabel = stackDismissal === "back" ? t("common.back", "Back") : null;

  const back = onBack ? (
    <button
      type="button"
      onClick={onBack}
      className="flex min-h-11 w-full items-center gap-1.5 px-4 text-left text-[13px] text-[#56635e] transition-colors hover:text-black dark:text-white/70 dark:hover:text-white"
    >
      <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
      {backLabel}
    </button>
  ) : null;

  if (isBelowDesktop) {
    return (
      <BottomSheet
        isOpen
        onClose={onClose}
        dismissible={dismissible}
        title={title}
        titleIcon={titleIcon}
        titleHidden={bare}
        description={bare ? undefined : summary}
        headerSize={headerSize}
        closeLabel={closeLabel}
        backLabel={stackBackLabel}
        headerBack={headerBack}
        snaps={sheetMinHeight === undefined ? snaps : "fit"}
        fitUpTo={sheetMinHeight === undefined ? undefined : "full"}
        fitMinHeight={sheetMinHeight}
        initialSnap={initialSnap}
        footer={footer}
        initialFocusRef={initialFocusRef}
      >
        {back}
        {children}
      </BottomSheet>
    );
  }

  return <SideDrawer {...{ title, titleIcon, summary, headerSize, titleId, titleClassName, overlayId, panelRef, onClose, closeLabel, stackBackLabel, dismissible, modal, width, footer, returnFocusRef, initialFocusRef, back, expansion, headerActions, bare, children }} />;
}

const EXPANDED_WIDTH: DrawerBounds = { preferred: 1200, min: 720, maxVw: 88 };

type DrawerProps = {
  title: ReactNode;
  titleIcon?: ReactNode;
  summary?: ReactNode;
  headerSize: "default" | "large";
  titleId: string;
  titleClassName?: string;
  overlayId: string;
  panelRef: React.RefObject<HTMLDivElement | null>;
  onClose: () => void;
  closeLabel: string;
  stackBackLabel: string | null;
  dismissible: boolean;
  modal: boolean;
  width: AdaptivePanelWidth;
  expansion?: PanelExpansion;
  headerActions?: ReactNode;
  footer?: ReactNode;
  returnFocusRef?: React.RefObject<HTMLElement | null>;
  initialFocusRef?: React.RefObject<HTMLElement | null>;
  back: ReactNode;
  bare?: boolean;
  children: ReactNode;
};

type StackPlace = { drawn: boolean; hasBelow: boolean };

function SideDrawerSurface(props: DrawerProps) {
  const place = useSheetStack(props.overlayId, true);
  return props.modal ? <ModalDrawer {...props} {...place} /> : <TrayDrawer {...props} {...place} />;
}

function ModalDrawer(props: DrawerProps & StackPlace) {
  const { overlayId, panelRef, onClose, closeLabel, dismissible, returnFocusRef, initialFocusRef, drawn, hasBelow } = props;
  useModalSurface({
    isOpen: true,
    overlayId,
    containerRef: panelRef,
    onDismiss: onClose,
    canDismiss: () => dismissible,
    onEscape: dismissible ? onClose : () => {},
    returnFocusRef,
    initialFocusRef,
  });
  return (
    <div className="fixed inset-0 z-[70]" hidden={!drawn} data-sheet-stacked={hasBelow ? "true" : undefined}>
      {/* The page stays in view: no dimming, no blur. A click beside the drawer closes it. */}
      <button type="button" tabIndex={-1} className="absolute inset-0 cursor-default" onClick={dismissible ? onClose : undefined} aria-label={closeLabel} />
      <DrawerPanel {...props} className="absolute inset-y-0 right-0" role="dialog" />
    </div>
  );
}

/**
 * The page beside it keeps its Tab order and its controls: a row beside it swaps the record. A click
 * on the page itself, Escape and the X close it, all through the owner's `onClose`, which may ask first.
 */
function TrayDrawer(props: DrawerProps & StackPlace) {
  const { panelRef, onClose, dismissible, initialFocusRef, returnFocusRef, drawn } = props;
  const titleRef = useRef<HTMLHeadingElement>(null);
  const markInside = useTrayDismiss({ panelRef, onClose: dismissible && drawn ? onClose : null, returnFocusRef });
  useEffect(() => {
    (initialFocusRef?.current ?? titleRef.current)?.focus();
  }, [initialFocusRef]);
  return (
    <DrawerPanel
      {...props}
      titleRef={titleRef}
      hidden={!drawn}
      className="fixed inset-y-0 right-0 z-[70]"
      role="region"
      onPointerDownCapture={markInside}
      onKeyDown={(event) => {
        if (!event.defaultPrevented && event.key === "Tab" && props.width === "dossier") holdTabInside(event, titleRef.current);
      }}
    />
  );
}

/**
 * A press on one of these does its own job beside the tray (a row swaps the record), so it does not close it.
 * A tab panel takes focus to hold its list, not to do a job: a press on its blank space is a press on the page.
 */
const OWN_JOB = [
  "a[href]", "button", "input", "select", "textarea", "summary", "label",
  "[contenteditable]:not([contenteditable='false'])", "[tabindex]:not([tabindex='-1']):not([role='tabpanel'])", "tr[tabindex]",
  ...["button", "link", "tab", "option", "menuitem", "checkbox", "radio", "switch", "row"].map((role) => `[role='${role}']`),
].join(",");

function lostFocus(): boolean {
  const active = document.activeElement;
  return !(active instanceof HTMLElement) || active === document.body || !active.matches(FOCUSABLE_SELECTOR);
}

/**
 * Escape and a click on the page close the tray unless something nearer takes them: a layer above it,
 * a handler that claimed the key, or a control the press landed on. Window listeners run after the
 * page's own, so a claimed Escape is already marked. On close, focus goes back to `returnFocusRef`,
 * else to what had it when the tray opened, unless the person has since put it on another control.
 */
function useTrayDismiss({ panelRef, onClose, returnFocusRef }: { panelRef: RefObject<HTMLDivElement | null>; onClose: (() => void) | null; returnFocusRef?: RefObject<HTMLElement | null> }) {
  const close = useRef(onClose);
  useLayoutEffect(() => { close.current = onClose; });
  const [opener] = useState(() => (typeof document === "undefined" ? null : document.activeElement));
  const pressedOutside = useRef(false);
  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      pressedOutside.current = event.button === 0 && !hasOpenOverlay() && !!target && !panelRef.current?.contains(target) && !target.closest(OWN_JOB);
    };
    const onClick = (event: MouseEvent) => {
      const outside = pressedOutside.current;
      pressedOutside.current = false;
      if (!outside || event.defaultPrevented || panelRef.current?.contains(event.target as Node) || window.getSelection()?.isCollapsed === false) return;
      close.current?.();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing || hasOpenOverlay() || !close.current) return;
      event.preventDefault();
      close.current();
    };
    window.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("click", onClick);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("click", onClick);
      window.removeEventListener("keydown", onKeyDown);
      if (!lostFocus()) return;
      // Read at close: the owner names the row that is open now, which may not be the one that opened the tray.
      // eslint-disable-next-line react-hooks/exhaustive-deps
      const target = [returnFocusRef?.current, opener].find((element): element is HTMLElement => element instanceof HTMLElement && element.isConnected);
      target?.focus({ preventScroll: true });
    };
  }, [opener, panelRef, returnFocusRef]);
  // React carries a press inside a menu the tray portals elsewhere back through the tray, so it counts as inside.
  return () => { pressedOutside.current = false; };
}

/**
 * A dossier lies over most of the page, so Tab past either end of it wraps instead of landing on a
 * control it covers. Escape closes it; a layer opened from inside it keeps its own Tab handling.
 */
function holdTabInside(event: React.KeyboardEvent<HTMLDivElement>, title: HTMLElement | null) {
  if (!(event.target instanceof Node) || !event.currentTarget.contains(event.target)) return;
  const stops = focusableWithin(event.currentTarget);
  const at = stops.indexOf(document.activeElement as HTMLElement);
  if (at === -1 && document.activeElement !== title) return;
  const leaving = event.shiftKey ? at <= 0 : at === stops.length - 1;
  if (!stops.length || !leaving) return;
  event.preventDefault();
  focusByTab(stops[nextFocusIndex({ count: stops.length, currentIndex: at, direction: event.shiftKey ? "focus-previous" : "focus-next" })]);
}

function DrawerPanel({
  title,
  titleIcon,
  summary,
  headerSize,
  titleId,
  titleClassName,
  panelRef,
  onClose,
  closeLabel,
  stackBackLabel,
  dismissible,
  width,
  expansion,
  headerActions,
  footer,
  back,
  bare,
  children,
  hasBelow,
  className,
  role,
  hidden,
  titleRef,
  onKeyDown,
  onPointerDownCapture,
}: DrawerProps & StackPlace & {
  className: string;
  role: "dialog" | "region";
  hidden?: boolean;
  titleRef?: React.RefObject<HTMLHeadingElement | null>;
  onKeyDown?: React.KeyboardEventHandler<HTMLDivElement>;
  onPointerDownCapture?: React.PointerEventHandler<HTMLDivElement>;
}) {
  const bounds = expansion?.expanded ? EXPANDED_WIDTH : DRAWER_WIDTH[width];
  const useBackControl = hasBelow && stackBackLabel !== null;
  return (
    <div
      ref={panelRef}
      role={role}
      aria-modal={role === "dialog" ? "true" : undefined}
      aria-labelledby={titleId}
      data-testid="side-drawer"
      data-width={width}
      data-expanded={expansion ? expansion.expanded : undefined}
      hidden={hidden}
      onKeyDown={onKeyDown}
      onPointerDownCapture={onPointerDownCapture}
      style={{ width: `min(${bounds.preferred}px, ${bounds.maxVw}vw)`, minWidth: `${bounds.min}px` }}
      className={`${className} ${styles.dossier} flex flex-col border-l border-[#DCE0DA] bg-white dark:border-white/10 dark:bg-[#1b1d20] ${hasBelow ? "" : "cuadrao-side-drawer-enter"}`}
    >
      <div className={bare ? "absolute right-3 top-3 z-10 flex" : "flex shrink-0 items-start gap-2 border-b border-[#DCE0DA] px-5 py-4 dark:border-white/10"}>
        {useBackControl && dismissible ? (
          <button
            type="button"
            onClick={onClose}
            aria-label={stackBackLabel ?? undefined}
            className="-ml-2 flex min-h-11 min-w-11 items-center justify-center rounded-full text-black/70 hover:bg-black/5 dark:text-white/70 dark:hover:bg-white/10"
          >
            <ChevronLeft className="h-5 w-5" aria-hidden="true" />
          </button>
        ) : null}
        <div className={bare ? "sr-only" : "min-w-0 flex-1 pt-2.5"}>
          <h2 id={titleId} ref={titleRef} tabIndex={titleRef ? -1 : undefined} className={`${titleClassName ?? ""} min-w-0 [overflow-wrap:anywhere] rounded-mark font-display ${headerSize === "large" ? "text-[21px]" : "text-[17px]"} font-medium text-black focus:outline-none ${FOCUS_RING} dark:text-white ${titleIcon ? "flex items-center gap-2" : ""}`}>{titleIcon ? <span aria-hidden="true" className="flex shrink-0">{titleIcon}</span> : null}{title}</h2>
          {/* A summary slot another component portals into takes no room while it is empty. */}
          {summary ? <div className={`mt-1 min-w-0 [overflow-wrap:anywhere] ${headerSize === "large" ? "text-[14px]" : "text-[13px]"} text-[#56635e] has-[>[data-header-slot]:empty]:hidden dark:text-white/70`}>{summary}</div> : null}
        </div>
        {headerActions}
        {expansion ? (
          <button type="button" onClick={expansion.onToggle} aria-label={expansion.expanded ? expansion.collapseLabel : expansion.expandLabel} aria-expanded={expansion.expanded} className={styles.expandButton}>
            {expansion.expanded ? <Minimize2 size={18} aria-hidden="true" /> : <Maximize2 size={18} aria-hidden="true" />}
          </button>
        ) : null}
        {dismissible && !useBackControl ? (
          <button
            type="button"
            onClick={onClose}
            aria-label={closeLabel}
            className="flex min-h-11 min-w-11 items-center justify-center rounded-full text-black/60 transition-colors hover:bg-black/5 hover:text-black dark:text-white/60 dark:hover:bg-white/10 dark:hover:text-white"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        ) : null}
      </div>
      {back}
      <div className="argus-thin-scrollbar min-h-0 flex-1 overflow-y-auto">
        {children}
      </div>
      {footer ? (
        // A footer slot another component portals into takes no room while it is empty.
        <div className="shrink-0 border-t border-[#DCE0DA] px-5 py-3 has-[>[data-footer-slot]:empty]:hidden dark:border-white/10">
          {footer}
        </div>
      ) : null}
    </div>
  );
}

const SideDrawer = withViewportPortal(SideDrawerSurface);
