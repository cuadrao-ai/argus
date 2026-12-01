"use client";

import {useCallback,useEffect,useId,useRef,useState} from "react";
import {createPortal} from "react-dom";
import {useTranslation} from "react-i18next";
import {ErrorSummary,FormField,SelectField} from "@/components/ui/FormField";
import {primaryButtonClass,quietButtonClass,secondaryButtonClass} from "@/components/business-app/business-ui";
import {getDominicanLocationDirectory,refusedFields,type DetailsCheck,type LocationDirectory} from "@/lib/business-profile-api";
import {normalizeBusinessProvidedDetails,providedDetailFields,providedDetailLimits,type BusinessProvidedDetails,type ProvidedDetailField} from "./businessProfilePreviewState";

/** What the server said about one typed value, and the form it saves an accepted one in. The form holds no format rule of its own. */
type Answer = {value:string;code:string|null;savedForm:string};
type Check = (typed:Partial<BusinessProvidedDetails>,signal:AbortSignal)=>Promise<DetailsCheck>;
const isAbout = (answer:Answer,value:string) => answer.value === value || (!answer.code && answer.savedForm === value);
const errorCopy: Record<string,string> = {invalid_business_location:"profile_review_province",invalid_business_email:"profile_error_email",invalid_business_website:"profile_error_website",invalid_business_phone_empty:"profile_error_phone_empty",invalid_business_phone_length:"profile_error_phone_length",invalid_business_phone_format:"profile_error_phone_format",invalid_business_phone_region:"profile_error_phone_region",string_too_long:"profile_error_length"};
const formatCopy: Partial<Record<ProvidedDetailField,string>> = {email:"profile_format_email",website:"profile_format_website",phone:"profile_format_phone_placeholder"};
const FIXING_DELAY_MS = 300;

/** Asks the server about one field at a time. A newer question or an edit drops the older one, so an answer is always about the text in the field. */
function useServerAnswers(onCheck:Check|undefined,onAnswer:(field:ProvidedDetailField,answer:Answer)=>void) {
  const [answers,setAnswers] = useState<Partial<Record<ProvidedDetailField,Answer>>>({});
  const asking = useRef<Partial<Record<ProvidedDetailField,{stop:AbortController;timer:ReturnType<typeof setTimeout>}>>>({});
  const stop = useCallback(()=>{for(const ask of Object.values(asking.current)){ask.stop.abort();clearTimeout(ask.timer);}},[]);
  useEffect(()=>stop,[stop]);
  const drop = (field:ProvidedDetailField) => {const pending=asking.current[field];pending?.stop.abort();clearTimeout(pending?.timer);};
  const forget = (field:ProvidedDetailField) => {drop(field);setAnswers(was=>was[field] ? {...was,[field]:undefined} : was);};
  const ask = (field:ProvidedDetailField,value:string,delay=0,left=false) => {
    if(!onCheck)return;
    drop(field);
    const controller=new AbortController();
    const timer=setTimeout(()=>{
      // No answer shows nothing here; Save asks the same rules again.
      void onCheck({[field]:value},controller.signal).then(({refused,savedForm})=>{
        if(controller.signal.aborted)return;
        const answer={value,code:refused[field]??null,savedForm:savedForm[field]??value};
        setAnswers(was=>({...was,[field]:answer}));
        if(left)onAnswer(field,answer);
      },()=>{});
    },delay);
    asking.current[field]={stop:controller,timer};
  };
  return {answers,setAnswers,ask,drop,forget,stop};
}

export default function BusinessProfileDetails({saved,canEdit,onSave,onCheck,onSaved,group="all",onDirtyChange,initialDraft,onDraftChange,footerTarget,country,location}:{saved:BusinessProvidedDetails;canEdit:boolean;onSave:(details:BusinessProvidedDetails)=>BusinessProvidedDetails|Promise<BusinessProvidedDetails>;onCheck?:Check;onSaved?:()=>void;group?:"all"|"contact"|"presence";onDirtyChange?:(dirty:boolean)=>void;initialDraft?:BusinessProvidedDetails|null;onDraftChange?:(draft:BusinessProvidedDetails)=>void;footerTarget?:HTMLElement|null;country?:string;location?:LocationDirectory}) {
  const {t} = useTranslation();
  const [draft,setDraft] = useState(initialDraft ?? saved);
  const useDirectory = country === "DO" || location !== undefined;
  const [fetched,setFetched] = useState<LocationDirectory | null>(null);
  const [directoryAttempt,setDirectoryAttempt] = useState(0);
  const [failedDirectoryAttempt,setFailedDirectoryAttempt] = useState<number | null>(null);
  useEffect(()=>{
    if (!useDirectory || location || group === "presence") return;
    const controller = new AbortController();
    void getDominicanLocationDirectory(controller.signal).then(
      result=>{if(!controller.signal.aborted){setFetched(result);setFailedDirectoryAttempt(null);}},
      ()=>{if(!controller.signal.aborted)setFailedDirectoryAttempt(directoryAttempt);},
    );
    return ()=>controller.abort();
  },[useDirectory,location,group,directoryAttempt]);
  const directory = location ?? fetched;
  const directoryFailed = !location && failedDirectoryAttempt === directoryAttempt;
  const provinces = directory?.provinces ?? [];
  const province = provinces.find(item=>item.code===draft.province);
  const municipalities = province?.municipalities ?? [];
  const reviewProvince = Boolean(directory?.version && draft.province && !province);
  useEffect(()=>{onDraftChange?.(draft);},[draft,onDraftChange]);
  const [feedback,setFeedback] = useState<"saved"|"failed"|"conflict"|null>(null);
  const [saving,setSaving] = useState(false);
  // A left phone shows the server's saved form, unless it was typed again before the answer came.
  const showSavedForm = useCallback((field:ProvidedDetailField,answer:Answer)=>{
    if(field === "phone" && !answer.code)setDraft(current=>current[field] === answer.value ? {...current,[field]:answer.savedForm} : current);
  },[]);
  const {answers,setAnswers,ask,drop,forget,stop:stopAsking} = useServerAnswers(onCheck,showSavedForm);
  const [attempt,setAttempt] = useState(0);
  const form = useRef<HTMLFormElement>(null);
  const mounted = useRef(true);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  // The summary takes focus when it opens, so the first refused field takes it on the next frame.
  useEffect(()=>{
    if(!attempt)return;
    const frame=requestAnimationFrame(()=>form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus());
    return()=>cancelAnimationFrame(frame);
  },[attempt]);
  const id = useId();
  const visibleFields = providedDetailFields.filter(field=>group === "all" || (group === "presence" ? field === "website" || field === "description" : field !== "website" && field !== "description"));
  const errorOf = (field:ProvidedDetailField) => {
    const code=answers[field]?.code;
    return code ? t(`business.settings.${errorCopy[code] ?? "profile_details_failed"}`,{count:providedDetailLimits[field]}) : null;
  };
  const refusedNow = attempt > 0 ? visibleFields.filter(field=>answers[field]?.code) : [];
  const normalized = normalizeBusinessProvidedDetails(draft);
  const unchanged = visibleFields.every(field=>normalized[field] === saved[field]);
  useEffect(()=>{onDirtyChange?.(!unchanged);},[unchanged,onDirtyChange]);
  const locationFields = (["province","municipality"] as const).map(field=>{
    const options = field === "province" ? provinces : municipalities;
    const value = draft[field];
    const legacy = value && !options.some(option=>option.code===value);
    return <SelectField key={field} id={`${id}-${field}`} name={`profile-${field}`}
      label={t(`business.settings.profile_${field}`)} value={value}
      disabled={!canEdit || saving || !directory?.version || (field === "municipality" && !province)}
      hint={field === "province" && reviewProvince ? t("business.settings.profile_review_province") : undefined}
      error={errorOf(field)}
      onChange={event=>{
        const next = event.target.value;
        setDraft(current=>{
          if(field === "municipality")return {...current,municipality:next};
          const fits = provinces.find(item=>item.code===next)?.municipalities.some(item=>item.code===current.municipality);
          return {...current,province:next,municipality:fits ? current.municipality : ""};
        });
        setFeedback(null);
        forget("province");
        forget("municipality");
      }}>
      <option value="">{t(field === "province" ? "business.settings.profile_province_pick" : province ? "business.settings.profile_municipality_pick" : "business.settings.profile_municipality_pick_province_first")}</option>
      {legacy ? <option value={value} disabled>{value}</option> : null}
      {options.map(option=><option key={option.code} value={option.code}>{option.name}</option>)}
    </SelectField>;
  });
  const locationRetry = directoryFailed ? <div className="flex flex-wrap items-center gap-x-3">
    <p role="alert" className="text-[14px] text-[#9e2f39] dark:text-[#ec9aa0]">{t("common.error_occurred")}</p>
    <button type="button" className={quietButtonClass} onClick={()=>setDirectoryAttempt(value=>value+1)}>{t("common.retry")}</button>
  </div> : null;
  const fields = (names:ProvidedDetailField[]) => names.map(field=>{
    const format = formatCopy[field];
    const answer = answers[field];
    const success = format && draft[field] && answer && !answer.code && isAbout(answer,draft[field]) ? t(`business.settings.${format}`) : undefined;
    const reserveMessages = format ? [...Object.keys(errorCopy).filter(code=>code.startsWith(`invalid_business_${field}`)).map(code=>t(`business.settings.${errorCopy[code]}`)),t("business.settings.profile_error_length",{count:providedDetailLimits[field]}),t(`business.settings.${format}`)] : [];
    return <FormField key={field} id={`${id}-${field}`} name={`profile-${field}`}
      label={t(`business.settings.profile_${field}${country && country !== "DO" && (field === "province" || field === "municipality") ? "_other" : ""}`)} placeholder={t(`business.settings.profile_placeholder_${field}`)}
      value={draft[field]} disabled={!canEdit || saving}
      type={field === "email" ? "email" : field === "website" ? "url" : field === "phone" ? "tel" : "text"}
      autoComplete={field === "email" ? "email" : field === "website" ? "url" : field === "phone" ? "tel" : field === "address" ? "street-address" : field === "province" ? "address-level1" : field === "municipality" ? "address-level2" : "off"}
      autoCapitalize={format ? "none" : undefined} spellCheck={format ? false : undefined}
      maxLength={providedDetailLimits[field]} error={errorOf(field)} success={success} reserveMessages={reserveMessages}
      onBlur={()=>{if(answer && isAbout(answer,draft[field]))showSavedForm(field,answer);else if(draft[field] !== saved[field])ask(field,draft[field],0,true);}}
      onChange={event=>{const value=event.target.value;setDraft(current=>({...current,[field]:value}));setFeedback(null);if(value === saved[field])forget(field);else if(answer?.code)ask(field,value,FIXING_DELAY_MS);else drop(field);}} />;
  });
  const saveButton = <button style={footerTarget === undefined ? undefined : {borderRadius:"var(--radius-item)"}} type="submit" form={`${id}-form`} className={footerTarget === undefined ? secondaryButtonClass : `${primaryButtonClass} h-12 w-full`} disabled={unchanged || saving}>{t(footerTarget === undefined ? "common.save" : "business.settings.profile_save_changes")}</button>;
  const status = <p role={feedback === "failed"||feedback === "conflict" ? "alert" : "status"} className={`${feedback ? "" : "sr-only"} text-[14px] ${feedback === "failed"||feedback === "conflict" ? "text-[#9e2f39] dark:text-[#ec9aa0]" : "text-[#56635e] dark:text-white/70"}`}>{feedback ? t(feedback==="conflict"?"identity.business_profile_conflict":`business.settings.profile_details_${feedback}`) : ""}</p>;
  const actions = footerTarget === undefined ? <div className="flex min-h-11 flex-wrap items-center gap-3">{saveButton}{status}</div> : <div className="flex flex-col gap-2">{status}{saveButton}</div>;
  return <section aria-label={t(group === "presence" ? "business.settings.profile_presence_title" : "business.settings.profile_contact_title")}>
    {footerTarget === undefined ? <p className="mb-5 mt-1 text-[14px] text-[#56635e] dark:text-white/70">{t("business.settings.profile_details_hint")}</p> : null}
    <form ref={form} id={`${id}-form`} noValidate className="space-y-4" onSubmit={async event=>{
      event.preventDefault();if(!canEdit || saving)return;
      setSaving(true);setFeedback(null);stopAsking();
      try {
        const next=await onSave({...saved,...Object.fromEntries(visibleFields.map(field=>[field,draft[field]]))});
        if(!mounted.current)return;
        setDraft(next);setAnswers({});setAttempt(0);
        if(onSaved)onSaved();else setFeedback("saved");
      }
      catch(error) {
        if(!mounted.current)return;
        const refused=refusedFields(error);
        if(useDirectory && refused.municipality==="invalid_business_location"){
          refused.province=refused.municipality;
          delete refused.municipality;
        }
        const refusedHere=visibleFields.filter(field=>refused[field]);
        if(refusedHere.length){setAnswers(was=>({...was,...Object.fromEntries(refusedHere.map(field=>[field,{value:draft[field],code:refused[field],savedForm:draft[field]}]))}));setAttempt(count=>count+1);}
        else setFeedback(error&&typeof error==="object"&&"status" in error&&error.status===409?"conflict":"failed");
      }
      finally {if(mounted.current)setSaving(false);}
    }}>
      <ErrorSummary key={attempt} title={t("common.form_summary")} items={refusedNow.map(field=>({id:`${id}-${field}`,label:t(`business.settings.profile_${field}`)}))} />
      {group !== "presence" ? <>{fields(["address"])}<div className="grid gap-4">{useDirectory ? <>{locationFields}{locationRetry}</> : fields(["province","municipality"])}</div><div className="grid gap-4">{fields(["email","phone"])}</div></> : null}
      {group !== "contact" ? fields(["website","description"]) : null}
      {canEdit ? footerTarget === undefined ? actions : footerTarget ? createPortal(actions,footerTarget) : null : null}
    </form>
  </section>;
}
