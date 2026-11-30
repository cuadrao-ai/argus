"use client";

import { useRef, useState } from "react";
import { AlertCircle } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { ClosedGrantedSpace } from "@/lib/business-api";
import { businessDeadlineParts, businessLifecycleErrorKey, reopenBusinessSpace } from "@/lib/business-lifecycle-api";
import { browserAuthGeneration, requireBrowserAuthGeneration } from "@/lib/browser-auth-generation";
import { serverRequestReference } from "@/lib/failure-screen";
import { resolveLanguage } from "@/lib/language-features";
import { randomId } from "@/lib/random-id";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { primaryButtonClass } from "./business-ui";

const EXPIRED = "business.lifecycle.errors.reopen_expired";
const UNCERTAIN = businessLifecycleErrorKey(null, "reopen_uncertain");

type Reopen =
  | { kind: "idle" }
  | { kind: "reopening" }
  | { kind: "refused"; message: string; reference: string | null }
  | { kind: "expired" };

const windowEnded = (space: Pick<ClosedGrantedSpace, "reopen_until">) => Date.parse(space.reopen_until) <= Date.now();

/** The reopen deadline the server set, or that it passed: the one wording for the view and its switcher row. */
export function useClosedDeadline(space: Pick<ClosedGrantedSpace, "reopen_until">, refusedAsExpired = false): string {
  const { t, i18n } = useTranslation();
  if (refusedAsExpired || windowEnded(space)) return t(EXPIRED);
  return t("business.lifecycle.close_preview.reopen_until", { purgeDate: businessDeadlineParts(space.reopen_until, i18n.resolvedLanguage ?? resolveLanguage({})).purgeDate });
}

/** A closed Business, inside the shell: its status, its deadline, and Reabrir for the owner while the window lasts. */
export default function BusinessClosedView({ space, name }: { space: ClosedGrantedSpace | null; name: string }) {
  const { t } = useTranslation();
  const { isBelowTablet: phone } = useResponsiveLayout();
  return (
    <section data-testid="business-closed" className="w-full pb-6">
      {phone ? <h1 className="font-display text-[26px] font-medium leading-tight tracking-tight text-black dark:text-white">{name}</h1> : null}
      <div className={`max-w-[520px] ${phone ? "pt-8" : "pt-12"}`}>
        <p data-testid="business-closed-status" className="flex items-center gap-2 text-[14px] font-medium leading-5 text-[#9e2f39] dark:text-[#ec9aa0]"><span aria-hidden="true" className="h-2 w-2 rounded-full bg-current" />{t("business.lifecycle.closed_status")}</p>
        {space ? <ClosedState space={space} name={name} phone={phone} /> : null}
      </div>
    </section>
  );
}

function ClosedState({ space, name, phone }: { space: ClosedGrantedSpace; name: string; phone: boolean }) {
  const { t } = useTranslation();
  const [reopen, setReopen] = useState<Reopen>({ kind: "idle" });
  const key = useRef(randomId());
  const pending = useRef(false);
  const deadline = useClosedDeadline(space, reopen.kind === "expired");
  const owner = space.role === "owner";
  const open = owner && reopen.kind !== "expired" && !windowEnded(space);
  const run = async () => {
    if (pending.current) return;
    pending.current = true;
    setReopen({ kind: "reopening" });
    const generation = browserAuthGeneration();
    try {
      await reopenBusinessSpace({ spaceId: space.space_id, idempotencyKey: key.current });
      requireBrowserAuthGeneration(generation);
      window.location.assign("/biz");
    } catch (error) {
      if (browserAuthGeneration() !== generation) return;
      pending.current = false;
      const words = businessLifecycleErrorKey(error, "reopen_uncertain");
      // A refusal with its own words is expected; only the fallback is a fault worth a reference.
      setReopen(words === EXPIRED ? { kind: "expired" } : { kind: "refused", message: t(words), reference: words === UNCERTAIN ? serverRequestReference(error) : null });
    }
  };
  return <>
    <p data-testid="business-closed-lead" className="mt-3 text-[20px] font-medium leading-7 text-[#172b26] dark:text-white">{owner ? deadline : t("business.lifecycle.member_closed", { businessName: name })}</p>
    {open ? <>
      <p data-testid="business-closed-sub" className="mt-2 text-[15px] leading-[22px] text-[#56635e] dark:text-white/70">{t("business.lifecycle.purge_consequence")}</p>
      <div className="mt-6">
        <button type="button" className={`${primaryButtonClass} min-h-12 px-6${phone ? " w-full" : ""}`} disabled={reopen.kind === "reopening"} onClick={() => { void run(); }}>{reopen.kind === "reopening" ? t("common.loading") : t("business.lifecycle.reopen.action")}</button>
      </div>
      {reopen.kind === "refused" ? <div role="alert" className="mt-3 text-[14px] leading-[22px] text-[#9e2f39] dark:text-[#ec9aa0]">
        <p className="flex items-start gap-2"><AlertCircle aria-hidden="true" className="mt-[3px] h-4 w-4 shrink-0" /><span>{reopen.message}</span></p>
        {reopen.reference ? <div className="mt-1 pl-6"><ReferenceCode reference={reopen.reference} /></div> : null}
      </div> : null}
    </> : null}
  </>;
}
