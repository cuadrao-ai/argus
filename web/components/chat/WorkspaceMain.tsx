"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import ChatInput from "./ChatInput";
import { WORKSPACE_CANVAS_CLASS } from "./workspace-canvas";
import type {
  ChatShellBridge,
  ChatShellView,
  ChatWorkspace,
} from "./ChatWorkspace";
import type { ChatMention } from "./types";

type ShellBridgeInput = {
  workspace: ChatWorkspace | null;
  currentView: ChatShellView;
  conversationId: string | null;
  isBelowTablet: boolean;
  sidebarCollapsed: boolean;
  greetingName: string | null;
  memberEmail?: string | null;
  memberId?: string | null;
  dismissedGuideCards?: ChatShellBridge["dismissedGuideCards"];
  dismissGuideCard?: ChatShellBridge["dismissGuideCard"];
  openSearch?: (query?: string) => void;
  openPersonalInvitation?: (trigger: HTMLElement) => void;
  openHeldFiles?: () => void;
  resetToEmptyChatSurface: (conversationId?: string | null, view?: ChatShellView) => void;
  closeTransientSidebar: () => void;
};

export type ShellBridgeWithSlots = {
  bridge: ChatShellBridge;
  profileSlot: HTMLElement | null;
  setProfileSlot: (element: HTMLElement | null) => void;
};

export function useChatShellBridge({
  workspace,
  currentView,
  conversationId,
  isBelowTablet,
  sidebarCollapsed,
  greetingName,
  memberEmail,
  memberId,
  dismissedGuideCards,
  dismissGuideCard,
  openSearch,
  openPersonalInvitation,
  openHeldFiles,
  resetToEmptyChatSurface,
  closeTransientSidebar,
}: ShellBridgeInput): ShellBridgeWithSlots {
  const [profileSlot, setProfileSlot] = useState<HTMLElement | null>(null);
  const [preparedQuestion, setPreparedQuestion] = useState<string | null>(null);
  const bridge = useMemo<ChatShellBridge>(
    () => ({
      currentView,
      conversationId,
      isBelowTablet,
      sidebarCollapsed,
      greetingName,
      memberEmail,
      memberId,
      dismissedGuideCards,
      dismissGuideCard,
      openSearch,
      openPersonalInvitation,
      openHeldFiles,
      showWorkspace: () => {
        resetToEmptyChatSurface(null, "workspace");
        closeTransientSidebar();
      },
      newChat: () => {
        resetToEmptyChatSurface();
        closeTransientSidebar();
      },
      prepareQuestion: (text: string) => {
        resetToEmptyChatSurface();
        setPreparedQuestion(text);
        closeTransientSidebar();
      },
    }),
    [
      closeTransientSidebar,
      conversationId,
      currentView,
      greetingName,
      memberEmail,
      memberId,
      dismissedGuideCards,
      dismissGuideCard,
      isBelowTablet,
      openSearch,
      openPersonalInvitation,
      openHeldFiles,
      resetToEmptyChatSurface,
      sidebarCollapsed,
    ],
  );
  useEffect(() => {
    workspace?.onShellChange(bridge);
  }, [bridge, workspace]);
  useEffect(() => {
    if (preparedQuestion === null || !workspace) return;
    workspace.composer(bridge).replaceDraft(preparedQuestion);
    setPreparedQuestion(null);
  }, [bridge, preparedQuestion, workspace]);
  return { bridge, profileSlot, setProfileSlot };
}

export function workspaceComposerProps(
  workspace: ChatWorkspace | null,
  bridge: ChatShellBridge,
) {
  if (!workspace) return {};
  const { leadingControl, draftText, onDraftChange, placeholder, onSent } = workspace.composer(bridge);
  return { leadingControl, draftText, onDraftChange, placeholder, onSent };
}

type WorkspaceMainProps = {
  workspace: ChatWorkspace;
  bridge: ChatShellBridge;
  composerNotice?: ReactNode;
  disabled: boolean;
  onToast: (message: string) => void;
  onSend: (
    text: string,
    mentions?: ChatMention[],
  ) => void | boolean | Promise<void | boolean>;
  setCurrentView: (view: ChatShellView) => void;
};

/** The main area while a workspace panel is showing, composer included. */
export function WorkspaceMain({
  workspace,
  bridge,
  composerNotice,
  disabled,
  onToast,
  onSend,
  setCurrentView,
}: WorkspaceMainProps) {
  const composer = workspace.composer(bridge);
  const hasComposer = workspace.chatAvailable && workspace.panelHasComposer;
  // The conversation opens while the send is admitted; a refused send comes
  // back to the panel with its text.
  const send = async (text: string, mentions?: ChatMention[]) => {
    composer.onDraftChange("");
    setCurrentView("chat");
    const accepted = await onSend(text, mentions);
    if (accepted === false) {
      setCurrentView("workspace");
      composer.replaceDraft(text);
    }
    return accepted;
  };
  return (
    <div className="relative flex h-[100dvh] w-full flex-col" style={workspace.bottomNavigation && bridge.isBelowTablet ? { height: "calc(100dvh - 64px - env(safe-area-inset-bottom))" } : undefined}>
      <div
        data-testid="workspace-panel-region"
        className="argus-scrollbar flex-1 overflow-y-auto overscroll-y-contain px-4 pt-[calc(6rem+var(--cuadrao-banner-space,0px))] tablet:px-8 tablet:pt-[calc(var(--workspace-bar,5rem)+2rem+var(--cuadrao-banner-space,0px))]"
        style={{ paddingBottom: hasComposer ? 190 : 48 }}
      >
        <div data-testid="workspace-canvas" data-workspace-canvas="" className={WORKSPACE_CANVAS_CLASS}>{workspace.panel(bridge)}</div>
      </div>
      {hasComposer ? (
        <>
          <div className={`pointer-events-none absolute inset-x-0 bottom-0 z-10 h-40 backdrop-blur-[0.8px] [mask-image:linear-gradient(to_top,black_50%,transparent_100%)] dark:bg-[#141517]/80 ${workspace.id === "business" ? "bg-[var(--cuadrao-cream)]/80" : "bg-[#f9f9f9]/80"}`} />
          <div className="pointer-events-none absolute inset-x-0 bottom-6 z-20 px-4 tablet:px-8">
            {/* Centred in the canvas, not in the main area. */}
            <div className={WORKSPACE_CANVAS_CLASS}><div className="pointer-events-auto mx-auto max-w-3xl">
              {composerNotice}
              <ChatInput
                key={composer.draftKey}
                onSend={send}
                disabled={disabled}
                placeholder={composer.placeholder}
                onToast={onToast}
                leadingControl={composer.leadingControl}
                draftText={composer.draftText}
                onDraftChange={composer.onDraftChange}
                onSent={composer.onSent}
              />
            </div></div>
          </div>
        </>
      ) : null}
    </div>
  );
}
