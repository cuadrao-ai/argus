"use client";

import { useCallback, useMemo, useRef, useState } from "react";
import type { GrantedSpace } from "@/lib/business-api";
import { getOwnedBusinessSpaces, type OwnedBusiness } from "@/lib/business-lifecycle-api";
import { browserAuthGeneration, requireBrowserAuthGeneration } from "@/lib/browser-auth-generation";
import { businessLifecycleControlsEnabled } from "@/lib/private-alpha-flags";
import { serverRequestReference } from "@/lib/failure-screen";
import { BUSINESS_SETTING_ROWS, BUSINESS_TAB_LABELS, type BusinessSetting, type BusinessTab } from "./business-settings-navigation";
import { canManageBusiness } from "./business-ui";

type Ownership = { kind: "loading" } | { kind: "hidden" } | { kind: "failed"; reference: string | null } | { kind: "ready"; business: OwnedBusiness | null };

function settingsRows({ canManage, invitations, emailAvailable, canClose, canTransfer }: {
  canManage: boolean; invitations: boolean; emailAvailable: boolean; canClose: boolean; canTransfer: boolean;
}) {
  return new Set((Object.keys(BUSINESS_SETTING_ROWS) as BusinessSetting[]).filter(id => {
    const row = BUSINESS_SETTING_ROWS[id];
    switch ("show" in row ? row.show : null) {
      case "manage": return canManage;
      case "invite": return canManage && invitations;
      case "email": return emailAvailable;
      case "emailManage": return emailAvailable && canManage;
      case "transfer": return canClose && canTransfer;
      case "ownership": return canClose;
      default: return true;
    }
  }));
}

export function isolatedSettingRows(chosen: GrantedSpace | null, invitations = false) {
  return settingsRows({ canManage: canManageBusiness(chosen), invitations, emailAvailable: false, canClose: false, canTransfer: false });
}

/** Visibility comes from the current grant and the facts returned for that Business, not its named role. */
export function useVisibleBusinessSettings(chosen: GrantedSpace | null, options: {
  live: boolean; invitations: boolean; emailAvailable: boolean; person?: string | null; revision?: number;
}) {
  const canManage = canManageBusiness(chosen);
  const canOwn = options.live && businessLifecycleControlsEnabled() && chosen?.permissions?.includes("assign_owner") === true;
  const inviteKey = JSON.stringify([options.person, chosen?.grant_id]);
  const key = JSON.stringify([inviteKey, options.revision]);
  const [inviteRead, setInviteRead] = useState<{ key: string; available: boolean } | null>(null);
  const reportInvitations = useCallback((available: boolean | null) => {
    setInviteRead(current => available === null
      ? (current?.key === inviteKey ? null : current)
      : (current?.key === inviteKey && current.available === available ? current : { key: inviteKey, available }));
  }, [inviteKey]);
  const invitations = options.invitations && (inviteRead?.key === inviteKey ? inviteRead.available : true);
  const [snapshot, setSnapshot] = useState<{ key: string; state: Ownership }>();
  const read = useRef("");
  const ownership = snapshot?.key === key && canOwn ? snapshot.state : null;
  const readOwnership = useCallback((retry = false) => {
    if (!canOwn || (read.current === key && !retry)) return;
    read.current = key;
    const generation = browserAuthGeneration();
    setSnapshot({ key, state: { kind: "loading" } });
    void getOwnedBusinessSpaces().then(open => {
      requireBrowserAuthGeneration(generation);
      if (read.current === key) setSnapshot({ key, state: { kind: "ready", business: open.find(business => business.space_id === chosen?.space_id) ?? null } });
    }).catch(error => {
      if (read.current !== key || browserAuthGeneration() !== generation) return;
      const hidden = typeof error === "object" && error !== null && "code" in error && error.code === "business_unavailable";
      setSnapshot({ key, state: hidden ? { kind: "hidden" } : { kind: "failed", reference: serverRequestReference(error) } });
    });
  }, [canOwn, chosen?.space_id, key]);

  const owned = ownership?.kind === "ready" ? ownership.business : null;
  // The ownership endpoint selects open grants with assign_owner too. Until
  // that read answers, the directory grant is enough for Close, not Transfer.
  const canClose = canOwn && ownership?.kind !== "hidden" && (ownership?.kind !== "ready" || owned !== null);
  const rows = useMemo(() => settingsRows({
    canManage, invitations, emailAvailable: options.emailAvailable,
    canClose, canTransfer: owned !== null && !owned.has_other_owner,
  }), [canManage, invitations, options.emailAvailable, canClose, owned]);
  const tabs = useMemo(() => (Object.keys(BUSINESS_TAB_LABELS) as BusinessTab[]).filter(tab =>
    [...rows].some(id => BUSINESS_SETTING_ROWS[id].tab === tab)
  ), [rows]);

  return useMemo(() => ({ rows, tabs, canManage, emailAvailable: options.emailAvailable, ownership, readOwnership, reportInvitations }), [rows, tabs, canManage, options.emailAvailable, ownership, readOwnership, reportInvitations]);
}
