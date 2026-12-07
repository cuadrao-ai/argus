import { wholeTaxId, type FiscalProfileInput, type TaxId } from "@/lib/business-dgii";
import { invitationStorageKeys } from "./businessAccessPreviewState";

type StorageLike = Pick<Storage, "getItem" | "setItem">;
type Saved = Record<string, unknown>;
const object = (value: unknown): Saved => value && typeof value === "object" && !Array.isArray(value) ? value as Saved : {};
const text = (value: unknown) => typeof value === "string" ? value.trim() : "";
const digits = (value: unknown) => text(value).replace(/[ -]/g, "");
function read(storage: StorageLike, businessId: string): Saved {
  try { return object(JSON.parse(storage.getItem(invitationStorageKeys(businessId).guide) || "{}")); } catch { return {}; }
}

export const providedDetailFields = ["address", "province", "municipality", "email", "phone", "website", "description"] as const;
export type ProvidedDetailField = typeof providedDetailFields[number];
export type BusinessProvidedDetails = Record<ProvidedDetailField, string>;
export function normalizeBusinessProvidedDetails(value: unknown): BusinessProvidedDetails {
  const input = object(value);
  return Object.fromEntries(providedDetailFields.map(field => [field,text(input[field])])) as BusinessProvidedDetails;
}
/** The local preview has no server, so it has no format rules: it keeps what was typed. */
export function saveBusinessProvidedDetails(storage: StorageLike,businessId:string,input:BusinessProvidedDetails): BusinessProvidedDetails {
  const details = normalizeBusinessProvidedDetails(input);
  const saved = read(storage,businessId);
  saved.businessProvidedDetails = details;
  storage.setItem(invitationStorageKeys(businessId).guide,JSON.stringify(saved));
  return details;
}
export function readBusinessProfilePreview(storage: StorageLike, businessId: string, name: string, country?: string | null) {
  const saved = read(storage, businessId);
  const workspace = object(saved.workspace), details = object(saved.businessDetails);
  const cedula = object(saved.profileTaxId);
  const rnc = digits(details.enteredRnc);
  const taxId: TaxId | null = cedula.type === "cedula" && digits(cedula.value) ? {type:"cedula",value:digits(cedula.value)} : rnc ? {type:"rnc",value:rnc} : null;
  const providedDetails = normalizeBusinessProvidedDetails(saved.businessProvidedDetails);
  // The legal name is the server fiscal profile's alone; browser storage never supplies one.
  return {name:text(name) || text(workspace.name),country:text(country) || text(workspace.country) || null,taxId,providedDetails};
}

/** Only the named synthetic review business starts with saved values, so a row shows both states. */
export function seedProfilePreview(storage: StorageLike, businessId: string) {
  if(businessId !== "fixture-space") return false;
  const saved = read(storage, businessId);
  if(saved.profileFixtureVersion === 1) return false;
  saved.profileFixtureVersion = 1;
  saved.businessDetails = {...object(saved.businessDetails),enteredRnc:"131245678"};
  saved.businessProvidedDetails = normalizeBusinessProvidedDetails({address:"Calle El Conde 101",province:"Distrito Nacional",municipality:"Santo Domingo",phone:"+1 809 555 0142"});
  storage.setItem(invitationStorageKeys(businessId).guide, JSON.stringify(saved));
  return true;
}

/** The local preview has no server to name the number's kind, so the number's length names it. Answers with what it kept. */
export function saveBusinessProfilePreview(storage: StorageLike, businessId: string, input: FiscalProfileInput): TaxId | null {
  const saved = read(storage, businessId), details = object(saved.businessDetails);
  const taxId = input.tax_id ? wholeTaxId(input.tax_id.value) : null;
  const rnc = taxId?.type === "rnc" ? taxId.value : "";
  saved.workspace = {...object(saved.workspace),name:input.name};
  saved.businessDetails = {...details,enteredRnc:rnc};
  saved.taxnumber = rnc;
  if(taxId?.type === "cedula") saved.profileTaxId = taxId;
  else delete saved.profileTaxId;
  storage.setItem(invitationStorageKeys(businessId).guide, JSON.stringify(saved));
  return taxId;
}
