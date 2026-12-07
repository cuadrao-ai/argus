"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { businessLifecycleHref, getOwnedBusinessSpaces, type OwnedBusiness } from "@/lib/business-lifecycle-api";
import { browserAuthGeneration, requireBrowserAuthGeneration } from "@/lib/browser-auth-generation";
import { serverRequestReference } from "@/lib/failure-screen";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { useBusinessOwnershipCopy } from "./BusinessOwnershipDeletionBlock";
import { secondaryButtonClass, dangerButtonClass } from "./business-ui";
import { formatBusinessName } from "./business-format";

type Listing = { kind: "loading" } | { kind: "hidden" } | { kind: "failed"; reference: string | null } | { kind: "ready"; open: OwnedBusiness[] };

const blockClass = "border-t border-[#172b26]/10 py-5 dark:border-white/10";
const blockTitle = "text-[16px] font-medium leading-6 text-[#172b26] dark:text-white";
const blockHelp = "mt-[3px] max-w-[62ch] text-[14px] leading-[21px] text-[#56635e] dark:text-white/70";

/** Propiedad: Traspasar and Cerrar for the Businesses the person owns. A closed Business is BusinessClosedView's. */
export default function BusinessLifecycleControls({ spaceId }: { spaceId?: string } = {}) {
  const { t } = useTranslation();
  const copy = useBusinessOwnershipCopy();
  const [listed, setListed] = useState<Listing>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const generation = browserAuthGeneration();
    setListed({ kind: "loading" });
    void getOwnedBusinessSpaces(controller.signal).then(open => {
      requireBrowserAuthGeneration(generation);
      if (!controller.signal.aborted) setListed({ kind: "ready", open });
    }).catch(error => {
      if (controller.signal.aborted) return;
      const hidden = typeof error === "object" && error !== null && "code" in error && error.code === "business_unavailable";
      setListed(hidden ? { kind: "hidden" } : { kind: "failed", reference: serverRequestReference(error) });
    });
    return () => controller.abort();
  }, [attempt]);
  if (listed.kind === "hidden") return null;
  if (listed.kind === "loading") return <p role="status" className="text-[14px]">{t("common.loading")}</p>;
  if (listed.kind === "failed") return <section><p role="alert">{t("business.lifecycle.errors.discovery")}</p>{listed.reference ? <ReferenceCode reference={listed.reference} /> : null}<button type="button" className={`${secondaryButtonClass} mt-3`} onClick={() => setAttempt(value => value + 1)}>{t("common.retry")}</button></section>;
  const open = listed.open.filter(business => !spaceId || business.space_id === spaceId);
  if (!open.length) return null;
  return <section data-testid="business-lifecycle-controls" aria-label={t("business.settings.tab_propiedad")}>
    {open.map(business => <div key={business.space_id}>
      {!spaceId ? <p className="break-words pb-3 text-[15px] font-medium">{formatBusinessName(business.name, t("business.overview.title", "My business"))}</p> : null}
      {/* A Business with another owner has nobody to hand it to: the server says so. */}
      {business.has_other_owner ? null : <div className={blockClass} data-testid="business-transfer-block" data-setting-row="transfer">
        <h3 className={blockTitle}>{copy.transfer}</h3>
        <p className={blockHelp}>{t("business.lifecycle.transfer.help")}</p>
        <a className={`${secondaryButtonClass} mt-4`} href={businessLifecycleHref(business.space_id, "transfer")}>{copy.transfer}</a>
      </div>}
      <div className={blockClass} data-testid="business-close-block" data-setting-row="close">
        <h3 className={blockTitle}>{copy.close}</h3>
        <p className={blockHelp}>{t("business.lifecycle.close.warning")}</p>
        <a className={`${dangerButtonClass} mt-4`} href={businessLifecycleHref(business.space_id, "close")}>{copy.close}</a>
      </div>
    </div>)}
  </section>;
}
