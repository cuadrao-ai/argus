"use client";

import {
  useCallback,
  useContext,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import businessName from "@cuadrao/shared/business-name.json";
import CreateBusinessPreview from "@/app/design-workspace/CreateBusinessPreview";
import {createLocalBusinessPreviewSource,useLocalBusinessDirectory,localBusinessGrant,LOCAL_BUSINESS_EVENT} from "@/app/design-workspace/localBusinessPreview";
import { readStored, writeStored } from "@/lib/browser-storage";
import { useSearchParams } from "next/navigation";
import { useTranslation } from "react-i18next";
import {
  ChatWorkspaceProvider,
  PanelShellProvider,
  type ChatShellBridge,
  type ChatWorkspace,
} from "@/components/chat/ChatWorkspace";
import {
  businessReceivingChannels,
  NO_RECEIVING_CHANNELS,
  type ReceivingChannels,
  businessInvoicingAvailable,
  type AddedReceiptPart,
  type BusinessCapture,
  type BusinessWorkspaceInfo,
  type GrantedSpace,
  type ReceiptSummary,
  type ReceiptActivityCounts,
} from "@/lib/business-api";
import { businessSelectionRevision, closedGrantToShow, enteredIn, getChosenGrant, setChosenGrant, soleClientGrantId, subscribeChosenGrant } from "@/lib/business-grant";
import { isProgrammaticPop, openOverlayEntries, replaceUrlFromOverlay } from "@/lib/overlay-history";
import { classifyFailure, referenceCode, refusedForGood, subscribeBusinessReadRefusal, runQuietRetries } from "@/lib/failure-screen";
import { normalizeEnabledLanguage } from "@/lib/language-features";
import { BUSINESSES, createReadCache } from "@/lib/read-cache";
import { ReadCacheContext, useReadCache } from "./read-cache-context";
import { responsiveLayoutSnapshot, subscribeResponsiveLayout } from "@/lib/responsive-layout";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { recordList, shownScreen } from "./record-tray";
import { browserAuthGeneration } from "@/lib/browser-auth-generation";
import { withBusinessSession, withBusinessSpace, type BusinessDataSource } from "./business-data";
import { periodRange, type Period, type PeriodKey, formatBusinessName } from "./business-format";
import { useBusinessActions, type BusinessActions } from "./business-actions";
import { BusinessContext } from "./business-context";
import { clearTitleFocusUnless } from "./bandeja-order";
import BusinessSidebarNav, { BusinessSidebarFooter } from "./BusinessSidebarNav";
import BusinessInvitationForm, { clearInvitationDraft } from "./BusinessInvitationForm";
import BusinessSwitcher, { BusinessMark } from "./BusinessSwitcher";
import BusinessClosedView from "./BusinessClosedView";
import { BusinessClosedNotice } from "@/components/status/BusinessClosedNotice";
import { RemovedMemberScreen } from "@/components/status/RemovedMemberScreen";
import type { BusinessDirectory, ClosedGrantedSpace } from "@/lib/business-api";
import { ReportToastDrawer } from "./foundation/ToastViewport";
import { BUSINESS_VISIT_TOAST_SCOPE } from "./foundation/toast-outcomes";
import { clearToasts,showToast } from "./foundation/toasts";
import { BusinessReviewShortcutsProvider } from "./BusinessReviewShortcuts";
import { useBusinessKeyboardShortcuts } from "./business-keyboard-shortcuts";
import BusinessBottomTabs from "./BusinessBottomTabs";
import { PhoneSearchButton } from "./foundation/BusinessPhoneHeader";
import BusinessPanel from "./BusinessPanel";
import { ReceiptUploadQueue, composerUploadDisposition, isPartTarget, type IntakeTarget } from "./receipt-upload-queue";
import ReceiptIntakeDialog from "./ReceiptIntakeDialog";
import { RecordsExportJob, RecordsExportJobContext } from "./transacciones/records-export-job";
import ReceiptUploadIsland, { morphUploadPanel, ReportRecordDrawer, type RecordDrawer } from "./ReceiptUploadIsland";
import { intakeWork } from "./intake-work";
import { openRecordsExport } from "./transacciones/records-export-request";
import { HandHeart } from "lucide-react";
import { Tooltip } from "@/components/ui/Tooltip";
import { AmountsToggle } from "./foundation/AmountsToggle";
import BusinessNotifications from "./foundation/BusinessNotifications";
import type { AcceptedVia } from "./foundation/BusinessInvitationNotices";
import BusinessHeader from "./foundation/BusinessHeader";
import { afterListCheck, afterVersionCheck, useReceiptInboxRefresh, withLists } from "./useReceiptInboxRefresh";
import { useVisibleBusinessSettings } from "./useVisibleBusinessSettings";
import { useBusinessSearch } from "./useBusinessSearch";
import { BUSINESS_TAB_LABELS, type BusinessSetting, type BusinessTab } from "./business-settings-navigation";
import { createReloadWaits } from "./list-reload";
import { withAnsweredCounts } from "./inbox-count";
import { countChanges, NO_CHANGES, WorkspaceChangesContext, type WorkspaceChange } from "./workspace-changes";
import type { RefreshOutcome } from "@/components/ui/pull-to-refresh";
import type { RecordsFocus } from "./transacciones/records-focus";
import type { DossierTab } from "./dossier-attention";
import { useEmailDeliveries } from "./useEmailDeliveries";
import { emailDeliveriesNeedRefresh, type BusinessEmailDelivery } from "@/lib/business-email";
import { canEnterBusiness } from "@/lib/business-privacy-notice";
import { useBusinessConsent } from "./business-consent-context";
import { canAddRecords, canManageBusiness } from "./business-ui";
import { clearPendingListSearch, requestListSearch, type RecordSearchKind, type SearchResultList, applyListSearch, SEARCHABLE_LISTS, useScopedList } from "./foundation/list-search";
import { loadFailure, type BandejaSource, type LoadFailure } from "./bandeja-sources";
import { beginBusinessAppearance, clearBusinessAppearance, failBusinessAppearance, getBusinessProfile, publishBusinessAppearance } from "@/lib/business-profile-api";

type ReceiptReviewList = Readonly<{
  scope: "batch" | "inbox";
  receiptIds: readonly string[];
  /** While the list still has this original, its create answer stands in the original's slot. */
  replacing?: string;
}>;

export type DossierDetailsCard = "note" | "support";

export type BusinessPanelState =
  | { kind: "overview" }
  | { kind: "inbox"; view?: "eliminados" }
  | { kind: "invoicing" }
  // Actividad: the history of changes in this Business, live from the server.
  | { kind: "activity" }
  // Transacciones, the third screen: the period's saved records, or the bank's movements to igualar. `cameFrom` is the record a phone comes back from.
  // `focus` opens Registros on one list, as a count elsewhere counted it.
  | { kind: "transactions"; cameFrom?: Extract<BusinessPanelState, { kind: "receipt" | "draft" | "expense" }>; focus?: RecordsFocus; deletedDraftId?: string }
  | { kind: "expense"; expenseId: string; detailsCard?: DossierDetailsCard }
  // Negocio: the business's own settings, one tab at a time; `?view=access` from before lands on Acceso.
  // `focus` names the row a guide step or another screen sends the person to; it is never in the address.
  | { kind: "business"; tab?: BusinessTab; focus?: BusinessFocus; setting?: BusinessSetting }
  // `list` is the screen behind the dossier and the screen it closes to. `dossierTab` is the tab the person tapped while the record resolved from its own id.
  | { kind: "receipt"; receiptId: string; list?: RecordList; reviewList?: ReceiptReviewList; confirmDelete?: boolean; detailsCard?: DossierDetailsCard; dossierTab?: DossierTab }
  | { kind: "draft"; draftId: string; list?: RecordList; reviewList?: ReceiptReviewList; confirmDelete?: boolean; detailsCard?: DossierDetailsCard; dossierTab?: DossierTab }
  // An email that brought no receipt, or the one a receipt arrived in; it opens beside the Bandeja.
  | { kind: "email"; emailId: string };

export type RecordList = "inbox" | "transactions";
export type { BusinessTab } from "./business-settings-navigation";
export type BusinessFocus = "rnc" | "reading" | "invite";
const BUSINESS_TABS = new Set(Object.keys(BUSINESS_TAB_LABELS));

type Records = {
  workspace: BusinessWorkspaceInfo | null;
  workspaceGrant?: string | null;
  /** The `revision` whose read answered `workspace`; a read always starts after its revision commits. */
  workspaceRevision?: number;
  inbox: ReceiptSummary[] | null;
  receiptActivity?: ReceiptActivityCounts | null;
  /** The version of the Business's lists that `inbox` and `receiptActivity` came with; the change check sends it back. Null until the server names one. */
  listVersion?: string | null;
  /** The `due_at` that came with `listVersion`. */
  listDueAt?: string | null;
  /** Counts the times the change check brought something new; a list that follows it reads itself again. */
  listChanges?: number;
  /** Counts every answered change check, also the ones that brought nothing; a list whose own read failed asks again on it. */
  listChecks?: number;
  /** Saved notes, newest first; null until loaded or after a failed load. A notes outage never hides receipts, and never reads as no notes. */
  notes: BusinessCapture[] | null;
  notesFailure?: LoadFailure | null;
  /** The server says more notes exist past the page it sent; older open notes are found through search. */
  notesTruncated: boolean;
  /** Received emails, newest first; null until loaded. An email outage never hides receipts. */
  emails: BusinessEmailDelivery[] | null;
  emailsFailure?: LoadFailure | null;
  error: boolean;
  serverReference?: string | null;
  /** With error: the reference to show beside its way out (the server's request id, else a generated one). */
  failureReference?: string | null;
};

export type BusinessDirectoryStatus = "loading" | "ready" | "failed";

/**
 * What Facturación is here. The server's workspace answer decides (`available` or `unavailable`); `null` until it
 * answers, when no entry point shows. `sample` is the full invoicing shell, asked for with `?invoicePreview` in development
 * with mock auth only.
 */
export type InvoicingState = "available" | "unavailable" | "sample" | null;

/** Whether any Facturación entry point shows: the screen, its sidebar item, Inicio's links and the rest. */
export function invoicingShown(state: InvoicingState | undefined): boolean {
  return state === "available" || state === "sample";
}

export type BusinessContextValue = Readonly<{
  userId?: string|null;
  source: BusinessDataSource;
  records: Records;
  /** Absent means the server has not answered, so nothing shows. */
  invoicing?: InvoicingState;
  receivingChannels?: ReceivingChannels;
  directoryStatus?: BusinessDirectoryStatus;
  directoryReference?: string | null;
  /** The directory chose this Business and its initial list answer has settled. */
  inboxReady?: boolean;
  /** Every Business the person may enter, the server's list; null until read. */
  spaces: GrantedSpace[] | null;
  closedSpaces?: ClosedGrantedSpace[];
  /** The Business the person is working in: their own unless they chose a client's. */
  chosen: GrantedSpace | null;
  chooseBusiness: (grantId: string | null) => void;
  renamePreviewBusiness?: (name: string) => void;
  /** The server offers Business invitations: its last directory answer. */
  invitationsAvailable?: boolean;
  visibleSettings?: ReturnType<typeof useVisibleBusinessSettings>;
  /** The one-time access line for the chosen client Business was dismissed. */
  markAccessSeen: (grantId?: string) => Promise<void>;
  revision: number;
  reload: () => void;
  /** Reloads and settles once every list has answered, "failed" when any could not. */
  refresh: () => Promise<RefreshOutcome>;
  period: Period;
  setPeriod: (next: PeriodKey | Period) => void;
  panel: BusinessPanelState;
  panelNow: () => BusinessPanelState;
  openPanel: (panel: BusinessPanelState, jump?: PanelJump) => void;
  openReceiptPart?: (draftId: string) => void;
  savedPart?: AddedReceiptPart;
  finishPartFollow?: (draftId: string, receiptId: string, version: number) => void;
  /** A dossier opened from the Bandeja follows these ids when its list changes. */
  followReceiptList: (receiptIds: readonly string[]) => void;
  /** Asks `guard` before the open panel changes, until the returned function runs. */
  guardPanel: (guard: PanelGuard) => () => void;
  actions: BusinessActions;
  bridge: ChatShellBridge | null;
  attachedReceipt: ReceiptSummary | null;
  clearAttachedReceipt: () => void;
  /** Asks the server for the emails again; the Negocio history shows it working. */
  emailRefresh: Readonly<{ refresh: () => void; refreshing: boolean; stalled: boolean }>;
  /** Asks again for only the lists named; the rest stay as they are. */
  retrySources: (sources: readonly BandejaSource[]) => void;
}>;

/** A step out of an open dialog that keeps the screen behind the dialog one Back away. `query` and `kind` start the list it opens on a search. */
export type PanelJump = Readonly<{ keepsBack: true; query?: string; kind?: RecordSearchKind }>;

/** Decides whether the open panel may change; `proceed` makes the change. */
export type PanelGuard = (next: BusinessPanelState, proceed: () => void) => void;

export { BusinessContext, useBusiness } from "./business-context";

// A closed Business offers no screen or search to reach, and an empty list also keeps the shell's own ⌘K off.
const NO_SHORTCUTS: never[] = [];
// The captures endpoint's largest page; it has no cursor, so `has_more` sends the rest to search.
const NOTES_PAGE = 50;
const PANEL_KINDS = new Set(["overview", "inbox", "transactions"]);
/** The Bandeja tab, kept while the Bandeja or a record opened from it is on screen. */
export const RECEPTION_VIEW_PARAM = "receptionView";

// Read from the route's search params, not window.location: on a client-side
// navigation (the sign-in return path) this renders before the address bar moves.
function panelFromSearch(params: URLSearchParams): BusinessPanelState {
  const draftId = params.get("draft");
  if (draftId) return { kind: "draft", draftId };
  const emailId = params.get("email");
  if (emailId) return { kind: "email", emailId };
  const receiptId = params.get("receipt");
  if (receiptId) return { kind: "receipt", receiptId };
  const expenseId = params.get("expense");
  if (expenseId) return { kind: "expense", expenseId };
  const view = params.get("view");
  if (view === "activity") return { kind: "activity" };
  // Kept until the server answers; an unavailable Facturación sends the link to Inicio instead.
  if (view === "invoicing") return { kind: "invoicing" };
  // Correos left the Bandeja; its history lives in Negocio > Recepción.
  if (view === "inbox" && params.get("segment") === "emails") return { kind: "business", tab: "correo" };
  if (view && PANEL_KINDS.has(view)) {
    return { kind: view as "overview" | "inbox" | "transactions" };
  }
  // Gastos became Transacciones; an old link lands there.
  if (view === "expenses") return { kind: "transactions" };
  if (view === "business") {
    const tab = params.get("tab");
    return tab && BUSINESS_TABS.has(tab) ? { kind: "business", tab: tab as BusinessTab } : { kind: "business" };
  }
  if (view === "access") return { kind: "business", tab: "equipo" };
  // Novedades became part of the Bandeja; an old link lands there.
  if (view === "updates") return { kind: "inbox" };
  return { kind: "overview" };
}

const EMPTY_RECORDS: Records = {
  workspace: null,
  inbox: null,
  receiptActivity: null,
  listVersion: null,
  notes: null,
  notesFailure: null,
  notesTruncated: false,
  emails: null,
  emailsFailure: null,
  error: false,
  serverReference: null,
};

const subscribeLocation = (notify: () => void) => {
  window.addEventListener("popstate", notify);
  return () => window.removeEventListener("popstate", notify);
};
const invoicePreviewRequested = () => new URLSearchParams(window.location.search).has("invoicePreview");

/** Whether the Bandeja is on screen; undefined while a linked record has not loaded and said which list it belongs to. */
function onBandeja(panel: BusinessPanelState): boolean | undefined {
  if (panel.kind === "inbox") return true;
  if ((panel.kind === "receipt" || panel.kind === "draft") && panel.list === undefined) return undefined;
  return recordList(panel) === "inbox";
}

/** The part of the address that names a screen: two panels with the same part are the same screen. */
function panelParams(panel: BusinessPanelState): URLSearchParams {
  switch (panel.kind) {
    case "overview": return new URLSearchParams();
    case "receipt": return new URLSearchParams({ receipt: panel.receiptId });
    case "draft": return new URLSearchParams({ draft: panel.draftId });
    case "expense": return new URLSearchParams({ expense: panel.expenseId });
    case "email": return new URLSearchParams({ email: panel.emailId });
    case "business": return new URLSearchParams({ ...(panel.tab && { tab: panel.tab }), view: "business" });
    default: return new URLSearchParams({ view: panel.kind });
  }
}

function writePanelToUrl(panel: BusinessPanelState, keepsBack = false) {
  try {
    const url = new URL(window.location.href);
    // A part that is already right stays where it is, so an address that names this screen is never written again.
    const named = panelParams(panel);
    for (const key of ["conversation", "message", "view", "receipt", "draft", "expense", "email", "segment", "tab"]) {
      if (!named.has(key)) url.searchParams.delete(key);
    }
    if (panel.kind !== "transactions" && recordList(panel) !== "transactions" && onBandeja(panel) !== undefined) {
      url.searchParams.delete("report");
      url.searchParams.delete("report_row");
      url.searchParams.delete("report_scope");
    }
    if (onBandeja(panel) === false) url.searchParams.delete(RECEPTION_VIEW_PARAM);
    named.forEach((value, key) => url.searchParams.set(key, value));
    const next = `${url.pathname}${url.search}`;
    if (next !== `${window.location.pathname}${window.location.search}`) {
      if (keepsBack) replaceUrlFromOverlay(next);
      else window.history.replaceState(null, "", next);
    }
  } catch {
    // The address bar is a convenience; the shell state is the truth.
  }
}

type WorkspaceAccess = "open" | "closed" | "removed" | "account_refused";

function BusinessWorkspaceContent({
  source: apiSource,
  closedAccess,
  setAccess,
  children,
  userId,
}: {
  source: BusinessDataSource;
  closedAccess: boolean;
  setAccess: (access: WorkspaceAccess) => void;
  children: ReactNode;
  userId?:string|null;
}) {
  const { t, i18n } = useTranslation();
  const searchParams = useSearchParams();
  const previewEnabled = process.env.NODE_ENV === "development" && process.env.NEXT_PUBLIC_MOCK_AUTH === "true";
  const localPreview = apiSource.mode !== "live" && previewEnabled;
  const localBusinesses = useLocalBusinessDirectory(localPreview);
  const sampleInvoicing = useSyncExternalStore(subscribeLocation, invoicePreviewRequested, () => false) && previewEnabled;
  const chosenGrant = useSyncExternalStore(subscribeChosenGrant, getChosenGrant, () => null);
  const [creatingBusiness,setCreatingBusiness] = useState(false);
  // A landing on a record URL (the sign-in return path) skips the space
  // bootstrap until the person leaves the record; opening a record later never
  // flips it, so a record's effects do not refetch on every address-bar write.
  // A desktop shows the record beside its list, so the list loads from the start.
  const [directRecord, setDirectRecord] = useState(() => (searchParams.has("draft") || searchParams.has("receipt")) && responsiveLayoutSnapshot().isBelowDesktop);
  const [sessionGeneration] = useState(browserAuthGeneration);
  const sessionSource = useMemo(() => apiSource.mode === "live" ? withBusinessSession(apiSource, sessionGeneration) : apiSource, [apiSource, sessionGeneration]);
  const workspaceSource = useMemo(
    () => withBusinessSpace(sessionSource, () => normalizeEnabledLanguage(i18n.language)),
    [sessionSource, i18n],
  );
  const [panel, setPanel] = useState<BusinessPanelState>(() =>
    panelFromSearch(new URLSearchParams(searchParams.toString())),
  );
  // Derived, not the latch: the moment the person leaves the record the
  // workspace-scoped source is in effect, so the first fetch is already scoped.
  const onRecord = directRecord && (panel.kind === "receipt" || panel.kind === "draft");
  const scopedSource = onRecord ? sessionSource : workspaceSource;
  const [records, setRecords] = useState<Records>(EMPTY_RECORDS);
  // An action's counts show only on the Business it started in: an answer that lands after a switch names another one's.
  const countedSource = useMemo(() => withAnsweredCounts(scopedSource, () => {
    const asked = getChosenGrant();
    return (counts) => setRecords((current) => (current.workspaceGrant === asked ? { ...current, receiptActivity: counts } : current));
  }), [scopedSource]);
  const previewSourceFor = useMemo(() => createLocalBusinessPreviewSource(countedSource), [countedSource]);
  const source = localPreview ? previewSourceFor(chosenGrant) : countedSource;
  useEffect(() => {
    if (directRecord && panel.kind !== "receipt" && panel.kind !== "draft") setDirectRecord(false);
  }, [directRecord, panel.kind]);
  useEffect(() => subscribeResponsiveLayout(() => {
    if (!responsiveLayoutSnapshot().isBelowDesktop) setDirectRecord(false);
  }), []);
  const [period, setPeriodState] = useState<Period>(() => periodRange("this_month"));
  const setPeriod = useCallback((next: PeriodKey | Period) => setPeriodState(typeof next === "string" ? periodRange(next) : next), []);
  const [notesAttempt, setNotesAttempt] = useState(0);
  const notesReadOwed = useRef<{ grant: string | null; revision: number } | null>(null);
  const [revision, setRevision] = useState(0);
  const [directoryReference, setDirectoryReference] = useState<string | null>(null);
  const [directoryStatus, setDirectoryStatus] = useState<BusinessDirectoryStatus>("loading");
  const [directorySpaces, setSpaces] = useState<GrantedSpace[] | null>(null);
  const [closedSpaces, setClosedSpaces] = useState<ClosedGrantedSpace[]>([]);
  const [accessRevision, setAccessRevision] = useState(0);
  const [workspaceRetry, retryWorkspace] = useState(0);
  const workspaceReadOwed = useRef<{ grant: string | null; revision: number } | null>(null);
  const [invitationBusiness, setInvitationBusiness] = useState<string | null>(null);
  const [invitationAvailability, setInvitationAvailability] = useState<{ grant: string | null; available: boolean } | null>(null);
  const invitationsAvailable = invitationAvailability?.grant === chosenGrant && invitationAvailability.available;
  const [canStartBusiness, setCanStartBusiness] = useState(false);
  const [countries, setCountries] = useState<string[]>([]);
  const [notificationsAvailable, setNotificationsAvailable] = useState(false);
  const [previewNames, setPreviewNames] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!localPreview) return;
    try {
      const cached: unknown = JSON.parse(readStored("cuadrao-preview-business-names-v1") || "{}");
      if (cached && typeof cached === "object" && !Array.isArray(cached)) setPreviewNames(Object.fromEntries(Object.entries(cached).filter(([, name]) => typeof name === "string" && name.trim() && [...name].length <= businessName.max_length)));
    } catch { /* A damaged preview cache leaves the source name intact. */ }
  }, [localPreview]);
  const spaces = useMemo(() => {
    if(!localPreview)return directorySpaces;
    if(directorySpaces===null&&!localBusinesses.length)return null;
    const directory=new Map([...(directorySpaces??[]),...localBusinesses.map(localBusinessGrant)].map(space=>[space.space_id,space]));
    return [...directory.values()].map(space=>previewNames[space.space_id]?{...space,name:previewNames[space.space_id]}:space);
  },[directorySpaces,localPreview,previewNames,localBusinesses]);
  const chosen = useMemo(() => spaces?.find(space => chosenGrant ? space.grant_id === chosenGrant : space.role === "owner") ?? null, [spaces, chosenGrant]);
  const appearanceBusinessId=chosen?.space_id;
  useEffect(()=>{
    if(source.mode!=="live"||!appearanceBusinessId)return;
    const controller=new AbortController();
    beginBusinessAppearance(appearanceBusinessId);
    getBusinessProfile(appearanceBusinessId,controller.signal).then(value=>publishBusinessAppearance(value,controller.signal),()=>{if(!controller.signal.aborted)failBusinessAppearance(appearanceBusinessId);}).catch(()=>{});
    return()=>{controller.abort();clearBusinessAppearance(appearanceBusinessId);};
  },[source.mode,appearanceBusinessId,chosenGrant]);
  const renamePreviewBusiness = useCallback((name: string) => {
    if (!localPreview || !chosen || !canManageBusiness(chosen) || !name.trim() || [...name.trim()].length > businessName.max_length) return;
    setPreviewNames(current => {
      const next = { ...current, [chosen.space_id]: name.trim() };
      writeStored("cuadrao-preview-business-names-v1", JSON.stringify(next));
      return next;
    });
  }, [chosen, localPreview]);
  const closedChosen = closedAccess ? closedSpaces.find(space => space.grant_id === chosenGrant) ?? null : null;
  const businessTitle = formatBusinessName((closedChosen ?? chosen)?.name, t("business.overview.title", "My business"));
  useEffect(() => {
    let cancelled = false;
    setDirectoryStatus("loading");
    setDirectoryReference(null);
    const requestedSelection = businessSelectionRevision();
    const directory: Promise<BusinessDirectory> = source.spaceDirectory ? source.spaceDirectory() : source.spaces().then(listed => ({ spaces: listed, closed_spaces: [], invitations_available: false, can_start_business: false, notifications_available: false }));
    directory.then(
      ({ spaces: listed, closed_spaces: closed, invitations_available: capability, can_start_business: mayStart, notifications_available: bell, countries: offered }) => {
        if (cancelled || requestedSelection !== businessSelectionRevision()) return;
        setSpaces(listed);
        setCanStartBusiness(mayStart === true);
        setCountries(offered ?? []);
        setNotificationsAvailable(bell === true);
        setDirectoryStatus("ready");
        setClosedSpaces(closed);
        const grant = getChosenGrant();
        const selected = listed.find(space => space.grant_id === grant);
        if (grant && !selected) {
          const held = closed.find(space => space.grant_id === grant);
          if (held) { setAccess("closed"); return; }
          setAccess("removed");
        } else if (!grant) {
          // Live, a person always works in a Business the server listed: their own, else the first they were given.
          const defaultGrant = source.mode === "live" ? listed.find(space => space.role === "owner")?.grant_id ?? listed[0]?.grant_id : soleClientGrantId(listed);
          if (defaultGrant) {
            setChosenGrant(defaultGrant);
            setRevision((value) => value + 1);
          } else {
            const shown = closedGrantToShow(closed);
            if (shown) { setChosenGrant(shown); setAccess("closed"); }
          }
        }
        setInvitationAvailability({ grant: getChosenGrant(), available: capability === true });
      },
      (error: unknown) => {
        if (cancelled || requestedSelection !== businessSelectionRevision()) return;
        const kind = classifyFailure(error);
        if (kind === "closed" || kind === "session_ended" || refusedForGood(error)) {
          setAccess("account_refused");
          return;
        }
        if (kind === "removed" || kind === "business_closed") {
          setAccess(kind === "removed" ? "removed" : "closed");
          return;
        }
        setSpaces(current => current ?? []);
        setDirectoryStatus("failed");
        setDirectoryReference(referenceCode(error));
        // A passing failure is not a directory answer: the bell and invite
        // permission stay with the last answer until the next check.
      },
    );
    return () => { cancelled = true; };
  }, [source, revision, accessRevision, setAccess]);
  const markAccessSeen = useCallback(async (grantId = chosen?.grant_id) => {
    const granted = grantId === chosen?.grant_id ? chosen : spaces?.find(space => space.grant_id === grantId);
    if (!granted || granted.role === "owner") return;
    await source.markAccessSeen(granted.grant_id);
    setAccessRevision((value) => value + 1);
    setSpaces((current) => current?.map((space) => (space.grant_id === granted.grant_id ? { ...space, access_seen: true } : space)) ?? current);
  }, [chosen, source, spaces]);
  const [bridge, setBridge] = useState<ChatShellBridge | null>(null);
  const [recordDrawer, setRecordDrawer] = useState<RecordDrawer | null>(null);
  const reportToastDrawer = useContext(ReportToastDrawer);
  const reportDrawer = useCallback((drawer: RecordDrawer | null) => {
    setRecordDrawer(drawer);
    reportToastDrawer(drawer?.node ?? null);
  }, [reportToastDrawer]);
  const [intake, setIntake] = useState<{ target: IntakeTarget; fromIsland: boolean } | null>(null);
  const intakeTarget = intake?.target ?? null;
  const [attachedReceipt, setAttachedReceipt] = useState<ReceiptSummary | null>(null);
  // Switching Business closes whatever was open in the old one before the new
  // one loads: the open record and its address, the dialogs and their typed
  // text, the attached receipt, and every list. Nothing of A shows under B.
  const consent = useBusinessConsent();
  const panelGuard = useRef<PanelGuard | null>(null);
  const guardPanel = useCallback((guard: PanelGuard) => {
    panelGuard.current = guard;
    return () => { if (panelGuard.current === guard) panelGuard.current = null; };
  }, []);
  const mayInvite = invitationsAvailable && chosen?.permissions?.includes("manage") === true;
  const canInvite = directoryStatus === "ready" && mayInvite;
  useEffect(() => {
    if (!mayInvite) {
      if (invitationBusiness) clearInvitationDraft(invitationBusiness);
      else if (chosen?.space_id) clearInvitationDraft(chosen.space_id);
      setInvitationBusiness(null);
    }
  }, [mayInvite, chosen?.space_id, invitationBusiness]);
  const openInvitation = useCallback(() => {
    if (canInvite && chosen) setInvitationBusiness(chosen.space_id);
  }, [canInvite, chosen]);
  const chooseBusiness = useCallback((grantId: string | null) => {
    if (invitationBusiness) clearInvitationDraft(invitationBusiness);
    else if (chosen?.space_id) clearInvitationDraft(chosen.space_id);
    setInvitationBusiness(null);
    setCreatingBusiness(false);
    // While a closed Business shows, the consent gate stands aside and asks again once an open one is chosen.
    if (!closedAccess && !canEnterBusiness(consent.accepted, grantId)) {
      consent.reopen();
      return;
    }
    if (grantId === getChosenGrant()) return;
    const choose = () => {
      clearTitleFocusUnless();
      setAccess(closedSpaces.some(space => space.grant_id === grantId) ? "closed" : "open");
      setChosenGrant(grantId);
      setPanel({ kind: "overview" });
      writePanelToUrl({ kind: "overview" });
      setDirectRecord(false);
      setIntake(null);
      clearToasts();
      setAttachedReceipt(null);
      setRecords(EMPTY_RECORDS);
      setRevision((value) => value + 1);
    };
    if (panelGuard.current) panelGuard.current({ kind: "overview" }, choose);
    else choose();
  }, [consent, chosen, invitationBusiness, closedAccess, closedSpaces, setAccess]);
  const enterBusiness = useRef(chooseBusiness);
  useEffect(() => { enterBusiness.current = chooseBusiness; }, [chooseBusiness]);
  // A person the server lists no Business for (their access is an invitation not yet accepted) gets no Business
  // screen: only the bar with their bell. Nothing that needs a Business is asked for, also while the listing loads.
  const noBusiness = source.mode === "live" && directoryStatus === "ready" && spaces?.length === 0 && closedSpaces.length === 0 && !closedAccess;
  const awaitsBusiness = closedAccess || noBusiness || (source.mode === "live" && !chosenGrant && directoryStatus === "loading");

  // A write that ends here keeps its own answer after this call: the call empties what was kept before it.
  const readCache = useReadCache();
  const reload = useCallback(() => {
    readCache.invalidate(BUSINESSES);
    setDirectoryStatus("loading");
    setRevision((value) => value + 1);
  }, [readCache]);
  const [changes, setChanges] = useState(NO_CHANGES);
  // The upload identifies the record to follow; only the list answer advances its read in live mode.
  const partUpload = useRef<{ grant: string | null; part: AddedReceiptPart } | null>(null);
  const [checkedPart, setCheckedPart] = useState<typeof partUpload.current>(null);
  const savedPart = checkedPart?.grant === chosenGrant ? checkedPart.part : undefined;
  useLayoutEffect(() => () => { partUpload.current = null; }, [chosenGrant]);
  const finishPartFollow = useCallback((draftId: string, receiptId: string, version: number) => {
    const saved = partUpload.current;
    if (saved?.grant === chosenGrant && saved.part.draft_id === draftId
      && saved.part.receipt_id === receiptId && saved.part.version <= version) partUpload.current = null;
  }, [chosenGrant]);
  const changed = useCallback((what: readonly WorkspaceChange[]) => {
    readCache.invalidate(BUSINESSES);
    setChanges((counts) => countChanges(counts, what));
  }, [readCache]);
  const announced = useMemo(() => ({ counts: changes, changed }), [changes, changed]);
  const [reloadWaits] = useState(createReloadWaits);
  useEffect(() => reloadWaits.committed(revision), [reloadWaits, revision]);
  const refresh = useCallback(() => {
    reload();
    return reloadWaits.next();
  }, [reload, reloadWaits]);
  const emailsAnswered = useCallback((at: number, ok: boolean) => reloadWaits.answered("emails", at, ok), [reloadWaits]);

  // A receipt saved from the composer belongs to the conversation it was added in.
  const conversationId = bridge?.conversationId ?? null;
  useEffect(() => {
    setAttachedReceipt(null);
  }, [conversationId]);

  // One export job outlives its panel: the island and the panel read the same run.
  const [exportJob] = useState(() => new RecordsExportJob());
  useLayoutEffect(() => () => exportJob.retire(), [exportJob, chosenGrant]);
  // One queue outlives the dialog: closing it never drops a running upload.
  const [uploadQueue] = useState(() => new ReceiptUploadQueue(
    (file, consent, key, documentType, onProgress, grant) => runQuietRetries(() => source.uploadReceipt(file, consent, key, documentType, onProgress, grant)),
    () => undefined,
    (draftId, file, key, progress, grant) => {
      if (!source.addPart) return Promise.reject(new Error("Part upload unavailable"));
      return runQuietRetries(() => source.addPart!(draftId, file, key, progress, grant));
    },
  ));
  // A saved file adds one row: the list's change check brings it while the batch runs, and the batch is read once when it ends.
  useLayoutEffect(() => {
    uploadQueue.setOnSaved((receipt, origin) => {
      readCache.invalidate(BUSINESSES);
      const disposition = composerUploadDisposition(origin, { conversationId, intakeTarget });
      if (disposition !== "inbox") setAttachedReceipt(receipt);
      if (disposition === "attach_and_close") setIntake(null);
    });
    uploadQueue.setOnDrained(() => changed(["lists", "setup"]));
    uploadQueue.setPartHandlers((part, target, grant) => {
      if (grant !== chosenGrant) return;
      const saved = { grant, part };
      partUpload.current = saved;
      if (source.mode !== "live") setCheckedPart(saved);
      changed(["record"]);
      setIntake(current => current?.target === target ? null : current);
      showToast({ kind: "success", text: t("business.intake.part_added") });
    }, grant => {
      if (grant === chosenGrant) changed(["lists", "record"]);
    });
  }, [uploadQueue, readCache, changed, conversationId, intakeTarget, chosenGrant, source.mode, t]);
  const uploading = useSyncExternalStore(uploadQueue.subscribe, () => uploadQueue.uploading, () => false);
  // A lost connection stops a file where it was; when the browser is back online each one goes again by itself.
  useEffect(() => {
    const resume = () => uploadQueue.retryOffline();
    window.addEventListener("online", resume);
    return () => window.removeEventListener("online", resume);
  }, [uploadQueue]);
  // Leaving the page asks first while anything Agregar took is still being sent.
  const [inFlight] = useState(() => intakeWork([uploadQueue]));
  const unfinishedIntake = useSyncExternalStore(inFlight.subscribe, inFlight.unfinished, () => false);
  useEffect(() => {
    if (!unfinishedIntake) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unfinishedIntake]);
  const openIntake = useCallback((target: IntakeTarget) => {
    // A new composer upload starts clean unless one of this Business's is still in flight.
    if (target === "composer" && !uploadQueue.snapshot().filter(enteredIn(chosenGrant)).some((item) => item.target === target && item.status !== "saved" && item.status !== "rejected")) uploadQueue.clear(target, chosenGrant);
    setIntake({ target, fromIsland: false });
  }, [uploadQueue, chosenGrant]);

  const openReceiptPart = useCallback((draftId: string) => openIntake(`part:${draftId}`), [openIntake]);

  // The held rows and workspace answer own whether there is anything to show.
  const hasWorkspace = useEffectEvent(() => records.workspaceGrant === chosenGrant && records.workspace !== null && records.inbox !== null);
  // The workspace and its inbox are scoped to the chosen grant, language and channel settings.
  useEffect(() => {
    let cancelled = false;
    if (onRecord || awaitsBusiness) return;
    workspaceReadOwed.current = null;
    const ask = () => Promise.all([
      source.workspace(normalizeEnabledLanguage(i18n.language)),
      source.receiptPage?.("inbox") ?? source.receipts("inbox").then((items) => ({ items, activity: null })),
    ]);
    // The first load may quietly wait; a reread that can pass owes its next
    // attempt to the existing list check instead of another clock.
    (hasWorkspace() ? ask() : runQuietRetries(ask))
      .then(([workspace, page]) => {
        if (cancelled) return;
        setRecords((current) => ({ ...withLists(current, page), workspace, workspaceGrant: chosenGrant, workspaceRevision: revision, error: false, serverReference: null, failureReference: null }));
        reloadWaits.answered("records", revision, true);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        const kind = classifyFailure(error, { fetch: true });
        reloadWaits.answered("records", revision, false);
        // The email list may be waiting on this answer to learn whether email is on. The refresh has failed either way, so it stops waiting.
        reloadWaits.answered("emails", revision, false);
        const refused = kind === "session_ended" || kind === "closed" || kind === "removed" || kind === "business_closed" || refusedForGood(error);
        if (!refused && hasWorkspace()) {
          workspaceReadOwed.current = { grant: chosenGrant, revision };
          return;
        }
        if (refused) {
          if (kind === "closed") setAccessRevision(value => value + 1);
          setRecords({ ...EMPTY_RECORDS, error: true, failureReference: referenceCode(error) });
          return;
        }
        if (kind === "unavailable" || kind === "server") {
          setRecords((current) => ({ ...current, error: false, serverReference: referenceCode(error), failureReference: null }));
          return;
        }
        setRecords((current) => ({ ...current, error: true, serverReference: null, failureReference: referenceCode(error) }));
      });
    return () => {
      cancelled = true;
    };
  }, [chosenGrant, i18n.language, onRecord, awaitsBusiness, revision, changes.channels, source, reloadWaits, workspaceRetry]);

  // A phone that lands on a record skips the lists, but the record still reads the workspace answer, into the place every reader looks.
  // A failed answer leaves it unknown, and the record offers nothing that depends on it.
  useEffect(() => {
    if (!onRecord || awaitsBusiness) return;
    let cancelled = false;
    runQuietRetries(() => source.workspace(normalizeEnabledLanguage(i18n.language))).then(
      (workspace) => { if (!cancelled) setRecords((current) => ({ ...current, workspace, workspaceGrant: chosenGrant })); },
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
  }, [chosenGrant, i18n.language, onRecord, awaitsBusiness, changes.channels, source]);

  const workspaceAnswer = records.workspaceGrant === chosenGrant ? records.workspace : null;
  const answeredChannels = useMemo(() => businessReceivingChannels(workspaceAnswer), [workspaceAnswer]);
  // Null until the server answers for this Business; only its answer of off hides email.
  const emailReceiving = answeredChannels?.email.available ?? null;
  const receivingChannels = answeredChannels ?? NO_RECEIVING_CHANNELS;
  const emailDeliveries = useEmailDeliveries({ source, enabled: !onRecord && !awaitsBusiness, receiving: emailReceiving, revision, businessKey: chosenGrant, onAnswered: emailsAnswered });
  const workspaceRecords = useMemo<Records>(
    () => ({ ...records, emails: workspaceAnswer ? emailDeliveries.items : null, emailsFailure: workspaceAnswer ? emailDeliveries.failure : null }),
    [records, workspaceAnswer, emailDeliveries.items, emailDeliveries.failure],
  );
  const emailRefresh = useMemo(
    () => ({ refresh: emailDeliveries.refresh, refreshing: emailDeliveries.refreshing, stalled: emailDeliveries.stalled }),
    [emailDeliveries.refresh, emailDeliveries.refreshing, emailDeliveries.stalled],
  );

  useReceiptInboxRefresh({
    source,
    active: !awaitsBusiness && bridge?.currentView !== "chat",
    // Files on their way are read soon after they land, so the list checks as often as while the server reads.
    reading: !awaitsBusiness && !onRecord && ((records.receiptActivity?.reading_count ?? 0) > 0 || uploading),
    businessKey: chosenGrant,
    known: records.listVersion ?? null,
    due: records.listDueAt ?? null,
    epoch: revision,
    nudge: changes.lists,
    onRefresh: (page) => {
      setRecords((value) => (onRecord ? afterVersionCheck : afterListCheck)(value, page));
      const owed = workspaceReadOwed.current;
      if (owed?.grant === chosenGrant && owed.revision === revision) {
        workspaceReadOwed.current = null;
        retryWorkspace(value => value + 1);
      }
      if (directoryStatus === "failed") setAccessRevision(value => value + 1);
      const saved = partUpload.current;
      if (page && saved && saved.grant === chosenGrant) {
        const version = page.items.find((row) => row.bandeja_group?.draft_id === saved.part.draft_id)?.bandeja_group?.version;
        if (version != null && version >= saved.part.version) {
          setCheckedPart((checked) => checked?.grant === saved.grant && checked.part.draft_id === saved.part.draft_id
            && checked.part.receipt_id === saved.part.receipt_id && checked.part.version >= version
            ? checked : { grant: saved.grant, part: { ...saved.part, version } });
        }
      }
      if (onRecord) return;
      if (notesReadOwed.current?.grant === chosenGrant && notesReadOwed.current.revision === revision) {
        notesReadOwed.current = null;
        setNotesAttempt(value => value + 1);
      }
      // A long read outlasts the email poll; each receipt refresh asks again while an email is still moving.
      if (!emailDeliveries.refreshing && (emailDeliveries.failure && !emailDeliveries.failure.refused || emailDeliveries.items && emailDeliveriesNeedRefresh(emailDeliveries.items))) emailDeliveries.refresh();
    },
  });

  const hasNotes = useEffectEvent(() => records.notes !== null);
  useEffect(() => {
    let cancelled = false;
    if (onRecord || awaitsBusiness) return;
    notesReadOwed.current = null;
    source.captures(NOTES_PAGE, "inbox").then(
      (page) => {
        if (cancelled) return;
        setRecords((current) => ({ ...current, notes: page.items, notesFailure: null, notesTruncated: page.has_more === true }));
        reloadWaits.answered("notes", revision, true);
      },
      (error: unknown) => {
        if (cancelled) return;
        const failure = loadFailure(error);
        const kind = classifyFailure(error);
        const refused = failure.refused || kind === "session_ended" || kind === "closed" || kind === "removed" || kind === "business_closed";
        if (!refused && hasNotes()) notesReadOwed.current = { grant: chosenGrant, revision };
        setRecords((current) => ({
          ...current,
          notes: refused ? null : current.notes,
          notesFailure: refused ? { ...failure, refused: true } : failure,
          notesTruncated: !refused && current.notesTruncated,
        }));
        reloadWaits.answered("notes", revision, false);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [chosenGrant, onRecord, awaitsBusiness, revision, notesAttempt, changes.notes, source, reloadWaits]);

  const retryEmails = emailDeliveries.refresh;
  const retrySources = useCallback((sources: readonly BandejaSource[]) => {
    if (sources.includes("notes")) setNotesAttempt((value) => value + 1);
    if (sources.includes("emails")) retryEmails();
  }, [retryEmails]);

  // The screen writes the address only when the screen changes; `agree` alone answers a history step.
  useEffect(() => {
    if (bridge) writePanelToUrl(panel);
  }, [bridge, panel]);
  const panelOnScreen = useRef(panel);
  useEffect(() => { panelOnScreen.current = panel; }, [panel]);
  const panelNow = useCallback(() => panelOnScreen.current, []);

  const openPanel = useCallback(
    (next: BusinessPanelState, jump?: PanelJump) => {
      const go = () => {
        clearPendingListSearch();
        if (jump?.query !== undefined && (next.kind === "inbox" || next.kind === "transactions")) requestListSearch(next.kind, jump.query, jump.kind);
        if (jump) writePanelToUrl(next, true);
        clearTitleFocusUnless(next.kind === "receipt" ? next.receiptId : next.kind === "draft" ? next.draftId : undefined);
        setPanel(next);
        bridge?.showWorkspace();
      };
      if (panelGuard.current) panelGuard.current(next, go);
      else go();
    },
    [bridge],
  );
  // After a history step the address and the screen agree: the person's own Back or Forward moves the screen, a dialog's step never does.
  // Added once, on mount: browsers call window listeners in the order they were added, and a dialog that takes this press must still hold its entry.
  const agree = useEffectEvent((event: PopStateEvent) => {
    const shown = panelOnScreen.current;
    const named = panelFromSearch(new URLSearchParams(window.location.search));
    if (panelParams(named).toString() === panelParams(shown).toString()) return;
    const dialogStep = isProgrammaticPop(event) || openOverlayEntries().length > 0;
    if (dialogStep || panelGuard.current) writePanelToUrl(shown);
    if (!dialogStep) openPanel(named);
  });
  useEffect(() => {
    const onStep = (event: PopStateEvent) => agree(event);
    window.addEventListener("popstate", onStep);
    return () => window.removeEventListener("popstate", onStep);
  }, []);
  const followReceiptList = useCallback((receiptIds: readonly string[]) => {
    setPanel((current) => {
      if ((current.kind !== "receipt" && current.kind !== "draft") || current.reviewList?.scope !== "inbox") return current;
      return { ...current, reviewList: { scope: "inbox", receiptIds } };
    });
  }, []);

  const invoicing: InvoicingState = sampleInvoicing ? "sample" : records.workspace ? (businessInvoicingAvailable(records.workspace) ? "available" : "unavailable") : null;
  // The top bar names the screen on the page, also the list under an open record; Facturación's waits for the server's answer like its screen does.
  const { isBelowDesktop } = useResponsiveLayout();
  const screen = shownScreen(panel, isBelowDesktop);
  const headerScreen = screen === "invoicing" && !invoicingShown(invoicing) ? undefined : screen;
  // A deep link to Facturación the server does not offer lands on Inicio, never on a refusal.
  useEffect(() => {
    if (panel.kind !== "invoicing" || invoicing !== "unavailable") return;
    setPanel({ kind: "overview" });
    writePanelToUrl({ kind: "overview" });
  }, [invoicing, panel.kind]);
  // A link to an email while email receiving is off lands on the Bandeja.
  useEffect(() => {
    if (panel.kind !== "email" || emailReceiving !== false) return;
    setPanel({ kind: "inbox" });
    writePanelToUrl({ kind: "inbox" });
  }, [emailReceiving, panel.kind]);

  const actions = useBusinessActions(openIntake);

  // Exportar registros from search opens Registros and its own export dialog.
  const exportRegistros = useCallback(() => openRecordsExport(openPanel), [openPanel]);

  const visibleSettings = useVisibleBusinessSettings(chosen, {
    live: source.mode === "live", invitations: source.mode !== "live" || invitationsAvailable,
    emailAvailable: receivingChannels.email.available, person: userId, revision,
  });
  const value = useMemo<BusinessContextValue>(
    () => ({
      userId,
      source,
      records: workspaceRecords,
      invoicing,
      receivingChannels,
      spaces,
      closedSpaces,
      chosen,
      chooseBusiness,
      renamePreviewBusiness: localPreview ? renamePreviewBusiness : undefined,
      invitationsAvailable,
      visibleSettings,
      markAccessSeen,
      revision,
      reload,
      refresh,
      period,
      setPeriod,
      panel,
      panelNow,
      openPanel,
      openReceiptPart,
      savedPart,
      finishPartFollow,
      followReceiptList,
      guardPanel,
      actions,
      bridge,
      attachedReceipt,
      clearAttachedReceipt: () => setAttachedReceipt(null),
      emailRefresh,
      retrySources,
    }),
    [userId,actions, attachedReceipt, bridge, chooseBusiness, chosen, guardPanel, invoicing, receivingChannels, localPreview, renamePreviewBusiness, emailRefresh, followReceiptList, invitationsAvailable, markAccessSeen, openPanel, openReceiptPart, panel, period, panelNow, workspaceRecords, visibleSettings, reload, refresh, retrySources, revision, savedPart, finishPartFollow, setPeriod, source, spaces, closedSpaces],
  );

  // A null choice is legitimate while the directory loads, but is not a list scope.
  // Wait for the lists' first answer too: its list version must precede Todos's
  // first read. A record opened from its link answers the workspace without the lists.
  // Background directory checks retain both answers and the mounted list.
  const inboxReady = directorySpaces !== null && chosen !== null && ((records.workspaceGrant === chosenGrant && records.inbox !== null) || records.error);
  const directoryValue = useMemo<BusinessContextValue>(() => ({ ...value, directoryStatus, directoryReference, inboxReady }), [value, directoryStatus, directoryReference, inboxReady]);

  // The list on screen lends its query (wide screens with bar search); the search then starts scoped to it.
  // Actividad has no query to lend, so its scope has nothing to filter the screen by.
  const scopedList = useScopedList(screen);
  const listScope = useMemo(() => (scopedList ? { list: scopedList, apply: SEARCHABLE_LISTS[scopedList].ownQuery === false ? undefined : (query: string) => applyListSearch(scopedList, query) } : null), [scopedList]);
  const openSearchResult = useCallback((target: BusinessPanelState) => openPanel(target, { keepsBack: true }), [openPanel]);
  const filterSearchList = useCallback((list: SearchResultList, query: string, kind?: RecordSearchKind) => openPanel({ kind: list }, { keepsBack: true, query, kind }), [openPanel]);
  const businessSearch = useBusinessSearch({
    source,
    filterList: filterSearchList,
    openPanel: openSearchResult,
    actions,
    canAdd: canAddRecords(chosen),
    scope: chosen?.space_id ?? "own",
    person: userId ?? undefined,
    canExport: chosen?.permissions?.includes("export") === true,
    openExport: exportRegistros,
    listScope,
    visibleSettings,
    country: workspaceAnswer?.country,
    settingsRevision: revision,
  });

  const keyboardShortcuts = useBusinessKeyboardShortcuts({ openPanel, actions, chosen });
  // From the email link the person goes straight into that Business, and its access line is the one confirmation.
  // From the bell they stay where they are, and once the listing names the new grant the toast says that same line
  // and offers the way in. A person with no Business has nowhere to stay, so they go in too.
  const acceptedFromBell = useRef<string | null>(null);
  const acceptedInvitation = useCallback((grantId: string, via: AcceptedVia) => {
    if (via === "link" || !chosen) {
      chooseBusiness(grantId);
      reload();
      return;
    }
    acceptedFromBell.current = grantId;
    reload();
  }, [chosen, chooseBusiness, reload]);
  useEffect(() => {
    const grantId = acceptedFromBell.current;
    if (!grantId || directoryStatus !== "ready") return;
    acceptedFromBell.current = null;
    const granted = spaces?.find((space) => space.grant_id === grantId);
    if (!granted) return;
    const name = formatBusinessName(granted.name, t("business.overview.title", "My business"));
    const role = granted.business_role ? t(`workspace_setup_preview.permission_${granted.business_role}`) : "";
    showToast({ kind: "success", text: t("business.switcher.access_line", { name, role }), scope: BUSINESS_VISIT_TOAST_SCOPE, action: { label: t("business.notifications.go_to_business"), run: () => { void markAccessSeen(grantId).then(() => enterBusiness.current(grantId), () => enterBusiness.current(grantId)); } } });
  }, [directoryStatus, spaces, t, markAccessSeen]);
  const workspace = useMemo<ChatWorkspace>(() => {
    const island = (phone = false) => closedAccess ? null : <ReceiptUploadIsland key={chosenGrant} phone={phone} drawer={recordDrawer}
      queue={uploadQueue} grant={chosenGrant} panelOpen={Boolean(intakeTarget)} onOpen={target => {
        morphUploadPanel(true, () => setIntake({ target, fromIsland: true }));
      }} onOpenExport={() => { exportJob.reopen(); openPanel({ kind: "transactions" }); }} />;
    return {
      id: "business",
      conversationSurface: "business",
      initialView: "workspace",
      // The person's account sits at the top right on a desktop; the rail keeps the business and its screens.
      profileInHeader: true,
      keyboardShortcuts: closedAccess ? NO_SHORTCUTS : keyboardShortcuts,
      bottomNavigation: (shell) => !closedAccess && !noBusiness && shell.isBelowTablet ? <BusinessBottomTabs shell={shell} /> : null,
      sidebarNav: (shell) => closedAccess || noBusiness ? null : <BusinessSidebarNav shell={shell} />,
      sidebarHeader: (shell) => shell.isBelowTablet || noBusiness ? null : <BusinessSwitcher spaces={spaces} closedSpaces={closedSpaces} chosen={chosen} chosenClosed={closedChosen} collapsed={shell.sidebarCollapsed} onChoose={chooseBusiness} onOpenSettings={closedAccess ? undefined : () => openPanel({ kind: "business" })} onInvite={canInvite ? openInvitation : undefined} memberEmail={shell.memberEmail} onAddBusiness={countries.length>0&&(source.mode==="live"?Boolean(userId)&&canStartBusiness:Boolean(shell.memberEmail))?()=>setCreatingBusiness(true):undefined} />,
      sidebarMark: () => noBusiness ? null : <BusinessMark businessId={(closedChosen ?? chosen)?.space_id} name={businessTitle} />,
      sidebarFooter: (shell) => shell.isBelowTablet ? null : <BusinessSidebarFooter shell={shell} />,
      headerLeading: (shell) => shell.isBelowTablet && !noBusiness ? <BusinessSwitcher spaces={spaces} closedSpaces={closedSpaces} chosen={chosen} chosenClosed={closedChosen} collapsed onChoose={chooseBusiness} onOpenSettings={closedAccess ? undefined : () => openPanel({ kind: "business" })} onOpenActivity={closedAccess ? undefined : () => openPanel({ kind: "activity" })} onInvite={canInvite ? openInvitation : undefined} memberEmail={shell.memberEmail} onAddBusiness={countries.length>0&&(source.mode==="live"?Boolean(userId)&&canStartBusiness:Boolean(shell.memberEmail))?()=>setCreatingBusiness(true):undefined} /> : null,
      headerActions: (shell) => <>
        {noBusiness ? null : <>
          {!closedAccess && shell.isBelowTablet && shell.openSearch ? <div className="relative isolate">
            {island(true)}
            <PhoneSearchButton label={t("common.search", "Buscar")} onSearch={shell.openSearch} />
          </div> : null}
          {!shell.isBelowTablet && shell.openPersonalInvitation ? <Tooltip content={t("cuadrao_invitation.title")} side="bottom">
            <button type="button" data-testid="personal-invitation-shortcut" aria-label={t("cuadrao_invitation.title")} aria-haspopup="dialog" onClick={(event) => shell.openPersonalInvitation?.(event.currentTarget)} className="flex h-11 w-11 items-center justify-center rounded-full text-[#56635e] transition-colors hover:bg-[#e3ebe1] hover:text-[#172b26] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2f5a49] dark:text-white/70 dark:hover:bg-white/10 dark:hover:text-white dark:focus-visible:outline-[#8fcbb0]">
              <HandHeart className="h-5 w-5" aria-hidden="true" />
            </button>
          </Tooltip> : null}
          <AmountsToggle />
        </>}
        {notificationsAvailable && (localPreview || consent.accepted) ? <BusinessNotifications businessId={chosen?.space_id} businessName={chosen ? businessTitle : undefined} emailAvailable={receivingChannels.email.available} preview={localPreview} openWhenWaiting={noBusiness} onInvitationAccepted={acceptedInvitation} onAction={(tab) => openPanel({ kind: "business", tab })} onOpenHeldFiles={shell.openHeldFiles} person={userId} /> : null}
      </>,
      headerSearch: (shell) => noBusiness ? <BusinessHeader home name={shell.greetingName} /> : <BusinessHeader island={shell.isBelowTablet ? null : island()} home={shell.currentView === "workspace" && panel.kind === "overview" && !closedAccess} name={shell.greetingName} business={businessTitle} title={closedAccess ? businessTitle : shell.currentView === "workspace" ? headerScreen === "transactions" ? t("business.nav.transactions") : headerScreen === "inbox" ? t("business.inbox.title") : headerScreen === "invoicing" ? t("business.invoicing_preview.title") : undefined : undefined} screen={shell.currentView === "workspace" && !closedAccess ? headerScreen : undefined} onSearch={closedAccess ? undefined : shell.openSearch} />,
      // The screens read the bridge this render was given: the stored `bridge` arrives one commit later.
      panel: (shell) => <PanelShellProvider value={shell}>{closedAccess ? <BusinessClosedView key={chosenGrant} space={closedChosen} name={businessTitle} /> : noBusiness ? null : <BusinessPanel />}</PanelShellProvider>,
      search: businessSearch,
      onShellChange: (shell) => setBridge(shell),
    };
  }, [notificationsAvailable, noBusiness, consent.accepted, acceptedInvitation, canStartBusiness, countries, receivingChannels.email.available, keyboardShortcuts, headerScreen, panel.kind, businessSearch, uploadQueue, exportJob, chosenGrant, intakeTarget, recordDrawer, t, spaces, closedSpaces, closedAccess, closedChosen, chosen, businessTitle, chooseBusiness, openPanel, localPreview,source.mode,userId,canInvite,openInvitation]);

  return (
    <BusinessContext.Provider value={directoryValue}>
      <WorkspaceChangesContext.Provider value={announced}>
      <RecordsExportJobContext.Provider value={exportJob}>
      <ChatWorkspaceProvider value={workspace}>
        <ReportRecordDrawer.Provider value={reportDrawer}>{children}</ReportRecordDrawer.Provider>
        {creatingBusiness?<CreateBusinessPreview countries={countries} accountKey={source.mode==="live"?userId??"":"preview"} live={source.mode==="live"} onClose={()=>setCreatingBusiness(false)} onCreated={business=>{setCreatingBusiness(false);window.dispatchEvent(new Event(LOCAL_BUSINESS_EVENT));chooseBusiness(business.grant_id??business.id);reload();openPanel({kind:"overview"});showToast({kind:"success",text:t("identity.business_created",{name:formatBusinessName(business.name,t("business.overview.title","My business"))})});}}/>:null}
        {mayInvite && invitationBusiness === chosen?.space_id ? <BusinessInvitationForm onClose={() => setInvitationBusiness(null)} /> : null}
        <ReceiptIntakeDialog
          key={isPartTarget(intakeTarget) ? intakeTarget : "intake"}
          target={intakeTarget}
          focusAttention={intake?.fromIsland}
          queue={uploadQueue}
          onClose={() => {
            const close = () => {
              if (intakeTarget) uploadQueue.clearSettled(intakeTarget, chosenGrant, true);
              setIntake(null);
            };
            const hasFiles = uploadQueue.snapshot().filter(enteredIn(chosenGrant)).some(item => item.target === intakeTarget);
            if (intake?.fromIsland || hasFiles) morphUploadPanel(false, close, intake?.fromIsland);
            else close();
          }}
          onReview={(saved) => {
            setIntake(null);
            // The dossier opens on the first one and walks only this batch: "1 de N".
            if (saved.length > 0) openPanel({
              kind: "receipt",
              receiptId: saved[0].id,
              list: "inbox",
              reviewList: { scope: "batch", receiptIds: saved.map((receipt) => receipt.id) },
            });
          }}
        />
      </ChatWorkspaceProvider>
      </RecordsExportJobContext.Provider>
      </WorkspaceChangesContext.Provider>
    </BusinessContext.Provider>
  );
}

export function BusinessWorkspaceProvider(props: { source: BusinessDataSource; children: ReactNode;userId?:string|null }) {
  const [access, setAccess] = useState<WorkspaceAccess>("open");
  const [readCache] = useState(createReadCache);
  useLayoutEffect(() => clearToasts, []);
  useLayoutEffect(() => subscribeBusinessReadRefusal((_grant, kind) => {
    // A later answer from the same retired screen cannot replace its first refusal.
    setAccess(current => current === "open" ? (kind === "business_closed" ? "closed" : "removed") : current);
  }), []);
  useLayoutEffect(() => {
    if (access !== "open") {
      clearToasts();
      clearTitleFocusUnless();
      readCache.clear();
    }
  }, [access, readCache]);
  if (access === "account_refused") return <main className="flex min-h-dvh items-center justify-center p-6"><BusinessClosedNotice /></main>;
  if (access === "removed") return <RemovedMemberScreen onReturn={() => {
    window.history.replaceState(null, "", window.location.pathname);
    setChosenGrant(null);
    setAccess("open");
  }} />;
  // Changing access retires every list, open drawer and search, including their pending reads.
  return <ReadCacheContext.Provider value={readCache}><BusinessReviewShortcutsProvider><BusinessWorkspaceContent key={access} {...props} closedAccess={access === "closed"} setAccess={setAccess} /></BusinessReviewShortcutsProvider></ReadCacheContext.Provider>;
}

