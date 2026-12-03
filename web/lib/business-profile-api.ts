import { identityPictureRequest } from "./identity-upload";
import { identityPictureData } from "./identity-picture-cache";
import { z } from "zod";
import { authenticatedRequestHeaders } from "./chat-auth-ownership";
import { browserAuthGeneration, requireBrowserAuthGeneration } from "./browser-auth-generation";
import { argusApiRequestHeaders, businessFetch, serverRequestId } from "./argus-api-transport";
import { onBusinessReadFailure, type BusinessReadScope } from "./failure-screen";
import { getChosenGrant } from "./business-grant";
import { parseRetryAfterDelaySeconds } from "./retry-after";
import type { IdentityAppearance, IdentityCrop } from "./identity-appearance";

const crop = z.object({ mode: z.enum(["fit", "fill"]), zoom: z.number().min(1).max(4), x: z.number().min(-1).max(1), y: z.number().min(-1).max(1) });
const appearance = z.discriminatedUnion("kind", [z.object({ kind: z.literal("default") }), z.object({ kind: z.literal("avatar"), token: z.enum(["ocean", "ember", "gold", "slate", "teal", "indigo", "plum"]), mark: z.enum(["initials", "icon"]) }), z.object({ kind: z.literal("image"), asset_id: z.string(), crop })]);
const image = z.object({ asset_id: z.string(), width: z.number(), height: z.number(), source_url: z.string().nullable(), rendered_url: z.string().nullable(), rendered_version: z.string().nullable().default(null) });
const details = z.object({ address: z.string().default(""), province: z.string().default(""), municipality: z.string().default(""), email: z.string().default(""), phone: z.string().default(""), website: z.string().default(""), description: z.string().default("") });
const locality = z.object({ code: z.string(), name: z.string() });
const locationDirectory = z.object({
  version: z.string().nullable(),
  provinces: z.array(locality.extend({ municipalities: z.array(locality) })),
});
export type LocationDirectory = z.infer<typeof locationDirectory>;

const profile = z.object({ space_id: z.string(), name: z.string().nullable(), country: z.enum(["DO", "US", "CA"]), currency: z.string(), revision: z.number().int().nonnegative(), details, appearance, image: image.nullable(), location_directory: locationDirectory.nullable().default(null), picture_transport: z.object({ edge: z.number().int().positive(), media_types: z.array(z.string()) }).optional() });
export type BusinessProfile = z.infer<typeof profile>;
export type BusinessProfilePatch = { expected_revision: number; name?: string; details?: Partial<BusinessProfile["details"]>; appearance?: BusinessProfile["appearance"] };
type Scope = { selection: string | null; grant: string | null; userId?:string };
const currentScope = (): Scope => ({ selection: getChosenGrant(), grant: getChosenGrant() });

/** Pin both the selected context and the header before auth resolves. A late reply cannot update another Business. */
export async function businessSettingsRequest<T>(path: string, options: RequestInit & { businessRead?: BusinessReadScope } = {}, scope = currentScope()): Promise<T> {
  const { businessRead, ...requestOptions } = options;
  const report = businessRead && onBusinessReadFailure(businessRead, scope.grant);
  const generation = browserAuthGeneration();
  const check = () => { options.signal?.throwIfAborted(); requireBrowserAuthGeneration(generation); if (getChosenGrant() !== scope.selection) throw new Error("Business selection changed"); };
  const auth = await authenticatedRequestHeaders(scope.userId);
  check();
  const headers = argusApiRequestHeaders(options.headers, auth, scope.grant);
  const response = await businessFetch(path, { ...requestOptions, headers, credentials: "include", cache: "no-store" });
  check();
  const text = await response.text();
  const body = text ? JSON.parse(text) : undefined;
  check();
  if (!response.ok) {
    const grant = body?.context?.existing_grant_id;
    const error = Object.assign(new Error("Business settings unavailable"), {
      status: response.status,
      code: body?.code ?? "unknown",
      requestId: serverRequestId(response, body ?? {}),
      context: typeof grant === "string" ? { existing_grant_id: grant } :
        typeof body?.context?.reason === "string" ? { reason: body.context.reason } : undefined,
      fieldErrors: body?.context?.field_errors,
      retryAfterSeconds: parseRetryAfterDelaySeconds(response.headers.get("Retry-After")),
    });
    report?.(error);
    throw error;
  }
  return body;
}
const textByField = z.record(z.string(), z.string()).catch({});
/** The server's code for each field it refused, or nothing when the failure was about something else. */
export const refusedFields = (error: unknown): Record<string, string> => textByField.parse(error && typeof error === "object" && "fieldErrors" in error ? error.fieldErrors : undefined);
export type DetailsCheck = { refused: Record<string, string>; savedForm: Record<string, string> };
/** Asks the server's save rules about typed details without saving them. Accepted fields come back in their saved form. */
export async function checkBusinessDetails(typed: Partial<BusinessProfile["details"]>, signal?: AbortSignal): Promise<DetailsCheck> {
  try { return { refused: {}, savedForm: textByField.parse(await businessSettingsRequest("/business/profile-details/check", { method: "POST", body: JSON.stringify(typed), signal })) }; }
  catch (error) { const refused = refusedFields(error); if (Object.keys(refused).length === 0) throw error; return { refused, savedForm: {} }; }
}
const profilePath = (id: string) => `/business/spaces/${encodeURIComponent(id)}/profile`;
function selectedProfile(value:unknown,id:string){
  const saved=profile.parse(value);
  if(saved.space_id!==id)throw new Error("Business profile target changed");
  return saved;
}
export async function getBusinessProfile(id: string, signal?: AbortSignal, scope?: Scope): Promise<BusinessProfile> {
  // Creation can read the new Business before the viewer has switched to it.
  const businessRead = scope && scope.grant !== scope.selection ? undefined : "resource";
  return selectedProfile(await businessSettingsRequest(profilePath(id), { signal, businessRead }, scope), id);
}
export async function saveBusinessProfile(id: string, patch: BusinessProfilePatch, key: string, scope?: Scope): Promise<BusinessProfile> {
  const result = selectedProfile(await businessSettingsRequest(profilePath(id), { method: "PATCH", headers: { "Idempotency-Key": key }, body: JSON.stringify(patch) }, scope),id);
  return result;
}
const savedAppearances = new Map<string, IdentityAppearance>();
const appearanceAssets = new Map<string,Set<string>>();
const renderedImages = new Map<string,string>();
const appearanceStates=new Map<string,"loading"|"ready"|"failed">();
const appearanceRevisions=new Map<string,number>();
const listeners = new Set<() => void>();
export const subscribeBusinessAppearance = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
export const businessAppearanceSnapshot = (id: string) => savedAppearances.get(`${browserAuthGeneration()}:${id}`) ?? null;
export const businessAppearanceState = (id:string) => appearanceStates.get(`${browserAuthGeneration()}:${id}`)??null;
export function beginBusinessAppearance(id:string){appearanceStates.set(`${browserAuthGeneration()}:${id}`,"loading");for(const listener of listeners)listener();}
export function failBusinessAppearance(id:string){appearanceStates.set(`${browserAuthGeneration()}:${id}`,"failed");for(const listener of listeners)listener();}
export function clearBusinessAppearance(id:string){
  const target=`${browserAuthGeneration()}:${id}`;
  for(const asset of appearanceAssets.get(target)??[])renderedImages.delete(asset);
  appearanceAssets.delete(target);savedAppearances.delete(target);appearanceStates.delete(target);appearanceRevisions.delete(target);
  for(const listener of listeners)listener();
}
/** Test seam: forget every Business appearance, so one test's load is not the next test's mark. */
export function resetBusinessAppearances(){
  for(const store of [savedAppearances,appearanceAssets,renderedImages,appearanceStates,appearanceRevisions])store.clear();
}
export function profileIdentity(profile: BusinessProfile): IdentityAppearance {
  if (profile.appearance.kind !== "image") return profile.appearance;
  const rendered=profile.image?renderedImages.get(`${browserAuthGeneration()}:${profile.image.asset_id}`):null;
  if (!profile.image || !rendered) return { kind: "default" };
  return { kind: "image", source: rendered, rendered, asset_id: profile.image.asset_id, width: profile.image.width, height: profile.image.height, crop: profile.appearance.crop };
}
export async function publishBusinessAppearance(value: BusinessProfile,signal?:AbortSignal) {
  const generation=browserAuthGeneration();
  const target=`${generation}:${value.space_id}`;
  if((appearanceRevisions.get(target)??-1)>value.revision)return;
  appearanceRevisions.set(target,value.revision);
  if(value.image){const assets=appearanceAssets.get(target)??new Set<string>();assets.add(`${generation}:${value.image.asset_id}`);appearanceAssets.set(target,assets);}
  if(value.appearance.kind==="image"&&!value.image?.rendered_url){failBusinessAppearance(value.space_id);return;}
  if(value.appearance.kind==="image"&&value.image?.rendered_url){
    appearanceStates.set(target,"loading");for(const listener of listeners)listener();
    try{
      const rendered=await identityPictureData(value.image.rendered_url,value.image.rendered_version?{name:value.image.rendered_version,proof:"immutable-address"}:null,signal);
      signal?.throwIfAborted();requireBrowserAuthGeneration(generation);
      if(appearanceRevisions.get(target)!==value.revision)return;
      renderedImages.set(`${generation}:${value.image.asset_id}`,rendered);
    }catch{if(!signal?.aborted&&browserAuthGeneration()===generation&&appearanceRevisions.get(target)===value.revision)failBusinessAppearance(value.space_id);return;}
  }
  signal?.throwIfAborted();requireBrowserAuthGeneration(generation);
  if(appearanceRevisions.get(target)!==value.revision)return;
  savedAppearances.set(target, profileIdentity(value));
  appearanceStates.set(`${generation}:${value.space_id}`,"ready");
  for (const listener of listeners) listener();
}
type AppearanceCommandState = { upload:string;save:string;asset_id?:string;crop?:IdentityCrop;revision?:number };
export function appearanceCommand(id: string, value: IdentityAppearance, saved?: BusinessProfile, scope = currentScope(), state:AppearanceCommandState = {upload:crypto.randomUUID(),save:crypto.randomUUID()}, onProgress?:()=>void) {
  let asset: { asset_id: string } | undefined = state.asset_id?{asset_id:state.asset_id}:undefined;
  return async () => {
    state.revision ??= saved?.revision ?? (await getBusinessProfile(id, undefined, scope)).revision;
    onProgress?.();
    let next: BusinessProfile["appearance"];
    if (value.kind !== "image") next = value;
    else {
      state.crop=value.crop;onProgress?.();
      if (value.asset_id) asset = { asset_id: value.asset_id };
      if (!asset) {
        const blob = value.file ?? await (await fetch(value.source)).blob();
        const { query, headers, body } = identityPictureRequest(blob, value.crop);
        query.set("expected_revision", String(state.revision));
        try {
          const response = await businessSettingsRequest(
            `/business/spaces/${encodeURIComponent(id)}/appearance/assets?${query}`,
            { method: "POST", headers: { ...headers, "Idempotency-Key": state.save }, body },
            scope,
          );
          return selectedProfile(response, id);
        } catch (error) {
          if (error && typeof error === "object" && "status" in error && error.status === 409) {
            state.revision = undefined;
            state.save = crypto.randomUUID();
            onProgress?.();
          }
          throw error;
        }
      }
      next = { kind: "image", asset_id: asset.asset_id, crop: value.crop satisfies IdentityCrop };
    }
    try{return await saveBusinessProfile(id, { expected_revision: state.revision, appearance: next }, state.save, scope);}
    catch(error){if(error&&typeof error==="object"&&"status" in error&&error.status===409){state.revision=undefined;state.save=crypto.randomUUID();onProgress?.();}throw error;}
  };
}
const createdSpace = z.object({ id: z.string(), name: z.string().nullable(), country: z.enum(["DO", "US", "CA"]), currency: z.string(), logo_url: z.string().nullable() });
export const businessCreationState = z.object({key:z.string().min(1),upload:z.string().min(1),save:z.string().min(1),asset_id:z.string().optional(),crop:crop.optional(),revision:z.number().int().nonnegative().optional(),created:z.object({id:z.string()}).optional()});
export type BusinessCreationState = z.infer<typeof businessCreationState>;
async function createdGrant(id:string,scope:Scope,signal?:AbortSignal){
  const directory = z.object({ spaces: z.array(z.object({ space_id: z.string(), grant_id: z.string() })) }).parse(await businessSettingsRequest("/business/spaces", {signal}, scope));
  const selected = directory.spaces.find(item => item.space_id === id);
  if (!selected) throw new Error("Created Business is not accessible");
  return selected;
}
/** The picture and its save travel in one request, so a lost reply leaves no asset ID behind. When the server
 * already shows that crop, its asset completes the recorded save, which then replays under the same key. */
export async function recoverCreationPicture(state:BusinessCreationState,userId:string,signal?:AbortSignal):Promise<BusinessCreationState|undefined>{
  if(!state.created||!state.crop||state.asset_id)return undefined;
  const selection=getChosenGrant();
  const {grant_id}=await createdGrant(state.created.id,{selection,grant:selection,userId},signal);
  const {appearance}=await getBusinessProfile(state.created.id,signal,{selection,grant:grant_id,userId});
  const crop=state.crop;
  if(appearance.kind!=="image"||(["mode","zoom","x","y"] as const).some(field=>appearance.crop[field]!==crop[field]))return undefined;
  return {...state,asset_id:appearance.asset_id};
}
export function createBusinessCommand(input: { name: string; country: "DO" | "US" | "CA"; appearance: IdentityAppearance;userId?:string }, restored?: BusinessCreationState, onProgress?: (state:BusinessCreationState)=>void) {
  const state = restored ?? {key:crypto.randomUUID(),upload:crypto.randomUUID(),save:crypto.randomUUID()};
  const key = state.key, selection = getChosenGrant();
  let created: {id:string} | undefined = state.created;
  let finishAppearance: ReturnType<typeof appearanceCommand> | undefined;
  return {
    get created() { return created; },
    async run() {
      onProgress?.(state);
      created ??= createdSpace.parse(await businessSettingsRequest("/business/spaces", { method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ name: input.name, country: input.country }) }, { selection, grant: selection,userId:input.userId }));
      state.created={id:created.id};onProgress?.(state);
      const selected = await createdGrant(created.id, { selection, grant: selection,userId:input.userId });
      let accepted:BusinessProfile|undefined;
      if(state.asset_id&&state.crop&&input.appearance.kind==="default"){
        state.revision??=(await getBusinessProfile(created.id,undefined,{selection,grant:selected.grant_id,userId:input.userId})).revision;
        onProgress?.(state);
        try{accepted=await saveBusinessProfile(created.id,{expected_revision:state.revision,appearance:{kind:"image",asset_id:state.asset_id,crop:state.crop}},state.save,{selection,grant:selected.grant_id,userId:input.userId});}
        catch(error){if(error&&typeof error==="object"&&"status" in error&&error.status===409){state.revision=undefined;state.save=crypto.randomUUID();onProgress?.(state);}throw error;}
      }else if (input.appearance.kind !== "default") {
        finishAppearance ??= appearanceCommand(created.id, input.appearance, undefined, { selection, grant: selected.grant_id,userId:input.userId },state,()=>onProgress?.(state));
        accepted=await finishAppearance();
      }
      accepted??=await getBusinessProfile(created.id,undefined,{selection,grant:selected.grant_id,userId:input.userId});
      return {id:created.id,name:accepted.name,country:accepted.country,currency:accepted.currency,logo_url:null,grant_id:selected.grant_id};
    },
  };
}
