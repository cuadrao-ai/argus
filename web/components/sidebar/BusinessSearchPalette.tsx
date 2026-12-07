"use client";

import { BUSINESS_SEARCH_QUERY_LIMIT } from "@/lib/business-search-api";
import { useId, useLayoutEffect, useRef, useState } from "react";
import { ListFilter, Search, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { withViewportPortal } from "@/components/ui/withViewportPortal";
import { useSheetStack } from "@/components/ui/sheetStack";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { useModalSurface } from "@/components/layout/useModalSurface";
import type { WorkspaceSearch, WorkspaceSearchHit } from "@/components/chat/ChatWorkspace";
import type { SearchFeedbackContext } from "@/components/feedback/FeedbackDialog";
import { primaryButtonClass, quietButtonClass } from "@/components/business-app/business-ui";
import { CommandPaletteShortcutLegend, useCommandPaletteShortcutLegend } from "./command-palette/CommandPaletteShortcutLegend";
import { ScopeFilterRow, useWorkspaceSearchScope, WorkspaceScopeChip } from "./command-palette/WorkspaceSearchScope";
import { RecentSearchIcon, suggestedShortcuts, useRecentSearches, useWorkspaceSearch, WorkspaceSearchHome, WorkspaceSearchNoMatch, WorkspaceSearchResults } from "./command-palette/WorkspaceSearchResults";

type Highlight = { key: string; hit: WorkspaceSearchHit };

function useSearchBox(phone: boolean, tablet: boolean) {
  const [box, setBox] = useState<{ marginLeft: number; width: number }>();
  useLayoutEffect(() => {
    if (phone) return;
    const canvas = document.querySelector('[data-testid="workspace-canvas"]');
    const place = () => {
      const viewport = window.innerWidth;
      const rect = canvas?.getBoundingClientRect();
      const width = Math.min(1040, viewport - 32);
      const center = !tablet && rect?.width ? rect.left + rect.width / 2 : viewport / 2;
      const left = Math.max(16, Math.min(viewport - 16 - width, center - width / 2));
      setBox({ width, marginLeft: 2 * (left - (viewport - width) / 2) });
    };
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(place) : null;
    if (canvas) observer?.observe(canvas);
    window.addEventListener("resize", place);
    place();
    return () => { observer?.disconnect(); window.removeEventListener("resize", place); };
  }, [phone, tablet]);
  return phone ? undefined : box;
}

function BusinessSearchPalette({ search, initialQuery, onClose, onFeedback }: {
  search: WorkspaceSearch; initialQuery: string; onClose: () => void;
  onFeedback?: (context: SearchFeedbackContext) => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState(initialQuery);
  const [selection, select] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const overlayId = useId();
  const { drawn } = useSheetStack(overlayId, true);
  const { isBelowTablet: phone, isBelowDesktop: tablet } = useResponsiveLayout();
  const box = useSearchBox(phone, tablet);
  const { scope, scopedSearch, searchesRecords, remove } = useWorkspaceSearchScope(search);
  const results = useWorkspaceSearch(scopedSearch, query, searchesRecords);
  const recents = useRecentSearches(search.recents);
  const hints = useCommandPaletteShortcutLegend();
  const text = query.trim();
  const filtering = Boolean(text);
  const short = Array.from(text).length < 3;
  const groups = "groups" in results.state ? results.state.groups ?? [] : [];
  const shortcuts = scopedSearch?.shortcuts ?? [];
  const homeGroups = shortcuts.filter((group) => group.id !== "screens");

  const activate = (hit: WorkspaceSearchHit) => {
    if (!hit.open) return;
    if (filtering) recents.remember(text);
    onClose();
    hit.open();
  };
  const fill = (query: string) => { select(null); setQuery(query); input.current?.focus(); };
  const filter = (title: string, open: () => void): WorkspaceSearchHit => ({ id: "filter", title, icon: ListFilter, detail: "", amount: null, badge: "", open });
  const filterHit = filtering && scope?.apply ? filter(scope.filterLabel(text), () => scope.apply?.(text)) : null;
  const shownShortcuts = !filtering ? homeGroups : results.quiet && !short ? suggestedShortcuts(shortcuts) : results.shortcuts;
  const items: Highlight[] = [
    ...(filterHit ? [{ key: "scope:filter", hit: filterHit }] : []),
    ...(!filtering ? recents.items.map(({ q }) => ({ key: `recent:${q}`, hit: { id: q, title: q, icon: RecentSearchIcon, detail: "", amount: null, badge: "", open: () => fill(q) } })) : []),
    ...shownShortcuts.flatMap((group) => group.hits.map((hit) => ({ key: `${group.id}:${hit.id}`, hit }))),
    ...groups.flatMap((group) => [
      ...group.hits.filter((hit) => hit.open).map((hit) => ({ key: `${group.id}:${hit.id}`, hit })),
      ...(!scope && group.filter ? [{ key: `${group.id}:filter`, hit: filter(group.filter.title, group.filter.open) }] : []),
    ]),
  ];
  const active = items.find((item) => item.key === selection) ?? items[0];
  const picked = active?.hit;

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onClose(); return; }
    const fromInput = event.target === input.current;
    const fromRow = event.target instanceof HTMLElement && event.target.dataset.searchKey;
    if ((!fromInput && !fromRow) || event.isComposing) return;
    if (event.key === "Backspace" && !query && scope) { event.preventDefault(); remove(); return; }
    if (!active) return;
    if (event.key === "Enter" && fromInput) {
      event.preventDefault();
      if (filtering) activate(active.hit);
      else if (active.key.startsWith("recent:")) active.hit.open?.();
      else activate(active.hit);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const index = items.indexOf(active) + (event.key === "ArrowDown" ? 1 : -1);
      const next = items[Math.min(Math.max(index, 0), items.length - 1)];
      select(next.key);
      const row = Array.from(root.current?.querySelectorAll<HTMLElement>("[data-search-key]") ?? [])
        .find((element) => element.dataset.searchKey === next.key);
      if (fromRow) row?.focus();
      else row?.scrollIntoView?.({ block: "nearest" });
    }
  };
  useModalSurface({ isOpen: true, overlayId, containerRef: root, onKeyDown, onDismiss: onClose, initialFocusRef: input });
  const feedback = search.businessId && onFeedback ? () => {
    onClose();
    onFeedback({
      business_id: search.businessId!,
      query: results.answeredQuery ?? text,
      scope: scope?.id,
      records: groups.flatMap((group) => group.total === undefined ? [] : group.hits.map((hit) => ({ kind: group.id, id: hit.id }))),
    });
  } : null;
  const groupRows = groups.map((group) => scope ? { ...group, filter: undefined } : group);
  const state = "groups" in results.state ? { ...results.state, groups: groupRows } : results.state;
  const previewIcon = picked?.icon;
  const QuietIcon = previewIcon ?? Search;
  const selectHit = (group: string, hit: WorkspaceSearchHit) => select(`${group}:${hit.id}`);
  return (
    <div ref={root} hidden={!drawn} className={`fixed inset-0 z-[60] flex justify-center ${phone ? "items-start" : "items-start pt-3"}`}>
      <button tabIndex={-1} type="button" className="absolute inset-0 bg-[#172b26]/[0.14] dark:bg-black/60" onClick={onClose} aria-label={t("command_palette.close")} />
      <div data-testid="workspace-search-panel" style={box} role="dialog" aria-modal="true" aria-label={search.copy.region}
        className={`relative flex min-w-0 flex-col overflow-hidden bg-[var(--cuadrao-menu-surface)] text-[#172b26] dark:bg-[#1b1d20] dark:text-white ${phone ? "h-[100dvh] w-full" : "h-[720px] max-h-[calc(100dvh-28px)] w-[1040px] max-w-[calc(100vw-32px)] rounded-surface border border-black/10 dark:border-white/10"}`}>
        <div className="flex items-center gap-3 border-b border-black/5 px-5 py-3.5 dark:border-white/10">
          <Search className="h-4 w-4 shrink-0 text-black/40 dark:text-white/50" aria-hidden="true" />
          {scope ? <WorkspaceScopeChip scope={scope} onRemove={() => { remove(); select(null); input.current?.focus(); }} /> : null}
          <input ref={input} type="search" value={query} maxLength={BUSINESS_SEARCH_QUERY_LIMIT} onChange={(event) => fill(event.target.value)}
            placeholder={search.copy.placeholder} className="min-h-11 min-w-0 flex-1 bg-transparent font-display text-[16px] font-medium outline-none [&::-webkit-search-cancel-button]:hidden" />
          {query ? <button type="button" onClick={() => fill("")} className={quietButtonClass} aria-label={t("business.transactions.layout.clear_search")}><X size={16} aria-hidden="true" /></button> : null}
          {phone ? <button type="button" onClick={onClose} className={quietButtonClass}>{search.copy.close}</button> : null}
        </div>
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="min-w-0 flex-1 overflow-y-auto" data-command-palette-action-region {...hints.actionRegionProps}>
            {!filtering && scopedSearch ? <WorkspaceSearchHome search={scopedSearch} groups={homeGroups} recents={recents} onFill={fill} onOpened={onClose} selectedKey={active?.key} onPreview={selectHit} /> : null}
            {filterHit ? <ScopeFilterRow label={filterHit.title} onApply={() => activate(filterHit)} selected={active?.key === "scope:filter"} onPoint={() => select("scope:filter")} /> : null}
            {filtering && scopedSearch ? <WorkspaceSearchResults {...results} state={state} search={scopedSearch} onOpened={onClose}
              shownQuery={results.answeredQuery ?? text} onChosen={() => recents.remember(results.answeredQuery ?? text)} selectedKey={active?.key} onPreview={selectHit} /> : null}
            {filtering && scopedSearch && searchesRecords && results.quiet ? <WorkspaceSearchNoMatch search={short ? { ...scopedSearch, shortcuts: [] } : scopedSearch} query={query} waiting={short} onOpened={onClose} selectedKey={active?.key} onPreview={selectHit} /> : null}
          </div>
          {!phone ? <aside data-dossier-pane="true" className="flex w-[44%] min-w-0 shrink-0 flex-col gap-4 overflow-y-auto border-l border-black/5 bg-black/[0.02] p-6 dark:border-white/10 dark:bg-white/[0.03]">
            {picked?.preview ? <>{picked.preview}<button type="button" className={`${primaryButtonClass} mt-auto`} onClick={() => activate(picked)}>{t("business.search.open_record")}</button></>
              : picked ? <div className="m-auto flex flex-col items-center gap-3 text-center"><QuietIcon className="h-9 w-9 text-[#56635e] dark:text-white/65" aria-hidden="true" /><p>{picked.title}</p></div> : null}
          </aside> : null}
        </div>
        {feedback || hints.isVisible ? <footer className="flex min-h-11 items-center justify-end gap-3 border-t border-black/5 px-5 dark:border-white/10">
          {!phone && hints.isVisible ? <CommandPaletteShortcutLegend /> : null}
          {feedback ? <button type="button" onClick={feedback} className={quietButtonClass}>{t("feedback.title")}</button> : null}
        </footer> : null}
      </div>
    </div>
  );
}

export default withViewportPortal(BusinessSearchPalette);
