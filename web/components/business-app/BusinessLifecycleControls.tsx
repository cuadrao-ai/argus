"use client";

import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { businessLifecycleHref } from "@/lib/business-lifecycle-api";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { useBusinessOwnershipCopy } from "./BusinessOwnershipDeletionBlock";
import { secondaryButtonClass, dangerButtonClass } from "./business-ui";
import type { useVisibleBusinessSettings } from "./useVisibleBusinessSettings";

const blockClass = "border-t border-[#172b26]/10 py-5 dark:border-white/10";
const blockTitle = "text-[16px] font-medium leading-6 text-[#172b26] dark:text-white";
const blockHelp = "mt-[3px] max-w-[62ch] text-[14px] leading-[21px] text-[#56635e] dark:text-white/70";

/** Propiedad: Traspasar and Cerrar for the selected Business. */
export default function BusinessLifecycleControls({ settings }: { settings: ReturnType<typeof useVisibleBusinessSettings> }) {
  const { t } = useTranslation();
  const copy = useBusinessOwnershipCopy();
  const { ownership, readOwnership, rows } = settings;
  useEffect(() => { readOwnership(); }, [readOwnership]);
  if (!ownership || ownership.kind === "loading") return <p role="status" className="text-[14px]">{t("common.loading")}</p>;
  if (ownership.kind === "hidden") return null;
  if (ownership.kind === "failed") return <section><p role="alert">{t("business.lifecycle.errors.discovery")}</p>{ownership.reference ? <ReferenceCode reference={ownership.reference} /> : null}<button type="button" className={`${secondaryButtonClass} mt-3`} onClick={() => readOwnership(true)}>{t("common.retry")}</button></section>;
  const { business } = ownership;
  if (!business) return null;
  return <section data-testid="business-lifecycle-controls" aria-label={t("business.settings.tab_propiedad")}>
    <div>
      {rows.has("transfer") ? <div className={blockClass} data-testid="business-transfer-block" data-setting-row="transfer">
        <h3 className={blockTitle}>{copy.transfer}</h3>
        <p className={blockHelp}>{t("business.lifecycle.transfer.help")}</p>
        <a className={`${secondaryButtonClass} mt-4`} href={businessLifecycleHref(business.space_id, "transfer")}>{copy.transfer}</a>
      </div> : null}
      {rows.has("close") ? <div className={blockClass} data-testid="business-close-block" data-setting-row="close">
        <h3 className={blockTitle}>{copy.close}</h3>
        <p className={blockHelp}>{t("business.lifecycle.close.warning")}</p>
        <a className={`${dangerButtonClass} mt-4`} href={businessLifecycleHref(business.space_id, "close")}>{copy.close}</a>
      </div> : null}
    </div>
  </section>;
}
