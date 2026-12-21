"use client";

import { useTranslation } from "react-i18next";
import { ToastViewport } from "@/components/business-app/foundation/ToastViewport";
import { secondaryButtonClass } from "@/components/business-app/business-ui";
import { clearToasts, showToast, type ToastInput } from "@/components/business-app/foundation/toasts";

export default function ToastPreview() {
  const { t } = useTranslation();
  const samples = [
    { kind: "success", text: t("business.intake.part_added"), scope: "toast-preview", action: { label: t("business.transactions.undo"), run() {} } },
    { kind: "info", text: t("business.email.copied") },
    { kind: "error", text: t("settings.logout_toast_error"), scope: "toast-preview", action: { label: t("common.retry"), run() {} } },
  ] satisfies ToastInput[];
  return (
    <main className="min-h-[100dvh] bg-background px-4 py-6 text-foreground">
      <div className="mx-auto flex max-w-xl flex-col gap-3">
        <h1 className="font-display text-[28px] font-medium">Toasts</h1>
        {samples.map(sample => <button key={sample.kind} type="button" data-testid={`toast-${sample.kind}`}
          onClick={() => showToast(sample)} className={`${secondaryButtonClass} w-full justify-start`}>
          {sample.kind}
        </button>)}
        <button type="button" data-testid="toast-deck-sample" className={`${secondaryButtonClass} w-full justify-start`}
          onClick={() => { clearToasts(); samples.forEach(sample => showToast(sample)); }}>3</button>
      </div>
      <ToastViewport />
    </main>
  );
}
