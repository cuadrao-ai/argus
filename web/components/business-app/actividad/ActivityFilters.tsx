"use client";

// DRAFT (design lane): Actividad's Filtros on the shared filter frame, with removable chips.

import { ListFilterChips } from "../foundation/ListFilterToolbar";
import { useState, type ReactNode } from "react";
import { CalendarDays, ListChecks, Shapes, Users, X, type LucideIcon } from "lucide-react";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { FilterFrame, FilterPanel, type FilterOpening } from "../foundation/FilterPanel";
import RecordsFilterSelection from "../transacciones/RecordsFilterSelection";
import styles from "../transacciones/records-filter-preview.module.css";

export type ActivityDate = "all" | "today" | "week" | "month";
export type ActivityFilterValue = { date: ActivityDate; people: string[]; areas: string[]; actions: string[] };
export const EMPTY_ACTIVITY_FILTERS: ActivityFilterValue = { date: "all", people: [], areas: [], actions: [] };

type Group = "date" | "people" | "areas" | "actions";
type Option = { value: string; label: string };
export type ActivityFilterWords = { date: string; people: string; areas: string; actions: string; clear: string; dates: Record<ActivityDate, string>; remove: (label: string) => string };
type Props = { value: ActivityFilterValue; onChange: (value: ActivityFilterValue) => void; options: { people: Option[]; areas: Option[]; actions: Option[] }; words: ActivityFilterWords };

const ICONS: Record<Group, LucideIcon> = { date: CalendarDays, people: Users, areas: Shapes, actions: ListChecks };
const DATES: readonly ActivityDate[] = ["all", "today", "week", "month"];
const isActive = (value: ActivityFilterValue, group: Group) => group === "date" ? value.date !== "all" : value[group].length > 0;

function FilterEditor({ opening, value, onChange, options, words, groups }: Props & { opening: FilterOpening<Group>; groups: readonly Group[] }) {
  const [draft, setDraft] = useState(value);
  return <FilterFrame opening={opening} sections={groups.map(key => ({ key, label: words[key], icon: ICONS[key], active: isActive(draft, key) }))}
    canClear={groups.some(group => isActive(draft, group))} onClear={() => setDraft(groups.includes("date") ? EMPTY_ACTIVITY_FILTERS : { ...EMPTY_ACTIVITY_FILTERS, date: draft.date })} onApply={() => onChange(draft)}>
    {group => group === "date"
      ? DATES.map(date => <label key={date} className={styles.choice}><input type="radio" name="activity-date" className="!rounded-full" checked={draft.date === date} onChange={() => setDraft({ ...draft, date })} /><span>{words.dates[date]}</span></label>)
      : <RecordsFilterSelection options={options[group]} selected={draft[group]} onChange={next => setDraft({ ...draft, [group]: next })} />}
  </FilterFrame>;
}

/** Fecha sits beside Filtros where there is room; on phones it is the sheet's first group. */
export default function ActivityFilters(props: Props & { datePicker: ReactNode }) {
  const { isBelowTablet: narrow } = useResponsiveLayout();
  const groups: readonly Group[] = narrow ? ["date", "people", "areas", "actions"] : ["people", "areas", "actions"];
  const count = groups.filter(group => isActive(props.value, group)).length;
  return <>
    {narrow ? null : props.datePicker}
    <FilterPanel<Group> count={count} height={405}>{opening => <FilterEditor {...props} groups={groups} opening={opening} />}</FilterPanel>
  </>;
}

/** Applied filters as removable chips; Fecha shows here only when it lives in the sheet. */
export function ActivityFilterChips({ value, onChange, options, words }: Props) {
  const { isBelowTablet: narrow } = useResponsiveLayout();
  const chips: { key: string; label: string; remove: () => void }[] = [
    ...(narrow && value.date !== "all" ? [{ key: "date", label: words.dates[value.date], remove: () => onChange({ ...value, date: "all" }) }] : []),
    ...(["people", "areas", "actions"] as const).flatMap(group => value[group].map(id => ({ key: `${group}:${id}`, label: options[group].find(option => option.value === id)?.label ?? id, remove: () => onChange({ ...value, [group]: value[group].filter(item => item !== id) }) }))),
  ];
  if (!chips.length) return null;
  return <ListFilterChips testId="activity-filter-chips">
    {chips.map(chip => <button type="button" key={chip.key} className={styles.chip} aria-label={words.remove(chip.label)} onClick={chip.remove}><span>{chip.label}</span><X size={14} aria-hidden="true" /></button>)}
    <button type="button" className={styles.clear} onClick={() => onChange({ ...EMPTY_ACTIVITY_FILTERS, date: narrow ? "all" : value.date })}>{words.clear}</button>
  </ListFilterChips>;
}
