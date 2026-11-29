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
import { SURFACE_CARD } from "./foundation/surfaces";

type Listing = { kind: "loading" } | { kind: "hidden" } | { kind: "failed"; reference: string | null } | { kind: "ready"; open: OwnedBusiness[] };

/** Transferir and Cerrar for the Businesses the person owns; a closed Business is BusinessClosedView's. */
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
  if (listed.kind === "failed") return <section className={SURFACE_CARD}><p role="alert">{t("business.lifecycle.errors.discovery")}</p>{listed.reference ? <ReferenceCode reference={listed.reference} /> : null}<button type="button" className={`${secondaryButtonClass} mt-3`} onClick={() => setAttempt(value => value + 1)}>{t("common.retry")}</button></section>;
  const open = listed.open.filter(business => !spaceId || business.space_id === spaceId);
  if (!open.length) return null;
  return <section data-testid="business-lifecycle-controls" className={SURFACE_CARD}>
    <h2 className="font-display text-[17px] font-medium">{t("business.lifecycle.owner_title")}</h2>
    {open.map(business => <div key={business.space_id} className="mt-5 space-y-3">
      {!spaceId ? <p className="break-words text-[15px] font-medium">{formatBusinessName(business.name, t("business.overview.title", "My business"))}</p> : null}
      <div className="flex flex-wrap gap-3">{business.has_other_owner ? null : <a className={secondaryButtonClass} href={businessLifecycleHref(business.space_id, "transfer")}>{copy.transfer}</a>}<a className={dangerButtonClass} href={businessLifecycleHref(business.space_id, "close")}>{copy.close}</a></div>
    </div>)}
  </section>;
}
