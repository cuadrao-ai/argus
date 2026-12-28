"use client";

import type { LogoutOptions } from "@/lib/account-deletion-api";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Search, User } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useChatWorkspace } from "@/components/chat/ChatWorkspace";
import type { ApiUser } from "@/lib/argus-api";
import { isKeyboardShortcutHintModifierActive, keyboardShortcutHintDisplay } from "@/lib/keyboard-shortcuts";
import { sidebarShortcutHintsVisible } from "@/lib/sidebar-shortcuts";
import type { PersonalInvitationSource } from "@/lib/personal-invitations";
import ProfileMenu, { type InvitationOpenRequest } from "./ProfileMenu";
import type { SidebarPreference } from "./ProfileSettingsPanels";
export type SidebarMode = "expanded" | "collapsed" | "hover";
import SidebarNavButton from "./SidebarNavButton";
import SidebarHeader, { type SidebarVariant } from "./SidebarHeader";

export type BusinessSidebarProps = {
  /** Whether the sidebar is expanded or collapsed */
  isOpen: boolean;
  /** Tablet icon strip stays collapsed. The mark does not expand it. */
  railLocked?: boolean;
  /** Business rail: 240px labeled or 64px icons on the cream canvas. */
  business?: boolean;
  onToggle: () => void;

  /** Sidebar behavior mode */
  mode?: SidebarMode;

  onOpenSearch: () => void;
  /** Callback when a profile setting is saved, so the shell's account copy follows */
  onProfileUpdated?: (user: ApiUser) => void;
  onLogout: (options?: LogoutOptions) => void;
  onFeedback?: (type: "bug" | "feature" | "general") => void;
  /** Sidebar preference handler */
  /** The rail's mode and setter, which Ajustes shows as Barra lateral. */
  sidebarPreference?: SidebarPreference;
  onOpenKeyboardShortcuts?: () => void;
  settingsOpenRequest?: number;
  invitationOpenRequest?: InvitationOpenRequest | null;
  invitationSource?: PersonalInvitationSource | null;
  /** Each change opens Ajustes on WhatsApp's Archivos sin negocio. */
  heldFilesRequest?: number;
  showSearch?: boolean;
  /** Keep background shortcut hints visually quiet while a foreground surface owns focus. */
  shortcutHintsSuppressed?: boolean;
  showProfileMenu?: boolean;
  /** Rail on desktop, off-canvas drawer below the mobile threshold. */
  variant?: SidebarVariant;
  /** Drawer only: the X in the sidebar header dismisses the panel. */
  onRequestClose?: () => void;
  /** The workspace navigation below Search. */
  primaryNav?: ReactNode;
  /** Rendered directly under the lockup, before any nav entry. */
  headerSlot?: ReactNode;
  /** The workspace's mark, the expand button on a closed rail. */
  headerMark?: ReactNode;
  /** The person's avatar for the header account trigger; a person icon when absent. */
  profileAvatar?: ReactNode;
  /** A workspace's actions, pinned above the profile footer. */
  footerActions?: ReactNode;
  /**
   * When set, the profile trigger and menu render into this header element
   * instead of the footer. The sidebar stays the one owner of profile state.
   */
  profileSlot?: HTMLElement | null;
};
export default function BusinessSidebar({
  isOpen,
  railLocked = false,
  business = false,
  onToggle,
  mode = "expanded",
  onOpenSearch,
  onProfileUpdated,
  onLogout,
  onFeedback,
  sidebarPreference,
  onOpenKeyboardShortcuts,
  settingsOpenRequest = 0,
  invitationOpenRequest,
  invitationSource,
  heldFilesRequest = 0,
  showSearch = false,
  shortcutHintsSuppressed = false,
  showProfileMenu = true,
  variant = "rail",
  onRequestClose,
  primaryNav = null,
  headerSlot = null,
  headerMark = null,
  profileAvatar = null,
  footerActions = null,
  profileSlot = null,
}: BusinessSidebarProps) {
  const { t } = useTranslation();
  const workspace = useChatWorkspace();
  const workspaceShortcuts = workspace?.keyboardShortcuts;
  const [isProfileMenuOpen, setIsProfileMenuOpen] = useState(false);
  const [usesCommandKey, setUsesCommandKey] = useState(false);
  const [showShortcutHints, setShowShortcutHints] = useState(false);
  const shortcutHintsVisible = sidebarShortcutHintsVisible({
    modifierHeld: showShortcutHints,
    suppressed: shortcutHintsSuppressed,
    variant,
  });
  const profileButtonRef = useRef<HTMLElement | null>(null);
  const previousSettingsOpenRequestRef = useRef(settingsOpenRequest);
  const hoverTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  const isPointerInsideSidebarRef = useRef(false);

  // ─── Hover Logic ────────────────────────────────────────────────────────────

  const handleMouseEnter = () => {
    isPointerInsideSidebarRef.current = true;
    if (railLocked || mode !== "hover") return;
    if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);

    hoverTimeoutRef.current = setTimeout(() => {
      if (!isOpen) {
        onToggle();
      }
    }, 300);
  };

  const handleMouseLeave = () => {
    isPointerInsideSidebarRef.current = false;
    if (mode !== "hover") return;
    if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);
    if (isProfileMenuOpen) return;

    hoverTimeoutRef.current = setTimeout(() => {
      if (isOpen) {
        onToggle();
      }
    }, 300);
  };

  useEffect(() => {
    return () => {
      if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);
    };
  }, []);

  useEffect(() => {
    if (
      mode === "hover" &&
      isOpen &&
      !isProfileMenuOpen &&
      !isPointerInsideSidebarRef.current
    ) {
      hoverTimeoutRef.current = setTimeout(() => {
        onToggle();
      }, 300);
    }
    return () => {
      if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);
    };
  }, [isProfileMenuOpen, isOpen, mode, onToggle]);

  useEffect(() => {
    setUsesCommandKey(
      /Mac|iPhone|iPad|iPod/.test(navigator.userAgent),
    );
  }, []);

  useEffect(() => {
    if (!isOpen) {
      setShowShortcutHints(false);
      return;
    }

    const updateShortcutHints = (event: KeyboardEvent) => {
      setShowShortcutHints(
        isKeyboardShortcutHintModifierActive(event, usesCommandKey),
      );
    };
    const hideShortcutHints = () => setShowShortcutHints(false);

    document.addEventListener("keydown", updateShortcutHints);
    document.addEventListener("keyup", updateShortcutHints);
    window.addEventListener("blur", hideShortcutHints);
    return () => {
      document.removeEventListener("keydown", updateShortcutHints);
      document.removeEventListener("keyup", updateShortcutHints);
      window.removeEventListener("blur", hideShortcutHints);
    };
  }, [isOpen, usesCommandKey]);

  useEffect(() => {
    if (settingsOpenRequest === previousSettingsOpenRequestRef.current) return;
    previousSettingsOpenRequestRef.current = settingsOpenRequest;
    setIsProfileMenuOpen(true);
  }, [settingsOpenRequest]);
  const isDrawer = variant === "drawer";
  // No rail exists in drawer mode, so its preference entry is absent, not greyed.
  const railPreference = isDrawer ? undefined : sidebarPreference;
  const businessRail = business && !isDrawer;
  // Business keeps one inset open or closed, so icons never shift sideways as the rail moves.
  const railInset = businessRail || !isOpen ? "px-[10px]" : "px-3";
  const rowVariant = businessRail ? "business" : undefined;

  return (
    <aside
      onMouseEnter={isDrawer ? undefined : handleMouseEnter}
      onMouseLeave={isDrawer ? undefined : handleMouseLeave}
      className={
        isDrawer
          ? "flex h-full w-full flex-col border-r border-black/5 bg-white dark:border-white/5 dark:bg-[#141517]"
          : businessRail
            ? `flex shrink-0 flex-col overflow-hidden border-r border-black/5 bg-[var(--cuadrao-cream)] transition-[width] duration-200 ease-out will-change-[width] motion-reduce:transition-none dark:border-white/5 ${
                isOpen ? "w-60" : "w-16"
              }`
          : `flex shrink-0 flex-col border-r border-black/5 bg-white transition-[width] duration-300 ease-in-out overflow-hidden will-change-[width] dark:border-white/5 dark:bg-[#141517] ${
              isOpen ? "w-72" : "w-14"
            }`
      }
    >
      <SidebarHeader
        variant={variant}
        isOpen={isOpen}
        railLocked={railLocked}
        business={businessRail}
        businessSlot={businessRail ? headerSlot : undefined}
        businessMark={businessRail ? headerMark : undefined}
        onToggle={onToggle}
        onRequestClose={onRequestClose}
      />

      {businessRail ? null : headerSlot}

      <div className={`flex flex-1 flex-col overflow-y-auto overflow-x-hidden ${businessRail ? `${railInset} pt-2` : "px-[6px] pb-4 pt-2"}`}>
        {/* Main Navigation */}
        {showSearch && (
          <SidebarNavButton
            icon={Search}
            label={t("common.search", "Search")}
            collapsed={!isOpen}
            variant={rowVariant}
            shortcutHint={keyboardShortcutHintDisplay("omnisearch", usesCommandKey)}
            showShortcutHint={Boolean(workspaceShortcuts) || shortcutHintsVisible}
            onClick={onOpenSearch}
            iconSize={20}
          />
        )}

        {primaryNav}
      </div>

      {footerActions ? (
        <div
          data-testid="sidebar-workspace-actions"
          className={businessRail ? `shrink-0 ${railInset}` : "border-t border-black/5 p-[6px] dark:border-white/5"}
        >
          {footerActions}
        </div>
      ) : null}

      {showProfileMenu && profileSlot
        ? createPortal(
            <>
              <ProfileMenu
                isOpen={isProfileMenuOpen}
                onClose={() => setIsProfileMenuOpen(false)}
                onLogout={onLogout}
                onFeedback={onFeedback}
                onProfileUpdated={onProfileUpdated}
                sidebarPreference={railPreference}
                onOpenKeyboardShortcuts={onOpenKeyboardShortcuts}
                anchorRef={profileButtonRef}
                sidebarCollapsed={!isOpen}
                invitationOpenRequest={invitationOpenRequest}
                invitationSource={invitationSource}
                heldFilesRequest={heldFilesRequest}
                placement="header"
              />
              <button
                ref={profileButtonRef as React.RefObject<HTMLButtonElement>}
                type="button"
                data-testid="header-profile-trigger"
                aria-label={t("common.settings")}
                aria-haspopup="menu"
                aria-expanded={isProfileMenuOpen}
                onClick={() => setIsProfileMenuOpen(!isProfileMenuOpen)}
                className={profileAvatar
                  ? "flex h-11 w-11 items-center justify-center rounded-full transition-opacity hover:opacity-85 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2f5a49]"
                  : "flex h-10 w-10 items-center justify-center rounded-full border border-black/10 bg-white text-black/70 transition-colors hover:bg-black/5 focus-visible:outline-none focus-visible:ring-[0.125rem] focus-visible:ring-black/25 dark:border-white/10 dark:bg-[#1f2225] dark:text-white/70 dark:hover:bg-white/5"}
              >
                {profileAvatar ?? <User className="h-[18px] w-[18px]" />}
              </button>
            </>,
            profileSlot,
          )
        : null}

      {/* Footer: Profile menu trigger */}
      {showProfileMenu && !profileSlot ? (
        <div className={businessRail ? `relative shrink-0 ${railInset} pb-3` : "relative border-t border-black/5 p-[6px] dark:border-white/5"}>
          <ProfileMenu
            isOpen={isProfileMenuOpen}
            onClose={() => setIsProfileMenuOpen(false)}
            onLogout={onLogout}
            onFeedback={onFeedback}
            onProfileUpdated={onProfileUpdated}
            sidebarPreference={railPreference}
            onOpenKeyboardShortcuts={onOpenKeyboardShortcuts}
            anchorRef={profileButtonRef}
            sidebarCollapsed={!isOpen}
            heldFilesRequest={heldFilesRequest}
            invitationSource={invitationSource}
            placement={variant}
          />
          <div ref={profileButtonRef as React.RefObject<HTMLDivElement>}>
            <SidebarNavButton
              icon={User}
              label={t("common.settings")}
              collapsed={!isOpen}
              variant={rowVariant}
              shortcutHint={keyboardShortcutHintDisplay(
                "open_settings",
                usesCommandKey,
              )}
              showShortcutHint={shortcutHintsVisible}
              onClick={() => setIsProfileMenuOpen(!isProfileMenuOpen)}
              iconSize={20}
            />
          </div>
        </div>
      ) : null}
    </aside>
  );
}
