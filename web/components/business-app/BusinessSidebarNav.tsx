"use client";

import { useEffect, useState, type ReactNode } from "react";
import { isKeyboardShortcutHintModifierActive, isWorkspaceTypingTarget, workspaceShortcutKeys } from "@/lib/keyboard-shortcuts";
import { NAV_GLYPHS, navGlyph } from "./nav-glyphs";
import { useTranslation } from "react-i18next";
import SidebarNavButton from "@/components/sidebar/SidebarNavButton";
import { CuadraoMark } from "@/components/CuadraoMark";
import { useChatWorkspace, type ChatShellBridge } from "@/components/chat/ChatWorkspace";
import { invoicingShown, useBusiness, type BusinessPanelState } from "./BusinessWorkspace";
import { inboxCount as countInbox, porIgualarCount } from "./inbox-count";
import { useIgualarEnabled } from "./transacciones/transacciones-gate";
import { businessScreens } from "./business-screens";
import { recordList } from "./record-tray";
import { SidebarSetup } from "./inicio/HomeSetup";

export default function BusinessSidebarNav({ shell }: { shell: ChatShellBridge }) {
  const { t } = useTranslation();
  const [command, setCommand] = useState(false);
  useEffect(() => { setCommand(/Mac|iPhone|iPad|iPod/.test(navigator.userAgent)); }, []);
  const shortcuts = useChatWorkspace()?.keyboardShortcuts;
  const [modifierHeld, setModifierHeld] = useState(false);
  const [typing, setTyping] = useState(false);
  useEffect(() => {
    const update = (event: KeyboardEvent) => {
      setTyping(isWorkspaceTypingTarget(event.target));
      setModifierHeld(isKeyboardShortcutHintModifierActive(event, command));
    };
    const focus = () => {
      setTyping(isWorkspaceTypingTarget(document.activeElement));
    };
    const hide = () => setModifierHeld(false);
    document.addEventListener("keydown", update);
    document.addEventListener("keyup", update);
    document.addEventListener("focusin", focus);
    document.addEventListener("focusout", focus);
    window.addEventListener("blur", hide);
    focus();
    return () => {
      document.removeEventListener("keydown", update);
      document.removeEventListener("keyup", update);
      document.removeEventListener("focusin", focus);
      document.removeEventListener("focusout", focus);
      window.removeEventListener("blur", hide);
    };
  }, [command]);
  const hint = (id: string) => {
    const shortcut = shortcuts?.find((item) => item.id === id);
    const show = modifierHeld && !typing && !shell.isBelowTablet;
    return {
      shortcutHint: shortcut ? workspaceShortcutKeys(shortcut, command).join(command ? "" : "+") : undefined,
      showShortcutHint: show,
      shortcutOnInteraction: !show && !typing && !shell.isBelowTablet,
    };
  };
  const { panel, openPanel, records, invoicing } = useBusiness();
  const inboxCount = countInbox(records);
  // Only beside the screen that lists them: with igualar off here, Transacciones shows no Por igualar.
  const igualarCount = useIgualarEnabled() ? porIgualarCount(records) : null;
  const isActive = (kind: BusinessPanelState["kind"]) =>
    shell.currentView === "workspace" &&
    (panel.kind === kind || recordList(panel) === kind);
  const count = (value: number | null, testId = "business-inbox-count") =>
    value !== null && value > 0 && !shell.sidebarCollapsed ? (
      <span data-testid={testId} className="rounded-mark bg-black/5 px-2 py-0.5 text-[14px] tabular-nums text-black/60 dark:bg-white/10 dark:text-white/60">
        {value}
      </span>
    ) : null;
  const trailing: Partial<Record<BusinessPanelState["kind"], ReactNode>> = {
    inbox: count(inboxCount),
    transactions: count(igualarCount, "business-igualar-count"),
  };
  const presentation = records.receiptActivity?.presentation;
  const receiptActivity = presentation === "working" ? "working" : presentation === "unread" ? "new_activity" : "none";

  return (
    <nav
      aria-label={t("business.nav.label", "Business")}
      data-testid="business-sidebar-nav"
      className="flex flex-col"
    >
      {businessScreens({ invoicing: invoicingShown(invoicing) }).map(({ kind, label }) => (
        <SidebarNavButton
          key={kind}
          glyph={navGlyph(NAV_GLYPHS[kind])}
          label={t(label)}
          active={isActive(kind)}
          {...hint(kind)}
          collapsed={shell.sidebarCollapsed}
          onClick={() => openPanel({ kind })}
          trailing={trailing[kind]}
          activityPresentation={kind === "inbox" ? receiptActivity : "none"}
          iconSize={20}
          variant="business"
        />
      ))}
    </nav>
  );
}

/** The foot of the rail: the product's own mark, quiet, so the business above stays the one name that reads first. */
export function BusinessSidebarFooter({ shell }: { shell: ChatShellBridge }) {
  return (
    <>
      {/* Configurar negocio, while the server says a required step is open, just above the mark. */}
      <SidebarSetup collapsed={shell.sidebarCollapsed} />
      {/* The mark keeps one place, centred on the closed rail; the word fades and the rail's width clips it. */}
      <div data-testid="sidebar-brand" className="flex items-center gap-2 overflow-hidden pb-3 pl-3 pt-2">
        <CuadraoMark size={20} className="h-5 w-5 shrink-0 opacity-70" />
        <span aria-hidden={shell.sidebarCollapsed || undefined} className={`whitespace-nowrap font-display text-[15px] font-medium tracking-tight text-[#56635e] transition-opacity duration-150 ease-out motion-reduce:transition-none dark:text-white/60 ${shell.sidebarCollapsed ? "opacity-0" : "opacity-100"}`}>cuadrao</span>
      </div>
    </>
  );
}
