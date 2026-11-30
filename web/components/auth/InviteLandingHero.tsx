"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { InviteLanding } from "@/lib/business-invite-landing";
import { AuthHero } from "./AuthHero";

const heading = "font-display text-balance text-[28px] font-medium leading-[1.2] tracking-tight text-[var(--cuadrao-green)] min-[80rem]:text-[40px]";

export function InviteLandingHero({ mode, landing }: {
  mode: "signup" | "login";
  landing: InviteLanding;
}) {
  const { t } = useTranslation();
  const [expired, setExpired] = useState(false);
  const expiresAt = landing?.state === "pending" ? Date.parse(landing.expires_at) : undefined;
  useEffect(() => {
    if (expiresAt === undefined) return;
    const timeout = window.setTimeout(() => setExpired(true), Math.max(0, expiresAt - Date.now()));
    return () => window.clearTimeout(timeout);
  }, [expiresAt]);
  if (!landing) return <AuthHero mode={mode} />;
  if (landing.state === "unavailable" || expired) return (
    <h2 className={`${heading} mb-[21px] min-[80rem]:mb-[34px]`} data-testid="auth-hero">
      {landing.state === "pending"
        ? t("auth.invite_landing.expired", { person: landing.inviter_name })
        : t("business.notifications.invitation_gone_title")}
    </h2>
  );
  return (
    <header className="mb-[21px] space-y-3 min-[80rem]:mb-[34px]">
      <h2 className={heading} data-testid="auth-hero">
        {t("auth.invite_landing.heading", {
          person: landing.inviter_name,
          business: landing.business_name,
          role: t(`workspace_setup_preview.permission_${landing.role}`),
        })}
      </h2>
      <p className="text-[16px]">{t(`auth.invite_landing.${mode}`)}</p>
    </header>
  );
}
