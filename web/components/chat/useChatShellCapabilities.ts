"use client";

import { useCallback, useEffect } from "react";
import { hasOpenOverlay } from "@/components/layout/overlayStack";
import type { UserResponse } from "@/lib/account-types";
import { matchesKeyboardShortcut } from "@/lib/keyboard-shortcuts";

type UseChatShellCapabilitiesInput = {
  account: UserResponse | null;
  closeTransientSidebar: () => void;
  onNewChat: () => void | Promise<unknown>;
  onOpenOmnisearch: () => void;
  omnisearchShortcutEnabled: boolean;
};

export function useChatShellCapabilities({
  account,
  closeTransientSidebar,
  onNewChat,
  onOpenOmnisearch,
  omnisearchShortcutEnabled,
}: UseChatShellCapabilitiesInput) {
  const capabilities = account?.capabilities;
  const registered = account?.account_kind === "registered";
  const canManageConversation =
    capabilities?.can_manage_conversation ?? registered;
  const canSaveDecision = capabilities?.can_save_decision ?? registered;
  const canSubmitFeedback = capabilities?.can_submit_feedback ?? false;

  const requestOmnisearch = useCallback(() => {
    onOpenOmnisearch();
  }, [onOpenOmnisearch]);

  const requestNewChat = useCallback(() => {
    void onNewChat();
    closeTransientSidebar();
  }, [closeTransientSidebar, onNewChat]);

  useEffect(() => {
    if (!omnisearchShortcutEnabled) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (!matchesKeyboardShortcut("omnisearch", event)) return;
      if (hasOpenOverlay()) return;
      event.preventDefault();
      requestOmnisearch();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [omnisearchShortcutEnabled, requestOmnisearch]);

  return {
    canManageConversation,
    canSaveDecision,
    canSubmitFeedback,
    requestNewChat,
    requestOmnisearch,
  };
}
