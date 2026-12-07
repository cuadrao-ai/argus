"use client";

import type { ReactNode } from "react";
import { Lock } from "lucide-react";
import { useTranslation } from "react-i18next";

/** Negocio's tabs share one frame: the tabs, 24px, then one 50rem column at the canvas's left edge. */
export function SettingsLayout({ tabs, children }: { tabs: ReactNode; children: ReactNode }) {
  return (
    <div data-testid="settings-layout">
      <div className="mb-6">{tabs}</div>
      <div data-testid="settings-column" className="min-w-0 max-w-[50rem] @container">{children}</div>
    </div>
  );
}

/** Above a tab whose facts this person can read and cannot change. */
export function SettingsReadOnly() {
  const { t } = useTranslation();
  return (
    <p data-testid="business-read-only" className="mb-[21px] flex items-start gap-2 text-[14px] leading-[21px] text-[#56635e] dark:text-white/70">
      <Lock aria-hidden="true" className="mt-[3px] h-4 w-4 shrink-0" />
      <span>{t("business.settings.read_only")}</span>
    </p>
  );
}
