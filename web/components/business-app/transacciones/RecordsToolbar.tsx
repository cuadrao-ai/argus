"use client";

import { BUSINESS_SEARCH_QUERY_LIMIT } from "@/lib/business-search-api";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { CalendarDays, Check, ChevronDown, Search, X } from "lucide-react";
import BottomSheet from "@/components/ui/BottomSheet";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { useOverlayLayer } from "@/components/layout/overlayStack";
import { businessDay } from "@/lib/business-day";
import { customPeriod, PERIOD_PRESETS, type Period, type PeriodKey } from "../business-format";
import { usePeriodLabel } from "../BusinessPeriodControl";
import { RangeCalendar, type DayRange } from "../foundation/RangeCalendar";
import { ListFilterChips, ListFilterToolbar } from "../foundation/ListFilterToolbar";
import { primaryButtonClass, secondaryButtonClass } from "../business-ui";
import styles from "./records-filter-preview.module.css";
import type { RecordsViewPreferences } from "./records-view-preferences";
import type { RecordKind } from "./transacciones-model";
import { useTransaccionesWords } from "./transacciones-words";
import RecordsDatePreview from "./RecordsDatePreview";
import { useRecordsSearchShortcut } from "./useRecordsSearchShortcut";
import { barSearchAvailable, useLendListSearch } from "../foundation/list-search";
import RecordsFiltersPreview, { type ReportFilterCatalogues } from "./RecordsFiltersPreview";
import { recordsCurrencySchema, type RecordsCurrency, type ReportPeriod } from "@/lib/business-reports-api";
import type { PreviewFilters } from "./records-filter-preview-model";
import { RecordsViewsPreview, sameRecipe, type RecordsViews, type SavedRecordsView, type RecordsViewSelection } from "./RecordsViewsPreview";
import { RecordsLoadingBar } from "./RecordsLoadingPreview";
import loading from "./records-loading-preview.module.css";

export type RecordsFilter = { query: string; kind: RecordKind };
export const EMPTY_RECORDS_FILTER: RecordsFilter = { query: "", kind: "gasto" };

const optionClass = "flex min-h-11 w-full items-center justify-between gap-3 rounded-item px-3 text-left text-[15px] text-[#172b26] hover:bg-black/5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--cuadrao-green)] dark:text-white dark:hover:bg-white/5";

export function ToolbarPicker({ label, value, icon, wide = false, flip = false, children }: { flip?: boolean; label: string; value: string; icon?: ReactNode; wide?: boolean; children: (close: () => void) => ReactNode }) {
  const { t } = useTransaccionesWords();
  const { isBelowTablet: phone } = useResponsiveLayout();
  const [open, setOpen] = useState(false);
  const [availableHeight, setAvailableHeight] = useState(480);
  const [above, setAbove] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const id = useId();
  const close = () => setOpen(false);
  useOverlayLayer({ isOpen: open && !phone, overlayId: id, containerRef: root, onEscape: close, onOutsidePointerDown: close });
  useEffect(() => {
    if (!open || phone) return;
    const trigger = button.current;
    content.current?.querySelector<HTMLButtonElement>("button")?.focus();
    return () => trigger?.focus();
  }, [open, phone]);
  return (
    <div ref={root} className="relative min-w-0">
      <button ref={button} type="button" aria-label={`${label}: ${value}`} aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => { const rect = button.current?.getBoundingClientRect(); const below = window.innerHeight - (rect?.bottom ?? 0) - 16; const useAbove = flip && below < 180 && (rect?.top ?? 0) > below; setAbove(useAbove); setAvailableHeight(Math.max(96, useAbove ? (rect?.top ?? 0) - 16 : below)); setOpen((current) => !current); }} className={`${secondaryButtonClass} max-w-full gap-2 px-3 text-[14px]`}>
        {icon}<span className="truncate">{value}</span><ChevronDown aria-hidden="true" className={`h-4 w-4 shrink-0 transition-transform duration-150 motion-reduce:transition-none ${open ? "rotate-180" : ""}`} />
      </button>
      {open && !phone ? (
        <div ref={content} id={id} role="dialog" aria-label={label} style={{ maxHeight: availableHeight, overflowY: "auto", ...(above ? { top: "auto", bottom: "calc(100% + 8px)", marginTop: 0 } : {}), ...(flip ? { left: "auto", right: 0 } : {}) }} className={`absolute left-0 top-full z-[70] mt-2 max-w-[calc(100vw-2rem)] rounded-surface border border-[#DCE0DA] bg-[var(--cuadrao-menu-surface)] p-2 dark:border-white/10 ${wide ? "w-[22rem]" : "w-48"}`}>
          {children(close)}
        </div>
      ) : null}
      {phone ? <BottomSheet isOpen={open} onClose={close} title={label} closeLabel={t("common.close")} snaps="fit"><div id={id} className="p-4">{open ? children(close) : null}</div></BottomSheet> : null}
    </div>
  );
}

/** The currency pill of a list toolbar: one of the currencies records keep. `all` is the caller's choice of no currency, in its own words. */
export function RecordsCurrencyPicker({ value, onChange, all }: { onChange: (currency: RecordsCurrency) => void } & ({ value: RecordsCurrency; all?: undefined } | { value: RecordsCurrency | null; all: { label: string; choose: () => void } })) {
  const { t } = useTransaccionesWords();
  const chosen = <Check className="h-4 w-4" aria-hidden="true" />;
  return <ToolbarPicker label={t("business.transactions.layout.filters.currency")} value={value ?? all?.label ?? ""}>
    {(close) => <div>
      {all ? <button type="button" className={optionClass} onClick={() => { if (value !== null) all.choose(); close(); }}>{all.label}{value === null ? chosen : null}</button> : null}
      {recordsCurrencySchema.options.map((currency) => <button key={currency} type="button" className={optionClass} onClick={() => { if (currency !== value) onChange(currency); close(); }}>{currency}{value === currency ? chosen : null}</button>)}
    </div>}
  </ToolbarPicker>;
}

function PeriodChoices({ period, setPeriod, close }: { period: Period; setPeriod: (period: PeriodKey | Period) => void; close: () => void }) {
  const { t } = useTransaccionesWords();
  const name = usePeriodLabel();
  const [custom, setCustom] = useState(false);
  const [draft, setDraft] = useState<DayRange>({ from: period.from, to: period.to ?? businessDay() });
  const next = customPeriod(draft.from, draft.to);
  return <>
    <div className={custom ? "mb-3 grid grid-cols-2 gap-1" : "space-y-0.5"}>
      {PERIOD_PRESETS.map((key) => <button key={key} type="button" className={optionClass} onClick={() => { setPeriod(key); close(); }}>
        {name({ ...period, key })}{period.key === key ? <Check className="h-4 w-4 shrink-0" aria-hidden="true" /> : null}
      </button>)}
      <button type="button" className={optionClass} aria-expanded={custom} onClick={() => setCustom((value) => !value)}>{t("business.period.custom")}{period.key === "custom" ? <Check className="h-4 w-4" aria-hidden="true" /> : null}</button>
    </div>
    {custom ? <div className="border-t border-[#DCE0DA] px-1 pt-3 dark:border-white/10">
      <RangeCalendar label={t("business.period.custom")} value={draft} maxDays={366} onChange={setDraft} />
      <button type="button" disabled={!next} className={`${primaryButtonClass} mt-3 w-full`} onClick={() => { if (next) { setPeriod(next); close(); } }}>{t("business.period.apply")}</button>
    </div> : null}
  </>;
}

/** The connected toolbar before Registros can be asked: each control keeps its slot and size, with no value in it. */
export function RecordsToolbarPending({ options }: { options: ReactNode }) {
  const { isBelowTablet: phone, isBelowDesktop } = useResponsiveLayout();
  const control = (size: string) => <RecordsLoadingBar className={`${loading.control} ${size} !rounded-full`} />;
  return <ListFilterToolbar className={styles.toolbarContainer} controlsClassName={styles.toolbar} controlsTestId="records-toolbar" hidden>
    {isBelowDesktop ? null : control(loading.views)}
    {!phone && barSearchAvailable ? null : <div className={styles.toolbarSearch} data-phone={phone}>{control(loading.search)}</div>}
    {control(loading.period)}{control(loading.currency)}{control(loading.filters)}
    <div className={styles.toolbarOptions}>{options}</div>
  </ListFilterToolbar>;
}

export type ConnectedRecordsToolbar = { reportPeriod: ReportPeriod; catalogues?: ReportFilterCatalogues; applyFilters: (filters: PreviewFilters) => void; views: RecordsViews };

export function RecordsToolbar({ connected, defaultView, filter, onChange, period, setPeriod, options, onPreviewChange, onViewRestore, preferences, onPreferencesChange, appliedFilters, onFiltersChange, appliedPeriod, onPeriodChange }: { connected?: ConnectedRecordsToolbar; defaultView?: RecordsViewSelection; appliedPeriod?: Period; onPeriodChange?: (value: Period) => void; appliedFilters: PreviewFilters; onFiltersChange: (value: PreviewFilters) => void; preferences?: RecordsViewPreferences; onPreferencesChange?: (value: RecordsViewPreferences) => void; onPreviewChange?: () => void; onViewRestore?: () => void; filter: RecordsFilter; onChange: (filter: RecordsFilter) => void; period: Period; setPeriod: (period: PeriodKey | Period) => void; options: ReactNode }) {
  const { t } = useTransaccionesWords();
  const periodName = usePeriodLabel();
  const searchInput = useRef<HTMLInputElement>(null);
  const { isBelowTablet: phone, isBelowDesktop } = useResponsiveLayout();
  // On a wide screen with the bar's search on, the search lives in the top bar: this list lends it the query (and the
  // same search query cap), and ⌘K reaches the search window scoped to Registros. A phone, or a build without
  // Business search, keeps its own field.
  const searchInBar = !phone && barSearchAvailable;
  useLendListSearch("transactions", { query: filter.query, setQuery: (query, kind) => onChange({ kind: kind ?? filter.kind, query }), maxLength: connected ? BUSINESS_SEARCH_QUERY_LIMIT : undefined, inBar: searchInBar });
  useRecordsSearchShortcut(searchInput);
  const datePreview = Boolean(connected) || process.env.NODE_ENV === "development" && process.env.NEXT_PUBLIC_MOCK_AUTH === "true";
  const preview = datePreview && !isBelowDesktop;
  const [localPeriod, setLocalPeriod] = useState(period);
  const previewPeriod = appliedPeriod ?? localPeriod;
  const setPreviewPeriod = onPeriodChange ?? setLocalPeriod;
  const previewFilters = appliedFilters;
  const setPreviewFilters = onFiltersChange;
  const [views, setViews] = useState<SavedRecordsView[]>([]);
  const restoreView = (selection: RecordsViewSelection) => {
    onViewRestore?.();
    onPreviewChange?.();
    onChange(selection.record);
    setPreviewFilters(selection.filters);
    if (selection.preferences) onPreferencesChange?.(selection.preferences);
  };
  const applyFilters = (next: PreviewFilters) => { if (connected) connected.applyFilters(next); else { setPreviewFilters(next); onPreviewChange?.(); } };
  const shown = (): RecordsViewSelection => structuredClone({ record: filter, filters: previewFilters, preferences });
  const sampleActive = views.find((view) => !(defaultView && sameRecipe(view.selection, defaultView)) && sameRecipe(view.selection, shown()))?.id ?? null;
  const sampleViews: RecordsViews = {
    items: views,
    active: sampleActive,
    canSave: !sampleActive && !(defaultView && sameRecipe(shown(), defaultView)),
    select: (id) => { const view = views.find((view) => view.id === id); if (view) restoreView(structuredClone(view.selection)); },
    reset: () => { if (defaultView) restoreView(structuredClone(defaultView)); },
    save: async (name) => { setViews((current) => [...current, { id: crypto.randomUUID(), name, selection: shown() }]); return true; },
    rename: async (id, name) => { setViews((current) => current.map((view) => view.id === id ? { ...view, name } : view)); return true; },
    remove: async (id) => {
      const index = views.findIndex((view) => view.id === id);
      const view = views[index];
      if (!view) return null;
      setViews((current) => current.filter((each) => each.id !== id));
      return async () => { setViews((current) => [...current.slice(0, index), view, ...current.slice(index)]); return true; };
    },
    busy: false,
    notice: null,
  };
  const controls = <>
    {preview ? <RecordsViewsPreview views={connected?.views ?? sampleViews} /> : null}
    {searchInBar ? null : (
      <div className={styles.toolbarSearch} data-phone={phone}>
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#56635e] dark:text-white/60" aria-hidden="true" />
        <input ref={searchInput} type="search" maxLength={connected ? BUSINESS_SEARCH_QUERY_LIMIT : undefined} value={filter.query} onChange={(event) => onChange({ ...filter, query: event.target.value })} aria-label={t("business.transactions.layout.search")} placeholder={t("business.transactions.layout.search")} className="h-11 w-full rounded-full border border-[#DCE0DA] bg-white pl-10 pr-3 text-[16px] text-[#172b26] placeholder:text-[#7d8a84] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--cuadrao-green)] dark:border-white/15 dark:bg-[#1f2225] dark:text-white dark:placeholder:text-white/45" />
      </div>
    )}
    {datePreview ? <RecordsDatePreview reportPeriod={connected?.reportPeriod} period={period} value={previewPeriod} onChange={(next) => { setPreviewPeriod(next); onPreviewChange?.(); }} /> : <ToolbarPicker label={t("business.period.label")} value={periodName(period)} icon={<CalendarDays className="h-4 w-4 shrink-0" aria-hidden="true" />} wide>
      {(close) => <PeriodChoices period={period} setPeriod={setPeriod} close={close} />}
    </ToolbarPicker>}
    <RecordsCurrencyPicker value={previewFilters.amount.currency} onChange={(currency) => applyFilters({ ...previewFilters, amount: { currency, min: "", max: "" } })} />
  </>;
  const searchClear = filter.query && !searchInBar ? (
    <button type="button" onClick={() => onChange({ ...filter, query: "" })} className="flex min-h-11 items-center gap-1.5 rounded-full px-2 text-[13px] text-[#56635e] hover:bg-black/5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--cuadrao-green)] dark:text-white/65 dark:hover:bg-white/5"><X className="h-3.5 w-3.5" aria-hidden="true" />{t(datePreview ? "business.transactions.layout.clear_search" : "business.transactions.layout.clear")}</button>
  ) : null;
  return datePreview ? (
    <RecordsFiltersPreview offered={preferences?.columns.map((column) => column.key)} family={filter.kind === "venta" ? "sale" : "purchase"} catalogues={connected?.catalogues} controls={controls} options={options} searchClear={searchClear} value={previewFilters} onChange={applyFilters} />
  ) : (
    <ListFilterToolbar className={styles.toolbarContainer} controlsClassName={styles.toolbar} controlsTestId="records-toolbar" chips={searchClear ? <ListFilterChips>{searchClear}</ListFilterChips> : null}>
      {controls}
      <div className={styles.toolbarOptions}>{options}</div>
    </ListFilterToolbar>
  );
}
