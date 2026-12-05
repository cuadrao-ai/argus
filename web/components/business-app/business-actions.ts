"use client";

import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Plus, type LucideIcon } from "lucide-react";
import type { IntakeTarget } from "./ReceiptIntakeDialog";

export type BusinessActionId = "upload_receipt";
export type BusinessAction = Readonly<{
  id: BusinessActionId;
  label: string;
  icon: LucideIcon;
  run: () => void;
}>;
export type BusinessActions = Readonly<{ create: readonly BusinessAction[] }>;

export function useBusinessActions(openIntake: (target: IntakeTarget) => void): BusinessActions {
  const { t } = useTranslation();
  return useMemo(() => ({
    create: [{ id: "upload_receipt", label: t("business.actions.add", "Add"), icon: Plus, run: () => openIntake("inbox") }],
  }), [openIntake, t]);
}
