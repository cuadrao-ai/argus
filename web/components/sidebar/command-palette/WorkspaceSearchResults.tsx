"use client";

import CutText from "@/components/ui/CutText";
import { useCallback, useEffect, useRef, useState } from "react";
import { History, ListFilter, Loader2, MessageSquareWarning, X } from "lucide-react";
import type { WorkspaceSearch, WorkspaceSearchGroup, WorkspaceSearchHit, WorkspaceSearchPage } from "@/components/chat/ChatWorkspace";
import { panelFailureIconClass } from "@/lib/failure-treatment";
import { keepPreviousSearchAnswer, searchAfterPause } from "@/lib/search-request";
import { searchQueryIsIndexable } from "@/lib/search-text";
import { foldedWords } from "./search-fold";
import type { RecentSearches } from "./useRecentSearches";

export const RecentSearchIcon = History;
export { useRecentSearches } from "./useRecentSearches";

function searchableQuery(query: string) {
  return Array.from(query).length >= 3 && searchQueryIsIndexable(query);
}
const HIT = "data-workspace-hit";

const ROW_CLASS =
  "flex min-h-11 w-full items-center gap-3 rounded-item px-3 py-2.5 text-left transition-colors hover:bg-black/[0.03] focus:bg-black/[0.04] aria-pressed:bg-[#e3ebe1] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[#2f5a49] dark:hover:bg-white/[0.03] dark:focus:bg-white/[0.05] dark:aria-pressed:bg-white/[0.09] dark:focus-visible:outline-[#8fcbb0]";
const LABEL_CLASS = "font-display text-[12px] font-medium text-[#56635e] dark:text-white/65";
const MUTED_CLASS = "text-[#56635e] dark:text-white/65";
const ACTION_CLASS = "text-[13px] font-medium text-[#2f5a49] dark:text-[#8fcbb0]";

export type WorkspaceSearchState =
  | { status: "idle" }
  | { status: "loading"; groups?: readonly WorkspaceSearchGroup[] }
  | { status: "failed" }
  | { status: "ready"; groups: readonly WorkspaceSearchGroup[] };

/** Screens and actions whose words start with every word typed, accents and case aside. */
export function matchShortcuts(groups: readonly WorkspaceSearchGroup[], query: string): WorkspaceSearchGroup[] {
  const typed = foldedWords(query);
  if (typed.length === 0) return [];
  const matches = (words: string[]) => typed.every((part) => words.some((word) => word.startsWith(part)));
  return groups
    .map((group) => {
      const hits = group.hits.filter(hit => matches(foldedWords(searchableQuery(query) ? `${hit.title} ${hit.keywords ?? ""}` : hit.title)));
      // A setting's visible label wins over an alias on its enclosing tab (RNC
      // vs Negocio), without reordering hits that match by their visible label.
      const byTitle = hits.filter(hit => matches(foldedWords(hit.title)));
      return { ...group, hits: byTitle.some(hit => hit.queryOnly) ? [...byTitle, ...hits.filter(hit => !byTitle.includes(hit))] : hits };
    })
    .filter((group) => group.hits.length > 0);
}

export type GroupLoad = "loading" | "error";

/** A group with the page that came after its first rows; a restarted page replaces them. */
function withPage(group: WorkspaceSearchGroup, page: WorkspaceSearchPage): WorkspaceSearchGroup {
  const known = new Set(page.restarted ? [] : group.hits.map((hit) => hit.id));
  return { ...group, hits: page.restarted ? page.hits : [...group.hits, ...page.hits.filter((hit) => !known.has(hit.id))], loadMore: page.loadMore };
}

/** Retain the last answer during a same-Business read, and abort when the query or scope changes. */
export function useWorkspaceSearch(search: WorkspaceSearch | null, query: string, searchesRecords = true) {
  const [answeredQuery, setAnsweredQuery] = useState<string>();
  const [storedState, setState] = useState<WorkspaceSearchState>({ status: "idle" });
  const [resultIdentity, setResultIdentity] = useState(search?.identity);
  const [loads, setLoads] = useState<Readonly<Record<string, GroupLoad>>>({});
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(0);
  const previousIdentity = useRef(search?.identity);
  const current = useRef(search);
  const trimmed = query.trim();
  const enabled = search !== null && searchesRecords;
  const identity = search?.identity;
  const state: WorkspaceSearchState = identity === resultIdentity ? storedState : { status: enabled && searchableQuery(trimmed) ? "loading" : "idle" };

  // A new query or retry searches again; a re-rendered workspace does not.
  useEffect(() => {
    current.current = search;
  }, [search]);

  useEffect(() => {
    latest.current += 1;
    setLoads({});
    const answeredIdentity = previousIdentity.current;
    previousIdentity.current = identity;
    setResultIdentity(identity);
    if (!enabled || !searchableQuery(trimmed)) {
      setAnsweredQuery(undefined);
      setState({ status: "idle" });
      return;
    }
    const controller = new AbortController();
    setState((previous) => ({
      status: "loading",
      groups: keepPreviousSearchAnswer({ scope: identity, query: trimmed, pending: true },
        "groups" in previous ? { scope: answeredIdentity, value: previous.groups } : undefined),
    }));
    void searchAfterPause(controller.signal, signal => current.current?.find(trimmed, signal) ?? Promise.resolve([])).then(
      (groups) => {
        if (!controller.signal.aborted) {
          setAnsweredQuery(trimmed);
          setState({ status: "ready", groups: groups.filter((group) => group.hits.length > 0 || Boolean(group.error)) });
        }
      },
      () => { if (!controller.signal.aborted) setState({ status: "failed" }); },
    );
    return () => controller.abort();
  }, [attempt, enabled, identity, trimmed]);

  const retry = useCallback(() => setAttempt((value) => value + 1), []);

  const groups = state.status === "ready" ? state.groups : null;
  const loadMore = useCallback((groupId: string) => {
    const next = groups?.find((group) => group.id === groupId)?.loadMore;
    if (!next) return;
    const request = latest.current;
    setLoads((value) => ({ ...value, [groupId]: "loading" }));
    next().then(
      (page) => {
        if (latest.current !== request) return;
        setState((value) => (value.status === "ready" ? { status: "ready", groups: value.groups.map((group) => (group.id === groupId ? withPage(group, page) : group)) } : value));
        setLoads((value) => Object.fromEntries(Object.entries(value).filter(([id]) => id !== groupId)));
      },
      () => {
        if (latest.current === request) setLoads((value) => ({ ...value, [groupId]: "error" }));
      },
    );
  }, [groups]);

  const shortcuts = search ? matchShortcuts(search.shortcuts, trimmed) : [];
  const hasHits = shortcuts.length > 0 || (state.status === "ready" && state.groups.length > 0);
  /** Nothing of the workspace's is showing or still coming. */
  const quiet = !hasHits && (state.status === "idle" || state.status === "ready");
  return { state, shortcuts, retry, hasHits, quiet, loads, loadMore, answeredQuery: resultIdentity === identity && "groups" in state && state.groups ? answeredQuery : undefined };
}

type RowHandlers = {
  onOpened: () => void;
  /** Hover and keyboard focus show the hit's record without opening it. */
  onPreview?: (groupId: string, hit: WorkspaceSearchHit) => void;
  /** A record was chosen from this query, so the query is worth remembering. */
  onChosen?: () => void;
  selectedKey?: string;
  shownQuery?: string;
};

function Badge({ children }: { children: string }) {
  return <span className="shrink-0 rounded-mark border border-black/10 px-2 py-0.5 text-[11px] font-medium text-[#56635e] dark:border-white/15 dark:text-white/70">{children}</span>;
}

function Highlight({ text, spans }: { text: string; spans: readonly { start: number; end: number }[] }) {
  const points = Array.from(text);
  const { parts, from } = spans.reduce<{ parts: React.ReactNode[]; from: number }>((prior, { start, end }) => {
    if (start < prior.from || end <= start || end > points.length) return prior;
    return {
      from: end,
      parts: [...prior.parts, points.slice(prior.from, start).join(""), <strong key={start} className="font-bold">{points.slice(start, end).join("")}</strong>],
    };
  }, { parts: [], from: 0 });
  return <>{parts}{points.slice(from).join("")}</>;
}

/** Bold visible title matches only. Never use this decoration to include or rank a record. */
function titleSpans(title: string, query: string) {
  const words = foldedWords(query);
  const marks = new Set<number>();
  const letters = Array.from(title).map((point) => foldedWords(point).join("") || " ");
  const flat = letters.join("");
  for (const word of words) {
    for (let at = flat.indexOf(word); at >= 0; at = flat.indexOf(word, at + word.length)) {
      for (let i = at; i < at + word.length; i++) marks.add(i);
    }
  }
  const spans: { start: number; end: number }[] = [];
  let offset = 0;
  letters.forEach((letter, point) => {
    const match = Array.from({ length: letter.length }, (_, i) => i + offset).some((i) => marks.has(i));
    offset += letter.length;
    if (!match) return;
    const previous = spans.at(-1);
    if (previous?.end === point) previous.end += 1;
    else spans.push({ start: point, end: point + 1 });
  });
  return spans;
}

function HitBody({ hit, query = "" }: { hit: WorkspaceSearchHit; query?: string }) {
  const Icon = hit.icon;
  return <>
    <Icon className={`h-4 w-4 shrink-0 ${MUTED_CLASS}`} aria-hidden="true" />
    <span className="min-w-0 flex-1">
      <CutText wrapOnTouch inAction={Boolean(hit.open)} fileName={hit.titleIsFileName} text={hit.title} className="block truncate text-[14px] font-medium text-[#172b26] dark:text-white"><Highlight text={hit.title} spans={titleSpans(hit.title, query)} /></CutText>
      {hit.snippet ? <span className={`block truncate text-[12px] ${MUTED_CLASS}`}><Highlight text={hit.snippet.text} spans={hit.snippet.highlights} /></span> : null}
      {hit.detail ? <span className={`block truncate text-[12px] ${MUTED_CLASS}`}>{hit.detail}</span> : null}
    </span>
    <Badge>{hit.badge}</Badge>
    {hit.amount ? <span className="cuadrao-amount shrink-0 text-[14px] font-medium tabular-nums text-[#172b26] dark:text-white/85">{hit.amount}</span> : null}
  </>;
}

function HitGroup({ group, handlers, copy, load, onLoadMore }: { group: WorkspaceSearchGroup; handlers: RowHandlers; copy: WorkspaceSearch["copy"]; load?: GroupLoad; onLoadMore?: (groupId: string) => void }) {
  const { onOpened, onPreview, onChosen, selectedKey } = handlers;
  const filter = group.filter;
  return (
    <div role="group" aria-label={group.label} data-workspace-group={group.id}>
      <div className="flex items-center justify-between px-2 pb-1.5 pt-1"><span className={LABEL_CLASS}>{group.label}</span>{group.total !== undefined ? <span className={`ml-2 tabular-nums ${LABEL_CLASS}`}>{group.total}</span> : null}</div>
      {group.error ? <p role="alert" className={`px-3 py-2 text-[13px] ${MUTED_CLASS}`}>{group.error}</p> : null}
      {group.hits.map((hit) => {
        const open = hit.open;
        if (!open) {
          return <div key={hit.id} data-testid="workspace-hit-static" className="flex min-h-11 w-full items-center gap-3 px-3 py-2.5"><HitBody hit={hit} query={handlers.shownQuery} /></div>;
        }
        return (
          <button
            key={hit.id}
            type="button"
            {...{ [HIT]: "" }}
            data-row-action
            data-search-key={`${group.id}:${hit.id}`}
            aria-pressed={selectedKey === `${group.id}:${hit.id}`}
            onMouseEnter={() => onPreview?.(group.id, hit)}
            onFocus={() => onPreview?.(group.id, hit)}
            onClick={() => { onChosen?.(); onOpened(); open(); }}
            className={ROW_CLASS}
          >
            <HitBody hit={hit} query={handlers.shownQuery} />
          </button>
        );
      })}
      {filter ? <button type="button" {...{ [HIT]: "" }} data-row-action data-group-filter data-search-key={`${group.id}:filter`} aria-pressed={selectedKey === `${group.id}:filter`} onMouseEnter={() => onPreview?.(group.id, { id: "filter", icon: ListFilter, title: filter.title, detail: "", amount: null, badge: "", open: filter.open })} onClick={() => { onChosen?.(); onOpened(); filter.open(); }} className={`${ROW_CLASS} ${ACTION_CLASS}`}><ListFilter size={16} aria-hidden="true" />{filter.title}</button> : null}
      {group.loadMore && onLoadMore ? (
        <>
          {load === "error" ? <p role="alert" data-group-load-error className={`px-3 pt-1 text-[13px] ${MUTED_CLASS}`}>{copy.loadMoreFailed}</p> : null}
          <button type="button" {...{ [HIT]: "" }} data-row-action data-group-load disabled={load === "loading"} aria-busy={load === "loading"} onClick={() => onLoadMore(group.id)} className={`${ROW_CLASS} ${ACTION_CLASS} disabled:opacity-60`}>
            {load === "loading" ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : null}
            {load === "error" ? copy.retryLoad : copy.loadMore}
          </button>
        </>
      ) : null}
    </div>
  );
}

function ShortcutGroups({ search, groups, onOpened, handlers }: { search: WorkspaceSearch; groups: readonly WorkspaceSearchGroup[]; onOpened: () => void; handlers?: RowHandlers }) {
  return <>{groups.map((group) => <HitGroup key={group.id} group={group} handlers={handlers ?? { onOpened }} copy={search.copy} />)}</>;
}

export function suggestedShortcuts(groups: readonly WorkspaceSearchGroup[]) {
  return groups.map(group => ({ ...group, hits: group.hits.filter(hit => !hit.queryOnly) })).filter(group => group.hits.length > 0);
}

/** Before a query: what was searched lately, then where to go and what to do (`groups`, when the window trims them). */
export function WorkspaceSearchHome({ search, groups = search.shortcuts, recents, onFill, onOpened, selectedKey, onPreview }: { search: WorkspaceSearch; groups?: readonly WorkspaceSearchGroup[]; recents: RecentSearches; onFill: (query: string) => void; onOpened: () => void; selectedKey?: string; onPreview?: RowHandlers["onPreview"] }) {
  return (
    <section aria-label={search.copy.region} data-testid="workspace-search-home" className="flex flex-col gap-3 px-3 pt-3">
      {recents.items.length ? (
        <div role="group" aria-label={search.copy.recent}>
          <div className="flex items-center justify-between px-2 pb-1.5 pt-1">
            <span className={LABEL_CLASS}>{search.copy.recent}</span>
            <button type="button" {...{ [HIT]: "" }} data-row-action data-recent-clear onClick={recents.clear} className={`min-h-11 rounded-full px-3 ${ACTION_CLASS} hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#2f5a49] dark:focus-visible:outline-[#8fcbb0]`}>
              {search.copy.clearRecents}
            </button>
          </div>
          {recents.items.map((item) => (
            <div key={item.id ?? item.q} className="flex items-center">
              <button type="button" {...{ [HIT]: "" }} data-row-action data-recent-search data-search-key={`recent:${item.q}`} aria-pressed={selectedKey === `recent:${item.q}`} onMouseEnter={() => onPreview?.("recent", { id: item.q, title: item.q, icon: RecentSearchIcon, detail: "", amount: null, badge: "" })} onClick={() => onFill(item.q)} className={`${ROW_CLASS} flex-1`}>
                <RecentSearchIcon className={`h-4 w-4 shrink-0 ${MUTED_CLASS}`} aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate text-[14px] text-[#172b26] dark:text-white">{item.q}</span>
              </button>
              <button type="button" {...{ [HIT]: "" }} data-row-action data-recent-remove aria-label={search.copy.removeRecent(item.q)} onClick={() => recents.remove(item)} className={`flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full ${MUTED_CLASS} hover:bg-black/[0.04] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#2f5a49] dark:hover:bg-white/[0.05] dark:focus-visible:outline-[#8fcbb0]`}>
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          ))}
        </div>
      ) : null}
      <ShortcutGroups search={search} groups={suggestedShortcuts(groups)} onOpened={onOpened} handlers={{ onOpened, selectedKey, onPreview }} />
    </section>
  );
}

/** Nothing matched: say so, say what search reads, and offer every screen and action. */
export function WorkspaceSearchNoMatch({ search, query, waiting, onOpened, selectedKey, onPreview }: { search: WorkspaceSearch; query: string; waiting: boolean; onOpened: () => void; selectedKey?: string; onPreview?: RowHandlers["onPreview"] }) {
  return (
    <section aria-label={search.copy.region} data-testid="workspace-search-no-match" className="flex flex-col gap-3 px-3 pt-3">
      <div className="px-2 py-3" aria-live="polite">
        <p className="text-[15px] font-medium text-[#172b26] dark:text-white">{waiting ? search.copy.keepTyping : search.copy.noMatch(query.trim())}</p>
        <p className={`mt-1 text-[13px] ${MUTED_CLASS}`}>{search.copy.noResultsHint}</p>
      </div>
      <ShortcutGroups search={search} groups={suggestedShortcuts(search.shortcuts)} onOpened={onOpened} handlers={{ onOpened, selectedKey, onPreview }} />
    </section>
  );
}

export function WorkspaceSearchResults({
  search,
  state,
  shortcuts = [],
  retry,
  onOpened,
  onPreview,
  onChosen,
  selectedKey,
  shownQuery,
  loads = {},
  loadMore,
}: RowHandlers & {
  search: WorkspaceSearch;
  state: WorkspaceSearchState;
  /** Which groups are fetching their next page or failed to. */
  loads?: Readonly<Record<string, GroupLoad>>;
  loadMore?: (groupId: string) => void;
  /** Screens and actions the query matched; they sit first because they never wait on the network. */
  shortcuts?: readonly WorkspaceSearchGroup[];
  retry: () => void;
}) {
  const { copy } = search;
  const handlers: RowHandlers = { onOpened, onPreview, onChosen, selectedKey, shownQuery };
  const records = "groups" in state ? state.groups ?? [] : [];
  if (state.status === "idle" && shortcuts.length === 0) return null;
  if (state.status === "ready" && records.length === 0 && shortcuts.length === 0) return null;
  return (
    <section aria-label={copy.region} data-testid="workspace-search-results" className="flex flex-col gap-3 px-3 pt-3">
      <ShortcutGroups search={search} groups={shortcuts} onOpened={onOpened} handlers={handlers} />
      {state.status === "loading" ? <span role="status" className="sr-only">{copy.loading}</span> : null}
      {state.status === "failed" ? (
        <div role="alert" className={`flex flex-wrap items-center gap-2 px-2 pt-1 text-[13px] ${MUTED_CLASS}`}>
          <MessageSquareWarning className={`h-4 w-4 ${panelFailureIconClass}`} aria-hidden="true" />
          <span>{copy.failed}</span>
          <button
            type="button"
            data-row-action
            onClick={retry}
            className="min-h-11 rounded-full px-3 font-medium text-[#2f5a49] underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#2f5a49] dark:text-[#8fcbb0]"
          >
            {copy.retry}
          </button>
        </div>
      ) : null}
      {records.map((group) => <HitGroup key={group.id} group={group} handlers={handlers} copy={copy} load={loads[group.id]} onLoadMore={loadMore} />)}
    </section>
  );
}
