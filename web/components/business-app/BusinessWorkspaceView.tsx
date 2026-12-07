"use client";

import { useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { Avatar } from "@/components/ui/Avatar";
import ChatToast from "@/components/chat/ChatToast";
import { useChatToast } from "@/components/chat/useChatToast";
import FullscreenLoading from "@/components/FullscreenLoading";
import { BANNER_HEIGHT_PX, ConnectionBanner, useOnline } from "@/components/ui/ConnectionBanner";
import { useProfileUpdates } from "@/components/chat/useProfileUpdates";
import { getMe, logoutFromApi } from "@/lib/argus-api";
import { commitShellLanguage } from "@/lib/language-features";
import { activeProfilePhoto } from "@/lib/account-types";
import { profileAvatarName } from "@/lib/account-profile";
import { memoryAvailable } from "@/lib/memory-privacy";
import { WEB_APP_NAME } from "@/lib/app-brand";
import { currentAuthLoginPath } from "@/lib/landing-intent";
import type { LogoutOptions } from "@/lib/account-deletion-api";
import { leaveSession } from "@/lib/logout-flow";
import { synchronizeBusinessAccount } from "@/lib/business-grant";
import { SessionRecoveryContext } from "@/components/status/session-recovery-context";
import { useChatWorkspace, type ChatShellBridge } from "@/components/chat/ChatWorkspace";
import { WORKSPACE_BAR_PADDING_CLASS } from "@/components/chat/workspace-canvas";
import { businessShellLayout, useMobileShell, useSidebarRail } from "@/components/chat/useMobileShell";
import { sidebarOpenAfterTransientNavigation } from "@/lib/sidebar-mode-state";
import SidebarShell from "@/components/sidebar/SidebarShell";
import { BusinessWorkspaceCanvas } from "./BusinessWorkspaceCanvas";
import BusinessSidebar from "@/components/sidebar/BusinessSidebar";
import BusinessSearchPalette from "@/components/sidebar/BusinessSearchPalette";
import KeyboardShortcutsOverlay from "@/components/sidebar/KeyboardShortcutsOverlay";
import { useWorkspaceKeyboardShortcuts } from "@/components/keyboard/useWorkspaceKeyboardShortcuts";
import type { InvitationOpenRequest } from "@/components/sidebar/ProfileMenu";
import BusinessPhoneAccount from "./foundation/BusinessPhoneAccount";
import FeedbackDialog, { type SearchFeedbackContext } from "@/components/feedback/FeedbackDialog";
import SidebarMenuTrigger from "@/components/sidebar/SidebarMenuTrigger";

export default function BusinessWorkspaceView() {
  const { t, i18n } = useTranslation();
  const router = useRouter();
  const workspace = useChatWorkspace();
  const recovery = useContext(SessionRecoveryContext);
  const { toast, showToast } = useChatToast();
  useEffect(() => {
    if (recovery?.takeLogoutFailure()) {
      showToast(t("settings.logout_error", "We couldn’t sign out this browser. Try again."), "error");
    }
  }, [recovery, showToast, t]);
  const [account, setAccount] = useState<Awaited<ReturnType<typeof getMe>> | null>(null);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    document.title = WEB_APP_NAME;
    // Warm the account setting while the workspace opens.
    void memoryAvailable();
    let active = true;
    async function loadProfile() {
      const me = await getMe();
      if (!active) return;
      await commitShellLanguage(i18n, true, me?.user.language);
      if (!active) return;
      if (!me) { router.replace(currentAuthLoginPath()); return; }
      const owner = recovery?.getSnapshot();
      if (owner?.kind === "same-owner" && owner.userId !== me.user.id) {
        recovery?.recheckAfterMismatch();
        return;
      }
      setAccount(me);
      setReady(true);
    }
    void loadProfile().catch(() => { if (active) router.replace(currentAuthLoginPath()); });
    return () => { active = false; };
  }, [i18n, recovery, router]);
  const { onProfileUpdated, dismissGuideCard, greetingName } = useProfileUpdates(account, setAccount);
  const { isSidebarOpen, setIsSidebarOpen, sidebarMode, chooseSidebarMode, toggleSidebar } = useSidebarRail(workspace?.id);
  const mobileShell = useMobileShell();
  const [searchOverlayOpen, setSearchOverlayOpen] = useState(false);
  const closeDrawer = mobileShell.closeDrawer;
  const closeTransientSidebar = useCallback(() => {
    // Navigating out of the drawer always dismisses it; the rail keeps its own
    // transient rule, which depends on the user's sidebar mode.
    closeDrawer();
    setIsSidebarOpen((currentOpen) =>
      sidebarOpenAfterTransientNavigation({
        currentOpen,
        mode: sidebarMode,
      }),
    );
  }, [closeDrawer, setIsSidebarOpen, sidebarMode]);
  const layout = businessShellLayout(workspace?.id, mobileShell.isBelowTablet, mobileShell.isBelowDesktop, isSidebarOpen);
  // An app-wide problem docks a banner at the top; the bar, its fade and the page move down by it.
  const online = useOnline();
  const bannerSpace = workspace && !online ? BANNER_HEIGHT_PX : 0;
  const surfaceFade = `${layout.businessShell ? "bg-[#F7F5EE]/80" : "bg-[#f9f9f9]/80"} dark:bg-[#141517]/80`;
  // A click handler may pass its event: only a string seeds the search.
  const [searchSeed, setSearchSeed] = useState("");
  const openSearch = useCallback((query?: unknown) => { setSearchSeed(typeof query === "string" ? query : ""); setSearchOverlayOpen(true); }, []);
  const [invitationOpenRequest, setInvitationOpenRequest] = useState<InvitationOpenRequest | null>(null);
  const openPersonalInvitation = useCallback((trigger: HTMLElement) => {
    setInvitationOpenRequest((previous) => ({ id: (previous?.id ?? 0) + 1, trigger }));
  }, []);
  const [heldFilesRequest, setHeldFilesRequest] = useState(0);
  const openHeldFiles = useCallback(() => setHeldFilesRequest((previous) => previous + 1), []);
  const [profileSlot, setProfileSlot] = useState<HTMLElement | null>(null);
  const shellBridge = useMemo<ChatShellBridge>(() => ({
    currentView: "workspace", conversationId: null, isBelowTablet: mobileShell.isBelowTablet,
    sidebarCollapsed: layout.sidebarCollapsed, greetingName, memberEmail: account?.user.email,
    memberId: account?.user.id, dismissedGuideCards: account?.dismissed_guide_cards, dismissGuideCard,
    openSearch, openPersonalInvitation, openHeldFiles, showWorkspace: closeTransientSidebar,
  }), [mobileShell.isBelowTablet, layout.sidebarCollapsed, greetingName, account, dismissGuideCard,
    openSearch, openPersonalInvitation, openHeldFiles, closeTransientSidebar]);
  useEffect(() => { workspace?.onShellChange(shellBridge); }, [workspace, shellBridge]);
  const [searchFeedback, setSearchFeedback] = useState<SearchFeedbackContext>();
  const [feedback, setFeedback] = useState<"general" | "bug" | "feature" | null>(null);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [settingsOpenRequest, setSettingsOpenRequest] = useState(0);
  useEffect(() => {
    if (mobileShell.isBelowTablet) setShortcutsOpen(false);
  }, [mobileShell.isBelowTablet]);
  useWorkspaceKeyboardShortcuts({
    enabled: !mobileShell.isBelowTablet && !mobileShell.isDrawerOpen && !feedback && !searchFeedback && !searchOverlayOpen && !shortcutsOpen,
    openHelp: () => setShortcutsOpen(true),
    toggleSidebar: () => { if (!layout.railLocked) chooseSidebarMode(isSidebarOpen ? "collapsed" : "expanded"); },
    openSettings: () => setSettingsOpenRequest(n => n + 1),
    openSearch: () => setSearchOverlayOpen(true),
  });

  const onLogout = (options?: LogoutOptions) => {
    if (!recovery) return;
    void leaveSession({
      boundary: recovery, currentUserId: account?.user.id ?? null, signOut: logoutFromApi,
      clearLocalState: () => synchronizeBusinessAccount(null), navigate: href => { window.location.href = href; },
      businessBuild: true, accountDeleted: options?.accountDeleted,
    });
  };
  const profilePhoto = activeProfilePhoto(account?.user);
  const avatar = (size: 32 | 40) => <Avatar key={profilePhoto} name={profileAvatarName(account?.user)} src={profilePhoto} version={account?.user.photo_version} theme={account?.user.avatar_theme} size={size} testId={size === 40 ? "header-avatar" : undefined} />;
  const profile = { onProfileUpdated, onLogout, onFeedback: setFeedback, onOpenKeyboardShortcuts: () => setShortcutsOpen(true), settingsOpenRequest, heldFilesRequest };
  if (!ready || !workspace) return <div className="flex h-[100dvh] w-full items-center justify-center bg-background"><FullscreenLoading /></div>;
  return (
      <div data-business-nav={layout.nav} className={`relative flex h-[100dvh] w-full overflow-hidden text-black dark:bg-[#141517] dark:text-white tablet:flex-row ${layout.businessShell ? "business-foundation bg-[#F7F5EE]" : "bg-[#f9f9f9]"}`}>
      {/* ── Sidebar: rail on desktop, off-canvas drawer below the mobile threshold ── */}
      <SidebarShell
        isBelowTablet={mobileShell.isBelowTablet}
        isDrawerOpen={mobileShell.isDrawerOpen}
        onCloseDrawer={mobileShell.closeDrawer}
        label={t("common.navigation", "Navigation")}
      >
      <BusinessSidebar
        variant={mobileShell.isBelowTablet ? "drawer" : "rail"} onRequestClose={closeDrawer}
        isOpen={layout.sidebarIsOpen} railLocked={layout.railLocked} business onToggle={toggleSidebar}
        onOpenSearch={() => { closeDrawer(); setSearchOverlayOpen(true); }} {...profile}
        sidebarPreference={{ mode: sidebarMode, business: true, onSelect: chooseSidebarMode }}
        invitationOpenRequest={invitationOpenRequest} mode={sidebarMode}
        showSearch={!(workspace.headerSearch && !mobileShell.isBelowTablet)} shortcutHintsSuppressed={searchOverlayOpen}
        primaryNav={workspace.sidebarNav(shellBridge)} headerSlot={workspace.sidebarHeader?.(shellBridge)}
        headerMark={workspace.sidebarMark?.(shellBridge)} profileAvatar={avatar(40)}
        footerActions={workspace.sidebarFooter(shellBridge)} profileSlot={!mobileShell.isBelowTablet ? profileSlot : undefined}
      />
      </SidebarShell>
      {shortcutsOpen && <KeyboardShortcutsOverlay onClose={() => setShortcutsOpen(false)} />}
      {searchOverlayOpen && workspace.search && <BusinessSearchPalette search={workspace.search} initialQuery={searchSeed} onFeedback={setSearchFeedback} onClose={() => setSearchOverlayOpen(false)} />}
      <section style={{ "--cuadrao-banner-space": `${bannerSpace}px` } as React.CSSProperties} className={`relative z-10 flex h-full flex-1 flex-col overflow-hidden dark:bg-[#141517] ${layout.businessShell ? "bg-[#F7F5EE]" : "bg-[#f9f9f9]"}`}>
        {bannerSpace ? <ConnectionBanner /> : null}
          <div data-testid="header-fade" className={`workspace-bar-fade pointer-events-none absolute inset-x-0 top-[var(--cuadrao-banner-space,0px)] z-[40] h-32 tablet:h-[calc(var(--workspace-bar,5rem)+2rem)] backdrop-blur-[0.8px] [mask-image:linear-gradient(to_bottom,black_48%,transparent_100%)] ${surfaceFade}`} />
          <header data-workspace-bar={workspace?.headerSearch ? "" : undefined} className={`absolute inset-x-0 top-[var(--cuadrao-banner-space,0px)] z-[50] flex h-20 tablet:h-[var(--workspace-bar,5rem)] items-center tablet:[align-items:var(--workspace-bar-align,center)] tablet:pt-[var(--workspace-bar-inset,0px)] justify-between gap-2 px-4 pointer-events-none tablet:gap-4 ${workspace?.headerSearch ? WORKSPACE_BAR_PADDING_CLASS : "tablet:px-8"}`}>
            {mobileShell.isBelowTablet && (
              <div className="pointer-events-auto shrink-0">
                {workspace.headerLeading?.(shellBridge) ?? <SidebarMenuTrigger onOpen={mobileShell.openDrawer} />}
              </div>
            )}
            {!mobileShell.isBelowTablet && <div className="pointer-events-auto min-w-0 flex-1">{workspace.headerSearch?.(shellBridge)}</div>}
            <div className="ml-auto flex shrink-0 justify-end pointer-events-auto items-center gap-2">
              {workspace.headerActions(shellBridge)}
              {layout.businessPhone && <BusinessPhoneAccount avatar={avatar(32)} {...profile} />}
              {!mobileShell.isBelowTablet && <div ref={setProfileSlot} className="relative" />}
            </div>
          </header>
        <BusinessWorkspaceCanvas phone={mobileShell.isBelowTablet}>{workspace.panel(shellBridge)}</BusinessWorkspaceCanvas>
        <ChatToast message={toast?.message ?? null} variant={toast?.variant} action={toast?.action} />
      </section>
      <FeedbackDialog isOpen={feedback !== null || searchFeedback !== undefined} onClose={() => { setFeedback(null); setSearchFeedback(undefined); }} type={feedback ?? "general"} search={searchFeedback} context={{ surface: "sidebar" }} />
      {workspace.bottomNavigation?.(shellBridge)}
    </div>
  );
}
