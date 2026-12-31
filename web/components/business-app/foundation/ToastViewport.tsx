"use client";

import { createContext, useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { CircleAlert, CircleCheck, Info, X, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { compactSecondaryButtonClass } from "../business-ui";
import { FOCUS_RING, TOAST_CARD, TOAST_INK, TOAST_TONES } from "./presentation";
import { answerToastQuestion, closeToastQuestion, dismissToast, mountToastViewport, runToastAction, setToastDeckPaused, springEasing, TOAST_EXIT_MS, toastDuration, toastTimeLeft, useToastExits, useToasts, withdrawToastQuestions, type Toast, type ToastExit, type ToastKind, type ToastQuestion } from "./toasts";

const SPRING = springEasing(180, 20);
const GAP = 8;
const PEEK = 10;
const DESKTOP_WIDTH = 360;
const DESKTOP_MARGIN = 24;
const FOOTER_GAP = 16;
const PHONE_BOTTOM = { "--toast-phone-bottom": "calc(64px + env(safe-area-inset-bottom) + 16px)" } as CSSProperties;
const SWIPE_DISTANCE = 45;
const SWIPE_FLICK = 0.5;
const ICON: Record<ToastKind, LucideIcon> = { info: Info, success: CircleCheck, error: CircleAlert };
const CLOSE_BUTTON = `relative flex size-11 shrink-0 items-center justify-center rounded-full ${TOAST_TONES.info.ink} hover:bg-black/5 ${FOCUS_RING} dark:hover:bg-white/10`;
const QUESTION_GROW = "top 260ms cubic-bezier(.22,1,.36,1)";
const QUESTION_OLD_FADE = "opacity 120ms ease-out";
const QUESTION_NEW_FADE = "opacity 190ms ease-out 70ms, transform 190ms ease-out 70ms";

export const ReportToastDrawer = createContext<(drawer: HTMLElement | null) => void>(() => {});

export const ReportToastWorkspace = createContext<(workspace: HTMLElement | null) => void>(() => {});

export const ReportToastPageFooter = createContext<(footer: HTMLElement | null) => void>(() => {});

export function ToastBoundary({ children }: { children: ReactNode }) {
  const [drawer, setDrawer] = useState<HTMLElement | null>(null);
  const [workspace, setWorkspace] = useState<HTMLElement | null>(null);
  const [pageFooter, setPageFooter] = useState<HTMLElement | null>(null);
  return <ReportToastWorkspace.Provider value={setWorkspace}><ReportToastDrawer.Provider value={setDrawer}>
    <ReportToastPageFooter.Provider value={setPageFooter}>
      {children}
      <ToastViewport drawer={drawer} workspace={workspace} pageFooter={pageFooter} />
    </ReportToastPageFooter.Provider>
  </ReportToastDrawer.Provider></ReportToastWorkspace.Provider>;
}

/** One deck for the Business app. Its position follows the visible record actions. */
export function ToastViewport({ drawer = null, workspace = null, pageFooter = null }: {
  drawer?: HTMLElement | null;
  workspace?: HTMLElement | null;
  pageFooter?: HTMLElement | null;
}) {
  const { t } = useTranslation();
  const items = useToasts();
  const exits = useToastExits();
  const { isBelowTablet } = useResponsiveLayout();
  const [hover, setHover] = useState(false);
  const [focus, setFocus] = useState(false);
  const [heights, setHeights] = useState<Record<number, number>>({});
  const [drawerPlacement, setDrawerPlacement] = useState<{ style: CSSProperties; overDrawer: boolean }>();
  const [pageFooterBottom, setPageFooterBottom] = useState(0);
  const [portal, setPortal] = useState<{ host: HTMLElement; workspace: HTMLElement }>();
  const viewport = useRef<HTMLDivElement>(null);
  const opened = hover || focus;
  const drawn = items.length > 0 || exits.length > 0;
  const frontToast = items[0];

  useLayoutEffect(() => {
    if (!drawer || !drawn) return;
    // The drawer is anchored right. Its layout width does not follow its slide-in transform.
    const footer = drawer.querySelector("[data-footer-slot]")?.parentElement;
    const rail = document.querySelector('[data-testid="business-sidebar-nav"]')?.closest("aside");
    const measure = () => {
      const strip = window.innerWidth - drawer.offsetWidth;
      const railEdge = rail?.getBoundingClientRect().right ?? 0;
      const beside = strip - railEdge >= DESKTOP_WIDTH + 2 * DESKTOP_MARGIN;
      setDrawerPlacement(beside ? { overDrawer: false, style: { left: railEdge, right: drawer.offsetWidth } } : {
        overDrawer: true, style: { left: strip, right: 0, bottom: (footer?.offsetHeight ?? 0) + FOOTER_GAP },
      });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(drawer);
    if (footer) observer.observe(footer);
    if (rail) observer.observe(rail);
    window.addEventListener("resize", measure);
    return () => { observer.disconnect(); window.removeEventListener("resize", measure); };
  }, [drawer, drawn]);

  useLayoutEffect(() => {
    if (!pageFooter || !drawn) return;
    const measure = () => {
      const { top, bottom, height } = pageFooter.getBoundingClientRect();
      setPageFooterBottom(height > 0 && bottom > 0 && top < window.innerHeight
        ? window.innerHeight - top + FOOTER_GAP : 0);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(pageFooter);
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [pageFooter, drawn]);

  // Paint in the same stacking context as the local menus. Moving the portal's
  // host, not the portal target, preserves card instances, clocks and focus state.
  const inDrawer = Boolean(workspace && drawer && drawerPlacement?.overDrawer);
  const host = workspace ? portal?.host : undefined;
  const surface = portal?.workspace === workspace ? (inDrawer ? drawer : workspace) : null;
  useLayoutEffect(() => {
    if (!workspace) {
      setPortal(undefined);
      return;
    }
    const host = document.createElement("div");
    host.style.display = "contents";
    setPortal({ host, workspace });
    return () => { host.remove(); };
  }, [workspace]);
  useLayoutEffect(() => {
    // Moving or replacing a host need not dispatch a pointer leave.
    setHover(false);
    if (!host || !surface || host.parentElement === surface) return;
    const focused = document.activeElement;
    surface.appendChild(host);
    if (focused instanceof HTMLElement && host.contains(focused)) focused.focus({ preventScroll: true });
  }, [host, surface]);

  useLayoutEffect(() => {
    setToastDeckPaused(opened);
    if (focus && !viewport.current?.contains(document.activeElement)) setFocus(false);
    if (!items.length && hover) setHover(false);
  }, [focus, host, hover, items, opened, surface]);
  useLayoutEffect(() => mountToastViewport(), []);

  // A press anywhere else on the page is the person moving on.
  const asking = items.some(toast => toast.turnsInto || toast.question);
  useEffect(() => {
    if (!asking) return;
    const onPress = (event: PointerEvent) => {
      if (!(event.target instanceof Node) || !viewport.current?.contains(event.target)) withdrawToastQuestions();
    };
    document.addEventListener("pointerdown", onPress, true);
    return () => document.removeEventListener("pointerdown", onPress, true);
  }, [asking]);

  useEffect(() => {
    if (!items.some(toast => toast.action)) return;
    const undo = new Set([t("business.transactions.undo"), t("business.dossier.supporting.undo")]);
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.repeat || event.shiftKey || event.altKey
        || !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "z") return;
      const active = event.target instanceof Element ? event.target : document.activeElement;
      if (active instanceof Element && active.closest("input,textarea,[contenteditable]:not([contenteditable='false']),[role='textbox']")) return;
      const front = items.find(toast => toast.action && !toast.question && undo.has(toast.action.label));
      if (!front) return;
      event.preventDefault();
      runToastAction(front.id);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [items, t]);

  useLayoutEffect(() => {
    if (!frontToast?.action || frontToast.question || opened) return;
    let frame = 0;
    const ring = viewport.current?.querySelector<SVGCircleElement>(`[data-toast-ring="${frontToast.id}"]`);
    if (!ring) return;
    const draw = () => {
      ring.style.strokeDashoffset = String(1 - toastTimeLeft(frontToast.id) / toastDuration(frontToast));
      frame = requestAnimationFrame(draw);
    };
    const sync = () => { cancelAnimationFrame(frame); if (!document.hidden) draw(); };
    sync();
    document.addEventListener("visibilitychange", sync);
    return () => { cancelAnimationFrame(frame); document.removeEventListener("visibilitychange", sync); };
  }, [frontToast, host, opened]);

  const measure = useCallback((id: number, height: number | null) => {
    setHeights(current => {
      if (height === null) {
        if (!(id in current)) return current;
        const kept = { ...current };
        delete kept[id];
        return kept;
      }
      return current[id] === height ? current : { ...current, [id]: height };
    });
  }, []);

  const height = (id: number) => heights[id] || 60;
  const frontHeight = items[0] ? height(items[0].id) : 0;
  const offsets = items.map((toast, index) => opened
    ? -items.slice(0, index).reduce((sum, newer) => sum + height(newer.id) + GAP, 0)
    : height(toast.id) - frontHeight - index * PEEK);
  const deckHeight = Math.max(0, ...items.map((toast, index) => height(toast.id) - offsets[index]));
  const cards = [
    ...items.map((toast, index) => ({ toast, index, y: offsets[index], folded: !opened && index > 0, exit: undefined })),
    ...exits.map(({ toast, index, reason }) => ({ toast, index, y: 0, folded: index > 0, exit: reason })),
  ];

  const footerBottom = pageFooter ? pageFooterBottom : 0;
  const placement = drawer ? drawerPlacement?.style : isBelowTablet ? {
    ...PHONE_BOTTOM,
    bottom: footerBottom ? `max(var(--toast-phone-bottom), ${footerBottom}px)` : undefined,
  } : footerBottom ? { bottom: Math.max(DESKTOP_MARGIN, footerBottom) } : undefined;
  const updateHover = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!hover && event.pointerType !== "touch") setHover(true);
  };
  const deck = <div
    ref={viewport}
    data-testid="toast-viewport"
    className={`pointer-events-none inset-x-0 z-[var(--cuadrao-layer-toast)] ${inDrawer ? "absolute" : "fixed"} ${isBelowTablet ? "bottom-[var(--toast-phone-bottom)]" : "bottom-6"}`}
    style={inDrawer ? { bottom: placement?.bottom } : placement}
  >
    <div className={`relative mx-auto ${items.length ? "pointer-events-auto" : ""}`}
      style={{ height: deckHeight, width: isBelowTablet ? "calc(100% - 2rem)" : DESKTOP_WIDTH }}
      data-toast-deck={opened ? "open" : "closed"}
      onPointerEnter={updateHover}
      onPointerMove={updateHover}
      onPointerLeave={() => setHover(false)}
      onFocus={() => setFocus(true)}
      onBlur={event => {
        if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setFocus(false);
      }}
    >
      {cards.map(card => <ToastCard key={card.toast.id} {...card} height={height(card.toast.id)} onHeight={measure} surface={surface} />)}
    </div>
  </div>;
  return host ? createPortal(deck, host) : deck;
}

function ToastCard({
  toast, index, y, folded, exit, height, onHeight, surface,
}: {
  toast: Toast;
  index: number;
  y: number;
  folded: boolean;
  exit?: ToastExit["reason"];
  height: number;
  onHeight: (id: number, height: number | null) => void;
  surface: HTMLElement | null;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const swipe = useRef<{ x: number; y: number; at: number; pointerId: number; axis?: "x" | "y" } | null>(null);
  const [entered, setEntered] = useState(false);
  const [drag, setDrag] = useState({ x: 0, y: 0 });
  const tone = TOAST_TONES[toast.kind];

  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => onHeight(toast.id, node.offsetHeight);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => { observer.disconnect(); onHeight(toast.id, null); };
  }, [onHeight, toast.id]);

  useLayoutEffect(() => {
    const node = ref.current;
    if (!node || exit) return;
    node.dataset.toastFolded = String(folded);
    node.style.setProperty("--toast-y", `${y}px`);
    node.style.setProperty("--toast-scale", String(folded ? 1 - index * 0.05 : 1));
  }, [exit, folded, index, y]);

  useLayoutEffect(() => {
    const frame = requestAnimationFrame(() => setEntered(true));
    return () => cancelAnimationFrame(frame);
  }, []);

  const release = useCallback(() => {
    const pointerId = swipe.current?.pointerId;
    swipe.current = null;
    if (pointerId !== undefined && ref.current?.hasPointerCapture?.(pointerId)) {
      ref.current.releasePointerCapture(pointerId);
    }
    setDrag({ x: 0, y: 0 });
  }, []);
  useLayoutEffect(() => {
    if (swipe.current) release();
  }, [release, surface]);

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!event.isPrimary || event.button !== 0 || (event.target instanceof Element && event.target.closest("button"))) return;
    swipe.current = { x: event.clientX, y: event.clientY, at: event.timeStamp, pointerId: event.pointerId };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const start = swipe.current;
    if (!start) return;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    if (!start.axis && Math.max(Math.abs(dx), Math.abs(dy)) >= 4) start.axis = Math.abs(dx) >= Math.abs(dy) ? "x" : "y";
    if (start.axis === "x") setDrag({ x: dx, y: 0 });
    else if (start.axis === "y") setDrag({ x: 0, y: dy >= 0 ? dy : dy * 0.2 });
  };
  const onPointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    const start = swipe.current;
    swipe.current = null;
    if (!start) return;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    const distance = (start.axis ?? (Math.abs(dx) >= Math.abs(dy) ? "x" : "y")) === "x" ? Math.abs(dx) : dy;
    const speed = distance / Math.max(1, event.timeStamp - start.at);
    if (distance > SWIPE_DISTANCE || (distance > 4 && speed > SWIPE_FLICK)) dismissToast(toast.id);
    else setDrag({ x: 0, y: 0 });
  };

  const hidden = folded || Boolean(exit);
  const slide = exit === "overflow" ? -PEEK : exit ? 8 : entered ? 0 : 16;
  const transition = exit
    ? `transform ${TOAST_EXIT_MS[exit]}ms ease-out, opacity ${TOAST_EXIT_MS[exit]}ms ease-out`
    : drag.x || drag.y ? "none" : `transform ${SPRING.durationMs}ms ${SPRING.easing}, opacity 160ms ease-out`;

  return <div ref={ref}
    role={hidden ? undefined : toast.kind === "error" ? "alert" : "status"}
    aria-live={hidden ? undefined : toast.kind === "error" ? "assertive" : "polite"}
    aria-hidden={hidden || undefined}
    data-testid={exit ? undefined : "toast"}
    data-toast-exit={exit}
    data-toast-question={toast.question ? "" : undefined}
    data-kind={toast.kind}
    onPointerDown={hidden ? undefined : onPointerDown}
    onPointerMove={hidden ? undefined : onPointerMove}
    onPointerUp={hidden ? undefined : onPointerUp}
    onPointerCancel={hidden ? undefined : release}
    style={{
      "--toast-slide": `${slide}px`,
      transform: `translate3d(${drag.x}px,calc(var(--toast-y,0px) + ${drag.y}px + var(--toast-slide)),0) scale(${exit === "overflow" ? 0.85 : "var(--toast-scale,1)"})`,
      opacity: !entered || exit ? 0 : Math.max(0.25, 1 - (Math.abs(drag.x) + Math.max(0, drag.y)) / 240),
      transition, zIndex: exit ? 0 : 4 - index,
    } as CSSProperties}
    className={`group absolute inset-x-0 bottom-0 origin-top touch-none rounded-surface border motion-reduce:!transition-[opacity] motion-reduce:![--toast-slide:0px] ${toast.question ? `border-transparent ${TOAST_INK}` : `${TOAST_CARD} ${tone.border}`} ${exit ? "pointer-events-none" : ""}`}
  >
    {toast.question
      ? <QuestionCard toast={toast} question={toast.question} from={height} hidden={hidden} />
      : <>
        <span className="pointer-events-none absolute inset-0 hidden rounded-surface bg-black/5 group-data-[toast-folded=true]:block dark:bg-black/15" />
        <NoticeRow toast={toast} hidden={hidden} />
      </>}
  </div>;
}

/** The words and buttons of a notice. A question keeps them, unreachable, while they fade under it. */
function NoticeRow({ toast, hidden, fading }: { toast: Toast; hidden: boolean; fading?: CSSProperties }) {
  const { t } = useTranslation();
  const tone = TOAST_TONES[toast.kind];
  const Icon = ICON[toast.kind];
  return <div inert={hidden || undefined} aria-hidden={fading ? true : undefined} data-toast-fading={fading ? "" : undefined} style={fading}
    className={`flex min-h-[58px] items-center gap-2 py-1.5 pl-3 pr-1 ${fading ? "pointer-events-none absolute inset-x-0 bottom-0 motion-reduce:!transition-none" : "group-data-[toast-folded=true]:invisible"}`}>
    <Icon className={`size-5 shrink-0 ${tone.ink}`} aria-hidden="true" data-toast-icon={fading ? undefined : ""} />
    <p className="min-w-0 flex-1 break-words py-2 text-[14px] leading-5" data-toast-message={fading ? undefined : ""}>{toast.text}</p>
    {toast.action && <button type="button" onClick={() => runToastAction(toast.id)}
      className={`min-h-11 max-w-[40%] shrink-0 break-words rounded-full px-2 text-sm font-medium underline-offset-4 hover:underline ${FOCUS_RING}`}>{toast.action.label}</button>}
    <button type="button" aria-label={t("common.close", "Close")} onClick={() => dismissToast(toast.id)} className={CLOSE_BUTTON}>
      {toast.action && !fading && <svg viewBox="0 0 28 28" className={`pointer-events-none absolute size-7 ${tone.ink}`} fill="none" aria-hidden="true">
        <circle cx="14" cy="14" r="13" stroke="currentColor" strokeWidth="2" pathLength="1" strokeDasharray="1" transform="rotate(-90 14 14)"
          data-toast-ring={toast.id} style={{ strokeDashoffset: 1 - toastTimeLeft(toast.id) / toastDuration(toast) }} />
      </svg>}
      <span className="grid size-7 place-items-center" aria-hidden="true"><X className="size-4" /></span>
    </button>
  </div>;
}

/**
 * A notice grown into its question. The box keeps its bottom edge and width: the
 * surface rises from the notice's height while the old words fade where they stood.
 */
function QuestionCard({ toast, question, from, hidden }: { toast: Toast; question: ToastQuestion; from: number; hidden: boolean }) {
  const { t } = useTranslation();
  const tone = TOAST_TONES[toast.kind];
  const [start] = useState(from);
  const [grown, setGrown] = useState(false);
  const shown = useRef(false);
  const cameFrom = useRef<HTMLElement | null>(null);

  useLayoutEffect(() => {
    const frame = requestAnimationFrame(() => setGrown(true));
    return () => cancelAnimationFrame(frame);
  }, []);
  useEffect(() => {
    if (shown.current) return;
    shown.current = true;
    question.onShown?.();
  }, [question]);

  const answer = (button: HTMLButtonElement) => {
    const active = document.activeElement;
    const before = active instanceof HTMLElement && active !== document.body && !button.parentElement?.contains(active) ? active : cameFrom.current;
    answerToastQuestion(toast.id, before?.isConnected ? before : button);
  };

  return <>
    <span aria-hidden="true" data-toast-surface="" style={{ top: grown ? -1 : `calc(100% + 1px - ${start}px)`, transition: QUESTION_GROW }}
      className={`pointer-events-none absolute -inset-x-px -bottom-px rounded-surface border motion-reduce:!transition-none ${TOAST_CARD} ${tone.border}`} />
    {!hidden && <NoticeRow toast={toast} hidden fading={{ opacity: grown ? 0 : 1, transition: QUESTION_OLD_FADE }} />}
    <div inert={hidden || undefined} data-toast-question-body=""
      onFocus={event => {
        if (event.relatedTarget instanceof HTMLElement && !event.currentTarget.contains(event.relatedTarget)) cameFrom.current = event.relatedTarget;
      }}
      style={{ opacity: grown ? 1 : 0, transform: grown ? undefined : "translateY(6px)", transition: QUESTION_NEW_FADE }}
      className="relative grid grid-cols-[24px_minmax(0,1fr)_44px] items-start gap-x-3 py-4 pl-4 pr-1 motion-reduce:!transform-none motion-reduce:!transition-[opacity] motion-reduce:!delay-0 motion-reduce:!duration-[160ms]">
      <question.icon className={`size-6 ${tone.ink}`} strokeWidth={1.75} aria-hidden="true" data-toast-icon="" />
      <p className="text-pretty break-words text-[15px] font-medium leading-[22px]" data-toast-message="">{question.text}</p>
      <button type="button" onClick={event => answer(event.currentTarget)} className={`${compactSecondaryButtonClass} col-start-2 mt-3 justify-self-start`}>{question.action.label}</button>
      <button type="button" aria-label={t("common.close", "Close")} onClick={() => closeToastQuestion(toast.id)} className={`${CLOSE_BUTTON} col-start-3 row-start-1 -mt-3`}>
        <span className="grid size-7 place-items-center" aria-hidden="true"><X className="size-4" /></span>
      </button>
    </div>
  </>;
}
