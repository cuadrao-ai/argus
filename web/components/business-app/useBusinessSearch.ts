"use client";

import { createElement, useMemo, useRef, useState } from "react";
import { Building2, Copy, Download, FileText, House, Inbox, Mail, Plus, ReceiptText, Users } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { WorkspaceRecentSearchesServer, WorkspaceSearch, WorkspaceSearchGroup, WorkspaceSearchHit } from "@/components/chat/ChatWorkspace";
import { getOwnedBusinessSpaces } from "@/lib/business-lifecycle-api";
import { matchShortcuts } from "@/components/sidebar/command-palette/WorkspaceSearchResults";
import { BUSINESS_SETTING_ROWS, BUSINESS_TAB_LABELS, profileDetailLabelKey, profileTaxIdLabelKey, visibleBusinessSettings } from "./business-settings-navigation";
import type { BusinessAccount } from "@/lib/business-api";
import type { BusinessActions } from "./business-actions";
import type { BusinessDataSource } from "./business-data";
import BusinessSearchDossier, { type BusinessSearchRecord } from "./BusinessSearchDossier";
import { searchKindGroups } from "./business-search-groups";
import { formatDay } from "./business-format";
import type { BusinessPanelState } from "./BusinessWorkspace";
import { copyText } from "./foundation/CopyButton";
import { activitySearchGroup } from "./actividad/activity-search";
import { SEARCHABLE_LISTS, type SearchableList } from "./foundation/list-search";
import { showToast } from "./foundation/toasts";
import { useSourceForwardAddress } from "./useForwardAddress";
import { resolveLanguage } from "@/lib/language-features";

/**
 * Business expenses, sales, receipts, notes, accounts, emails and email
 * senders in the shared omnisearch, with the screens and actions a person
 * reaches for. Hovering or focusing a record previews it beside the results;
 * opening it shows the panel that holds it: an expense's receipt, with its
 * original, the expense in its period's list when it has no receipt, a note's
 * draft, or an email in the Bandeja's record tray. An account has no screen
 * of its own, so its row only shows it.
 */
export function useBusinessSearch({
  source,
  accounts,
  openPanel,
  actions,
  canAdd,
  scope,
  canExport,
  openExport,
  listScope = null,
  adaptive = false,
  emailAvailable = false,
  canManage = false,
  canOwn = false,
  country,
  settingsRevision = 0,
}: {
  source: BusinessDataSource;
  accounts: readonly BusinessAccount[];
  openPanel: (panel: BusinessPanelState) => void;
  actions: BusinessActions;
  /** The server's prepare capability: who may add records and hand out the forwarding address. */
  canAdd: boolean;
  /** Which Business the recent searches belong to. */
  scope: string;
  /** The export permission, as the server grants it; a member without it is not offered Exportar. */
  canExport: boolean;
  openExport: () => void;
  /** The list on screen the search starts scoped to: one that lends its query (Bandeja, Registros, a Facturación section), or Actividad. */
  listScope?: { list: SearchableList; apply?: (query: string) => void } | null;
  adaptive?: boolean;
  emailAvailable?: boolean;
  /** The server's manage permission: Negocio shows Acceso to nobody else, so neither does the search. */
  canManage?: boolean;
  canOwn?: boolean;
  country?: string;
  settingsRevision?: number;
}): WorkspaceSearch {
  const { t, i18n } = useTranslation();
  const forwardAddress = useSourceForwardAddress(canAdd && emailAvailable ? source : null);
  const locale = i18n.resolvedLanguage ?? resolveLanguage({});

  const settingsKey = JSON.stringify([scope, settingsRevision]);
  const [taxIdentity, setTaxIdentity] = useState<{ key: string; type: "rnc" | "cedula" | null }>();
  const [ownership, setOwnership] = useState<{ key: string; canTransfer: boolean; canClose: boolean }>();
  const metadataReads = useRef({ tax: "", ownership: "" });

  const recentsServer = useMemo<WorkspaceRecentSearchesServer | undefined>(() => {
    const { searchRecents, addSearchRecent, removeSearchRecent, clearSearchRecents } = source;
    if (!searchRecents || !addSearchRecent || !removeSearchRecent || !clearSearchRecents) return undefined;
    return { list: searchRecents, add: addSearchRecent, remove: removeSearchRecent, clear: clearSearchRecents };
  }, [source]);

  return useMemo<WorkspaceSearch>(() => {
    const line = (...parts: (string | null | undefined)[]) => parts.filter(Boolean).join(" · ");
    const preview = (record: BusinessSearchRecord) => createElement(BusinessSearchDossier, { record, source, accounts });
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
        ...go(`business-setting-${id}`, Building2, t(key), { kind: "business", tab: row.tab, setting: id }),
        detail: `${t("business.nav.business")} › ${t(BUSINESS_TAB_LABELS[row.tab])}`,
        queryOnly: true,
      };
    };
    const ownershipCurrent = ownership?.key === settingsKey ? ownership : null;
    const settings = visibleBusinessSettings({ canManage, emailAvailable, canOwn: canOwn && ownershipCurrent?.canClose === true, canTransfer: ownershipCurrent?.canTransfer === true });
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
          go("overview", House, t("business.nav.overview", "Home"), { kind: "overview" }),
          go("inbox", Inbox, t("business.nav.inbox", "Inbox"), { kind: "inbox" }),
          go("transactions", ReceiptText, t("business.nav.transactions", "Transactions"), { kind: "transactions" }),
          go("business", Building2, t("business.nav.business", "Business"), { kind: "business" }, t("business.search.keywords_business", "settings details tax")),
          ...(canManage ? [go("team", Users, t("business.settings.tab_equipo"), { kind: "business", tab: "equipo" }, t("business.search.keywords_team", "accountant people"))] : []),
          ...(emailAvailable ? [go("correo", Mail, t("business.settings.tab_correo", "Receipt email"), { kind: "business", tab: "correo" }, t("business.search.keywords_correo", "emails history forwarding"))] : []),
          ...settings.map(settingRow),
        ],
      },
      {
        id: "actions",
        label: t("business.document_delete.actions", "Actions"),
        hits: [
          ...(add ? [{ id: "add", icon: Plus, title: add.label, detail: "", amount: null, badge: action, keywords: t("business.search.keywords_add", "upload receipt photo file note"), open: add.run }] : []),
          ...(canExport ? [{ id: "export", icon: Download, title: t("business.overview.export_records", "Export records"), detail: "", amount: null, badge: action, keywords: "606 607", open: openExport }] : []),
          ...(copyAddress ? [{ id: "copy_forward", icon: Copy, title: t("business.overview.copy_forward", "Copy forwarding address"), detail: "", amount: null, badge: action, keywords: t("business.search.keywords_copy_forward", "email"), open: () => void copyAddress() }] : []),
        ],
      },
    ];
    const scoped = listScope ? { ...SEARCHABLE_LISTS[listScope.list], apply: listScope.apply } : null;
    const place = scoped ? t(scoped.place) : "";
    return {
      identity: JSON.stringify([scope, emailAvailable]),
      previewAvailable: true,
      adaptive,
      scope: scoped ? {
        chip: t("business.search.scope_in", { place, defaultValue: "In {{place}}" }),
        clearLabel: t("business.search.scope_clear", "Search the whole business"),
        groups: scoped.groups,
        actions: scoped.actions,
        filterLabel: (query: string) => t("business.search.filter_list", { place, query, defaultValue: "Filter {{place}} by “{{query}}”" }),
        apply: scoped.apply,
      } : undefined,
      shortcuts,
      recents: { key: "cuadrao:business_recent_searches:v1", scope, server: recentsServer },
      copy: {
        placeholder: t("business.search.placeholder", "Search a merchant, amount or note"),
        noResultsHint: t("business.search.no_results_hint", "Search by merchant, amount, category, account or note text."),
        region: t("business.search.region", "Business records"),
        loading: t("business.search.loading", "Searching this business"),
        failed: t("business.search.failed", "We couldn't search this business."),
        retry: t("command_palette.retry_search", "Try searching again"),
        recent: t("business.search.recent", "Recent searches"),
        showMore: (count) => t("business.search.show_more", { count, defaultValue: "See {{count}} more" }),
        showLess: t("business.search.show_less", "See less"),
        loadMore: t("business.activity_feed.load_more", "Load more"),
        loadMoreFailed: t("business.search.load_more_failed", "We couldn't load more results. The ones shown are still here."),
        retryLoad: t("common.retry", "Retry"),
        removeRecent: (query) => t("business.search.recent_remove", { query, defaultValue: "Remove “{{query}}” from recent searches" }),
        clearRecents: t("business.search.recent_clear", "Clear all"),
        noMatch: (query) => t("business.search.no_match", { query, defaultValue: "Nothing matched “{{query}}”." }),
        keepTyping: t("business.search.keep_typing", "Type at least 3 letters to search your records."),
        readError: t("business.search.chats_failed", "We couldn't load your chats. Your records are still shown."),
        loadMoreError: t("business.search.chats_more_failed", "We couldn't load more chats. The ones shown are still here."),
        ask: t("business.search.ask", "Ask in a new chat"),
        close: t("common.close", "Close"),
      },
      find: async (query) => {
        if (!listScope) readSettings(query);
        // Actividad's rows are searched only from its screen; without its scope they join the Business's results.
        const searchActivity = listScope?.list === "activity" ? source.searchActivity : undefined;
        const [records, captures, activity] = await Promise.allSettled([source.search(query), source.captures(query), searchActivity?.(query)]);
        if (records.status === "rejected") throw records.reason;
        const kinds = searchKindGroups({ t, locale, source, accounts, openPanel }, query, records.value);
        const notes: WorkspaceSearchGroup = {
          id: "captures",
          label: t("business.capture.notes", "Original notes"),
          ...(captures.status === "rejected" ? { error: t("business.capture.search_failed", "Notes are unavailable. Other record results are shown below.") } : {}),
          hits: captures.status === "fulfilled" ? captures.value.items.map((note) => ({
            id: note.source_id,
            icon: FileText,
            title: note.text,
            detail: line(t("business.capture.saved_note", "Saved original note"), formatDay(note.received_at, locale), note.bandeja_group?.label ? t(`business.bandeja.label.${note.bandeja_group.label}`) : null),
            amount: null,
            badge: t("business.dossier.note.title", "Note"),
            preview: preview({ kind: "note", note }),
            open: () => openPanel({ kind: "draft", draftId: note.draft_id, list: "inbox" }),
          })) : [],
        };
        return [
          kinds.expenses, kinds.ventas, kinds.receipts, notes, kinds.accounts, kinds.email_deliveries, ...(emailAvailable ? [kinds.email_senders] : []),
          ...(searchActivity ? [activitySearchGroup({ t, locale, openPanel }, activity.status === "fulfilled" ? activity.value ?? null : null, (cursor) => searchActivity(query, cursor))] : []),
        ];
      },
    };
  }, [emailAvailable, canManage, canOwn, country, settingsKey, taxIdentity, ownership, accounts, actions.create, adaptive, canExport, forwardAddress, listScope, locale, openExport, openPanel, canAdd, recentsServer, scope, source, t]);
}
