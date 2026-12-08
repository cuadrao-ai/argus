"use client";

import { ListFilterChips } from "../foundation/ListFilterToolbar";
import { useContext, useState } from "react";
import { Inbox, Users, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { FilterFrame, FilterPanel, type FilterOpening, type FilterSection } from "../foundation/FilterPanel";
import RecordsFilterSelection from "../transacciones/RecordsFilterSelection";
import styles from "../transacciones/records-filter-preview.module.css";
import { BusinessContext, useReceivingChannels } from "../business-context";
import { businessTypedNotesAvailable } from "@/lib/business-api";
import { CHANNEL_ICON, CHANNELS } from "../foundation/channel-icons";
import { receptionChannelKey } from "./reception-model";
import { emptyReceptionFilters, type ReceptionFiltersValue, type SenderOption } from "./reception-filters";
import receptionStyles from "./reception.module.css";

type Props = { senders: SenderOption[]; value: ReceptionFiltersValue; onChange: (value: ReceptionFiltersValue) => void };
type Group = "source" | "sender";

function FilterEditor({ opening, senders, value, onChange }: Props & { opening: FilterOpening<Group> }) {
  const { t } = useTranslation();
  const word = (key: string) => t(`business.reception_preview.${key}`);
  const [draft, setDraft] = useState(value);
  const [query, setQuery] = useState("");
  const receiving = useReceivingChannels();
  const typedNotes = businessTypedNotesAvailable(useContext(BusinessContext)?.records.workspace);
  const offered = CHANNELS.filter(channel => channel === "web" || (channel === "note" ? typedNotes : receiving[channel].available));
  const sections: FilterSection<Group>[] = [{ key: "source", label: word("source"), icon: Inbox, active: draft.channels.length > 0 }, { key: "sender", label: word("sender"), icon: Users, active: draft.senders.length > 0 }];
  return <FilterFrame opening={opening} sections={sections} canClear={sections.some(section => section.active)} onClear={() => setDraft(emptyReceptionFilters())} onApply={() => onChange(draft)}>
    {group => group === "source" ? <RecordsFilterSelection options={offered.map((value) => { const Icon = CHANNEL_ICON[value]; return { value, label: t(receptionChannelKey(value)), icon: <Icon size={17} aria-hidden="true" /> }; })} selected={draft.channels} onChange={channels => setDraft({ ...draft, channels })} /> : <>
      <input type="search" className={`${styles.input} ${receptionStyles.filterSearch}`} data-compact={!opening.phone} aria-label={word("sender_search")} placeholder={word("sender_search")} value={query} onChange={event => setQuery(event.target.value)} />
      <RecordsFilterSelection options={senders.map(sender => ({ value: sender.id, label: sender.name }))} selected={draft.senders} query={query} keepSelectedVisible onChange={senders => setDraft({ ...draft, senders })} />
    </>}
  </FilterFrame>;
}

export default function ReceptionFilters(props: Props) {
  const count = Number(props.value.channels.length > 0) + Number(props.value.senders.length > 0);
  return <FilterPanel<Group> count={count} height={405}>{opening => <FilterEditor {...props} opening={opening} />}</FilterPanel>;
}

export function ReceptionFilterChips({ value, senders, onChange }: Props) {
  const { t } = useTranslation();
  const word = (key: string) => t(`business.reception_preview.${key}`);
  const groups = ["channels", "senders"] as const;
  return <ListFilterChips testId="reception-filter-chips">{groups.flatMap(group => value[group].map(id => {
    const label = group === "channels" ? t(receptionChannelKey(id)) : senders.find(sender => sender.id === id)?.name || word("sender");
    return <button type="button" key={`${group}:${id}`} className={styles.chip} aria-label={t("business.reception_preview.remove_filter", { label })} onClick={() => onChange({ ...value, [group]: value[group].filter(item => item !== id) })}><span>{label}</span><X size={14} aria-hidden="true" /></button>;
  }))}{groups.some(group => value[group].length) ? <button type="button" className={styles.clear} onClick={() => onChange(emptyReceptionFilters())}>{word("clear")}</button> : null}</ListFilterChips>;
}
