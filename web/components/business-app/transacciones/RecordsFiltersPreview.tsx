"use client";

import { useRef, useState, type ReactNode } from "react";
import { Banknote, Paperclip, Tag, Users, X, type LucideIcon } from "lucide-react";
import { ListFilterChips, ListFilterToolbar } from "../foundation/ListFilterToolbar";
import MoneyInput from "@/components/money/MoneyInput";
import { FilterFrame, FilterPanel, type FilterOpening, type FilterPanelHandle } from "../foundation/FilterPanel";
import { dgiiOptionLabel } from "../receipt-fact-presentation";
import RecordsFilterSelection from "./RecordsFilterSelection";
import { activeFilterGroups, emptyPreviewFilters, FILTER_GROUPS, validPreviewAmount, type FilterGroup, type ActiveFilterGroup, type PreviewFilters } from "./records-filter-preview-model";
import { SAMPLE_EXPENSE_TYPES } from "./records-results-preview";
import { useTransaccionesWords } from "./transacciones-words";
import type { DgiiChoice } from "@/lib/business-reports-api";
import { counterpartyTerm, type RecordFamily, type Translate } from "@/lib/counterparty-term";
import styles from "./records-filter-preview.module.css";

export type ReportFilterCatalogues = { counterparties: { key: string; labels: string[] }[]; expense_types: DgiiChoice[] };
const ICONS: Record<FilterGroup, LucideIcon> = { attachment: Paperclip, amount: Banknote, counterparty: Users, expense_type: Tag };
const COUNTERPARTIES = ["Estación Ruta 3", "Nube Hosting", "Comedor Doña Ana"];
/** A filter group's name, in the editor and on its chip. The name group is the tab's counterparty word. */
const filterGroupLabel = (t: Translate, group: ActiveFilterGroup, family: RecordFamily) => group === "expense_type" ? t("business.dossier.placeholder.expense_type") : group === "counterparty" ? counterpartyTerm(t, family) : t(`business.transactions.layout.filters.groups.${group}`);
const expenseTypeValues = (types: readonly DgiiChoice[]) => [...types.map((choice) => choice.code), "missing"];

function expenseTypeLabel(t: Translate, value: string, types?: readonly DgiiChoice[]): string {
  if (value === "missing") return t("business.dossier.standing.missing");
  const defaultValue = types?.find((choice) => choice.code === value)?.label ?? value;
  return dgiiOptionLabel(t, "category", value, { defaultValue });
}

function FilterEditor({ opening, initial, apply, catalogues, offered, family }: { opening: FilterOpening<FilterGroup>; offered?: readonly string[]; family: RecordFamily; catalogues?: ReportFilterCatalogues; initial: PreviewFilters; apply: (next: PreviewFilters) => void }) {
  const { t } = useTransaccionesWords();
  const [draft, setDraft] = useState(initial);
  const [amountInvalid, setAmountInvalid] = useState({ min: false, max: false });
  const [amountReset, setAmountReset] = useState(0);
  const groups = FILTER_GROUPS.filter((key) => key !== "expense_type" || (family === "purchase" && (!offered || offered.includes(key))));
  const [query, setQuery] = useState("");
  const word = (key: string) => t(`business.transactions.layout.filters.${key}`);
  const expenseTypes = catalogues?.expense_types ?? SAMPLE_EXPENSE_TYPES;
  const labelFor = (kind: "counterparty" | "expense_type", value: string): string => {
    if (kind === "counterparty") return catalogues?.counterparties.find((choice) => choice.key === value)?.labels[0] ?? value;
    return expenseTypeLabel(t, value, expenseTypes);
  };
  const selection = (kind: "counterparty" | "expense_type", values: string[]) => <RecordsFilterSelection options={values.map((value) => ({ value, label: labelFor(kind, value) }))} selected={draft[kind]} query={query} onChange={(selected) => setDraft({ ...draft, [kind]: selected })} />;
  const active = activeFilterGroups(draft);
  return <FilterFrame opening={opening} sections={groups.map((key) => ({ key, label: filterGroupLabel(t, key, family), icon: ICONS[key], active: active.includes(key) }))} onSectionChange={() => setQuery("")}
    canClear={active.length > 0 || amountInvalid.min || amountInvalid.max} onClear={() => { setDraft(emptyPreviewFilters(draft.amount.currency)); setAmountInvalid({ min: false, max: false }); setAmountReset((value) => value + 1); }}
    canApply={!amountInvalid.min && !amountInvalid.max && validPreviewAmount(draft.amount)} onApply={() => { const keys = catalogues ? catalogues.counterparties.map((option) => option.key) : COUNTERPARTIES; apply({ ...draft, counterparty: keys.length > 0 && keys.every((key) => draft.counterparty.includes(key)) ? [] : draft.counterparty }); }}>
    {(group) => <>
      {group === "counterparty" || group === "expense_type" ? <input type="search" className={`${styles.input} ${styles.search}`} aria-label={word("search")} placeholder={word("search")} value={query} onChange={(event) => setQuery(event.target.value)} /> : null}
      {group === "attachment" ? <>{(["any", "with", "without"] as const).map((value) => <label key={value} className={styles.choice}><input type="radio" name="preview-attachment" checked={draft.attachment === value} onChange={() => setDraft({ ...draft, attachment: value })} /><span>{word(`attachment.${value}`)}</span></label>)}<p className={styles.hint}>{word("attachment.hint")}</p></> : null}
      {group === "amount" ? <>
        <div className={styles.fields}>{(["min", "max"] as const).map((key) => <label key={`${key}:${amountReset}`} className={styles.field}><span>{word(`amount.${key}`)}</span><MoneyInput label={word(`amount.${key}`)} currency={draft.amount.currency} allowZero value={draft.amount[key] || null} onValueChange={({ value, invalid }) => { setDraft((current) => ({ ...current, amount: { ...current.amount, [key]: value ?? "" } })); setAmountInvalid((current) => ({ ...current, [key]: invalid })); }} /></label>)}</div>
        {!validPreviewAmount(draft.amount) ? <p role="alert" className={styles.error}>{word("amount.invalid")}</p> : null}
      </> : null}
      {group === "counterparty" ? selection("counterparty", catalogues ? catalogues.counterparties.map((option) => option.key) : COUNTERPARTIES) : null}
      {group === "expense_type" ? selection("expense_type", expenseTypeValues(expenseTypes)) : null}
    </>}
  </FilterFrame>;
}

export default function RecordsFiltersPreview({ controls, options, searchClear, value: filters, onChange, catalogues, offered, family }: { offered?: readonly string[]; family: RecordFamily; catalogues?: ReportFilterCatalogues; controls: ReactNode; options: ReactNode; searchClear: ReactNode; value: PreviewFilters; onChange: (next: PreviewFilters) => void }) {
  const { t } = useTransaccionesWords();
  const panel = useRef<FilterPanelHandle<FilterGroup>>(null);
  const setFilters = onChange;
  const word = (key: string) => t(`business.transactions.layout.filters.${key}`);
  const active = activeFilterGroups(filters);
  const canClear = active.length > 0;
  const chipLabel = (group: ActiveFilterGroup) => filterGroupLabel(t, group, family);
  const valueLabel = (group: ActiveFilterGroup) => {
    if (group === "fiscal_data") return word(`fiscal_data.${filters.fiscal_data}`);
    if (group === "ready") return t("business.transactions.layout.workflow.not_ready");
    if (group === "counterparty") return String(filters.counterparty.length);
    if (group === "attachment") return word(`attachment.${filters.attachment}`);
    if (group === "amount") return [filters.amount.currency, filters.amount.min ? `${word("amount.min")} ${filters.amount.min}` : "", filters.amount.max ? `${word("amount.max")} ${filters.amount.max}` : ""].filter(Boolean).join(" · ");
    return filters.expense_type.map((value) => expenseTypeLabel(t, value, catalogues?.expense_types)).join(", ");
  };
  return <ListFilterToolbar className={styles.toolbarContainer} controlsClassName={styles.toolbar} controlsTestId="records-toolbar" chips={
    <ListFilterChips testId="records-preview-filter-chips">{active.map((group) => <button key={group} type="button" className={styles.chip} aria-label={group === "amount" ? undefined : word("remove") + " " + chipLabel(group)} aria-haspopup={group === "amount" ? "dialog" : undefined} onClick={(event) => group === "amount" ? panel.current?.open(event.currentTarget, "amount") : setFilters({ ...filters, [group]: emptyPreviewFilters(filters.amount.currency)[group] })}><span>{`${chipLabel(group)}${group === "fiscal_data" ? ": " : " · "}${valueLabel(group)}`}</span>{group !== "amount" ? <X size={14} aria-hidden="true" /> : null}</button>)}{canClear ? <button type="button" className={styles.clear} onClick={() => setFilters(emptyPreviewFilters(filters.amount.currency))}>{t("business.transactions.layout.clear")}</button> : null}{searchClear}</ListFilterChips>
  }>
    {controls}
    <FilterPanel ref={panel} count={active.length} height={320}>{(opening) => <FilterEditor opening={opening} offered={offered} family={family} catalogues={catalogues} initial={filters} apply={setFilters} />}</FilterPanel>
    <div className={styles.toolbarOptions}>{options}</div>
  </ListFilterToolbar>;
}
