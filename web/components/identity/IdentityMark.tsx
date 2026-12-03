"use client";
import { useCallback, useMemo, useSyncExternalStore } from "react";
import { BriefcaseBusiness, UserRound } from "lucide-react";
import { useInlineIdentityImage } from "./useInlineIdentityImage";
import { initialsOf } from "@/components/ui/Avatar";
import { avatarThemeClassName, avatarThemeStyle } from "@/lib/avatar-theme";
import {
  DEFAULT_APPEARANCE,
  IDENTITY_EVENT,
  identityKey,
  identityPreviewEnabled,
  parseAppearance,
  type IdentityAppearance,
} from "@/lib/identity-appearance";
import { businessAppearanceSnapshot, businessAppearanceState, subscribeBusinessAppearance } from "@/lib/business-profile-api";
export function useIdentityAppearance(scope: string): IdentityAppearance | null {
  const businessId=scope.startsWith("business:")?scope.slice(9):null;
  const savedBusiness=useSyncExternalStore(subscribeBusinessAppearance,()=>businessId?businessAppearanceSnapshot(businessId):null,()=>null);
  const subscribe = useCallback((listener: () => void) => {
    window.addEventListener("storage", listener);
    window.addEventListener(IDENTITY_EVENT, listener);
    return () => {
      window.removeEventListener("storage", listener);
      window.removeEventListener(IDENTITY_EVENT, listener);
    };
  }, []);
  const snapshot = useCallback(() => {
    if (!identityPreviewEnabled() || !scope) return "";
    try {
      // eslint-disable-next-line no-restricted-syntax -- Bounded development-only identity storage; no production data.
      return window.localStorage.getItem(identityKey(scope)) || "";
    } catch {
      return "";
    }
  }, [scope]);
  const raw = useSyncExternalStore(subscribe, snapshot, () => "");
  const preview=useMemo(() => {
    try {
      return parseAppearance(JSON.parse(raw));
    } catch {
      return null;
    }
  }, [raw]);
  return businessId && /^[0-9a-f-]{36}$/i.test(businessId) ? savedBusiness : preview;
}
export function IdentityMark({
  appearance,
  name,
  business = false,
  size = 40,
}: {
  appearance: IdentityAppearance;
  name?: string;
  business?: boolean;
  size?: number | "fill";
}) {
  const inline = useInlineIdentityImage(appearance.kind === "image" ? appearance.rendered : null);
  const shape = business ? "rounded-mark" : "rounded-full";
  const base = `inline-flex shrink-0 items-center justify-center overflow-hidden ${shape}`;
  const neutral = "bg-black/[0.05] dark:bg-white/[0.08]";
  const fill = size === "fill";
  const box = fill ? "100%" : size;
  const half = fill ? "50%" : size / 2;
  if (appearance.kind === "image")
    return (
      <span
        aria-hidden="true"
        className={`${base} ${neutral}`}
        style={{ width: box, height: box }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {inline ? <img src={inline} alt="" className="h-full w-full object-contain" /> : !business ? initialsOf(name) : null}
      </span>
    );
  const Icon = business ? BriefcaseBusiness : UserRound;
  return (
    <span
      aria-hidden="true"
      className={`${base} ${appearance.kind === "avatar" ? avatarThemeClassName(appearance.token) : neutral}`}
      style={{
        width: box,
        height: box,
        fontSize: fill ? 20 : Math.max(14, size / 3),
        ...(appearance.kind === "avatar"
          ? avatarThemeStyle(appearance.token)
          : {}),
      }}
    >
      {appearance.kind === "avatar" && appearance.mark === "initials" ? (
        initialsOf(name)
      ) : (
        <Icon style={{ width: half, height: half }} strokeWidth={2} />
      )}
    </span>
  );
}
export function SavedIdentityMark({
  scope,
  name,
  business = false,
  size = 40,
  fallback,
}: {
  scope: string;
  name?: string;
  business?: boolean;
  size?: number;
  fallback?: React.ReactNode;
}) {
  const appearance = useIdentityAppearance(scope);
  const state=useSyncExternalStore(subscribeBusinessAppearance,()=>business&&scope.startsWith("business:")?businessAppearanceState(scope.slice(9)):null,()=>null);
  if(business&&state==="loading"&&!appearance)return <span aria-busy="true" className="inline-flex shrink-0 animate-pulse rounded-mark bg-black/5 dark:bg-white/10" style={{width:size,height:size}}/>;
  if(business&&state==="failed")return <span aria-hidden="true" className="inline-flex shrink-0 items-center justify-center rounded-mark bg-black/5 dark:bg-white/10" style={{width:size,height:size}}>-</span>;
  return !appearance && fallback ? (
    <>{fallback}</>
  ) : (
    <IdentityMark
      appearance={appearance ?? DEFAULT_APPEARANCE}
      name={name}
      business={business}
      size={size}
    />
  );
}
