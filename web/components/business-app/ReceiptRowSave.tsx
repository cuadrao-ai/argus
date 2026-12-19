"use client";

import { useTranslation } from "react-i18next";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { supportEmail } from "@/lib/support-email";
import { quietButtonClass } from "./business-ui";
import type { RowSave } from "./receipt-review-save";

/** The row stays open for correction. Pickers have no editor, so they offer Cancelar here. */
export default function ReceiptRowSave({ save, onRetry, onCancel }: { save?: RowSave; onRetry: () => void; onCancel?: () => void }) {
  const { t } = useTranslation();
  if (!save) return null;
  if (save.state === "saving") return <span role="status" data-testid="row-saving" className="mt-1 block text-[13px] leading-[18px] text-[#56635e] dark:text-white/70">{t("business.capture.saving", "Saving…")}</span>;
  return (
    <div role="alert" data-testid="row-save-failed" className="mt-1 space-y-1 text-[13px] leading-[18px] text-[#9e2f39] dark:text-[#ec9aa0]">
      <p>{save.message}</p>
      {save.kind === "permanent" ? <p>{t("auth.business_unavailable.body", { supportEmail })}</p> : null}
      {save.reference || onCancel ? <div className="flex flex-wrap items-center gap-x-3">
        {save.reference ? <ReferenceCode reference={save.reference} /> : null}
        {save.kind === "lost" || save.kind === "stale" ? <button type="button" className={quietButtonClass} onClick={onRetry}>{t("common.retry", "Retry")}</button> : null}
        {onCancel && save.kind !== "lost" ? <button type="button" className={quietButtonClass} onClick={onCancel}>{t("common.cancel", "Cancel")}</button> : null}
      </div> : null}
    </div>
  );
}
