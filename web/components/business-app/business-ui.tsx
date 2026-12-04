"use client";

import { useContext, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { BusinessContext } from "./BusinessWorkspace";
import { FOCUS_RING, dangerHoverLook } from "./foundation/presentation";

export const cardClass =
  "rounded-surface border border-black/[0.06] bg-white p-5 dark:border-white/[0.06] dark:bg-[#1f2225]";
/**
 * The one owner of button looks (Lucas, October 21, 2026). Four levels, never a fifth:
 * primary is the screen's one main action in Cuadrao green; secondary is an outlined
 * alternative such as Listo or Volver; quiet is a green text action inside content;
 * danger is the red confirm of a delete. All are fully round with a 44px target.
 * Secondary and both reds darken while pressed (#1495, Ajustes · Cuenta estados).
 */
const pillLook = `inline-flex items-center justify-center gap-2 rounded-full font-medium transition-[opacity,background-color] hover:opacity-90 ${FOCUS_RING} disabled:opacity-40`;
export const pillButtonClass = `${pillLook} min-h-11 px-5 text-[16px]`;
/**
 * The compact size for an action inside a dense row (#2587): 36px to the eye, with 4px of invisible reach above and
 * below keeping the 44px target. Busy callers set aria-busy and aria-disabled, never disabled, so focus stays.
 * The two `!` outrank unlayered globals: the phone sheet's 44px min-height and the not-allowed cursor of aria-disabled.
 */
const compactPillLook = `${pillLook} relative h-9 min-h-0! whitespace-nowrap px-4 text-[14px] leading-5 after:absolute after:inset-x-0 after:-inset-y-1 aria-busy:cursor-wait! aria-busy:opacity-100`;

const primaryLook = "bg-[var(--cuadrao-green)] text-[var(--cuadrao-cream)]";
const secondaryLook = "border border-[#7d8a84]/60 bg-white text-[#172b26] hover:bg-[#F7F5EE] hover:opacity-100 active:bg-[#EFEDE6] dark:border-white/20 dark:bg-[#1f2225] dark:text-white dark:hover:bg-white/[0.06] dark:active:bg-white/10";
export const primaryButtonClass = `${pillButtonClass} ${primaryLook}`;
export const secondaryButtonClass = `${pillButtonClass} ${secondaryLook}`;
export const compactPrimaryButtonClass = `${compactPillLook} ${primaryLook}`;
export const compactSecondaryButtonClass = `${compactPillLook} ${secondaryLook}`;
export const quietButtonClass = `inline-flex min-h-11 items-center gap-1.5 rounded-full px-1 text-[16px] font-medium text-[var(--cuadrao-green)] underline-offset-4 hover:underline ${FOCUS_RING} disabled:opacity-40`;
export const trashButtonClass = "flex h-11 w-11 shrink-0 items-center justify-center rounded-item text-black/55 hover:bg-black/5 focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-40 dark:text-white/65 dark:hover:bg-white/5";
const dangerLook = `border border-[#9e2f39]/40 bg-white text-[#9e2f39] ${dangerHoverLook} hover:opacity-100 active:bg-[#9e2f39]/[0.08] active:opacity-100 dark:border-[#ec9aa0]/40 dark:bg-[#1f2225] dark:text-[#ec9aa0] dark:active:bg-[#ec9aa0]/[0.12]`;
/** A destructive action: red, and always behind a confirmation. */
export const dangerButtonClass = `${pillButtonClass} ${dangerLook}`;
/** The red action as a 44px circle holding only its icon. It carries no pill padding, because an appended px-0 loses to the pill's px-5 in the stylesheet and squeezes the icon to 2px. */
export const dangerIconButtonClass = `${pillLook} size-11 shrink-0 ${dangerLook}`;
export const dangerConfirmButtonClass = `${pillButtonClass} bg-[#9e2f39] text-white active:bg-[#85262f] active:opacity-100 dark:bg-[#ec9aa0] dark:text-[#172b26] dark:active:bg-[#e0868d]`;

export function PanelHeading({ title, subtitle, action }: { title: string; subtitle?: string; action?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h2 className="font-display text-[26px] font-medium tracking-tight text-black dark:text-white">{title}</h2>
        {subtitle ? <p className="mt-1 text-[14px] text-black/55 dark:text-white/55">{subtitle}</p> : null}
      </div>
      {action}
    </div>
  );
}

export function useCategoryLabel() {
  const { t } = useTranslation();
  return (id: string | null) =>
    id
      ? t(`business.category.${id}`, {
          defaultValue: {
            other: "Other",
            groceries: "Groceries",
            dining: "Dining",
            transport: "Transport",
            housing: "Housing",
            health: "Health",
            shopping: "Shopping",
            interest_fees: "Interest and fees",
          }[id] ?? id,
        })
      : t("business.category.none", "No category");
}

export function LoadingRows({ rows = 3, layout = "rows" }: { rows?: number; layout?: "rows" | "overview" }) {
  const { t } = useTranslation();
  const line = "rounded-mark bg-black/[0.06] dark:bg-white/[0.08]";
  const pulse = "animate-pulse motion-reduce:animate-none";
  const fields = Array.from({ length: rows }, (_, index) => (
    <div key={index} className={layout === "overview" ? `${cardClass} min-h-40 space-y-4` : "flex min-h-20 items-center gap-3 px-3 py-3"}>
      {layout === "rows" ? <div className={`${line} h-11 w-11 shrink-0 rounded-item`} /> : null}
      <div className="min-w-0 flex-1 space-y-3">
        <div className={`${line} h-3 w-2/5`} />
        <div className={`${line} ${layout === "overview" ? "h-7 w-3/5" : "h-4 w-3/4"}`} />
      </div>
      {layout === "rows" ? <div className={`${line} h-4 w-16 shrink-0`} /> : null}
    </div>
  ));
  return (
    <div role="status" aria-label={t("common.loading", "Loading")} data-testid="business-loading" data-layout={layout}>
      <div aria-hidden="true" className={pulse}>
        <div className={layout === "overview" ? "grid gap-3 tablet:grid-cols-2" : `${cardClass} divide-y divide-black/[0.05] p-2 dark:divide-white/[0.05]`}>{fields}</div>
      </div>
    </div>
  );
}

/** Where a source arrived from, by its channel; WhatsApp keeps its name, the rest have a word. */
export function useChannelLabel() {
  const { t } = useTranslation();
  return (channel: "web" | "whatsapp" | "email" | string) =>
    channel === "note" ? t("business.reception_preview.source_note")
      : channel === "whatsapp" ? "WhatsApp" : channel === "email" ? t("business.dossier.email", "Email") : t("business.dossier.web");
}

/** The person may add receipts and notes to the Business they are in: the server's prepare capability, the owner's included. */
export function canAddRecords(chosen: { capabilities: readonly string[] } | null | undefined): boolean {
  return Boolean(chosen?.capabilities.includes("prepare"));
}

/** Who may configure the Business (its name, details, access, reception and setup): the server's `manage` permission. */
export function canManageBusiness(chosen: { permissions?: readonly string[] } | null | undefined): boolean {
  return Boolean(chosen?.permissions?.includes("manage"));
}

/** The owner is looking: their own Business, not a client's opened through a grant. */
export function useOwnerView(): boolean {
  const business = useContext(BusinessContext);
  return !business?.chosen || business.chosen.role === "owner";
}

/** A record stated to have no comprobante fiscal: out of the 606 and 607. A missing NCF is not a mark: Estado says it. */
export function recordFiscalMark(record: { sin_comprobante?: boolean }): "sin_comprobante" | null {
  return record.sin_comprobante ? "sin_comprobante" : null;
}

/** A short announcement with one way back, for a change the person can undo. */
