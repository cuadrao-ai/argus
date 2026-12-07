"use client";

// Actividad: the live history reads GET /business/activity (#1407) and shows only what that feed returns. The local
// preview (sample data, `?activity=contract|empty|loading|error`) also shows the fields #1410 and ACT-2a add.
// UI copy lives in the locale files (`business.activity_feed`).

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { businessDay } from "@/lib/business-day";
import { useTranslation } from "react-i18next";
import { resolveLanguage } from "@/lib/language-features";
import { Check, CalendarBlank, Lock } from "@phosphor-icons/react";
import { Avatar } from "@/components/ui/Avatar";
import { CuadraoMark } from "@/components/CuadraoMark";
import { invoicingShown, useBusiness } from "../BusinessWorkspace";
import { formatRelativeDay, formatShortDay } from "../business-format";
import { EmptyState } from "../foundation/EmptyState";
import GuideCard from "../foundation/GuideCard";
import { PageHeading } from "../foundation/PageHeading";
import { SCREEN_READER_LOADING_LABEL, useDelayedPending } from "../business-skeletons";
import skeleton from "../business-skeletons.module.css";
import { ACTIVITY_CARD, ACTIVITY_DAY, ACTIVITY_GRID, ACTIVITY_GRID_LIVE, ACTIVITY_HEADER_ROW, ACTIVITY_ROW } from "./activity-layout";
import { useActivityFeed } from "./useActivityFeed";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { secondaryButtonClass } from "../business-ui";
import { ToolbarPicker } from "../transacciones/RecordsToolbar";
import ActivityFilters, { ActivityFilterChips, EMPTY_ACTIVITY_FILTERS, type ActivityFilterValue, type ActivityFilterWords } from "./ActivityFilters";
import { fixtureItems, toContract, type DraftItem } from "./activity-sample";
import { activityActorName, activityPhrase, activityTarget } from "./activity-words";

/* ---------- History ---------- */

/** Placeholder widths vary row to row, as real names and actions do; fixed so the placeholder never flickers. */
const PENDING_ROWS = [
  { name: "w-24", what: "w-32", record: "w-40" },
  { name: "w-20", what: "w-28", record: "w-36" },
  { name: "w-28", what: "w-36", record: "w-32" },
  { name: "w-24", what: "w-24", record: "w-44" },
  { name: "w-20", what: "w-40", record: "w-28" },
  { name: "w-28", what: "w-28", record: "w-36" },
  { name: "w-24", what: "w-32", record: "w-32" },
  { name: "w-20", what: "w-36", record: "w-40" },
] as const;
/** A second day starts after the fifth row, as a real history usually does. */
const PENDING_DAYS = [PENDING_ROWS.slice(0, 5), PENDING_ROWS.slice(5)];

/** A pending value holds one line of its slot's own text with the bar laid over it, so a pending row keeps its loaded height. */
function Pending({ className }: { className: string }) {
  return <span className={`relative inline-block max-w-full align-top ${className}`}>{"\u00a0"}<span data-testid="business-skeleton-shimmer" className={`${skeleton.shimmer} ${skeleton.block} absolute inset-x-0 inset-y-[22%] rounded-mark`} /></span>;
}
const pendingMark = (size: 24 | 32) => <span className={`${skeleton.shimmer} ${skeleton.block} block shrink-0 rounded-full ${size === 24 ? "h-6 w-6" : "h-8 w-8"}`} />;

type RowParts = { mark: (size: 24 | 32) => ReactNode; name: ReactNode; what: ReactNode; record: ReactNode | null; area: ReactNode; time: ReactNode; sentence: ReactNode; phoneRecord: ReactNode | null; meta: ReactNode };

/** One change's cells. A loaded row and a pending row both draw through it, so each value lands where its placeholder stood. */
function ActivityRowCells({ parts: p, withRecord }: { parts: RowParts; withRecord: boolean }) {
  return <>
    {/* Desktop: one row per change. */}
    <span className="hidden min-w-0 items-center gap-2.5 md:flex">{p.mark(24)}<span className="truncate">{p.name}</span></span>
    <span className="hidden min-w-0 truncate md:block">{p.what}</span>
    {withRecord ? <span className="hidden min-w-0 truncate md:block">{p.record}</span> : null}
    <span className="hidden min-w-0 items-center gap-1.5 truncate text-[#56635e] dark:text-white/60 md:flex">{p.area}</span>
    <span className="hidden text-right tabular-nums text-[#56635e] dark:text-white/60 md:block">{p.time}</span>
    {/* Phone: a sentence, then where and when. */}
    <span className="flex gap-3 md:hidden">
      <span className="pt-0.5">{p.mark(32)}</span>
      <span className="min-w-0 flex-1">
        <span className="block text-[15px] leading-snug">{p.sentence}</span>
        {p.phoneRecord ? <span className="mt-0.5 block truncate text-[15px] leading-snug">{p.phoneRecord}</span> : null}
        <span className="mt-1 flex flex-wrap items-center gap-x-1 text-[13px] text-[#56635e] dark:text-white/60">{p.meta}</span>
      </span>
    </span>
  </>;
}

function ActivityDay({ label, name, children }: { label: ReactNode; name?: string; children: ReactNode }) {
  return <section aria-label={name}><h3 className={`sticky top-0 z-[1] ${ACTIVITY_DAY}`}>{label}</h3><ul>{children}</ul></section>;
}

/**
 * The history card: the column titles, then each day's band and rows. While the first page loads it is the same card
 * with placeholder days and rows, hidden until the shared delay has passed, so content lands in place.
 */
function ActivityHistory({ columns, withRecord, pending, children }: { columns: readonly string[]; withRecord: boolean; pending?: { shown: boolean }; children?: ReactNode }) {
  const grid = withRecord ? ACTIVITY_GRID : ACTIVITY_GRID_LIVE;
  return (
    <div className={ACTIVITY_CARD} data-surface-block="history" data-testid={pending ? "activity-loading" : undefined} role={pending ? "status" : undefined} aria-busy={pending ? true : undefined} aria-label={pending ? SCREEN_READER_LOADING_LABEL : undefined} style={pending && !pending.shown ? { visibility: "hidden" } : undefined}>
      <div className={`${ACTIVITY_HEADER_ROW} ${grid}`} aria-hidden={pending ? true : undefined}>
        {columns.map((label, index) => <span key={label} className={index === columns.length - 1 ? "text-right" : undefined}>{label}</span>)}
      </div>
      {pending ? <div aria-hidden="true">{PENDING_DAYS.map((rows, day) => (
        <ActivityDay key={day} label={<Pending className="w-24" />}>
          {rows.map((row, index) => (
            <li key={index} className="border-b border-[#dce0da] last:border-0 dark:border-white/10"><div className={`${ACTIVITY_ROW} ${grid}`}>
              <ActivityRowCells withRecord={withRecord} parts={{ mark: pendingMark, name: <Pending className={row.name} />, what: <Pending className={row.what} />, record: <Pending className={row.record} />, area: <Pending className="w-20" />, time: <Pending className="w-16" />, sentence: <Pending className="w-4/5" />, phoneRecord: withRecord ? <Pending className="w-1/2" /> : null, meta: <Pending className="w-1/3" /> }} />
            </div></li>
          ))}
        </ActivityDay>
      ))}</div> : children}
    </div>
  );
}

/* ---------- Screen ---------- */

type DateKey = "all" | "today" | "week" | "month";
const DATE_DAYS: Record<Exclude<DateKey, "all">, number> = { today: 0, week: 7, month: 30 };
const PAGE = 12;

const localDay = (iso: string) => { const d = new Date(iso); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const capitalize = (text: string) => text.charAt(0).toLocaleUpperCase() + text.slice(1);

export default function ActivityDraft() {
  const { chosen } = useBusiness();
  return <ActivityHistoryScreen key={chosen?.grant_id ?? ""} />;
}

function ActivityHistoryScreen() {
  const { t, i18n } = useTranslation();
  const { openPanel, source, chosen, invoicing, userId } = useBusiness();
  const live = source.mode === "live";
  const lang = (i18n.resolvedLanguage ?? resolveLanguage({})) === "en" ? "en" : "es";
  const locale = lang === "en" ? "en-US" : "es-419";
  const c = {
    cols: { who: t("business.activity_feed.cols.who"), what: t("business.activity_feed.cols.what"), record: t("business.activity_feed.cols.record"), area: t("business.activity_feed.cols.area"), time: t("business.activity_feed.cols.time") },
    filters: { date: t("business.review.date"), person: t("business.activity_feed.filters.person"), area: t("business.activity_feed.cols.area"), action: t("business.search.badge_action"), clear: t("business.transactions.layout.clear"), remove: t("business.activity_feed.filters.remove"), all: t("business.activity_feed.filters.all"), today: t("business.history.today"), week: t("business.activity_feed.filters.week"), month: t("business.period.last_30_days") },
    areas: { documents: t("business.activity_feed.areas.documents"), records: t("business.nav.transactions"), invoicing: t("business.invoicing_preview.title"), business: t("business.nav.label") },
    groups: { uploads: t("business.activity_feed.groups.uploads"), reading: t("business.activity_feed.groups.reading"), reviews: t("business.activity_feed.groups.reviews"), approvals: t("business.activity_feed.groups.approvals"), edits: t("business.activity_feed.groups.edits"), files: t("business.email.files"), invoices: t("business.activity_feed.groups.invoices"), access: t("business.activity_feed.groups.access"), settings: t("business.activity_feed.groups.settings") },
    viaChat: t("business.activity_feed.via_chat"),
    channels: { whatsapp: t("business.reception_preview.source_whatsapp") },
    formerMember: t("business.activity_feed.former_member"),
    unmarkPersonal: t("business.activity_feed.unmark_personal"),
    managersOnly: t("business.activity_feed.managers_only"),
    noRecord: t("business.dossier.row.no_data"),
    loadMore: t("business.activity_feed.load_more"),
    am: t("business.activity_feed.am"),
    pm: t("business.activity_feed.pm"),
    firstRunTitle: t("business.activity_feed.first_run_title"),
    firstRunBody: t("business.activity_feed.first_run_body"),
    filteredTitle: t("business.activity_feed.filtered_title"),
    filteredBody: t("business.activity_feed.filtered_body"),
    errorTitle: t("business.activity_feed.error_title"),
    errorBody: t("business.activity_feed.error_body"),
    goHome: t("auth.screen.go_home"),
    loadMoreFailed: t("business.activity_feed.load_more_failed"),
    retry: t("business.activity_feed.retry"),
    recordPlaceholder: t("business.activity_feed.record_placeholder"),
  };
  const mode = live || typeof window === "undefined" ? null : new URLSearchParams(window.location.search).get("activity");
  const [{ filters, revision }, setSelection] = useState({ filters: EMPTY_ACTIVITY_FILTERS, revision: 0 });
  const [shown, setShown] = useState(PAGE);
  const applyFilters = (next: ActivityFilterValue) => {
    setSelection((previous) => JSON.stringify(previous.filters) === JSON.stringify(next) ? previous : { filters: next, revision: previous.revision + 1 });
    setShown(PAGE);
  };
  const { date, people, areas, actions: groups } = filters;
  const active = date !== "all" || people.length > 0 || areas.length > 0 || groups.length > 0;
  const query = useMemo(() => {
    if (date === "all") return { actor: people, area: areas, action_group: groups };
    const end = businessDay();
    const start = new Date(`${end}T00:00:00Z`);
    start.setUTCDate(start.getUTCDate() - DATE_DAYS[date]);
    return { from: start.toISOString().slice(0, 10), to: end, actor: people, area: areas, action_group: groups };
  }, [date, people, areas, groups]);
  const feed = useActivityFeed(live, chosen?.space_id ?? null, query, revision, active);
  const sentinel = useRef<HTMLDivElement>(null);
  const { next, more, loadMore } = feed;
  useEffect(() => {
    if (!live || !next || more !== "idle" || !sentinel.current || !window.IntersectionObserver) return;
    const observer = new window.IntersectionObserver(
      (entries) => { if (entries.some((entry) => entry.isIntersecting)) loadMore(); },
      { rootMargin: "0px 0px 240px" },
    );
    observer.observe(sentinel.current);
    return () => observer.disconnect();
  }, [live, next, more, loadMore]);
  const liveItems = feed.items;
  const all = useMemo<DraftItem[]>(() => live ? liveItems : mode === "empty" ? [] : mode === "contract" ? toContract(fixtureItems()) : fixtureItems(), [live, liveItems, mode]);

  const today = localDay(new Date().toISOString());
  const filtered = live ? all : all.filter((item) => {
    if (date !== "all") {
      const since = new Date(); since.setHours(0, 0, 0, 0); since.setDate(since.getDate() - DATE_DAYS[date]);
      if (new Date(item.occurred_at) < since) return false;
    }
    if (people.length && !people.includes(activityActorName(t, item.actor))) return false;
    if (areas.length && (!item.area || !areas.includes(item.area))) return false;
    if (groups.length && (!item.group || !groups.includes(item.group))) return false;
    return true;
  });
  const page = live ? filtered : filtered.slice(0, shown);
  const days = page.reduce<{ day: string; items: DraftItem[] }[]>((acc, item) => {
    const day = localDay(item.occurred_at);
    const last = acc[acc.length - 1];
    if (last?.day === day) last.items.push(item); else acc.push({ day, items: [item] });
    return acc;
  }, []);
  const clear = () => applyFilters(EMPTY_ACTIVITY_FILTERS);

  const dayLabel = (day: string) => {
    const relative = capitalize(formatRelativeDay(day, today, locale));
    const short = formatShortDay(day, locale);
    return relative === capitalize(short) ? relative : `${relative} · ${short}`;
  };
  const time = (iso: string) => { const d = new Date(iso); const h = d.getHours(); return `${h % 12 || 12}:${String(d.getMinutes()).padStart(2, "0")} ${h < 12 ? c.am : c.pm}`; };
  const open = (item: DraftItem) => {
    const target = activityTarget(item);
    return target ? () => openPanel(target) : undefined;
  };

  const filterOptions = {
    people: live ? feed.actors.map((actor) => ({ value: actor.id, label: activityActorName(t, actor) })) : [...new Set(all.map((item) => activityActorName(t, item.actor)))].map((name) => ({ value: name, label: name })),
    areas: live ? feed.areas.map(value => ({ value, label: c.areas[value] })) : Object.entries(c.areas).filter(([value]) => value !== "invoicing" || invoicingShown(invoicing)).map(([value, label]) => ({ value, label })),
    actions: live ? feed.actionGroups.map(value => ({ value, label: c.groups[value] })) : Object.entries(c.groups).filter(([value]) => all.some((item) => item.group === value)).map(([value, label]) => ({ value, label })),
  };
  const chipOptions = live ? {
    ...filterOptions,
    people: [...filterOptions.people, ...people.flatMap(value => {
      const actor = feed.knownActors?.get(value);
      return actor ? [{ value, label: activityActorName(t, actor) }] : [];
    })],
  } : filterOptions;
  const filterWords: ActivityFilterWords = {
    date: c.filters.date, people: c.filters.person, areas: c.filters.area, actions: c.filters.action,
    clear: c.filters.clear, remove: (label) => `${c.filters.remove} ${label}`,
    dates: { all: c.filters.all, today: c.filters.today, week: c.filters.week, month: c.filters.month },
  };
  const datePicker = (
    <ToolbarPicker label={c.filters.date} value={c.filters[date]} icon={<CalendarBlank size={17} aria-hidden="true" />}>
      {(close) => <div className="space-y-0.5">{(["all", "today", "week", "month"] as const).map((key) => (
        <button key={key} type="button" onClick={() => { applyFilters({ ...filters, date: key }); close(); }} className="flex min-h-11 w-full items-center justify-between gap-3 rounded-item px-3 text-left text-[15px] text-[#172b26] hover:bg-black/5 dark:text-white dark:hover:bg-white/5">
          {c.filters[key]}{date === key ? <Check size={16} aria-hidden="true" /> : null}
        </button>
      ))}</div>}
    </ToolbarPicker>
  );
  // One quiet row of controls, so the history stays the main content.
  const toolbar = (
    <div className="mb-5 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <ActivityFilters value={filters} onChange={applyFilters} options={filterOptions} words={filterWords} datePicker={datePicker} />
      </div>
      <ActivityFilterChips value={filters} onChange={applyFilters} options={chipOptions} words={filterWords} />
    </div>
  );

  const actor = (item: DraftItem, size: 24 | 32) => {
    if (!item.actor) return { mark: <Avatar name={null} size={size} />, name: <span className="text-[#56635e] dark:text-white/60">{activityActorName(t, item.actor)}</span> };
    if (item.actor.kind === "extractor") return { mark: <span className={`inline-flex shrink-0 items-center justify-center rounded-full bg-[#e3ebe1] dark:bg-white/10 ${size === 24 ? "h-6 w-6" : "h-8 w-8"}`}><CuadraoMark size={size === 24 ? 14 : 18} /></span>, name: <span>{activityActorName(t, item.actor)}</span> };
    // Someone who left with no name, or an erased account, reads as a former member; a named one keeps their name.
    const erased = item.actor.shown_as === "former";
    const former = item.actor.membership === "former" && !erased;
    return {
      mark: <Avatar key={item.actor.photo_url} name={erased ? null : activityActorName(t, item.actor)} src={item.actor.photo_url} version={item.actor.photo_version} theme={item.actor.avatar_theme ?? undefined} size={size} />,
      name: <span className={erased ? "text-[#56635e] dark:text-white/60" : undefined}>{activityActorName(t, item.actor)}{former ? <span className="text-[#56635e] dark:text-white/60"> · {c.formerMember}</span> : null}</span>,
    };
  };
  const what = (item: DraftItem, sentenceStart = false) => {
    const phrase = item.action === "mark_personal" && item.missing?.personal === false ? c.unmarkPersonal : activityPhrase(t, item);
    const words = sentenceStart ? capitalize(phrase) : phrase;
    const failed = item.action === "document_read_failed";
    return <span className={failed ? "text-[#9e2f39] dark:text-[#ec9aa0]" : undefined}>{failed ? <span aria-hidden="true" className="mr-1.5 inline-block h-1.5 w-1.5 -translate-y-0.5 rounded-full bg-current" /> : null}{words}{(item.action === "delete_document" || item.action === "restore_document") && open(item) ? <> <span className="underline underline-offset-2">{t(item.action === "delete_document" ? "business.document_delete.view_deleted" : "business.document_delete.open")}</span></> : null}</span>;
  };
  const channel = (item: DraftItem) => item.actor?.kind === "owner_via_agent" ? c.viaChat : item.channel ? c.channels[item.channel] : null;
  const record = (item: DraftItem) => item.missing?.object_label
    ? <>{item.missing.object_label}{item.missing.detail ? <span className="text-[#56635e] dark:text-white/60"> · {item.missing.detail}</span> : null}</>
    : <span aria-label={c.noRecord} className="text-[#56635e] dark:text-white/60">{c.recordPlaceholder}</span>;

  const columns = live ? [c.cols.who, c.cols.what, c.cols.area, c.cols.time] : [c.cols.who, c.cols.what, c.cols.record, c.cols.area, c.cols.time];
  const loading = mode === "loading" || (live && feed.status === "loading");
  const placeholdersShown = useDelayedPending(loading);
  let body: React.ReactNode;
  if (mode === "error" || (live && feed.status === "error")) {
    // A failure says what happened, keeps the server's reference and offers a way out.
    body = <div className="rounded-surface border border-black/[0.06] bg-white dark:border-white/[0.06] dark:bg-[#1f2225]">
      <EmptyState kind="error" title={c.errorTitle} body={c.errorBody} action={{ label: c.retry, run: live ? feed.retry : () => window.location.reload() }} secondary={{ label: c.goHome, run: () => openPanel({ kind: "overview" }) }} />
      {live && feed.reference ? <div className="flex justify-center pb-6"><ReferenceCode reference={feed.reference} /></div> : null}
    </div>;
  } else if (loading) {
    body = <ActivityHistory columns={columns} withRecord={!live} pending={{ shown: placeholdersShown }} />;
  } else if (all.length === 0 && !active && !feed.next) {
    body = <div className="rounded-surface border border-black/[0.06] bg-white dark:border-white/[0.06] dark:bg-[#1f2225]"><EmptyState kind="first_run" mark="calendar" title={c.firstRunTitle} body={c.firstRunBody} /></div>;
  } else if (filtered.length === 0 && !feed.next) {
    body = <div className="rounded-surface border border-black/[0.06] bg-white dark:border-white/[0.06] dark:bg-[#1f2225]"><EmptyState kind="filtered" title={c.filteredTitle} body={c.filteredBody} action={{ label: c.filters.clear, run: clear }} /></div>;
  } else {
    body = <>
      <ActivityHistory columns={columns} withRecord={!live}>
        {days.map(({ day, items }) => (
          <ActivityDay key={day} name={dayLabel(day)} label={dayLabel(day)}>
            {items.map((item) => {
              const run = open(item);
              const who = actor(item, 24);
              const area = item.area ? c.areas[item.area] : null;
              const phoneArea = <>{item.restricted ? <Lock size={13} aria-label={c.managersOnly} /> : null}{area}</>;
              const content = <ActivityRowCells withRecord={!live} parts={{
                mark: (size) => size === 24 ? who.mark : actor(item, 32).mark,
                name: who.name,
                what: <>{what(item, true)}{channel(item) ? <span className="text-[#56635e] dark:text-white/60"> · {channel(item)}</span> : null}</>,
                record: record(item),
                area: <>{area}{item.restricted ? <Lock size={14} aria-label={c.managersOnly} /> : null}</>,
                time: time(item.occurred_at),
                sentence: <><span className="font-medium">{who.name}</span> {what(item)}</>,
                phoneRecord: item.missing?.object_label ? record(item) : null,
                meta: <>{phoneArea}{channel(item) ? <> · {channel(item)}</> : null} · <span className="tabular-nums">{time(item.occurred_at)}</span></>,
              }} />;
              const rowClass = `${ACTIVITY_ROW} ${live ? ACTIVITY_GRID_LIVE : ACTIVITY_GRID}`;
              return (
                <li key={item.id} className="border-b border-[#dce0da] last:border-0 dark:border-white/10">
                  {run
                    ? <button type="button" onClick={run} className={`${rowClass} transition-colors duration-[80ms] hover:bg-black/[0.03] focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[#2f5a49] dark:hover:bg-white/[0.04]`}>{content}</button>
                    : <div className={rowClass}>{content}</div>}
                </li>
              );
            })}
          </ActivityDay>
        ))}
      </ActivityHistory>
      {live ? (feed.next ? <div className="mt-4 flex flex-col items-center gap-2">
        {feed.more === "error" ? <p role="alert" className="text-[14px] text-[#9e2f39] dark:text-[#ec9aa0]">{c.loadMoreFailed}</p> : null}
        {feed.more === "error" && feed.moreReference ? <ReferenceCode reference={feed.moreReference} /> : null}
        {feed.more === "error" ? <button type="button" onClick={feed.loadMore} className={secondaryButtonClass}>{c.retry}</button> : <div ref={sentinel} className="h-px w-full" aria-hidden="true" />}
      </div> : null) : filtered.length > shown ? <div className="mt-4 flex justify-center"><button type="button" onClick={() => setShown((n) => n + PAGE)} className={secondaryButtonClass}>{c.loadMore}</button></div> : null}
    </>;
  }

  return (
    <div data-testid="business-activity-draft">
      <PageHeading screen="activity" />
      {live && userId && chosen ? (
        <GuideCard cardId="actividad-intro" pending={loading} title={t("business.guide_cards.actividad_intro.title")} points={[
          { label: t("business.guide_cards.actividad_intro.follow.label"), body: t("business.guide_cards.actividad_intro.follow.body") },
          { label: t("business.guide_cards.actividad_intro.open.label"), body: t("business.guide_cards.actividad_intro.open.body") },
          { label: t("business.guide_cards.actividad_intro.deleted.label"), body: t("business.guide_cards.actividad_intro.deleted.body") },
        ]} />
      ) : null}
      {mode === "empty" || mode === "error" || (live && feed.status === "error") ? null : toolbar}
      {body}
    </div>
  );
}
