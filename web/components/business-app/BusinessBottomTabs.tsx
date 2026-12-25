"use client";

import { NAV_GLYPHS, NavIcon } from "./nav-glyphs";
import { useTranslation } from "react-i18next";
import type { ChatShellBridge } from "@/components/chat/ChatWorkspace";
import { invoicingShown, useBusiness } from "./BusinessWorkspace";
import { businessScreens } from "./business-screens";
import { inboxCount } from "./inbox-count";
import { recordList } from "./record-tray";

export default function BusinessBottomTabs({ shell }: { shell: ChatShellBridge }) {
  const { t } = useTranslation();
  const { panel, openPanel, records, invoicing } = useBusiness();
  const count = inboxCount(records);
  return <nav aria-label={t("business.nav.label", "Business")} data-testid="business-bottom-tabs" className="fixed inset-x-0 bottom-0 z-30 grid auto-cols-fr grid-flow-col border-t border-black/10 bg-[var(--cuadrao-cream)] pb-[env(safe-area-inset-bottom)] dark:border-white/15 dark:bg-[#141517]">
    {businessScreens({ invoicing: invoicingShown(invoicing) }).filter((screen) => screen.phoneTab).map(({ kind: section, label }) => {
      const Glyph = NAV_GLYPHS[section];
      const selected = shell.currentView === "workspace" && (panel.kind === section || recordList(panel) === section);
      return <button key={section} type="button" aria-current={selected ? "page" : undefined} onClick={() => openPanel({ kind: section })} className={`group flex min-h-16 min-w-11 flex-col items-center justify-center gap-1 rounded-item px-1 text-[12px] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2f5a49] ${selected ? "font-medium text-[var(--cuadrao-green)] dark:text-white" : "text-black/65 dark:text-white/65"}`}><span className="relative"><NavIcon glyph={Glyph} active={selected} size={22} />{section === "inbox" && count !== null && count > 0 ? <span className="absolute -right-4 -top-2 rounded-full bg-[var(--cuadrao-green)] px-1 text-[10px] text-white">{count}</span> : null}</span><span className="max-w-full whitespace-normal break-words text-center leading-4">{t(label)}</span></button>;
    })}
  </nav>;
}
