"use client";

import { useTranslation } from "react-i18next";
import { MenuGlyphIcon } from "@/components/chat/MenuGlyphIcon";

export default function SidebarMenuTrigger({ onOpen }: { onOpen: () => void }) {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      onClick={onOpen}
      data-testid="chat-shell-menu-trigger"
      aria-label={t("sidebar.open", "Open sidebar")}
      aria-haspopup="dialog"
      className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition-colors hover:bg-black/5 focus-visible:outline-none focus-visible:ring-[0.125rem] focus-visible:ring-black/25 active:scale-95 dark:hover:bg-white/5 dark:focus-visible:ring-white/30"
    >
      <MenuGlyphIcon className="h-5 w-5 text-black/70 dark:text-white/70" aria-hidden="true" />
    </button>
  );
}
