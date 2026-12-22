"use client";

import { profileDetailLabelKey } from "@/components/business-app/business-settings-navigation";
import {useEffect,useRef,useState,type FocusEvent,type ReactNode} from "react";
import {useTranslation} from "react-i18next";
import businessDetailsLimits from "@cuadrao/shared/business-details-limits.json";
import emailAddress from "@cuadrao/shared/email-address.json";
import {DossierPickRow,DossierRow,type RowEdit} from "@/components/business-app/dossier/DossierParts";
import {refusedFields,type DetailsCheck,type LocationDirectory} from "@/lib/business-profile-api";
import type {BusinessProvidedDetails,ProvidedDetailField} from "./businessProfilePreviewState";

const detailLimits: Record<ProvidedDetailField,number> = {...businessDetailsLimits,email:emailAddress.max_length};

/** Asks the server's save rules about one typed value. The rows hold no format rule of their own. */
type DetailsChecker = (typed:Partial<BusinessProvidedDetails>,signal:AbortSignal)=>Promise<DetailsCheck>;
/** Saves the named fields and answers with every saved detail, in the server's form. */
export type DetailsSaver = (changed:Partial<BusinessProvidedDetails>)=>Promise<BusinessProvidedDetails>;
/** The one row that is open on the page. `open` asks for a row and `close` shuts that row, and only if it is still the open one.
 * `busy` is a save on its way: nothing else saves, and a row asked for meanwhile opens when the save lands. */
export type OpenRow = {key:string|null;busy:boolean;open:(key:string)=>void;close:(key:string)=>void;onDirtyChange:(dirty:boolean)=>void};

const errorCopy: Record<string,string> = {invalid_business_location:"profile_review_province",invalid_business_email:"profile_error_email",invalid_business_website:"profile_error_website",invalid_business_phone_empty:"profile_error_phone_empty",invalid_business_phone_length:"profile_error_phone_length",invalid_business_phone_format:"profile_error_phone_format",invalid_business_phone_region:"profile_error_phone_region",string_too_long:"profile_error_length"};
const inputKind: Partial<Record<ProvidedDetailField,{type:string;autoComplete:string;plain?:boolean}>> = {
  address:{type:"text",autoComplete:"street-address",plain:true},email:{type:"email",autoComplete:"email"},phone:{type:"tel",autoComplete:"tel"},website:{type:"url",autoComplete:"url"},
  province:{type:"text",autoComplete:"address-level1",plain:true},municipality:{type:"text",autoComplete:"address-level2",plain:true},
};
type Failure = {kind:"refused";code:string}|{kind:"conflict"}|{kind:"failed"};
const statusOf = (error:unknown) => error && typeof error === "object" && "status" in error ? error.status : null;

/** What went wrong with a row, on the line under its value. A save that failed for no stated reason offers the retry. */
function RowFailure({failure,field,onRetry}:{failure:Failure|null;field:ProvidedDetailField;onRetry:()=>void}) {
  const {t} = useTranslation();
  if(!failure)return null;
  const text = failure.kind === "refused" ? t(`business.settings.${errorCopy[failure.code] ?? "profile_details_failed"}`,{count:detailLimits[field]}) : t(failure.kind === "conflict" ? "identity.business_profile_conflict" : "business.settings.profile_details_failed");
  return <p role="alert" data-testid={`profile-row-error-${field}`} className="text-[#9e2f39] dark:text-[#ec9aa0]">{text}{failure.kind === "failed" ? <> <button type="button" className="font-medium underline underline-offset-4" onClick={onRetry}>{t("common.retry")}</button></> : null}</p>;
}

/** One typed detail: it opens in place, asks the server about the text when the field is left, and saves that one field. */
function TextRow({field,label,placeholder,saved,canEdit,row,onSave,onCheck}:{field:ProvidedDetailField;label:string;placeholder:string;saved:string;canEdit:boolean;row:OpenRow;onSave:DetailsSaver;onCheck?:DetailsChecker}) {
  const {t} = useTranslation();
  const open = row.key === field;
  const [draft,setDraft] = useState(saved);
  const [saving,setSaving] = useState(false);
  const [failure,setFailure] = useState<Failure|null>(null);
  const asking = useRef<AbortController|null>(null);
  const mounted = useRef(true);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;asking.current?.abort();};},[]);
  const {onDirtyChange} = row;
  const dirty = open && draft.trim() !== saved;
  useEffect(()=>{if(open)onDirtyChange(dirty);},[open,dirty,onDirtyChange]);
  const start = () => {asking.current?.abort();setDraft(saved);setFailure(null);row.open(field);};
  const close = () => {asking.current?.abort();setFailure(null);onDirtyChange(false);row.close(field);};
  // A left field shows the server's answer for the text in it.
  const check = () => {
    if(!onCheck || draft.trim() === saved)return;
    asking.current?.abort();
    const controller = new AbortController();asking.current = controller;
    const asked = draft;
    void onCheck({[field]:asked},controller.signal).then(({refused,savedForm})=>{
      if(controller.signal.aborted)return;
      if(refused[field])setFailure({kind:"refused",code:refused[field]});
      else if(field === "phone" && savedForm[field])setDraft(current=>current === asked ? savedForm[field] : current);
    },()=>{});
  };
  const save = async () => {
    if(saving || row.busy)return;
    if(draft.trim() === saved){close();return;}
    asking.current?.abort();setSaving(true);setFailure(null);
    try {
      await onSave({[field]:draft});
      if(mounted.current)close();
    } catch(error) {
      if(!mounted.current)return;
      const code = refusedFields(error)[field];
      setFailure(code ? {kind:"refused",code} : statusOf(error) === 409 ? {kind:"conflict"} : {kind:"failed"});
    } finally {if(mounted.current)setSaving(false);}
  };
  // Typing on drops the question about the older text, so its answer never lands on the newer one.
  const typed = (text:string) => {asking.current?.abort();setDraft(text);setFailure(null);};
  const kind = inputKind[field];
  const common = {"aria-label":label,"aria-invalid":failure?.kind === "refused" || undefined,placeholder,value:draft,disabled:saving,maxLength:detailLimits[field],
    // Focus that moves to this row's Guardar or Cancelar is not a left field: the save asks the same rules.
    onBlur:(event:FocusEvent<HTMLElement>)=>{if(!event.currentTarget.closest("li")?.contains(event.relatedTarget))check();}};
  const editor: ReactNode = kind
    ? <label><input {...common} name={`profile-${field}`} type={kind.type} autoComplete={kind.autoComplete} autoCapitalize={kind.plain ? undefined : "none"} spellCheck={kind.plain ? undefined : false} onChange={event=>typed(event.target.value)} /></label>
    : <label><textarea {...common} name={`profile-${field}`} rows={3} onChange={event=>typed(event.target.value)} /></label>;
  const edit: RowEdit|undefined = canEdit ? {open,saving,disabled:row.busy,locked:false,onOpen:start,onSave:()=>void save(),onCancel:close,editor} : undefined;
  return <DossierRow row={field} label={label} value={saved} empty={t("business.settings.profile_pending")} wrap edit={edit} below={open ? <RowFailure failure={failure} field={field} onRetry={()=>void save()} /> : null} />;
}

/**
 * The rows a person fills in about the Business: where it is, how to reach it, and how it presents itself.
 * A typed row saves one field. Provincia and Municipio are picks from the server's directory, and a pick saves at once.
 */
export default function BusinessProfileDetails({group,saved,canEdit,row,onSave,onCheck,country,location}:{group:"contact"|"presence";saved:BusinessProvidedDetails;canEdit:boolean;row:OpenRow;onSave:DetailsSaver;onCheck?:DetailsChecker;country?:string;location?:LocationDirectory|null}) {
  const {t} = useTranslation();
  const [picking,setPicking] = useState<"province"|"municipality"|null>(null);
  const [pickFailure,setPickFailure] = useState<{field:"province"|"municipality";failure:Failure;changed:Partial<BusinessProvidedDetails>}|null>(null);
  const mounted = useRef(true);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  const text = (field:ProvidedDetailField,other=false) => <TextRow key={field} field={field} label={t(profileDetailLabelKey(field,other))} placeholder={t(`business.settings.profile_placeholder_${field}`)} saved={saved[field]} canEdit={canEdit} row={row} onSave={onSave} onCheck={onCheck} />;
  if(group === "presence")return <>{text("website")}{text("description")}</>;
  const provinces = location?.provinces ?? [];
  const province = provinces.find(item=>item.code === saved.province);
  const pick = async (field:"province"|"municipality",changed:Partial<BusinessProvidedDetails>) => {
    if(row.busy)return;
    setPicking(field);setPickFailure(null);
    try {await onSave(changed);}
    catch(error) {
      if(!mounted.current)return;
      const refused = refusedFields(error);
      const code = refused[field] ?? refused.municipality ?? refused.province;
      setPickFailure({field,failure:code ? {kind:"refused",code} : statusOf(error) === 409 ? {kind:"conflict"} : {kind:"failed"},changed});
    }
    finally {if(mounted.current)setPicking(null);}
  };
  const pickRow = (field:"province"|"municipality") => {
    const options = field === "province" ? provinces : province?.municipalities ?? [];
    const value = saved[field];
    const known = options.find(option=>option.code === value);
    const placeholder = t(field === "province" ? "business.settings.profile_province_pick" : province ? "business.settings.profile_municipality_pick" : "business.settings.profile_municipality_pick_province_first");
    const failed = pickFailure?.field === field ? pickFailure : null;
    // A province saved before the directory existed keeps its text and asks to be picked again.
    const review = field === "province" && value && !known ? <p>{t("business.settings.profile_review_province")}</p> : null;
    if(!canEdit)return <DossierRow key={field} row={field} label={t(profileDetailLabelKey(field))} value={known?.name ?? value} empty={t("business.settings.profile_pending")} below={review} />;
    return <DossierPickRow key={field} row={field} label={t(profileDetailLabelKey(field))} value={known?.name ?? value} empty={placeholder}
      below={failed ? <RowFailure failure={failed.failure} field={field} onRetry={()=>void pick(field,failed.changed)} /> : review}
      pick={{value,saving:picking === field,disabled:row.busy || !location?.version || (field === "municipality" && !province),
        options:[{value:"",label:placeholder},...options.map(option=>({value:option.code,label:option.name}))],
        onPick:next=>{
          if(field === "municipality"){void pick(field,{municipality:next});return;}
          const fits = provinces.find(item=>item.code === next)?.municipalities.some(item=>item.code === saved.municipality);
          void pick(field,fits ? {province:next} : {province:next,municipality:""});
        }}} />;
  };
  // The directory is the Dominican one. Another country, or a source with no directory, types both.
  const directory = country === "DO" || location != null;
  const elsewhere = Boolean(country && country !== "DO");
  return <>{text("address")}{directory ? <>{pickRow("province")}{pickRow("municipality")}</> : <>{text("province",elsewhere)}{text("municipality",elsewhere)}</>}{text("email")}{text("phone")}</>;
}
