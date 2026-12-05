"use client";
import { withViewportPortal } from "@/components/ui/withViewportPortal";
import { useEffect, useId, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import type { WorkspaceSearch } from "@/components/chat/ChatWorkspace";
import { effectivePaletteLayout, workspaceSearchView } from "./command-palette/paletteLayout";
import { useTranslation } from "react-i18next";
import { useBusinessSearchPlacement } from "./command-palette/useBusinessSearchPlacement";
import { usePaletteLayoutMode } from "./command-palette/usePaletteLayoutMode";
import { ScopeFilterRow, scopeKeyDown, useWorkspaceSearchScope, WorkspaceScopeChip } from "./command-palette/WorkspaceSearchScope";
import { BottomSheet } from "@/components/ui/BottomSheet";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { useModalSurface } from "@/components/layout/useModalSurface";
import { useSheetStack } from "@/components/ui/sheetStack";
import { CommandPaletteFooter, useCommandPaletteShortcutLegend } from "@/components/sidebar/command-palette/CommandPaletteShortcutLegend";
import { searchQueryIsIndexable } from "@/lib/search-text";
import { moveWorkspaceFocus, useRecentSearches, useWorkspaceSearch, WorkspaceSearchHome, WorkspaceSearchNoMatch, WorkspaceSearchResults } from "./command-palette/WorkspaceSearchResults";
import { primaryButtonClass, quietButtonClass } from "@/components/business-app/business-ui";

function BusinessSearchPalette({ search: workspaceSearch, initialQuery, onClose }: {
  search: WorkspaceSearch; initialQuery: string; onClose: () => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState(initialQuery);
  const hasPreviewPane = workspaceSearch.previewAvailable === true;
  const { layoutMode, toggleLayout: toggleSavedLayout } = usePaletteLayoutMode();
  const { isBelowTablet, isBelowDesktop } = useResponsiveLayout();
  const paletteOverlayId = useId();
  const paletteRef = useRef<HTMLDivElement>(null);
  const adaptive = workspaceSearch?.adaptive === true; // Business redesign: the window sizes itself (paletteLayout).
  const toggleLayout = adaptive ? undefined : toggleSavedLayout;
  const { scope: workspaceScope, scopedSearch, searchesRecords, remove: removeScope } = useWorkspaceSearchScope(workspaceSearch);
  const shortcutLegend = useCommandPaletteShortcutLegend();
  const inputRef = useRef<HTMLInputElement>(null);
  const workspaceResults = useWorkspaceSearch(!searchesRecords ? null : scopedSearch, query);
  const workspaceRecents = useRecentSearches(workspaceSearch?.recents ?? null);
  const [workspaceSelection, setWorkspaceSelection] = useState<string | null>(null);
  const [workspaceSheet, setWorkspaceSheet] = useState(false);
  const workspaceGroups = workspaceResults.state.status === "ready" ? workspaceResults.state.groups : [];
  const { key: shownWorkspaceSelection, hit: selectedWorkspaceHit, layout: effectiveLayoutMode } = workspaceSearchView(workspaceGroups, workspaceSelection, adaptive, isBelowTablet, hasPreviewPane ? effectivePaletteLayout(layoutMode, isBelowTablet) : "collapsed");
  const businessSearchStyle = useBusinessSearchPlacement(!isBelowTablet, effectiveLayoutMode, adaptive);
  useEffect(() => { setWorkspaceSelection(null); setWorkspaceSheet(false); }, [query]);
  const openSelectedWorkspaceHit = selectedWorkspaceHit?.open;
  const workspaceDossier = selectedWorkspaceHit?.preview ? <div data-dossier-pane="true" className="flex h-full flex-col gap-4">
    <div className="min-h-0 flex-1 overflow-y-auto">{selectedWorkspaceHit.preview}</div>
    {openSelectedWorkspaceHit ? <button type="button" className={`${primaryButtonClass} shrink-0`} onClick={() => { onClose(); openSelectedWorkspaceHit(); }}>{t("business.search.open_record", "Open record")}</button> : null}
  </div> : null;
  const isFiltering = query.trim().length > 0;
  const isWaitingForIndexableQuery =
    isFiltering && !searchQueryIsIndexable(query);

  const onPaletteKeyDown = (event: KeyboardEvent) => {
    if (moveWorkspaceFocus(event, inputRef.current)) return;
    if (event.key === "Escape") { event.preventDefault(); onClose(); }
  };
  const { drawn: paletteDrawn } = useSheetStack(paletteOverlayId, true);
  useModalSurface({
    isOpen: true,
    overlayId: paletteOverlayId,
    containerRef: paletteRef,
    onKeyDown: onPaletteKeyDown,
    onDismiss: onClose,
    initialFocusRef: inputRef,
  });
  const fillQuery = (text: string) => { setQuery(text); inputRef.current?.focus(); };
  const workspaceSheetRootClass = `fixed inset-0 z-[60] flex justify-center ${isBelowTablet ? "" : "items-start p-3 pt-[8dvh] sm:p-6 sm:pt-[8dvh]"}`;
  const workspaceSheetPanelClass = isBelowTablet
    ? "relative flex h-[100dvh] w-full flex-col overflow-hidden bg-white dark:bg-[#1b1d20]"
    : `relative flex max-h-[84dvh] flex-col overflow-hidden rounded-surface border border-black/10 bg-white dark:border-white/10 dark:bg-[#1b1d20] ${
        adaptive ? "" : effectiveLayoutMode === "expanded" ? "h-[78dvh] w-[94vw] max-w-6xl" : "h-[60dvh] w-full max-w-lg"
      }`;
  const footerCount = workspaceGroups.reduce((count, group) => count + group.hits.length, 0);

  return (
    <div ref={paletteRef} hidden={!paletteDrawn} className={workspaceSheetRootClass}>
      <button tabIndex={-1} type="button" className="absolute inset-0" onClick={onClose} aria-label={t("command_palette.close", "Close search")} />
      <div style={businessSearchStyle} data-testid="workspace-search-panel" className={workspaceSheetPanelClass}>
        <div className="flex items-center gap-3 border-b border-black/5 px-5 py-3.5 dark:border-white/5">
          <Search className="h-4 w-4 shrink-0 text-black/30 dark:text-white/30" />
          {workspaceScope ? <WorkspaceScopeChip scope={workspaceScope} onRemove={() => { removeScope(); inputRef.current?.focus(); }} /> : null}
          <input
            ref={inputRef}
            type="text"
            value={query}
            maxLength={512}
            onKeyDown={scopeKeyDown(workspaceScope, query, removeScope, onClose)}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={workspaceSearch.copy.placeholder}
            className="min-h-11 w-full bg-transparent font-display text-[16px] font-medium text-black outline-none placeholder:text-black/35 dark:text-white dark:placeholder:text-white/35"
          />
          {(query || !isBelowTablet) && (
            <button
              type="button"
              onClick={onClose}
              className="flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full hover:bg-black/5 dark:hover:bg-white/10"
              aria-label={t("command_palette.close", "Close search")}
            >
              <X className="h-3.5 w-3.5 text-black/40 dark:text-white/40" />
            </button>
          )}
          {workspaceSearch && isBelowTablet ? (
            <button
              type="button"
              onClick={onClose}
              className={`${quietButtonClass} shrink-0 px-3`}
            >
              {workspaceSearch.copy.close}
            </button>
          ) : null}
        </div>
        <div className="flex flex-1 flex-col overflow-hidden md:flex-row">
          <div
            className={`flex-1 overflow-y-auto ${
              effectiveLayoutMode === "expanded"
                ? "border-b border-black/5 dark:border-white/5 tablet:border-b-0 tablet:border-r"
                : ""
            }`}
            data-command-palette-action-region
            {...shortcutLegend.actionRegionProps}
          >
            {scopedSearch && !isFiltering ? <WorkspaceSearchHome search={scopedSearch} groups={adaptive ? scopedSearch.shortcuts.filter((group) => group.id !== "screens") : undefined} recents={workspaceRecents} onFill={fillQuery} onOpened={onClose} /> : null}
            {scopedSearch && isFiltering && workspaceScope?.apply && query.trim() ? <ScopeFilterRow label={workspaceScope.filterLabel(query.trim())} onApply={() => { workspaceScope.apply?.(query.trim()); onClose(); }} /> : null}
            {scopedSearch && isFiltering && <WorkspaceSearchResults search={scopedSearch} {...workspaceResults} onOpened={onClose} onChosen={() => workspaceRecents.remember(query)} selectedKey={shownWorkspaceSelection ?? undefined} onPreview={scopedSearch.previewAvailable ? (group, hit) => setWorkspaceSelection(`${group}:${hit.id}`) : undefined} onSelect={scopedSearch.previewAvailable ? (group, hit) => { setWorkspaceSelection(`${group}:${hit.id}`); if (isBelowDesktop || (effectiveLayoutMode === "collapsed" && !adaptive)) setWorkspaceSheet(true); } : undefined} />}

            {isFiltering && searchesRecords && workspaceResults.quiet && <WorkspaceSearchNoMatch search={workspaceSearch} query={query} waiting={isWaitingForIndexableQuery} onOpened={onClose} />}
          </div>

          {effectiveLayoutMode === "expanded" && !isBelowDesktop && (
            <div className="flex max-h-[42%] w-full shrink-0 flex-col overflow-y-auto bg-black/[0.02] p-5 dark:bg-white/[0.02] md:h-auto md:max-h-none md:w-[44%] md:overflow-visible md:p-6">
              {workspaceDossier ?? <p className="m-auto text-center text-[13px] text-[#56635e] dark:text-white/65">{t("command_palette.select_preview", "Select a result to preview its details.")}</p>}
            </div>
          )}
        </div>

        {workspaceSheet && selectedWorkspaceHit && workspaceDossier ? <BottomSheet isOpen snaps={["full"]} title={selectedWorkspaceHit.title} closeLabel={t("command_palette.close_dossier", "Close dossier")} backLabel={t("common.back", "Back")} onClose={() => setWorkspaceSheet(false)}>{workspaceDossier}</BottomSheet> : null}
          <CommandPaletteFooter
            footerCount={footerCount}
            isFiltering={isFiltering}
            layoutMode={effectiveLayoutMode}
            onToggleLayout={isBelowTablet || !hasPreviewPane ? undefined : toggleLayout}
            shortcutLegendVisible={shortcutLegend.isVisible}
          />

      </div>
    </div>
  );
}
export default withViewportPortal(BusinessSearchPalette);
