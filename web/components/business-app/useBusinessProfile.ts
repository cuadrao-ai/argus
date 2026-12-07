"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { getBusinessProfile, saveBusinessProfile, appearanceCommand, profileIdentity, publishBusinessAppearance, clearBusinessAppearance, type BusinessProfile, type BusinessProfilePatch } from "@/lib/business-profile-api";
import type { IdentityAppearance } from "@/lib/identity-appearance";
import {referenceCode} from "@/lib/failure-screen";
import { useBusinessCache } from "./read-cache-context";

/** The selected Business's profile: its details and its image. `onImageSaved` tells the workspace its image changed. */
export function useBusinessProfile(id: string, enabled: boolean, onImageSaved: () => void) {
  const cache = useBusinessCache(getBusinessProfile);
  const [profile,setProfile] = useState<BusinessProfile|null>(() => enabled ? cache.kept<BusinessProfile>(["profile", id]) ?? null : null);
  const [failed,setFailed] = useState(false);
  const [refused,setRefused] = useState(false);
  const [reference,setReference]=useState<string|null>(null);
  const [attempt,setAttempt] = useState(0);
  const current = useRef<BusinessProfile|null>(profile);
  const live = useRef(true);
  const denied=useRef(false);
  const imageRequest=useRef<AbortController|null>(null);
  const command = useRef<{ input: string; patch: BusinessProfilePatch; key: string }|null>(null);
  const imageCommand = useRef<{ input: string; run: ReturnType<typeof appearanceCommand> }|null>(null);
  const refuse=useCallback((error:unknown)=>{
    const status=error&&typeof error==="object"&&"status" in error?error.status:null;
    if(status!==403&&status!==404)return false;
    denied.current=true;imageRequest.current?.abort();clearBusinessAppearance(id);
    current.current=null;command.current=null;imageCommand.current=null;cache.forget(["profile", id]);
    setProfile(null);setRefused(true);setFailed(true);setReference(referenceCode(error));
    return true;
  },[id,cache]);
  const accept = useCallback((next: BusinessProfile) => {
    if (!live.current||denied.current) return;
    current.current=next;setProfile(next);setFailed(false);
    imageRequest.current?.abort();imageRequest.current=new AbortController();
    return publishBusinessAppearance(next,imageRequest.current.signal).catch(()=>{});
  },[]);
  useEffect(()=>{
    live.current=true;
    const controller=new AbortController();
    const keep=cache.begin<BusinessProfile>(["profile", id]);
    if(enabled) getBusinessProfile(id,controller.signal).then(next=>{if(current.current&&next.revision<current.current.revision)return;keep(next);accept(next);},error=>{if(!controller.signal.aborted){setFailed(true);setReference(referenceCode(error));refuse(error);}});
    return()=>{live.current=false;controller.abort();imageRequest.current?.abort();};
  },[id,enabled,attempt,accept,refuse,cache]);
  const saved=(next:BusinessProfile)=>{cache.put(["profile", id],next);return accept(next);};
  // Never backwards: an answer older than the profile on screen is dropped.
  const reread = async () => {const keep=cache.begin<BusinessProfile>(["profile", id]);const next=await getBusinessProfile(id);if(current.current&&next.revision<current.current.revision)return;keep(next);accept(next);};
  const failure = async (error: unknown): Promise<never> => {
    if (!live.current) throw error;
    const status = error && typeof error === "object" && "status" in error ? error.status : null;
    refuse(error);
    if(status===409){command.current=null;imageCommand.current=null;try{await reread();}catch(refreshError){refuse(refreshError);setFailed(true);}}
    throw error;
  };
  // No workspace read shows a detail, so a details save asks for nothing again. An image does: the switcher draws it.
  const save = async (patch: Pick<BusinessProfilePatch,"details">) => {
    if(!current.current||refused)throw new Error("Business profile unavailable");
    const input=JSON.stringify(patch);
    if(command.current?.input!==input) command.current={input,patch:{...patch,expected_revision:current.current.revision},key:crypto.randomUUID()};
    try {const next=await saveBusinessProfile(id,command.current.patch,command.current.key);command.current=null;saved(next);return next;}
    catch(error){return failure(error);}
  };
  const saveAppearance = async (value: IdentityAppearance) => {
    if(!current.current||refused)throw new Error("Business profile unavailable");
    const input=JSON.stringify(value);
    if(imageCommand.current?.input!==input)imageCommand.current={input,run:appearanceCommand(id,value,current.current)};
    try {
      const next = await imageCommand.current.run();
      imageCommand.current = null;
      onImageSaved();
      await saved(next);
      const appearance = profileIdentity(next);
      if (appearance.kind === "default" && next.appearance.kind === "image") return;
      return { appearance, storedImage: appearance.kind === "image" ? appearance : null };
    }
    catch(error){await failure(error);}
  };
  const retry=useCallback(()=>setAttempt(value=>value+1),[]);
  /** A write through another route moved the revision: the name is saved through the fiscal profile. The next save names the fresh one. */
  const refresh = async () => {if(!current.current||refused)return;try{await reread();}catch(error){refuse(error);}};
  return { profile,failed,refused,reference,save,saveAppearance,retry,refresh,refuse };
}
