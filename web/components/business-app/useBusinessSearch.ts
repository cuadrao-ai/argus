"use client";

import { useMemo, useRef, useState } from "react";
import { Copy, Download, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { WorkspaceRecentSearchesServer, WorkspaceSearch, WorkspaceSearchGroup, WorkspaceSearchHit } from "@/components/chat/ChatWorkspace";
import { getOwnedBusinessSpaces } from "@/lib/business-lifecycle-api";
import { matchShortcuts } from "@/components/sidebar/command-palette/WorkspaceSearchResults";
import { BUSINESS_SETTING_ROWS, BUSINESS_TAB_LABELS, profileDetailLabelKey, profileTaxIdLabelKey, visibleBusinessSettings } from "./business-settings-navigation";
import type { BusinessActions } from "./business-actions";
import type { BusinessDataSource } from "./business-data";
import { searchKindGroups } from "./business-search-groups";
import type { BusinessPanelState } from "./BusinessWorkspace";
import { copyText } from "./foundation/CopyButton";
import { activitySearchGroup } from "./actividad/activity-search";
import { SEARCHABLE_LISTS, type SearchableList, type RecordSearchKind, type SearchResultList } from "./foundation/list-search";
import { showToast } from "./foundation/toasts";
import { useSourceForwardAddress } from "./useForwardAddress";
import { SCREEN_ICON } from "./nav-glyphs";
import { resolveLanguage } from "@/lib/language-features";

export function useBusinessSearch({
  source,
  filterList,
  openPanel,
  actions,
  canAdd,
  scope,
  person,
  canExport,
  openExport,
  listScope = null,
  emailAvailable = false,
  canManage = false,
  canInvite = false,
  canOwn = false,
  country,
  settingsRevision = 0,
}: {
  source: BusinessDataSource;
  filterList?: (list: SearchResultList, query: string, kind?: RecordSearchKind) => void;
  openPanel: (panel: BusinessPanelState) => void;
  actions: BusinessActions;
  /** The server's prepare capability: who may add records and hand out the forwarding address. */
  canAdd: boolean;
  /** Which Business the recent searches belong to. */
  scope: string;
  person?: string;
  /** The export permission, as the server grants it; a member without it is not offered Exportar. */
  canExport: boolean;
  openExport: () => void;
  /** The list on screen the search starts scoped to: one that lends its query (Bandeja, Registros, a Facturación section), or Actividad. */
  listScope?: { list: SearchableList; apply?: (query: string) => void } | null;
  emailAvailable?: boolean;
  /** The server's manage permission: Negocio shows Acceso to nobody else, so neither does the search. */
  canManage?: boolean;
  canInvite?: boolean;
  canOwn?: boolean;
  country?: string;
  settingsRevision?: number;
}): WorkspaceSearch {
  const { t, i18n } = useTranslation();
  const forwardAddress = useSourceForwardAddress(canAdd && emailAvailable ? source : null);
  const locale = i18n.resolvedLanguage ?? resolveLanguage({});

  const settingsKey = JSON.stringify([person, scope, settingsRevision]);
  const [taxIdentity, setTaxIdentity] = useState<{ key: string; type: "rnc" | "cedula" | null }>();
  const [ownership, setOwnership] = useState<{ key: string; canTransfer: boolean; canClose: boolean }>();
  const metadataReads = useRef({ tax: "", ownership: "" });

  const recentsServer = useMemo<WorkspaceRecentSearchesServer | undefined>(() => {
    const { searchRecents, addSearchRecent, removeSearchRecent, clearSearchRecents } = source;
    if (!searchRecents || !addSearchRecent || !removeSearchRecent || !clearSearchRecents) return undefined;
    return { list: searchRecents, add: addSearchRecent, remove: removeSearchRecent, clear: clearSearchRecents };
  }, [source]);

  return useMemo<WorkspaceSearch>(() => {
    const screen = t("business.search.badge_screen", "Screen");
    const action = t("business.search.badge_action", "Action");
    const go = (id: string, icon: WorkspaceSearchHit["icon"], title: string, panel: BusinessPanelState, keywords?: string): WorkspaceSearchHit =>
      ({ id, icon, title, detail: "", amount: null, badge: screen, keywords, open: () => openPanel(panel) });
    const add = canAdd ? actions.create.find((item) => item.id === "upload_receipt") : undefined;
    const copyAddress = canAdd && forwardAddress ? async () => {
      const copied = await copyText(forwardAddress);
      if (copied) showToast({ kind: "success", text: t("business.email.copied", "Address copied.") });
      else openPanel({ kind: "business", tab: "correo" });
    } : null;
    const settingRow = (id: keyof typeof BUSINESS_SETTING_ROWS): WorkspaceSearchHit => {
      const row = BUSINESS_SETTING_ROWS[id];
      const key = id === "tax_id" ? profileTaxIdLabelKey(taxIdentity?.key === settingsKey ? taxIdentity.type : null)
        : (id === "province" || id === "municipality") && source.mode === "live" && country && country !== "DO"
          ? profileDetailLabelKey(id, true) : row.label;
      return {
        id: `business-setting-${id}`, icon: SCREEN_ICON.business, title: t(key), amount: null, badge: screen,
        open: () => openPanel({ kind: "business", tab: row.tab, setting: id }),
        detail: `${t("business.nav.business")} › ${t(BUSINESS_TAB_LABELS[row.tab])}`,
        queryOnly: true,
      };
    };
    const ownershipCurrent = ownership?.key === settingsKey ? ownership : null;
    const settings = visibleBusinessSettings({ canManage, canInvite, emailAvailable, canOwn: canOwn && ownershipCurrent?.canClose === true, canTransfer: ownershipCurrent?.canTransfer === true });
    const readSettings = (query: string) => {
      if (source.mode !== "live") return;
      const includes = (...hits: WorkspaceSearchHit[]) => matchShortcuts([{ id: "screens", label: "", hits }], query).length > 0;
      if (metadataReads.current.tax !== settingsKey && includes({ ...settingRow("tax_id"), keywords: t(profileTaxIdLabelKey()) })) {
        metadataReads.current.tax = settingsKey;
        void source.fiscalProfile().then(
          profile => { if (metadataReads.current.tax === settingsKey) setTaxIdentity({ key: settingsKey, type: profile.tax_id?.type ?? null }); },
          () => { if (metadataReads.current.tax === settingsKey) metadataReads.current.tax = ""; },
        );
      }
      if (canOwn && metadataReads.current.ownership !== settingsKey && includes(settingRow("transfer"), settingRow("close"))) {
        metadataReads.current.ownership = settingsKey;
        void getOwnedBusinessSpaces().then(
          spaces => {
            const owned = spaces.find(space => space.space_id === scope);
            if (metadataReads.current.ownership === settingsKey) setOwnership({ key: settingsKey, canClose: Boolean(owned), canTransfer: Boolean(owned && !owned.has_other_owner) });
          },
          () => { if (metadataReads.current.ownership === settingsKey) metadataReads.current.ownership = ""; },
        );
      }
    };
    const shortcuts: WorkspaceSearchGroup[] = [
      {
        id: "screens",
        label: t("business.search.go_to", "Go to"),
        hits: [
          go("overview", SCREEN_ICON.overview, t("business.nav.overview", "Home"), { kind: "overview" }),
          go("inbox", SCREEN_ICON.inbox, t("business.nav.inbox", "Inbox"), { kind: "inbox" }),
          go("transactions", SCREEN_ICON.transactions, t("business.nav.transactions", "Transactions"), { kind: "transactions" }),
          go("business", SCREEN_ICON.business, t("business.nav.business", "Business"), { kind: "business" }, t("business.search.keywords_business", "settings details tax")),
          ...(canManage ? [go("team", SCREEN_ICON.team, t("business.settings.tab_equipo"), { kind: "business", tab: "equipo" }, t("business.search.keywords_team", "accountant people"))] : []),
          ...(emailAvailable ? [go("correo", SCREEN_ICON.correo, t("business.settings.tab_correo", "Receipt email"), { kind: "business", tab: "correo" }, t("business.search.keywords_correo", "emails history forwarding"))] : []),
          ...settings.map(settingRow),
        ],
      },
      {
        id: "actions",
        label: t("business.document_delete.actions", "Actions"),
        hits: [
          ...(add ? [{ id: "add", icon: Plus, title: add.label, detail: "", amount: null, badge: action, open: add.run }] : []),
          ...(canExport ? [{ id: "export", icon: Download, title: t("business.overview.export_records", "Export records"), detail: "", amount: null, badge: action, keywords: "606 607", open: openExport }] : []),
          ...(copyAddress ? [{ id: "copy_forward", icon: Copy, title: t("business.overview.copy_forward", "Copy forwarding address"), detail: "", amount: null, badge: action, keywords: t("business.search.keywords_copy_forward", "email"), open: () => void copyAddress() }] : []),
        ],
      },
    ];
    const scoped = listScope ? { ...SEARCHABLE_LISTS[listScope.list], id: listScope.list, apply: listScope.apply } : null;
    const place = scoped ? t(scoped.place) : "";
    return {
      identity: JSON.stringify([person, scope, emailAvailable, canManage]),
      businessId: scope === "own" ? undefined : scope,
      scope: scoped ? {
        id: scoped.id,
        chip: t("business.search.scope_in", { place, defaultValue: "In {{place}}" }),
        clearLabel: t("business.search.scope_clear", "Search the whole business"),
        groups: scoped.groups,
        actions: scoped.actions,
        filterLabel: (query: string) => t("business.search.filter_list", { place, query, defaultValue: "Filter {{place}} by “{{query}}”" }),
        apply: scoped.apply,
      } : undefined,
      shortcuts,
      recents: { key: "cuadrao:business_recent_searches:v1", scope: JSON.stringify([person, scope]), server: recentsServer },
      copy: {
        placeholder: t("business.search.placeholder", "Search a merchant, amount or note"),
        noResultsHint: t("business.search.no_results_hint", "Search by merchant, amount, category, account or note text."),
        region: t("business.search.region", "Business records"),
        loading: t("business.search.loading", "Searching this business"),
        failed: t("business.search.failed", "We couldn't search this business."),
        retry: t("command_palette.retry_search", "Try searching again"),
        recent: t("business.search.recent", "Recent searches"),
        loadMore: t("business.activity_feed.load_more", "Load more"),
        loadMoreFailed: t("business.search.load_more_failed", "We couldn't load more results. The ones shown are still here."),
        retryLoad: t("common.retry", "Retry"),
        removeRecent: (query) => t("business.search.recent_remove", { query, defaultValue: "Remove “{{query}}” from recent searches" }),
        clearRecents: t("business.search.recent_clear", "Clear all"),
        noMatch: (query) => t("business.search.no_match", { query, defaultValue: "Nothing matched “{{query}}”." }),
        keepTyping: t("business.search.keep_typing", "Type at least 3 letters to search your records."),
        close: t("common.close", "Close"),
      },
      find: async (query, signal, activeScope) => {
        if (!activeScope) readSettings(query);
        if (activeScope === "activity") {
          const activity = source.searchActivity;
          if (!activity) return [];
          const found = await activity(query, undefined, signal).catch(() => null);
          return [activitySearchGroup({ t, locale, openPanel }, found, (cursor) => activity(query, cursor))];
        }
        return searchKindGroups({ t, locale, openPanel, filterList }, query, await source.search(query, signal, activeScope === "inbox" ? "bandeja" : undefined));
      },
    };
  }, [emailAvailable, canManage, canInvite, canOwn, country, settingsKey, taxIdentity, ownership, filterList, actions.create, canExport, forwardAddress, listScope, locale, openExport, openPanel, canAdd, recentsServer, scope, person, source, t]);
}
