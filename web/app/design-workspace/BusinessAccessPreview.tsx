"use client";

import { isolatedSettingRows } from "@/components/business-app/useVisibleBusinessSettings";
import { BUSINESS_SETTING_ROWS } from "@/components/business-app/business-settings-navigation";
import { useCallback, useEffect, useId, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { Trash2, UserPlus } from "lucide-react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useBusiness } from "@/components/business-app/BusinessWorkspace";
import { primaryButtonClass, secondaryButtonClass, trashButtonClass } from "@/components/business-app/business-ui";
import { RowAction } from "@/components/business-app/foundation/RowAction";
import { showToast } from "@/components/business-app/foundation/toasts";
import { Avatar } from "@/components/ui/Avatar";
import { Tooltip } from "@/components/ui/Tooltip";
import AccessRolePicker from "./AccessRolePicker";
import { accessActionGuard, accessRoleOptions, businessAccessChangedEvent, changeAccessPreview, invitationStorageKeys, readAccessPreview, seedAccessPreview, type AccessAction, type AccessRole, type PreviewActor, type PreviewPerson } from "./businessAccessPreviewState";
import { changeBusinessRole, getBusinessAccess, resendBusinessAccessInvite, revokeBusinessAccessGrant, revokeBusinessAccessInvite, type BusinessAccess } from "@/lib/business-api";
import { readResendRefusal, resendCapMessage, resendCooldownCode, type ResendRefusal } from "@/lib/business-invite-resend";
import { referenceCode, refusedForGood } from "@/lib/failure-screen";
import { supportEmail } from "@/lib/support-email";
import { useRetryAfterCountdown } from "@/lib/use-retry-after-countdown";
import BusinessInvitationForm, { clearInvitationDraft } from "@/components/business-app/BusinessInvitationForm";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { useBusinessCache } from "@/components/business-app/read-cache-context";

const emptyStorage = { getItem: () => null, setItem: () => {} };
// eslint-disable-next-line no-restricted-syntax -- Development-only bridge to the existing invitation sketch keys; production uses the live access component.
const storage = () => typeof window === "undefined" ? emptyStorage : window.localStorage;
const announceChange = () => window.dispatchEvent(new Event(businessAccessChangedEvent));
const ACCESS = ["access"];
/** Roles line up across rows because every row gives the picker the same width. */
const roleColumn = "w-36 shrink-0";
const personRowClass = "flex min-h-16 flex-col gap-1 border-t border-[#172b26]/10 py-2 sm:flex-row sm:items-center sm:gap-4 dark:border-white/10";
const groupTitleClass = "mb-2 flex min-h-7 items-center text-[14px] font-medium leading-5 text-[#56635e] dark:text-white/70";
const inviteWash = "outline outline-2 outline-offset-2 outline-[#2f5a49] dark:outline-[#8fcbb0]";

/** Invitaciones pendientes with its count: every invitation shows, none behind a fold. */
function PendingGroup({count,children}:{count:number;children:ReactNode}){
  const {t}=useTranslation();
  const id=useId();
  return <section aria-labelledby={id} className="mt-[34px]" data-testid="business-access-pending"><h3 id={id} className={groupTitleClass}>{t("workspace_setup_preview.access_pending_title")} · {count}</h3><ul>{children}</ul></section>;
}
/** When each invitation may be sent again, from the seconds the server listed with it. */
const resendTimes = (access: BusinessAccess, now = Date.now()): Record<string, number> => Object.fromEntries(access.invites.flatMap(invite => invite.resend_wait_seconds ? [[invite.id, now + invite.resend_wait_seconds * 1000]] : []));
/** Reenviar, counting down the server's wait in the words of the sign-up resend. */
function ResendAction({availableAtMs,disabled,describedBy,onResend}:{availableAtMs?:number;disabled:boolean;describedBy?:string;onResend:()=>void}){
  const {t}=useTranslation();
  const seconds=useRetryAfterCountdown(availableAtMs);
  return <RowAction className="mr-2" aria-describedby={describedBy} disabled={disabled||seconds>0} onClick={onResend}>{seconds>0?t("auth.signup.confirmation_resend_wait",{seconds}):t("workspace_setup_preview.access_resend")}</RowAction>;
}

/** Acceso: who can open this Business and what each may do. `flashInvite` is another screen sending the person to the invite button. */
export default function BusinessAccessPreview({flashInvite}:{flashInvite?:number}) {
  const {source}=useBusiness();
  return source.mode==="live"?<BusinessAccessLive flashInvite={flashInvite}/>:<BusinessAccessSketch/>;
}

function BusinessAccessLive({flashInvite}:{flashInvite?:number}){
  const {t}=useTranslation();
  const {chosen,reload,visibleSettings}=useBusiness();
  const reportInvitations=visibleSettings?.reportInvitations;
  const cache=useBusinessCache(getBusinessAccess);
  const [kept]=useState(()=>cache.kept<BusinessAccess>(ACCESS));
  const [access,setAccess]=useState<BusinessAccess|null>(kept??null);
  const [resendAt,setResendAt]=useState<Record<string,number>>(()=>kept?resendTimes(kept):{});
  const [failed,setFailed]=useState<{reference:string;permanent:boolean}|null>(null);
  const [actionError,setActionError]=useState<string|null>(null);
  const [refused,setRefused]=useState(false);
  const [busy,setBusy]=useState(false);
  const [inviting,setInviting]=useState(false);
  const [confirmation,setConfirmation]=useState<{id:string;email:string;pending:boolean}|null>(null);
  const refusalId=useId();
  const [attempt,setAttempt]=useState(0);
  const [invitationsReady,setInvitationsReady]=useState(false);
  // A reread of the directory hands over a new object for the same Business, so the load follows the id.
  const businessId=chosen?.space_id;
  const mounted=useRef(true);
  const loadGeneration=useRef(0);
  const failure=useCallback((error:unknown)=>{
    setFailed({reference:referenceCode(error),permanent:refusedForGood(error)});
    const status=error&&typeof error==="object"&&"status" in error?error.status:null;
    if(status===403||status===404){cache.forget(ACCESS);setRefused(true);setAccess(null);setInvitationsReady(false);setInviting(false);setConfirmation(null);}
    else{
      setInvitationsReady(false);
      setInviting(false);
      if(businessId)clearInvitationDraft(businessId);
    }
  },[businessId,cache]);
  const show=useCallback((value:BusinessAccess)=>{setAccess(value);setResendAt(resendTimes(value));setInvitationsReady(value.invitations_available===true);},[]);
  const receive=useCallback((value:BusinessAccess)=>{cache.put(ACCESS,value);show(value);},[cache,show]);
  useEffect(() => {
    reportInvitations?.(invitationsReady);
  }, [invitationsReady, reportInvitations]);
  useEffect(() => () => reportInvitations?.(null), [reportInvitations]);
  const rows = visibleSettings?.rows ?? isolatedSettingRows(chosen, invitationsReady);
  const canInvite=rows.has("invite");
  useEffect(()=>{
    mounted.current=true;
    const generation=++loadGeneration.current;
    setInvitationsReady(false);
    setInviting(false);
    const keep=cache.begin<BusinessAccess>(ACCESS);
    getBusinessAccess().then(value=>{
      if(!mounted.current||generation!==loadGeneration.current)return;
      keep(value);
      show(value);
      setFailed(null);
    },error=>{if(mounted.current&&generation===loadGeneration.current){setActionError(null);failure(error);}});
    return()=>{};
  },[attempt,failure,cache,show]);
  useEffect(()=>()=>{mounted.current=false;},[]);
  useEffect(()=>{
    if(!canInvite){
      setInviting(false);
      if(businessId)clearInvitationDraft(businessId);
    }
  },[canInvite,businessId]);
  useEffect(()=>{
    const reread=()=>setAttempt(value=>value+1);
    window.addEventListener(businessAccessChangedEvent,reread);
    return()=>window.removeEventListener(businessAccessChangedEvent,reread);
  },[]);
  const inviteButton=useRef<HTMLButtonElement>(null);
  const flashed=useRef(0);
  const [inviteWashed,setInviteWashed]=useState(false);
  useEffect(()=>{
    if(!flashInvite||flashed.current===flashInvite||!canInvite||!access)return;
    flashed.current=flashInvite;
    inviteButton.current?.focus();
    setInviteWashed(true);
  },[flashInvite,canInvite,access]);
  const act=async(work:()=>Promise<unknown>,errorKey:string,saved:string)=>{
    if(busy||refused)return;
    loadGeneration.current+=1;
    setBusy(true);setFailed(null);
    try{
      await work();
    }catch(error){if(mounted.current){setActionError(errorKey);failure(error);setBusy(false);}return;}
    showToast({kind:"success",text:saved});
    if(!mounted.current)return;
    setAccess(null);setInvitationsReady(false);setActionError(null);
    // The write empties what the Business kept, so the read that follows begins after it and is kept.
    reload();
    const keep=cache.begin<BusinessAccess>(ACCESS);
    try{
      const saved=await getBusinessAccess();
      keep(saved);
      if(mounted.current)show(saved);
    }
    catch(error){if(mounted.current)failure(error);}
    finally{if(mounted.current)setBusy(false);}
  };
  const resend=async(id:string,email:string)=>{
    if(busy||refused)return;
    loadGeneration.current+=1;
    setBusy(true);setFailed(null);
    try{
      const sent=await resendBusinessAccessInvite(id);
      showToast({kind:"success",text:t("workspace_setup_preview.access_resend_saved",{email})});
      if(mounted.current)receive(sent);
    }catch(error){
      if(!mounted.current)return;
      const refusal=readResendRefusal(error);
      if(!refusal){setActionError("business_access.delivery_uncertain");failure(error);}
      else if(refusal.code===resendCooldownCode){
        setResendAt(times=>({...times,[id]:Date.now()+refusal.seconds*1000}));
      }else{
        const {code}=refusal;
        setResendAt(times=>({...times,[id]:0}));
        setAccess(current=>current&&({...current,invites:current.invites.map(invite=>invite.id===id?{...invite,resend_refusal:code}:invite)}));
        // A race can exhaust the shared cap for other invitations too. Ask the server for the new list.
        const keep=cache.begin<BusinessAccess>(ACCESS);
        try{
          const value=await getBusinessAccess();
          keep(value);
          if(mounted.current)show(value);
        }catch(error){if(mounted.current)failure(error);}
      }
    }finally{if(mounted.current)setBusy(false);}
  };
  const contact=failed?.permanent?<p className="text-[14px] text-[#56635e] dark:text-white/70">{t("auth.business_unavailable.body", { supportEmail })}</p>:null;
  if(refused||!access)return <section>{failed?<div role="alert" className="space-y-2">
    <p>{t(refused?"business.lifecycle.errors.business_unavailable":"business_access.error")}</p>
    {contact}
    <p><ReferenceCode reference={failed.reference}/></p>
    {!refused&&!failed.permanent?<button className={primaryButtonClass} onClick={()=>setAttempt(value=>value+1)}>{t("common.retry")}</button>:null}
  </div>:<div className="h-40 animate-pulse rounded-item bg-black/5 dark:bg-white/10" aria-busy="true"/>}</section>;
  const personRow=(person:{id:string;email:string|null;role:AccessRole|undefined;pending:boolean;expired?:boolean;resend_refusal?:ResendRefusal|null})=>{
    const self=!person.pending&&person.id===chosen?.grant_id;
    const restricted=self||refused||!chosen?.permissions?.includes("manage")||(person.role==="owner"&&!chosen.permissions.includes("assign_owner"));
    const roleOptions=accessRoleOptions(t,chosen?.permissions,!person.pending&&!restricted);
    const email=person.email??"-";
    const cap = !person.expired && resendCapMessage(person.resend_refusal);
    const capId = cap ? `${refusalId}-${person.id}` : undefined;
    return <li key={person.id} className={personRowClass}>
      <div className="flex min-w-0 flex-1 items-center gap-3"><Avatar size={32} status={person.pending?"pending":null}/><div className="min-w-0 flex-1"><p className="flex min-w-0 items-baseline text-[16px]"><span className="truncate" title={email??undefined}>{email}</span>{self?<span className="ml-2 shrink-0 text-[14px] text-[#56635e] dark:text-white/70">{t("workspace_setup_preview.access_you")}</span>:null}</p>{person.pending?<div className="flex flex-wrap items-center gap-x-3 text-[14px] text-[#56635e] dark:text-white/70"><span>{t(person.expired?"business_access.invitation_expired":"workspace_setup_preview.invite_pending")}</span></div>:null}{cap?<p id={capId} role="status" className="text-[14px] text-[#56635e] dark:text-white/70">{t(cap)}</p>:null}</div></div>
      <div className="flex shrink-0 items-center gap-1 self-end sm:self-auto">{person.pending&&!person.expired&&canInvite?<ResendAction availableAtMs={cap?undefined:resendAt[person.id]} disabled={busy||restricted||Boolean(cap)} describedBy={capId} onResend={()=>void resend(person.id,email)}/>:null}<div className={roleColumn}>{!roleOptions.some(option=>option.value===person.role)?<p className="flex min-h-11 items-center text-[16px] text-[#56635e] dark:text-white/70">{person.role?t(`workspace_setup_preview.permission_${person.role}`):null}</p>:<AccessRolePicker variant="quiet" compact value={person.role??""} disabled={busy||restricted||person.pending||!person.role} label={t("workspace_setup_preview.access_role_for",{email})} options={roleOptions} onChange={role=>void act(()=>changeBusinessRole(person.id,role as AccessRole),"business_access.give_error",t("workspace_setup_preview.access_role_saved",{email}))}/>}</div><button type="button" className={trashButtonClass} disabled={busy||restricted} aria-label={t(person.pending?"workspace_setup_preview.access_cancel_for":"workspace_setup_preview.access_remove_for",{email})} onClick={()=>setConfirmation({id:person.id,email,pending:person.pending})}><Trash2 className="h-4 w-4"/></button></div>
    </li>;
  };
  return <section data-testid="business-access-preview" aria-label={t("business.settings.tab_equipo")}>
    <div className="flex min-h-11 flex-wrap items-center justify-end gap-3">{canInvite?<button ref={inviteButton} type="button" data-testid="business-access-invite" data-setting-row="invite" className={`${secondaryButtonClass} ${inviteWashed?inviteWash:""}`} disabled={busy||refused} onBlur={()=>setInviteWashed(false)} onClick={()=>setInviting(true)}><UserPlus className="h-4 w-4"/>{t(BUSINESS_SETTING_ROWS.invite.label)}</button>:null}</div>
    {rows.has("members") || !visibleSettings ? <ul className="mt-[13px]" data-setting-row="members">{access.grants.map(person=>personRow({...person,role:person.business_role,pending:false}))}</ul> : null}
    {access.invites.length?<PendingGroup count={access.invites.length}>{access.invites.map(person=>personRow({...person,role:person.requested_role,pending:true,expired:person.state==="expired"}))}</PendingGroup>:null}
    {failed?<div role="alert" className="mt-4 text-[14px] text-[#9e2f39] dark:text-[#ec9aa0]"><p>{t(actionError??"business_access.error")}</p>{contact}<ReferenceCode reference={failed.reference}/></div>:null}
    <ConfirmDialog isOpen={confirmation!==null} title={t(confirmation?.pending?"workspace_setup_preview.access_cancel_title":"workspace_setup_preview.access_remove_title",{email:confirmation?.email})} description={t(confirmation?.pending?"workspace_setup_preview.access_cancel_detail":"workspace_setup_preview.access_remove_detail")} confirmLabel={t(confirmation?.pending?"workspace_setup_preview.access_cancel":"workspace_setup_preview.access_remove")} cancelLabel={t("common.cancel")} onCancel={()=>setConfirmation(null)} onConfirm={()=>{if(confirmation){const target=confirmation;setConfirmation(null);void act(()=>target.pending?revokeBusinessAccessInvite(target.id):revokeBusinessAccessGrant(target.id),"business_access.remove_error",t(target.pending?"workspace_setup_preview.access_cancel_saved":"workspace_setup_preview.access_remove_saved",{email:target.email}));}}}/>
    {inviting&&canInvite?<BusinessInvitationForm onRefused={failure} onClose={()=>setInviting(false)}/>:null}
  </section>;
}

function BusinessAccessSketch() {
  const { t } = useTranslation();
  const { chosen, bridge, visibleSettings } = useBusiness();
  const businessId = chosen?.space_id ?? "";
  const memberEmail = bridge?.memberEmail;
  const memberRole = chosen?.role;
  const actor = useMemo<PreviewActor | null>(() => memberEmail && memberRole === "owner" ? {email: memberEmail, permission: "owner"} : null, [memberEmail, memberRole]);
  const keys = useMemo(() => invitationStorageKeys(businessId), [businessId]);
  const subscribe = useCallback((listener: () => void) => {
    window.addEventListener("storage", listener);window.addEventListener(businessAccessChangedEvent, listener);
    return () => {window.removeEventListener("storage", listener);window.removeEventListener(businessAccessChangedEvent, listener);};
  }, []);
  const readSnapshot = useCallback(() => `${storage().getItem(keys.draft) ?? ""}\n${storage().getItem(keys.guide) ?? ""}`, [keys]);
  const raw = useSyncExternalStore(subscribe, readSnapshot, () => "");
  const snapshot = useMemo(() => { void raw; return readAccessPreview(storage(), businessId, actor); }, [raw, businessId, actor]);
  const [inviting, setInviting] = useState(false);
  const [confirmation, setConfirmation] = useState<AccessAction | null>(null);
  const [notice, setNotice] = useState<{key:string;email:string} | null>(null);
  const id = useId();
  useEffect(() => { if (seedAccessPreview(storage(), businessId)) announceChange(); }, [businessId]);

  function act(action: AccessAction) {
    const reason = changeAccessPreview(storage(), businessId, actor, action);
    setNotice({key:reason ? `workspace_setup_preview.access_guard_${reason}` : `workspace_setup_preview.access_${action.kind}_saved`, email:action.email});
    announceChange();
  }
  function personRow(person: PreviewPerson) {
    const pending = person.status === "pending";
    const protectedReason = accessActionGuard(snapshot, actor, {kind:pending ? "cancel" : "remove",email:person.email});
    const controls = <div className="flex shrink-0 items-center gap-1" aria-describedby={protectedReason ? `${id}-guard-${person.email}` : undefined}>
      {pending ? <RowAction className="mr-2" onClick={() => act({kind:"resend",email:person.email})}>{t("workspace_setup_preview.access_resend")}</RowAction> : null}
      <div className={roleColumn}><AccessRolePicker variant="quiet" compact value={person.permission} disabled={Boolean(protectedReason)} label={t("workspace_setup_preview.access_role_for",{email:person.email})} options={accessRoleOptions(t,chosen?.permissions,!pending&&!protectedReason)} onChange={value => act({kind:"role",email:person.email,permission:value as AccessRole})} /></div>
      <span id={`${id}-role-${person.email}`} className="sr-only">{t(`workspace_setup_preview.permission_${person.permission}_detail`)}</span>
      <button type="button" className={trashButtonClass} disabled={Boolean(protectedReason)} aria-label={t(pending ? "workspace_setup_preview.access_cancel_for" : "workspace_setup_preview.access_remove_for",{email:person.email})} onClick={() => setConfirmation({kind:pending ? "cancel" : "remove",email:person.email})}><Trash2 className="h-4 w-4" aria-hidden="true" /></button>
    </div>;
    return <li key={person.email} className={personRowClass}>
      <div className="flex min-w-0 flex-1 items-center gap-3">
        <Avatar size={32} status={pending ? "pending" : null} />
        <div className="min-w-0 flex-1">
          <p className="flex min-w-0 items-baseline text-[16px] text-[#172b26] dark:text-white"><span className="truncate" title={person.email}>{person.email}</span>{person.current ? <span className="ml-2 shrink-0 text-[14px] text-black/55 dark:text-white/65">{t("workspace_setup_preview.access_you")}</span> : null}</p>
          {pending ? <p className="text-[14px] text-[#56635e] dark:text-white/70">{t("workspace_setup_preview.invite_pending")}</p> : null}
          {protectedReason ? <span id={`${id}-guard-${person.email}`} className="sr-only">{t(`workspace_setup_preview.access_guard_${protectedReason}`)}</span> : null}
        </div>
      </div>
      <div className="self-end sm:self-auto">
        {protectedReason ? <Tooltip content={t(`workspace_setup_preview.access_guard_${protectedReason}`)} side="top"><span tabIndex={0} role="group" aria-label={t("workspace_setup_preview.access_role_for",{email:person.email})} aria-describedby={`${id}-guard-${person.email}`} className="inline-flex rounded-md focus-visible:outline-2 focus-visible:outline-offset-2">{controls}</span></Tooltip> : controls}
      </div>
    </li>;
  }
  return <section data-testid="business-access-preview" aria-label={t("business.settings.tab_equipo")}>
    <div className="flex min-h-11 flex-wrap items-center justify-end gap-3">
      {(visibleSettings?.rows ?? isolatedSettingRows(chosen, true)).has("invite") ? <button type="button" data-setting-row="invite" className={secondaryButtonClass} disabled={!actor} onClick={() => setInviting(true)}><UserPlus className="h-4 w-4" aria-hidden="true" />{t(BUSINESS_SETTING_ROWS.invite.label)}</button> : null}
    </div>
    <ul className="mt-[13px]" data-setting-row="members">{snapshot.members.map(personRow)}</ul>
    {snapshot.pending.length ? <PendingGroup count={snapshot.pending.length}>{snapshot.pending.map(personRow)}</PendingGroup> : null}
    <p role="status" className="mt-4 text-[14px] text-[#56635e] empty:hidden dark:text-white/70">{notice ? t(notice.key,{email:notice.email}) : ""}</p>
    <ConfirmDialog isOpen={confirmation !== null} title={t(confirmation?.kind === "cancel" ? "workspace_setup_preview.access_cancel_title" : "workspace_setup_preview.access_remove_title", {email:confirmation?.email})} description={t(confirmation?.kind === "cancel" ? "workspace_setup_preview.access_cancel_detail" : "workspace_setup_preview.access_remove_detail")} confirmLabel={t(confirmation?.kind === "cancel" ? "workspace_setup_preview.access_cancel" : "workspace_setup_preview.access_remove")} cancelLabel={t("common.cancel")} onCancel={() => setConfirmation(null)} onConfirm={() => {if(confirmation)act(confirmation);setConfirmation(null);}} />
    {inviting ? <BusinessInvitationForm onClose={() => setInviting(false)} /> : null}
  </section>;
}
