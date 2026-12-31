"use client";

import { useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import type { TFunction } from "i18next";
import { ChevronLeft, CircleMinus, TriangleAlert } from "lucide-react";
import BottomSheet from "@/components/ui/BottomSheet";
import CenteredDialog from "@/components/ui/CenteredDialog";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { joinCurrencyList } from "@/lib/business-month-close";
import type { ReportingTransport } from "@/lib/business-reporting-wire";
import type { RecordsExportChoice, RecordsExportFile } from "@/lib/business-reports-api";
import { saveBlobDownload } from "@/lib/save-blob-download";
import { canSaveAs } from "@/lib/save-file-as";
import DgiiRegistryTag from "../DgiiRegistryTag";
import { primaryButtonClass, quietButtonClass } from "../business-ui";
import GuideCard from "../foundation/GuideCard";
import { BUSINESS_VISIT_TOAST_SCOPE } from "../foundation/toast-outcomes";
import { showToast, type ToastQuestion } from "../foundation/toasts";
import { exportFailureText, failureOn, pendingFiscalReview, useRecordsExportJob, type ExportPanelRequest, type ExportReview } from "./records-export-job";
import { RecordsLoadingBar } from "./RecordsLoadingPreview";
import { exportPreviewGeneration, exportPreviewKey } from "./records-export-preview";
import { useTransaccionesWords } from "./transacciones-words";
import type { ExportInviteCard } from "./useExportInviteCard";
import styles from "./records-filter-preview.module.css";
import frameStyles from "./records-export-panel.module.css";

type Mode = RecordsExportChoice["mode"];
type Format = RecordsExportChoice["format"];
type Currencies = "all" | "current";
const SAVE_TIP = "business.guide_cards.exportar_guardar.";
const noticeLinkClass = "inline min-h-0! min-w-0! cursor-pointer whitespace-nowrap rounded-mark text-[14px] leading-[inherit] text-[var(--cuadrao-green)] hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--cuadrao-green)]";

function PreviewBar({ slot }: { slot: "count" | "notice" | "columns" | "download" }) {
  const width = { count: "w-32", notice: "w-full", columns: "w-40", download: "w-8" }[slot];
  return <span aria-hidden="true" data-export-loading={slot} className={`inline-flex align-middle ${width}`}><RecordsLoadingBar className="w-full" /></span>;
}

const noticeClass = "flex items-start gap-2";
const noticeMark = <CircleMinus className="mt-0.5 h-4 w-4 shrink-0 text-[#7d8a84] dark:text-white/50" aria-hidden="true" />;

/** A notice's action in its own right-hand column, so the sentence wraps beside it. */
function NoticeAction({ children }: { children: ReactNode }) {
  return <span data-testid="records-export-notice-action" className="ml-4 min-w-[112px] shrink-0 text-right">{children}</span>;
}

/** The result of a finished export, said once in a toast. */
function sayExported(t: TFunction, result: "saved" | "downloaded", file: RecordsExportFile, turnsInto?: ToastQuestion) {
  if (result === "saved") showToast({ kind: "success", text: t("business.transactions.reporting.export.saved"), turnsInto });
  // The same bytes again, never a second request.
  else showToast({ kind: "success", text: t("business.transactions.reporting.export.done"), scope: BUSINESS_VISIT_TOAST_SCOPE, action: { label: t("business.transactions.reporting.export.download_again"), run: () => saveBlobDownload(file.blob, file.filename) }, turnsInto });
}

function fitExportFrame(frame: HTMLElement) {
  if (!frame.offsetHeight) return false;
  frame.style.removeProperty("--records-export-height");
  frame.style.setProperty("--records-export-height", `${frame.offsetHeight}px`);
  return true;
}

function ExportSaveGuide({ t }: { t: TFunction }) {
  const slot = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const guide = slot.current;
    const frame = guide?.closest<HTMLElement>('[role="dialog"]');
    if (!guide || !frame) return;
    // The guide can leave or return independently of the preview. Only its slot can refit the frame.
    const observer = new MutationObserver(() => fitExportFrame(frame));
    observer.observe(guide, { childList: true });
    return () => observer.disconnect();
  }, []);
  return <div ref={slot} className="mt-4 empty:hidden"><GuideCard cardId="exportar-guardar" title={t(`${SAVE_TIP}title`)} points={[
    { label: t(`${SAVE_TIP}settings.label`), body: t(`${SAVE_TIP}settings.body`) },
    { label: t(`${SAVE_TIP}downloads.label`), body: t(`${SAVE_TIP}downloads.body`) },
    { label: t(`${SAVE_TIP}ask.label`), body: t(`${SAVE_TIP}ask.body`) },
  ]} /></div>;
}

/** Fit on opening, then keep the frame steady as previews change. */
function ExportBody({ phone, busy, children }: { phone: boolean; busy: boolean; children: ReactNode }) {
  const body = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const frame = body.current?.closest<HTMLElement>('[role="dialog"]');
    if (!frame) return;
    let observer: ResizeObserver | undefined;
    if (!fitExportFrame(frame) && typeof ResizeObserver !== "undefined") {
      // The phone sheet can enter the portal hidden until the sheet stack draws it.
      observer = new ResizeObserver(() => { if (fitExportFrame(frame)) observer?.disconnect(); });
      observer.observe(frame);
    }
    return () => { observer?.disconnect(); frame.style.removeProperty("--records-export-height"); };
  }, []);
  return <div ref={body} className={`${frameStyles.exportBody} ${phone ? "pb-5 pt-1" : "px-6 pb-5 pt-1"}`} data-testid="records-export-panel" aria-busy={busy || undefined}>{children}</div>;
}

export type RecordsExportProps = {
  /** The one request this panel works on. Every action it offers gets this request, never the table behind it. */
  panel: ExportPanelRequest;
  generation?: string;
  transport: Pick<ReportingTransport, "exportPreview" | "exportFile">;
  /** Shows the pending fiscal records of the panel's period and family in the form's currency. */
  onReviewFiscal: (review: ExportReview) => void;
  /** Opens the Bandeja. Absent for a person who cannot work there: the count shows with no link. */
  onOpenBandeja?: (panel: ExportPanelRequest) => void;
  /** Words the question the result notice may turn into. Absent, or no answer for a file, means no question. */
  inviteCard?: ExportInviteCard;
  onClose: () => void;
};

/**
 * Exportar in Registros: the table as the person sees it, or the month's 606
 * lines, as one Excel or CSV file. Every count and notice is the server's.
 */
export default function RecordsExportPanel({ panel, generation: currentGeneration, transport, onReviewFiscal, onOpenBandeja, inviteCard, onClose }: RecordsExportProps) {
  const { request, periodLabel, filterCount } = panel;
  const { t, locale } = useTransaccionesWords();
  const { isBelowDesktop } = useResponsiveLayout();
  const sale = request.filters.record_families[0] === "sale";
  const current = request.filters.currencies[0] ?? "";
  const { job, state } = useRecordsExportJob();
  // Opened on a file that failed, the panel starts on that file's choices.
  const [seed] = useState(() => failureOn(state, panel)?.run.choice);
  const [selectedMode, setMode] = useState<Mode>(seed?.mode ?? "table");
  const [chosen, setChosen] = useState<string[] | null>(seed?.mode === "table" ? seed.columns : null);
  const [editing, setEditing] = useState(false);
  const [currencies, setCurrencies] = useState<Currencies>(seed?.mode === "table" ? seed.currencies : "all");
  const [suppliersExpanded, setSuppliersExpanded] = useState(false);
  const suppliersId = useId();
  const [format, setFormat] = useState<Format>(seed?.format ?? "xlsx");

  const { previews } = job;
  const { generation, report } = exportPreviewKey(panel, currentGeneration ?? exportPreviewGeneration(panel.scope, locale, null));
  const load = useSyncExternalStore(previews.subscribe, () => previews.read({ generation, report }), () => previews.read({ generation, report }));
  useEffect(() => {
    previews.warm({ generation, report }, panel, transport.exportPreview);
  }, [previews, generation, report, panel, transport.exportPreview]);

  const preview = load.kind === "ready" ? load.preview : null;
  const waiting = load.kind === "loading";
  // Legacy Registros and older APIs supply the offer in the preview.
  const form = preview?.dgii && !preview.dgii.form ? null
    : panel.dgiiForm === undefined ? preview?.dgii?.form : panel.dgiiForm;
  const dgii = form && preview?.dgii?.form === form ? preview.dgii : null;
  const mode: Mode = form ? selectedMode : "table";
  const everyCurrency = currencies === "all" && preview?.table.all !== null;
  const selection = preview ? (everyCurrency ? preview.table.all : preview.table.current) : null;
  // The server lists the file's columns for this currency choice; a required one is always checked.
  const fileColumns = selection?.columns ?? [];
  const ownColumns = fileColumns.filter((column) => column.shown || column.required).map((column) => column.key);
  const checked = (key: string) => (chosen ?? ownColumns).includes(key) || fileColumns.some((column) => column.key === key && column.required);
  const columns = fileColumns.map((column) => column.key).filter(checked);
  const count = mode === "dgii" ? dgii?.record_count ?? null : selection?.record_count ?? null;

  const summary = !preview ? [periodLabel] : mode === "dgii" && dgii
    ? dgii.pending_count
      ? [periodLabel, t("business.transactions.reporting.export.summary_dgii_ready", { count }), t("business.transactions.reporting.export.summary_dgii_pending", { count: dgii.pending_count })]
      : [periodLabel, t(sale ? "business.transactions.reporting.export.summary_dgii_sales" : "business.transactions.reporting.export.summary_dgii_purchases"), t("business.transactions.reporting.export.summary_records", { count })]
    : [periodLabel, filterCount ? t("business.transactions.reporting.export.summary_filters", { count: filterCount }) : null, t("business.transactions.reporting.export.summary_records", { count }), (selection?.currencies.length ?? 0) > 1 ? t("business.transactions.reporting.export.summary_currencies", { count: selection?.currencies.length }) : null];

  // The file this panel would download now. Until the preview answers, nothing in it can have changed.
  const choice: RecordsExportChoice | null = !preview || !selection ? null : mode === "dgii" ? { mode, format } : { mode, format, columns, currencies: everyCurrency ? "all" : "current" };
  const failed = failureOn(state, panel, choice);

  const download = () => {
    if (!choice || !count || !selection) return;
    const filename = (mode === "dgii" && dgii ? dgii : selection).filenames[format];
    void job.start({ panel, choice, filename, exportFile: transport.exportFile, onSaved: (result, file) => sayExported(t, result, file, inviteCard?.(file)) });
  };

  const toggle = (key: string) => setChosen(columns.includes(key) ? columns.filter((item) => item !== key) : fileColumns.map((column) => column.key).filter((item) => item === key || columns.includes(item)));
  const custom = chosen !== null && (columns.length !== ownColumns.length || columns.some((key) => !ownColumns.includes(key)));
  const problem = failed?.problem ?? (load.kind === "failed" ? load.problem : null);

  const supplierLines = dgii?.rnc_suppliers.map((supplier) => <li key={supplier.rnc}>
    <div className="flex items-start justify-between gap-3">
      <span className="min-w-0 [overflow-wrap:anywhere]">{supplier.name}</span>
      <span className="shrink-0"><DgiiRegistryTag status={supplier.status === "rnc_inactive" ? "inactive" : "unverified"} /></span>
    </div>
    <span className="block font-mono">{supplier.rnc}</span>
  </li>);
  const pendingFiscalSentence = dgii?.pending_fiscal_count ? t(sale ? "business.transactions.reporting.export.pending_fiscal_sales" : "business.transactions.reporting.export.pending_fiscal_purchases", { count: dgii.pending_fiscal_count }) : null;
  const reviewFiscal = dgii ? <button type="button" className={noticeLinkClass} onClick={() => { onClose(); onReviewFiscal(pendingFiscalReview(panel, dgii.currency)); }}>{t("business.transactions.reporting.export.review")}</button> : null;
  const pendingRate = dgii?.pending_rate_count ? t(sale ? "business.transactions.reporting.export.pending_rate_sales" : "business.transactions.reporting.export.pending_rate_purchases", { count: dgii.pending_rate_count, currencies: joinCurrencyList(dgii.pending_rate_currencies, t("common.and")) }) : null;
  // The 606 notices, then the Bandeja's count for the period in either mode, inside the chosen option.
  const formNotices = dgii && mode === "dgii";
  const noticeItems = preview ? [
    formNotices && dgii.rnc_warning_count > 0 ? <li key="rnc" data-testid="records-export-rnc-notice" className={`${noticeClass} @container flex-wrap`}>
      <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p>{t("business.transactions.reporting.export.rnc_notice_title", { count: dgii.rnc_supplier_count })}</p>
        <p>{t("business.transactions.reporting.export.rnc_notice_body")}</p>
      </div>
      <NoticeAction><button type="button" data-testid="records-export-rnc-toggle" className={noticeLinkClass} aria-expanded={suppliersExpanded} aria-controls={suppliersId} onClick={() => setSuppliersExpanded((expanded) => !expanded)}>{t(suppliersExpanded ? "business.transactions.reporting.export.rnc_hide_suppliers" : "business.transactions.reporting.export.rnc_view_suppliers")}</button></NoticeAction>
      {/* Labels stop 18px inside the border, clear of an overlay scrollbar. One with its own width takes that space instead of adding to it. */}
      <ul id={suppliersId} data-testid="records-export-rnc-suppliers" hidden={!suppliersExpanded} tabIndex={0} aria-label={t("business.transactions.reporting.export.rnc_view_suppliers")} className="ml-6 grid basis-full max-h-[132px] grid-cols-[minmax(0,calc(100cqw-1.5rem-28px))] space-y-2 overflow-y-auto rounded-mark border border-black/15 p-2 dark:border-white/20 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--cuadrao-green)]">{supplierLines}</ul>
    </li> : null,
    formNotices && pendingFiscalSentence ? <li key="fiscal" className={noticeClass}>{noticeMark}<p className="min-w-0 flex-1">{pendingFiscalSentence}</p><NoticeAction>{reviewFiscal}</NoticeAction></li> : null,
    formNotices && pendingRate ? <li key="rate" className={noticeClass}>{noticeMark}<p className="min-w-0 flex-1">{pendingRate}</p></li> : null,
    preview.bandeja_count > 0 ? <li key="bandeja" data-testid="records-export-bandeja-notice" className={noticeClass}>
      {noticeMark}
      <p className="min-w-0 flex-1">{t("business.transactions.reporting.export.bandeja_notice", { count: preview.bandeja_count })}</p>
      {onOpenBandeja ? <NoticeAction><button type="button" className={noticeLinkClass} onClick={() => { onClose(); onOpenBandeja(panel); }}>{t("business.transactions.reporting.export.bandeja_open")}</button></NoticeAction> : null}
    </li> : null,
  ].filter(Boolean) : [];
  const notices = noticeItems.length ? <ul data-testid="records-export-notices" className="flex flex-col gap-[10px] pb-3 pl-10 pr-3 text-[14px] text-[#56635e] dark:text-white/70">{noticeItems}</ul> : null;
  const [reserveNotice] = useState(() => waiting || noticeItems.length > 0);
  const messageId = useId();
  const message = problem || count === 0 ? (
    <div id={messageId} className="mt-3 space-y-2">
      {problem ? <p role="alert" className="text-[13px] text-[#9e2f39] dark:text-[#ec9aa0]">
        {exportFailureText(t, problem, Boolean(failed?.place))}
        {problem.kind !== "access" ? <> <button type="button" className={quietButtonClass} onClick={() => { if (failed) void job.start(failed.run); else previews.warm({ generation, report }, panel, transport.exportPreview, true); }}>{t("common.retry")}</button></> : null}
        {problem.requestId ? <ReferenceCode reference={problem.requestId} /> : null}
      </p> : null}
      {count === 0 ? <p role="status" className="text-[13px] text-[#56635e] dark:text-white/70">{t("business.transactions.reporting.export.empty")}</p> : null}
    </div>
  ) : null;

  const footer = editing && preview ? (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <button type="button" className={quietButtonClass} onClick={() => setChosen(null)}>{t("business.transactions.reporting.export.columns_reset")}</button>
      <button type="button" className={primaryButtonClass} onClick={() => setEditing(false)}>{t("business.transactions.reporting.export.columns_done")}</button>
    </div>
  ) : (
    <button type="button" data-testid="records-export-download" aria-describedby={message ? messageId : undefined} disabled={!count || state.kind === "preparing"} onClick={download} className={`${primaryButtonClass} w-full`}>
      {count === null ? <>{t("business.export.action")}{waiting ? <> <PreviewBar slot="download" /></> : null}</> : t("business.transactions.reporting.export.action", { count })}
    </button>
  );

  const tabTitle = t(sale ? "business.transactions.reporting.export.title_sales" : "business.transactions.reporting.export.title_purchases");
  const title = editing && preview ? t("business.transactions.reporting.export.columns_title") : tabTitle;
  const body = (
    <ExportBody phone={isBelowDesktop} busy={waiting}>
      {editing && preview ? <>
        {/* The column choice is a step inside this dialog; the arrow returns to it. */}
        <button type="button" data-testid="records-export-back" onClick={() => setEditing(false)} className="-ml-1 mb-1 flex min-h-11 items-center gap-1.5 rounded-full px-1 text-[14px] text-[#56635e] hover:text-black focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--cuadrao-green)] dark:text-white/70 dark:hover:text-white">
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />{tabTitle}
        </button>
        <ul data-testid="records-export-columns">
          {fileColumns.map(({ key, label_key, required }) => <li key={key}><label className={styles.choice}>
            <input type="checkbox" checked={columns.includes(key)} disabled={required} onChange={() => toggle(key)} />
            <span>{t(label_key, { currency: "" }).trim()}</span>
          </label></li>)}
        </ul>
      </> : <>
        <p data-testid="records-export-summary" className="mb-4 min-h-10 text-[14px] text-[#56635e] dark:text-white/70">{summary.filter(Boolean).join(" · ")}{waiting ? <> · <PreviewBar slot="count" /></> : null}</p>
        <div role="radiogroup" aria-label={t("business.transactions.reporting.export.what")} className="space-y-2">
          {(form ? ["table", "dgii"] as const : ["table"] as const).map((key) => <div key={key} data-testid={`records-export-mode-${key}`} className="rounded-item border border-black/15 dark:border-white/20">
            <label className="flex min-h-14 cursor-pointer items-center gap-3 px-3 py-2">
              <input type="radio" name="records-export-mode" checked={mode === key} onChange={() => setMode(key)} />
              <span className="min-w-0 text-[14px]">
                <span className="block font-medium">{key === "table" ? t("business.transactions.reporting.export.table_title") : t("business.transactions.reporting.export.dgii_title", { form })}</span>
                <span className="block text-black/60 dark:text-white/60">{t(key === "table" ? "business.transactions.reporting.export.table_body" : "business.transactions.reporting.export.dgii_body")}</span>
              </span>
            </label>
            {key === mode ? <div data-testid="records-export-notice-slot" aria-hidden={noticeItems.length === 0 || undefined} className={reserveNotice || waiting || noticeItems.length ? "min-h-14 max-sm:min-h-[75px]" : undefined}>
              {waiting ? <div className="pb-3 pl-10 pr-3"><PreviewBar slot="notice" /></div> : notices}
            </div> : null}
          </div>)}
        </div>
        {mode === "table" ? <>
          <div className="mt-3 flex min-h-11 items-center justify-between gap-3">
            <span className="text-[14px]">{preview ? t(custom ? "business.transactions.reporting.export.columns_custom" : "business.transactions.reporting.export.columns_table", { count: columns.filter((key) => preview.table.current.columns.some((column) => column.key === key)).length }) : waiting ? <PreviewBar slot="columns" /> : null}</span>
            <button type="button" data-testid="records-export-edit-columns" className={quietButtonClass} disabled={!preview} onClick={() => setEditing(true)}>{t("business.transactions.reporting.export.columns_edit")}</button>
          </div>
          <div className="mt-3"><SegmentedControl fill testId="records-export-currencies" label={t("business.transactions.reporting.export.currencies")} disabled={!preview || preview.table.all === null} value={everyCurrency ? "all" : "current"} onChange={setCurrencies} segments={[{ key: "all" as const, label: t("business.transactions.reporting.export.currencies_all") }, { key: "current" as const, label: t("business.transactions.reporting.export.currencies_current", { currency: current }) }]} /></div>
        </> : null}
        {mode === "dgii" ? <div className="mt-4 space-y-2 text-[14px]" data-testid="records-export-dgii">
          <p>{t("business.transactions.reporting.export.dgii_note")}</p>
        </div> : null}
        <div className="mt-3"><SegmentedControl fill testId="records-export-format" label={t("business.transactions.reporting.export.format")} disabled={panel.dgiiForm === undefined && !preview} value={format} onChange={setFormat} segments={[{ key: "xlsx" as const, label: t("business.transactions.reporting.export.format_xlsx") }, { key: "csv" as const, label: t("business.transactions.reporting.export.format_csv") }]} /></div>
        {/* Without Save As on a desktop, one tip on letting the browser ask where to save. */}
        {(panel.dgiiForm !== undefined || preview) && !isBelowDesktop && !canSaveAs() ? <ExportSaveGuide t={t} /> : null}
        {message}
      </>}
    </ExportBody>
  );

  // A centered dialog on desktop, the shared bottom sheet on a phone.
  if (isBelowDesktop) return <BottomSheet isOpen onClose={onClose} title={title} closeLabel={t("common.close")} snaps="fit" fitUpTo="full" footer={footer}>{body}</BottomSheet>;
  return <CenteredDialog title={title} closeLabel={t("common.close")} onClose={onClose} footer={footer} testId="records-export-dialog">{body}</CenteredDialog>;
}
