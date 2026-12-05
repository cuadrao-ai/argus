"use client";

import { useEffect } from "react";
import { useChatWorkspace } from "@/components/chat/ChatWorkspace";
import { hasOpenOverlay } from "@/components/layout/overlayStack";
import { matchesWorkspaceShortcut, workspaceKeyboardTargetBlocked } from "@/lib/keyboard-shortcuts";

type WorkspaceCommands = {
  enabled: boolean;
  openHelp?: () => void;
  toggleSidebar?: () => void;
  openSettings?: () => void;
  openSearch?: () => void;
};

export function useWorkspaceKeyboardShortcuts({
  enabled, openHelp, toggleSidebar, openSettings, openSearch,
}: WorkspaceCommands) {
  const shortcuts = useChatWorkspace()?.keyboardShortcuts;
  useEffect(() => {
    if (!enabled || !shortcuts) return;
    function keydown(event: KeyboardEvent) {
      if (workspaceKeyboardTargetBlocked(event) || hasOpenOverlay()) return;
      const command = /Mac|iPhone|iPad|iPod/.test(navigator.userAgent);
      const shortcut = shortcuts?.find(item => matchesWorkspaceShortcut(item, event, command));
      if (!shortcut) return;
      if (shortcut.id === "keyboard_shortcuts") openHelp?.();
      else if (shortcut.id === "sidebar") toggleSidebar?.();
      else if (shortcut.id === "settings") openSettings?.();
      else if (shortcut.id === "search") openSearch?.();
      else if (!shortcut.run?.()) return;
      event.preventDefault();
    }
    document.addEventListener("keydown", keydown, true);
    return () => document.removeEventListener("keydown", keydown, true);
  }, [enabled, shortcuts, openHelp, toggleSidebar, openSettings, openSearch]);
}
