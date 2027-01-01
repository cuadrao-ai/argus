"use client";

import { useCallback, useContext, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { ServerErrorScreen } from "@/components/status/ServerErrorScreen";
import { invoicingShown, useBusiness, type BusinessPanelState, type RecordList } from "./BusinessWorkspace";
import { useAccessBanner } from "./useAccessBanner";
import BusinessOverviewPanel from "./BusinessOverviewPanel";
import BusinessInboxPanel from "./BusinessInboxPanel";
import TransaccionesPanel from "./transacciones/TransaccionesPanel";
import InvoiceWorkspaceEntry from "./invoicing/InvoiceWorkspaceEntry";
import ActivityDraft from "./actividad/ActivityDraft";
import BusinessSettingsPanel from "./BusinessSettingsPanel";
import ReceiptReviewPanel from "./ReceiptReviewPanel";
import { EmailRecord } from "./BusinessEmailDeliveries";
import PanelErrorBoundary from "./PanelErrorBoundary";
import { formatBusinessName } from "./business-format";
import { RecordTrayContext, isRecordPanel, recordInTray, recordList, shownScreen, type RecordPanel } from "./record-tray";
import { ReportRecordDrawer } from "./ReceiptUploadIsland";
import { primaryButtonClass } from "./business-ui";

/**
 * While invitations are on, the first landing in a client's Business carries a
 * one-line welcome the person dismisses once; the server remembers the
 * dismissal per grant.
 */
export function BusinessContextCue() {
  const { t } = useTranslation();
  const { chosen } = useBusiness();
  const access = useAccessBanner();
  const clientName = formatBusinessName(chosen?.name, t("business.overview.title", "My business"));
  if (!access.visible) return null;
  return (
    <div role="status" data-testid="business-access-line" className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-item border border-[var(--cuadrao-green)]/30 bg-[var(--cuadrao-cream)] px-3.5 py-2.5 text-[13px] text-black/80 dark:bg-white/[0.06] dark:text-white/85">
      <span className="min-w-0 [overflow-wrap:anywhere]">{t("business.switcher.access_line", { name: clientName, role: chosen?.business_role ? t(`workspace_setup_preview.permission_${chosen.business_role}`) : "" })}</span>
      <button type="button" disabled={access.busy} onClick={() => void access.dismiss()} className={primaryButtonClass}>
        {t("business.switcher.got_it", "Got it")}
      </button>
    </div>
  );
}

function recordKey(panel: RecordPanel): string {
  switch (panel.kind) {
    case "receipt": return `receipt:${panel.receiptId}`;
    case "draft": return `draft:${panel.draftId}`;
    case "expense": return `expense:${panel.expenseId}`;
    case "email": return `email:${panel.emailId}`;
  }
}

/** Every record opens the one dossier, whichever id it was opened by. An email is a delivery, not a record. */
function RecordContent({ panel }: { panel: RecordPanel }) {
  if (panel.kind === "email") return <EmailRecord key={panel.emailId} emailId={panel.emailId} />;
  const id = panel.kind === "receipt" ? panel.receiptId : panel.kind === "draft" ? panel.draftId : panel.expenseId;
  return <ReceiptReviewPanel key={recordKey(panel)} target={{ kind: panel.kind, id }} detailsCard={panel.detailsCard} />;
}

type RecordPlace = {
  focused: HTMLElement | null;
  selection: { start: number; end: number; direction: "forward" | "backward" | "none" } | null;
  scroll: { node: HTMLElement; top: number; left: number }[];
  offset: number;
};

function scrollerFrom(node: HTMLElement | null): HTMLElement | null {
  for (let parent = node; parent; parent = parent.parentElement) {
    if (parent.scrollHeight > parent.clientHeight && /auto|scroll/.test(getComputedStyle(parent).overflowY)) return parent;
  }
  return null;
}

/** Only the frame moves. The mounted record is a single portal into a
 * permanent DOM node, not a second copy of the person's form. */
function RecordHost({ panel, inTray, list, listRef, returnFocusRef }: { panel: RecordPanel; inTray: boolean; list: RecordList | null; listRef: RefObject<HTMLDivElement | null>; returnFocusRef: RefObject<HTMLElement | null> }) {
  const { t } = useTranslation();
  const { openPanel } = useBusiness();
  const [body] = useState(() => {
    if (typeof document === "undefined") return null;
    const host = document.createElement("div");
    host.className = "contents";
    return host;
  });
  const [footer, setFooter] = useState<HTMLDivElement | null>(null);
  const [summary, setSummary] = useState<HTMLDivElement | null>(null);
  const [headerActions, setHeaderActions] = useState<HTMLDivElement | null>(null);
  const [title, setTitle] = useState<ReactNode>(null);
  const place = useRef<RecordPlace | null>(null);
  const initialFocusRef = useRef<HTMLElement | null>(null);
  const dossier = panel.kind !== "email";
  const anchor = useCallback((slot: HTMLDivElement | null) => {
    const node = body;
    if (!node) return;
    if (!slot) {
      if (!node.isConnected) return;
      const focused = document.activeElement instanceof HTMLElement && node.contains(document.activeElement) ? document.activeElement : null;
      const field = focused instanceof HTMLInputElement || focused instanceof HTMLTextAreaElement ? focused : null;
      const selection = field && field.selectionStart !== null && field.selectionEnd !== null
        ? { start: field.selectionStart, end: field.selectionEnd, direction: field.selectionDirection ?? "none" } : null;
      const panes = Array.from(node.querySelectorAll<HTMLElement>('[role="tabpanel"], [data-testid="receipt-image-zoom"], [data-testid="receipt-review-source"]'));
      if (focused) panes.push(focused);
      const scroll = panes.filter(element => element.scrollTop || element.scrollLeft)
        .map(element => ({ node: element, top: element.scrollTop, left: element.scrollLeft }));
      const tab = node.querySelector<HTMLElement>('[role="tabpanel"]:not([hidden])');
      const pane = scrollerFrom(tab ?? node);
      place.current = { focused, selection, scroll, offset: pane?.scrollTop ?? 0 };
      initialFocusRef.current = focused;
      return;
    }
    slot.append(node);
    const previous = place.current;
    place.current = null;
    if (!previous) return;
    for (const { node, top, left } of previous.scroll) { node.scrollTop = top; node.scrollLeft = left; }
    const pane = scrollerFrom(node.querySelector<HTMLElement>('[role="tabpanel"]:not([hidden])') ?? node);
    if (pane) pane.scrollTop = previous.offset;
    if (previous.focused?.isConnected) {
      previous.focused.focus({ preventScroll: true });
      if (previous.selection && (previous.focused instanceof HTMLInputElement || previous.focused instanceof HTMLTextAreaElement)) {
        previous.focused.setSelectionRange(previous.selection.start, previous.selection.end, previous.selection.direction);
      }
    }
  }, [body]);
  const settleList = useCallback((next: RecordList) => {
    if ((panel.kind === "receipt" || panel.kind === "draft") && panel.list === undefined) openPanel({ ...panel, list: next });
  }, [openPanel, panel]);
  const [resized, setResized] = useState<boolean | null>(null);
  const narrow = resized ?? list === "transactions";
  const reportDrawer = useContext(ReportRecordDrawer);
  useLayoutEffect(() => {
    const node = footer?.closest<HTMLElement>('[role="region"]');
    if (!node || !inTray) return;
    reportDrawer({ node, narrow: dossier && narrow });
    return () => reportDrawer(null);
  }, [footer, dossier, narrow, inTray, reportDrawer]);
  const toggleNarrow = useCallback(() => setResized((current) => !(current ?? list === "transactions")), [list]);
  const tray = useMemo(() => inTray ? ({ footer, summary: dossier ? summary : null, headerActions: dossier ? headerActions : null, setTitle, settleList, ...(dossier ? { narrow, toggleNarrow } : {}) }) : null, [inTray, footer, summary, headerActions, dossier, settleList, narrow, toggleNarrow]);
  const close = () => {
    const host = listRef.current;
    returnFocusRef.current = host?.querySelector<HTMLElement>('[aria-current="true"] button, tr[aria-selected="true"]') ?? host;
    openPanel({ kind: list ?? "inbox" });
  };
  return <>
    {inTray ? <AdaptivePanel
      modal={false}
      width={dossier && narrow ? "record" : "dossier"}
      title={(dossier ? title : null) ?? t("business.tray.title", "Details")}
      titleId={dossier ? "receipt-review-title" : undefined}
      headerSize={dossier ? "large" : "default"}
      summary={dossier ? <div ref={setSummary} data-header-slot="" /> : undefined}
      headerActions={dossier ? <div ref={setHeaderActions} data-header-actions="" className="flex items-center empty:hidden" /> : undefined}
      closeLabel={t("common.close", "Close")}
      onClose={close}
      returnFocusRef={returnFocusRef}
      initialFocusRef={initialFocusRef}
      footer={<div ref={setFooter} data-footer-slot="" />}
    ><div ref={anchor} className={dossier ? "relative h-full" : "px-5 py-5"} /></AdaptivePanel> : <div ref={anchor} className="contents" />}
    <RecordTrayContext.Provider value={tray}>
      {body ? createPortal(<PanelErrorBoundary key={recordKey(panel)}><RecordContent panel={panel} /></PanelErrorBoundary>, body) : null}
    </RecordTrayContext.Provider>
  </>;
}

/** Inside the one canvas every screen starts at its left edge; a list or a form keeps a narrower column there. */
const COLUMN = { canvas: "", reading: "max-w-3xl", form: "max-w-[40rem]" } as const;
const SCREEN_COLUMN: Partial<Record<BusinessPanelState["kind"], keyof typeof COLUMN>> = { overview: "canvas", inbox: "canvas", transactions: "canvas", invoicing: "canvas", activity: "canvas", receipt: "canvas", draft: "canvas", business: "canvas", expense: "canvas" };

export default function BusinessPanel() {
  const { panel, records, reload, chosen, userId, directoryStatus, directoryReference, inboxReady, invoicing } = useBusiness();
  const { isBelowDesktop } = useResponsiveLayout();
  const listRef = useRef<HTMLDivElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  if (records.serverReference) return <ServerErrorScreen reference={records.serverReference} onRetry={reload} />;
  if (panel.kind === "inbox" && inboxReady === false && directoryReference) return <ServerErrorScreen reference={directoryReference} onRetry={reload} />;
  const record = isRecordPanel(panel) ? panel : null;
  const inTray = recordInTray(panel, isBelowDesktop);
  const tray = inTray ? recordList(panel) : null;
  const shown = shownScreen(panel, isBelowDesktop);
  // Negocio bounds its own columns through SettingsLayout, so every tab shares one left edge and width.
  const column = SCREEN_COLUMN[shown] ?? "reading";
  return (
    <div ref={listRef} tabIndex={-1} data-column={column} className={`w-full ${record && !inTray ? "pb-0" : "pb-6"} outline-none ${COLUMN[column]}`}>
      <BusinessContextCue />
      {/* A dossier tray lies over the list, so what it covers leaves the Tab order and the accessibility tree. */}
      <div inert={tray === "inbox" ? true : undefined}>
      {/* Keyed by what the page shows, so opening a record beside the list keeps the list mounted. */}
      <PanelErrorBoundary key={shown}>
        {shown === "overview" ? <BusinessOverviewPanel /> : null}
        {shown === "inbox" && inboxReady !== false ? <BusinessInboxPanel /> : null}
        {shown === "transactions" ? <TransaccionesPanel /> : null}
        {shown === "invoicing" && invoicingShown(invoicing) ? <InvoiceWorkspaceEntry directoryStatus={directoryStatus} onRetry={reload} scope={userId && chosen?.permissions?.includes("read") === true ? { userId, businessId: chosen.space_id, grantId: chosen.grant_id } : null} business={chosen?.name ?? ""} capabilities={{ prepare: chosen?.permissions?.includes("prepare") === true, download: chosen?.permissions?.includes("download") === true }} sample={invoicing === "sample"} /> : null}
        {shown === "activity" ? <ActivityDraft /> : null}
        {shown === "business" ? <BusinessSettingsPanel tab={panel.kind === "business" ? panel.tab : undefined} /> : null}
      </PanelErrorBoundary>
      </div>
      {record ? <RecordHost panel={record} inTray={inTray} list={tray} listRef={listRef} returnFocusRef={returnFocusRef} /> : null}
    </div>
  );
}
