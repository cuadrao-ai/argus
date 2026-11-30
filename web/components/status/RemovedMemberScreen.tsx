"use client";

import { useTranslation } from "react-i18next";

import { BrandedStatusScreen } from "@/components/status/BrandedStatusScreen";

export function RemovedMemberScreen({ onReturn }: { onReturn: () => void }) {
  const { t } = useTranslation();
  return (
    <BrandedStatusScreen
      testId="removed-member-screen"
      title={<span role="alert">{t("business.lifecycle.errors.business_unavailable")}</span>}
      actionLabel={t("auth.screen.go_to_businesses", "Go to my businesses")}
      onAction={onReturn}
    />
  );
}
