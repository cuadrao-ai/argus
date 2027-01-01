"use client";

import { useContext, useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ArrowLeft } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useBusiness, type DossierDetailsCard } from "./BusinessWorkspace";
import { takeTitleFocus } from "./bandeja-order";
import { useDelayedPending } from "./business-skeletons";
import type { DossierTab } from "./dossier-attention";
import DossierDocument from "./dossier/DossierDocument";
import { DossierPlaceNav, DossierSizeButton, type DossierPlace, type JumpRow } from "./dossier/DossierHeader";
import DossierReadFields, { DOSSIER_TITLE_BAR } from "./dossier/DossierReadFields";
import styles from "./dossier/dossier.module.css";
import { FOCUS_RING } from "./foundation/presentation";
import { ReportToastPageFooter } from "./foundation/ToastViewport";
import { settledRecordList, TrayFooter, TraySlot, useRecordTray, type RecordWayBack } from "./record-tray";

/** The receipt's place in the list it was opened from, with the moves the list allows now. */
export type ReceiptPlace = DossierPlace;
/** The list's rows for the jump card under "N de M"; absent without a list to jump through. */
export type ReceiptJump = { title: string; rows: readonly JumpRow[] | null; onOpen: () => void; onPick: (id: string) => void };
/** One tab of the dossier. `count` is how many problems wait in it. */
export type DossierTabView = { key: Exclude<DossierTab, "documento">; count?: number; content: ReactNode };

/**
 * The one dossier frame. Its header holds the name and, on line two, the
 * record's status; then its place in the list with the jump card, the size
 * button and the way out. Under it the tabs: General, Datos fiscales, Detalles
 * and Historial on the left, and the document on the right.
 *
 * The frame has two sizes. In the regular one (1040px) the document stays
 * beside the tabs. In the narrow one (640px) the document is the Documento tab.
 * A full page, where a phone shows a record, is always narrow. Every tab stays
 * mounted while another shows, so a form keeps what the person typed. What an
 * action answered belongs to the record, not to a tab: it shows over all of them.
 *
 * Inside the tray the drawer's header is the receipt's: the title names the
 * drawer, and the status and the controls fill its slots. A view with no
 * document of its own fills the frame in one column.
 *
 * While the record loads (`DossierLoading`) nothing is known: the title is a
 * bar, and the frame neither takes the heading's focus nor settles its list.
 */
export type ReceiptReviewFrameProps = {
  recordId: string;
  back: RecordWayBack;
  /** Null while the record loads. */
  title: string | null;
  /** Line two of the header; absent on an accepted record. */
  status?: ReactNode;
  /** Absent without a list to move through. */
  place?: ReceiptPlace | null;
  jump?: ReceiptJump | null;
  tabs: readonly DossierTabView[];
  tab: DossierTab;
  onTab: (tab: DossierTab) => void;
  /** What an action or a refetch answered. It sits over the tabs' content, so it shows whichever tab is open. */
  notices?: ReactNode;
  /** Absent when the view shows its documents itself. */
  document?: ReactNode;
  /** Keep the document below the tabs in the narrow comparison. */
  documentBelow?: boolean;
  footer?: ReactNode;
};

export default function ReceiptReviewFrame({ recordId, back, title, status, place, jump, tabs, tab, onTab, notices, document, documentBelow, footer }: ReceiptReviewFrameProps) {
  const { t } = useTranslation();
  const { openPanel } = useBusiness();
  const tray = useRecordTray();
  const reportToastPageFooter = useContext(ReportToastPageFooter);
  const ids = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const known = title !== null;
  const setTitle = tray?.setTitle;
  useEffect(() => {
    if (!setTitle) return undefined;
    setTitle(title ?? DOSSIER_TITLE_BAR);
    return () => setTitle(null);
  }, [setTitle, title]);
  useEffect(() => {
    if (!known || !takeTitleFocus(recordId)) return;
    // In the tray the drawer's title is the receipt's.
    (heading.current ?? window.document.getElementById("receipt-review-title"))?.focus();
  }, [recordId, known]);
  const settleList = tray?.settleList;
  const list = back.list;
  useEffect(() => {
    if (known) settleList?.(list);
  }, [settleList, list, known]);

  const narrow = tray ? tray.narrow === true : true;
  const documentTab = narrow && !documentBelow && document !== undefined;
  const views: { key: DossierTab; count?: number; content: ReactNode }[] = documentTab
    ? [...tabs.slice(0, 1), { key: "documento", content: null }, ...tabs.slice(1)]
    : [...tabs];
  const current = views.some((view) => view.key === tab) ? tab : views[0]?.key;
  const walk = (event: KeyboardEvent<HTMLDivElement>) => {
    const at = views.findIndex((view) => view.key === current);
    const next = event.key === "ArrowRight" ? at + 1 : event.key === "ArrowLeft" ? at - 1 : null;
    if (next === null) return;
    event.preventDefault();
    const view = views[(next + views.length) % views.length];
    onTab(view.key);
    event.currentTarget.querySelector<HTMLElement>(`[data-tab="${view.key}"]`)?.focus();
  };
  const nav = place ? <DossierPlaceNav place={place} jump={jump ? { ...jump, current: recordId } : null} /> : null;
  const body = (
    <div className={styles.split} data-narrow={narrow || undefined} data-stacked-document={narrow && documentBelow || undefined} data-single={document === undefined || undefined} style={tray ? undefined : { height: "auto" }}>
      <div className={styles.info} style={documentTab && current === "documento" ? { flex: "none" } : undefined}>
        {views.length > 1 ? <div role="tablist" aria-label={t("business.dossier.tab.label")} data-testid="dossier-tabs" className={styles.tabs} onKeyDown={walk}>
          {views.map((view) => (
            <button key={view.key} type="button" role="tab" id={`${ids}-tab-${view.key}`} data-tab={view.key} aria-selected={view.key === current} aria-controls={`${ids}-panel-${view.key}`} tabIndex={view.key === current ? 0 : -1} className={styles.tab} onClick={() => onTab(view.key)}>
              {t(`business.dossier.tab.${view.key}`)}
              {view.count ? <span className={styles.tabCount} aria-label={t("business.dossier.tab.count", { count: view.count })}>{view.count}</span> : null}
            </button>
          ))}
        </div> : null}
        {notices ? <div className={styles.notices} data-testid="dossier-notices">{notices}</div> : null}
        {tabs.map((view) => (
          <div key={view.key} role="tabpanel" id={`${ids}-panel-${view.key}`} aria-labelledby={views.length > 1 ? `${ids}-tab-${view.key}` : undefined} hidden={view.key !== current} data-tab-panel={view.key} data-testid={view.key === "general" ? "receipt-review-fields" : view.key === "historial" ? "receipt-review-history" : `dossier-panel-${view.key}`} className={styles.panel}>
            <div className={styles.stack}>{view.content}</div>
          </div>
        ))}
      </div>
      {document !== undefined ? <div
        role={documentTab ? "tabpanel" : undefined}
        id={documentTab ? `${ids}-panel-documento` : undefined}
        aria-labelledby={documentTab ? `${ids}-tab-documento` : undefined}
        hidden={documentTab && current !== "documento"}
        data-tab-panel={documentTab ? "documento" : undefined}
        data-document={documentTab || undefined}
        data-testid={documentTab ? "dossier-panel-documento" : undefined}
        className={documentTab ? styles.panel : narrow && documentBelow ? "flex min-w-0 flex-col [&>*]:flex-1" : "contents"}
      >{document}</div> : null}
    </div>
  );
  return (
    <section aria-labelledby="receipt-review-title" data-testid="business-record-review" data-presentation={tray ? "tray" : "page"} data-size={narrow ? "narrow" : "regular"} className={`${styles.scope}${tray ? " absolute inset-0" : ""}`}>
      {tray ? <>
        {status ? <TraySlot slot="summary">{status}</TraySlot> : null}
        <TraySlot slot="headerActions"><div className="flex shrink-0 items-center gap-2">{nav}<DossierSizeButton /></div></TraySlot>
      </> : <div className="contents">
      {/* Opaque, and its shadow fills the see-through app bar above it, so the form never shows through either while it scrolls under. */}
      <header className="sticky top-0 z-20 -mx-4 border-b border-[#DCE0DA] bg-[#F7F5EE] px-4 pb-3 pt-2 shadow-[0_-6rem_0_0_#F7F5EE] tablet:-mx-8 tablet:px-8 dark:border-white/10 dark:bg-[#141517] dark:shadow-[0_-6rem_0_0_#141517]">
        <div className="flex items-center justify-between gap-2">
          <button type="button" onClick={() => openPanel(back.target)} className={`flex min-h-11 items-center gap-2 rounded-full pr-3 text-[15px] text-[#56635e] ${FOCUS_RING} dark:text-white/70`}>
            <ArrowLeft className="h-5 w-5" aria-hidden="true" />
            {t(back.word)}
          </button>
          {nav}
        </div>
        <h2 id="receipt-review-title" ref={heading} tabIndex={-1} className={`mt-1 min-w-0 [overflow-wrap:anywhere] rounded-mark font-display text-[22px] font-medium leading-7 text-[#172b26] focus:outline-none ${FOCUS_RING} dark:text-white`}>{title ?? DOSSIER_TITLE_BAR}</h2>
        {status ? <div className="mt-1">{status}</div> : null}
      </header></div>}
      <div className={tray ? "contents" : "-mx-4 tablet:-mx-8"}>{body}</div>
      {tray ? footer ? <TrayFooter><div data-testid="receipt-review-footer">{footer}</div></TrayFooter> : null : footer ? (
        // The workspace region pads its bottom by 48px and sticky offsets count from inside that padding; -48px on both puts the footer on the pane's edge.
        <div ref={reportToastPageFooter} data-testid="receipt-review-footer" className="sticky bottom-[-48px] z-10 -mx-4 -mb-12 border-t border-[#DCE0DA] bg-[#FFFEFA] px-4 py-3 tablet:-mx-8 tablet:px-6 dark:border-white/10 dark:bg-[#1f2225]">
          {footer}
        </div>
      ) : null}
    </section>
  );
}

/** A record's open tab: `picked` is the person's choice, and null until they make one. */
export type DossierTabs = { tab: DossierTab; picked: DossierTab | null; setTab: (tab: DossierTab) => void };

/**
 * The one owner of a record's open tab. The loading, reading and prepared states
 * use the same choice, so a tab the person tapped in one is the open tab of the next. Until they tap, a record opened
 * from a note or a supporting file opens on Detalles and any other on General; opening it that way again drops the choice.
 */
export function useDossierTab(detailsCard?: DossierDetailsCard): DossierTabs {
  const { panel } = useBusiness();
  const [picked, setTab] = useState<DossierTab | null>((panel?.kind === "receipt" || panel?.kind === "draft") && panel.dossierTab || null);
  const [entry, setEntry] = useState(panel);
  if (entry !== panel) {
    setEntry(panel);
    if (detailsCard && !settledRecordList(entry, panel)) setTab(null);
  }
  return { tab: picked ?? (detailsCard ? "detalles" : "general"), picked, setTab };
}

/**
 * The dossier while its record loads: the Leyendo frame with nothing known yet. A title bar, the tabs, the
 * cards of label and value bars, and the document pane; no status, no footer. A fast load shows nothing.
 * It shows General until the person picks a tab, and its caller keeps that pick for the record that arrives.
 */
export function DossierLoading({ recordId, back, picked, onTab, children }: { recordId: string; back: RecordWayBack; picked: DossierTab | null; onTab: (tab: DossierTab) => void; children?: ReactNode }) {
  const shown = useDelayedPending(true);
  if (!shown) return null;
  return <ReceiptReviewFrame
    recordId={recordId}
    back={back}
    title={null}
    tab={picked ?? "general"}
    onTab={onTab}
    tabs={[
      { key: "general", content: <>{children}<DossierReadFields wait="loading" /></> },
      { key: "detalles", content: null },
      { key: "historial", content: null },
    ]}
    document={<DossierDocument />}
  />;
}
