import {afterAll,afterEach,beforeAll,expect,test} from "bun:test";
import {GlobalRegistrator} from "@happy-dom/global-registrator";
import {act} from "react";
import {createRoot} from "react-dom/client";
import i18next from "i18next";
import {I18nextProvider} from "react-i18next";
import {pageInset} from "./support/page-inset";
import type {BusinessDataSource} from "../components/business-app/business-data";
import type {BusinessContextValue} from "../components/business-app/BusinessWorkspace";

beforeAll(()=>{GlobalRegistrator.register({url:"http://localhost/biz",settings:{navigation:{disableChildFrameNavigation:true}}});(globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;});
afterEach(async()=>{(await import("../components/business-app/foundation/toasts")).clearToasts();document.body.innerHTML="";window.localStorage.clear();});
afterAll(async()=>{await GlobalRegistrator.unregister();});

/** What the toast presenter would show right now. */
async function shownToasts(){
  const {useToasts}=await import("../components/business-app/foundation/toasts");
  const host=document.createElement("div"),root=createRoot(host);
  function Probe(){return <>{useToasts().map(toast=><p key={toast.id}>{toast.text}</p>)}</>;}
  await act(async()=>root.render(<Probe/>));
  const texts=[...host.querySelectorAll("p")].map(node=>node.textContent);
  await act(async()=>root.unmount());
  return texts;
}

async function mount(locale="es-419",live=false,sourceOverrides:Partial<BusinessDataSource>={}) {
  const {default:Profile}=await import("../app/design-workspace/BusinessProfilePreview");
  const {BusinessContext}=await import("../components/business-app/BusinessWorkspace");
  const {createFixtureBusinessDataSource}=await import("../components/business-app/fixture-data");
  const messages=locale === "en" ? (await import("../public/locales/en/common.json")).default : (await import("../public/locales/es-419/common.json")).default;
  const i18n=i18next.createInstance();await i18n.init({lng:locale,resources:{[locale]:{translation:messages}}});
  const fixture=createFixtureBusinessDataSource({chatAvailable:true});
  const context={invoicing:"sample" as const,source:live?{...fixture,mode:"live",...sourceOverrides}:fixture,chosen:{space_id:live?"55555555-5555-4555-8555-555555555555":"profile-test",name:"La Palma",role:"owner",permissions:["read","prepare","approve","manage"],capabilities:["read","prepare","approve"]},records:{workspace:{country:"DO"}},reload:()=>{},actions:{create:[]}} as unknown as BusinessContextValue;
  const host=document.createElement("div");document.body.append(host);const root=createRoot(host);
  await act(async()=>root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><Profile/></BusinessContext.Provider></I18nextProvider>));
  const button=(text:string,container:ParentNode=host)=>[...container.querySelectorAll<HTMLButtonElement>("button")].find(item=>item.textContent?.includes(text))!;
  const click=(element:HTMLElement)=>act(async()=>element.click());
  const type=(name:string,value:string)=>act(async()=>{const field=document.querySelector<HTMLInputElement>(`[name="${name}"]`)!;Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")?.set?.call(field,value);field.dispatchEvent(new Event("input",{bubbles:true}));});
  return {host,button,click,type,close:()=>act(async()=>root.unmount())};
}

test("a saved image must finish loading before editing and its read stops on unmount",async()=>{
 const previousFetch=globalThis.fetch,previousAuth=process.env.NEXT_PUBLIC_MOCK_AUTH;
 process.env.NEXT_PUBLIC_MOCK_AUTH="true";
 const signals:AbortSignal[]=[];
 globalThis.fetch=async(url,init)=>{
  if(String(url).includes("/assets/"))return new Promise((_resolve,reject)=>{const signal=init?.signal;if(!signal)throw new Error("Asset read needs an abort signal");signals.push(signal);signal.addEventListener("abort",()=>reject(new DOMException("Aborted","AbortError")),{once:true});});
  if(String(url).endsWith("/profile"))return Response.json({space_id:"55555555-5555-4555-8555-555555555555",name:"La Palma",country:"DO",currency:"DOP",revision:1,details:{},appearance:{kind:"image",asset_id:"profile-image",crop:{mode:"fit",zoom:1,x:0,y:0}},image:{asset_id:"profile-image",width:64,height:32,source_url:"http://127.0.0.1:4412/assets/source",rendered_url:"http://127.0.0.1:4412/assets/rendered"}});
  return Response.json({name:"La Palma",tax_id:null,can_edit:true});
 };
 const page=await mount("en",true);
 try{expect(signals.length).toBeGreaterThan(0);expect(page.button("Change image").disabled).toBe(true);}
 finally{await page.close();expect(signals.every(signal=>signal.aborted)).toBe(true);globalThis.fetch=previousFetch;if(previousAuth===undefined)delete process.env.NEXT_PUBLIC_MOCK_AUTH;else process.env.NEXT_PUBLIC_MOCK_AUTH=previousAuth;}
});

test("overview opens the shared non-modal right dossier, hides the checklist and restores it on close",async()=>{
  const page=await mount();try{
    expect(page.host.querySelector("input") === null).toBe(true);expect(page.host.textContent).toContain("Completa tu perfil");
    const opener=page.button("Identidad y datos fiscales");await page.click(page.host.querySelector<HTMLButtonElement>('[data-profile-checklist="name"]')!);
    expect(document.querySelector('[name="business-name"]')).not.toBeNull();expect(page.host.querySelector("#profile-next-title") === null).toBe(true);expect(opener.getAttribute("aria-expanded")).toBe("true");
    expect(document.querySelectorAll("#profile-section-dossier")).toHaveLength(1);
    const drawer=document.querySelector('[data-testid="side-drawer"]')!;expect(drawer.getAttribute("role")).toBe("region");expect(drawer.getAttribute("aria-modal")).toBeNull();
    expect(drawer.querySelector("#profile-section-dossier")).not.toBeNull();expect(page.host.querySelector("#profile-section-dossier") === null).toBe(true);
    expect(pageInset()).toBe("0px");
    await page.click(document.querySelector<HTMLButtonElement>('[aria-label="Cerrar"]')!);
    expect(page.host.querySelector("#profile-next-title")).not.toBeNull();expect(page.host.querySelector("input") === null).toBe(true);
    await act(async()=>new Promise(resolve=>requestAnimationFrame(resolve)));expect(document.activeElement === page.host.querySelector('[data-profile-checklist="name"]')).toBe(true);
  }finally{await page.close();}
});

test("changing sections asks before discarding drafts and summaries use saved contact facts",async()=>{
  const page=await mount();try{
    await page.click(page.button("Ubicación y contacto"));await page.type("profile-address","Calle Sol 10");
    expect(page.button("Ubicación y contacto").textContent).not.toContain("Calle Sol 10");
    await page.click(page.button("Presencia del negocio"));expect(document.querySelector('[role="alertdialog"]')).not.toBeNull();
    await page.click(page.button("Seguir editando",document));expect(document.querySelector<HTMLInputElement>('[name="profile-address"]')?.value).toBe("Calle Sol 10");
    await page.click(document.querySelector<HTMLButtonElement>('button[type="submit"]')!);expect(page.button("Ubicación y contacto").textContent).toContain("Calle Sol 10");
    await page.click(page.button("Presencia del negocio"));expect(document.querySelector('[role="alertdialog"]') === null).toBe(true);expect(document.querySelector('[name="profile-address"]') === null).toBe(true);expect(document.querySelector('[name="profile-website"]')).not.toBeNull();
    await page.type("profile-website","lapalma.do");await page.click(page.button("Identidad y datos fiscales"));await page.click(document.querySelector<HTMLButtonElement>('[data-testid="confirm-dialog-confirm"]')!);
    expect(document.querySelector('[name="business-name"]')).not.toBeNull();expect(page.button("Presencia del negocio").textContent).not.toContain("lapalma.do");
  }finally{await page.close();}
});

test("identity edits protect closing and invoicing reuses the same single right dossier",async()=>{
  const page=await mount("en");try{
    await page.click(page.button("Identity and tax details"));await page.type("business-name","Draft name");
    await page.click(document.querySelector<HTMLButtonElement>('[aria-label="Close"]')!);expect(document.querySelector('[role="alertdialog"]')).not.toBeNull();
    await page.click(document.querySelector<HTMLButtonElement>('[data-testid="confirm-dialog-confirm"]')!);expect(page.host.querySelector("#profile-next-title")).not.toBeNull();
    await page.click(page.button("Electronic invoicing"));expect(document.querySelector('iframe[src*="surface=invoicing"][src*="entry=profile"]')).not.toBeNull();expect(document.querySelectorAll('[data-testid="side-drawer"]')).toHaveLength(1);
  }finally{await page.close();}
});

test("identity marks its required field, never errors on an emptied name, and a successful save closes the panel",async()=>{
  const page=await mount();try{
    const opener=page.button("Identidad y datos fiscales");
    await page.click(opener);
    const name=document.querySelector<HTMLInputElement>('[name="business-name"]')!;
    const number=document.querySelector<HTMLInputElement>('[name="tax-id-value"]')!;
    const save=()=>document.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    expect(name.required).toBe(true);expect(name.getAttribute("aria-required")).toBe("true");expect(name.placeholder).toContain("Ej.");expect(number.required).toBe(false);expect(number.inputMode).toBe("numeric");expect(number.type).toBe("text");expect(number.placeholder).toBe("Ej. 131-23456-7");
    await page.type("business-name","");
    expect(save().disabled).toBe(true);expect(name.getAttribute("aria-invalid")).toBeNull();expect(document.getElementById(`${name.id}-note`)?.textContent).toBe("El negocio necesita un nombre");expect(document.querySelector('[data-testid="form-error-summary"]') === null).toBe(true);
    await page.type("business-name","La Palma actualizada");expect(save().disabled).toBe(false);expect(document.getElementById(`${name.id}-note`)?.textContent).toBe("");
    await page.type("tax-id-value","123");await page.click(save());expect(number.getAttribute("aria-invalid")).toBe("true");expect(document.querySelector('[name="business-name"]')).not.toBeNull();
    expect(await shownToasts()).toEqual([]);
    await page.type("tax-id-value","");await page.click(save());
    expect(document.querySelector('[name="business-name"]') === null).toBe(true);expect(document.querySelector('[data-testid="side-drawer"]') === null).toBe(true);
    expect(await shownToasts()).toEqual(["Datos guardados."]);
    await act(async()=>new Promise(resolve=>requestAnimationFrame(resolve)));expect(document.activeElement === opener).toBe(true);
  }finally{await page.close();}
});


test.each([["es-419","Ubicación y contacto","Agrega dirección, correo o teléfono.","Ver perfil","Abrir"],["en","Location and contact","Add an address, email or phone.","View profile","Open"]])("%s rows show a quiet action, the profile card is gone and focus returns to the row",async(locale,section,emptyHint,removed,open)=>{
  const page=await mount(locale);try{
    const trigger=page.button(section);
    expect(trigger.textContent).toContain(emptyHint);expect(trigger.textContent).toContain(open);expect(page.host.textContent).not.toContain(removed);
    await page.click(trigger);
    expect(document.querySelector('[data-testid="business-profile-card"]') === null).toBe(true);
    expect(page.host.querySelector("#profile-next-title") === null).toBe(true);expect(document.querySelectorAll('[data-testid="side-drawer"]')).toHaveLength(1);
    await page.click(document.querySelector<HTMLButtonElement>('[data-testid="side-drawer"] button[aria-label]')!);
    await act(async()=>new Promise(resolve=>requestAnimationFrame(resolve)));expect(document.activeElement === trigger).toBe(true);expect(page.host.querySelector("#profile-next-title")).not.toBeNull();
  }finally{await page.close();}
});

test("a row shows the saved value, never the draft discarded after it",async()=>{
  const page=await mount();try{
    await page.click(page.button("Ubicación y contacto"));await page.type("profile-email","saved@example.com");await page.click(document.querySelector<HTMLButtonElement>('button[type="submit"]')!);
    expect(document.querySelector('[name="profile-email"]') === null).toBe(true);await page.click(page.button("Ubicación y contacto"));
    await page.type("profile-email","draft@example.com");await page.click(page.button("Presencia del negocio"));expect(document.querySelector('[role="alertdialog"]')).not.toBeNull();
    await page.click(document.querySelector<HTMLButtonElement>('[data-testid="confirm-dialog-confirm"]')!);
    const row=page.button("Ubicación y contacto");expect(row.textContent).toContain("saved@example.com");expect(row.textContent).not.toContain("draft@example.com");expect(row.textContent).not.toContain("Agrega dirección");
  }finally{await page.close();}
});

test("a finished checklist item is checked and muted with no strikethrough",async()=>{
  const page=await mount();try{
    const name=page.host.querySelector<HTMLElement>('[data-profile-checklist="name"]')!;
    const label=name.querySelector<HTMLElement>("span:last-child")!;
    expect(name.querySelector("svg")).not.toBeNull();expect(label.className).toContain("text-[#56635e]");expect(label.style.textDecoration).toBe("");
  }finally{await page.close();}
});

test.each([["es-419","Ubicación y contacto","Guardar cambios"],["en","Location and contact","Save changes"]])("%s pinned footer submits its associated form, a refused save keeps the panel and drafts, a saved one closes it",async(locale,section,saveLabel)=>{
  const page=await savedProfilePage({locale,refuse:{"invalid-email":"invalid_business_email"}});try{
    await page.click(page.button(section));
    const footer=document.querySelector('[data-footer-slot]')!;
    const save=footer.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    const email=document.querySelector<HTMLInputElement>('[name="profile-email"]')!;
    expect(save.textContent).toBe(saveLabel);expect(save.form === email.form).toBe(true);expect(email.form?.contains(save)).toBe(false);expect(save.disabled).toBe(true);
    await page.type("profile-email","invalid-email");expect(save.disabled).toBe(false);await page.click(save);await page.saved();
    expect(await shownToasts()).toEqual([]);
    expect(document.querySelector<HTMLInputElement>('[name="profile-email"]') === email).toBe(true);expect(email.value).toBe("invalid-email");expect(email.getAttribute("aria-invalid")).toBe("true");expect(document.querySelector('[data-testid="form-error-summary"]')).not.toBeNull();await act(async()=>new Promise(resolve=>requestAnimationFrame(resolve)));expect(document.activeElement === email).toBe(true);
    expect(page.button(section).textContent).not.toContain("invalid-email");
    await page.type("profile-email","team@example.com");await act(async()=>new Promise(resolve=>setTimeout(resolve,340)));await page.click(save);await page.saved();
    expect(document.querySelector('[name="profile-email"]') === null).toBe(true);expect(document.querySelector('[data-testid="side-drawer"]') === null).toBe(true);expect(page.button(section).textContent).toContain("team@example.com");
    expect(await shownToasts()).toEqual([locale==="en"?"Details saved.":"Datos guardados."]);
    await act(async()=>new Promise(resolve=>requestAnimationFrame(resolve)));expect(document.activeElement === page.button(section)).toBe(true);
  }finally{await page.close();}
});

test("live Datos shows the server's confirmed legal name and its checklist item, and never one from browser storage",async()=>{
 const previousFetch=globalThis.fetch,previousAuth=process.env.NEXT_PUBLIC_MOCK_AUTH;
 process.env.NEXT_PUBLIC_MOCK_AUTH="true";
 let legalName:{value:string;confirmed_at:string}|null=null;
 globalThis.fetch=async(url)=>{
  if(String(url).endsWith("/profile"))return Response.json({space_id:"55555555-5555-4555-8555-555555555555",name:"La Palma",country:"DO",currency:"DOP",revision:1,details:{},appearance:{kind:"default"},image:null});
  return Response.json({name:"La Palma",tax_id:{type:"rnc",value:"131245678"},legal_name:legalName,can_edit:true});
 };
 const {invitationStorageKeys}=await import("../app/design-workspace/businessAccessPreviewState");
 window.localStorage.setItem(invitationStorageKeys("55555555-5555-4555-8555-555555555555").guide,JSON.stringify({registryResult:{status:"match",confirmedAt:"2026-10-24",queriedRnc:"131245678",record:{rnc:"131245678",legalName:"Nombre del navegador"}}}));
 const unconfirmed=await mount("es-419",true);
 try{
  expect(unconfirmed.host.textContent).not.toContain("Nombre del navegador");
  expect(unconfirmed.host.querySelector('[data-profile-checklist="legalName"] [aria-hidden="true"] svg') === null).toBe(true);
 }finally{await unconfirmed.close();}
 legalName={value:"Taller Palma de Ejemplo SRL",confirmed_at:"2026-11-09T12:00:00Z"};
 const confirmed=await mount("es-419",true);
 try{
  expect(confirmed.button("Identidad y datos fiscales").textContent).toContain("Taller Palma de Ejemplo SRL");
  expect(confirmed.host.querySelector('[data-profile-checklist="legalName"] [aria-hidden="true"] svg')).not.toBeNull();
 }finally{await confirmed.close();globalThis.fetch=previousFetch;if(previousAuth===undefined)delete process.env.NEXT_PUBLIC_MOCK_AUTH;else process.env.NEXT_PUBLIC_MOCK_AUTH=previousAuth;}
});

async function savedProfilePage({address = "", optional = false, registry, locale = "es-419", refuse = {}, holdFiscalSave = false, directory = null}: {address?: string; optional?: boolean; registry?: "missing" | "listed" | "failed" | "recover"; locale?: string; refuse?: Record<string,string>; holdFiscalSave?: boolean; directory?: import("@/lib/business-profile-api").LocationDirectory | null} = {}) {
  const previousFetch = globalThis.fetch;
  const previousAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  let details = {address, email: optional ? "team@example.com" : "", phone: optional ? "809-555-0100" : "", website: optional ? "https://example.com" : "", description: optional ? "Synthetic business" : ""};
  let finishSave: (() => void) | undefined;
  let finishFiscalSave: (() => void) | undefined;
  const patches: Record<string,string>[] = [];
  let finishLookup: (() => void) | undefined;
  const registryRequests: unknown[] = [];
  const requests: string[] = [];
  const profile = () => ({space_id:"55555555-5555-4555-8555-555555555555",name:"La Palma",country:"DO",currency:"DOP",revision:1,details,appearance:{kind:"default"},image:null,location_directory:directory});
  // The server's answer for typed details: the code for each value the test says it refuses.
  const refused = (typed: Record<string,string>) => {
    const fields = Object.fromEntries(Object.entries(typed).filter(([,value]) => refuse[value]).map(([field,value]) => [field,refuse[value]]));
    return Object.keys(fields).length ? Response.json({code:"invalid_business_details",context:{field_errors:fields}},{status:422}) : null;
  };
  globalThis.fetch = async (url, init) => {
    requests.push(new URL(String(url)).pathname);
    if(String(url).endsWith("/business/profile-details/check")) return refused(JSON.parse(String(init?.body))) ?? Response.json({});
    if(String(url).endsWith("/profile")) {
      if(init?.method === "PATCH") {
        const patch = JSON.parse(String(init.body));
        patches.push(patch.details);
        let answer: Response | null = null;
        await new Promise<void>(resolve => {finishSave = () => {answer = refused(patch.details); if(!answer) details = {...details, ...patch.details}; resolve();};});
        if(answer) return answer;
      }
      return Response.json(profile());
    }
    if(String(url).endsWith("/business/fiscal-profile") && init?.method === "PATCH" && holdFiscalSave) {
      const input = JSON.parse(String(init.body));
      await new Promise<void>(resolve => {finishFiscalSave = resolve;});
      return Response.json({name:input.name,tax_id:input.tax_id,legal_name:null,can_edit:true,retyped_drafts:0});
    }
    if(String(url).endsWith("/business/fiscal-profile")) return Response.json({name:"La Palma",tax_id:{type:"rnc",value:"131245678"},legal_name:registry ? null : {value:"Taller Palma de Ejemplo SRL",confirmed_at:"2026-11-09T12:00:00Z"},can_edit:true});
    if(String(url).endsWith("/business/fiscal-profile/registry")) {
      const body = JSON.parse(String(init?.body));
      registryRequests.push(body);
      const attempt = registryRequests.length;
      await new Promise<void>(resolve => {finishLookup = resolve;});
      if(registry === "failed" || registry === "recover" && attempt === 1) return Response.json({detail:"unavailable"},{status:503});
      return Response.json({tax_id:body.tax_id,verification:registry === "listed" ? "verificado" : "sin_verificar",record:registry === "listed" ? {rnc:body.tax_id.value,name:"Taller Palma de Ejemplo SRL",trade_name:null,status:"ACTIVO",file_date:null} : null,checked_at:"2026-11-11T12:00:00Z"});
    }
    throw new Error(`Unexpected request: ${url}`);
  };
  const {lookupRegistry,setLegalName} = await import("../lib/business-dgii");
  const page = await mount(locale, true, registry ? {lookupRegistry,saveLegalName:setLegalName} : {});
  return {...page, registryRequests, requests, patches, registrySettled: () => act(async () => finishLookup?.()), saved: () => act(async () => finishSave?.()), fiscalSaved: () => act(async () => finishFiscalSave?.()), close: async () => {
    await page.close();
    globalThis.fetch = previousFetch;
    if(previousAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousAuth;
  }};
}

test("opening contact uses the directory from the already-loaded profile", async () => {
  const page = await savedProfilePage({directory:{version:"2020-01",provinces:[
    {code:"DO-01",name:"Provincia sintética",municipalities:[{code:"0101",name:"Municipio sintético"}]},
  ]}});
  try {
    const before = page.requests.slice();
    await page.click(page.button("Ubicación y contacto"));
    expect(page.requests).toEqual(before);
    expect(before.filter(path => path.endsWith("/profile")).length).toBe(1);
    const province = document.querySelector<HTMLButtonElement>('[role="combobox"][id$="-province"]')!;
    expect(province.disabled).toBe(false);
    await page.click(province);
    expect([...document.querySelectorAll('[role="option"]')].map(option => option.textContent))
      .toEqual(["Elige una provincia", "Provincia sintética"]);
    expect(page.requests).toEqual(before);
  } finally { await page.close(); }
});

test.each([
  ["Ubicación y contacto","profile-address","Calle Sol 10",{address:"Calle Sol 10"}],
  ["Presencia del negocio","profile-description","Taller de ejemplo",{description:"Taller de ejemplo"}],
] as const)("%s saves only the fields that changed, so a saved value the rules now refuse does not block another field", async (section, name, typed, sent) => {
  const page = await savedProfilePage({optional:true, refuse:{"809-555-0100":"invalid_business_phone_region","https://example.com":"invalid_business_website"}});
  try {
    await page.click(page.button(section));
    await page.type(name, typed);
    await page.click(document.querySelector<HTMLButtonElement>('button[type="submit"]')!);
    await page.saved();
    expect(page.patches).toEqual([sent]);
    expect(document.querySelector('[data-testid="side-drawer"]') === null).toBe(true);
    expect(page.button(section).textContent).toContain(typed);
    expect(await shownToasts()).toEqual(["Datos guardados."]);
  } finally {await page.close();}
});

test("an identity save that ends after its panel was left does not close the panel open now or drop its draft", async () => {
  const page = await savedProfilePage({holdFiscalSave:true});
  try {
    await page.click(page.button("Identidad y datos fiscales"));
    await page.type("business-name", "La Palma actualizada");
    await page.click(document.querySelector<HTMLButtonElement>('button[type="submit"]')!);
    await page.click(page.button("Ubicación y contacto"));
    await page.click(document.querySelector<HTMLButtonElement>('[data-testid="confirm-dialog-confirm"]')!);
    await page.type("profile-address", "Calle Sol 10");
    await page.fiscalSaved();
    expect(document.querySelector<HTMLInputElement>('[name="profile-address"]')?.value).toBe("Calle Sol 10");
    expect(await shownToasts()).toEqual([]);
    await page.click(page.button("Presencia del negocio"));
    expect(document.querySelector('[role="alertdialog"]')).not.toBeNull();
  } finally {await page.close();}
});

test("the profile counts only basic saved facts and optional rows do not ask for completion", async () => {
  const page = await savedProfilePage();
  try {
    expect(page.host.textContent).toContain("Completa tu perfil");
    expect(page.host.querySelector('[data-profile-checklist="address"] [aria-hidden="true"] svg') === null).toBe(true);
    for(const key of ["email", "phone", "website", "description"]) {
      const row = page.host.querySelector(`[data-profile-checklist="${key}"]`)!;
      expect(row.querySelector("svg.lucide-plus")).not.toBeNull();
      expect(row.textContent).not.toContain("Pendiente");
    }
    const help = page.host.querySelector<HTMLButtonElement>('[aria-label="Más sobre RNC o cédula"]');
    expect(help).not.toBeNull();
    expect(help?.closest('[data-profile-checklist]') === null).toBe(true);
    await page.click(help!);
    expect(document.querySelector('[data-testid="side-drawer"]') === null).toBe(true);
  } finally {await page.close();}
});

test.each([false, true])("a new visit with the five basics saved hides the checklist even with optional saved=%s", async (optional) => {
  const page = await savedProfilePage({address:"Calle Sol 10", optional});
  try {
    expect(page.host.textContent).toContain("Calle Sol 10");
    expect(page.host.textContent).not.toContain("Completa tu perfil");
    expect(page.host.textContent).not.toContain("Tu perfil está listo");
    expect(page.host.querySelector('[data-testid="settings-columns"] > div')?.className).toContain("max-w-[40rem]");
  } finally {await page.close();}
});

test("the last basic fact shows the done moment only after its save, once for this visit", async () => {
  const page = await savedProfilePage();
  try {
    await page.click(page.button("Ubicación y contacto"));
    await page.type("profile-address", "Calle Sol 10");
    await page.click(document.querySelector<HTMLButtonElement>('button[type="submit"]')!);
    expect(page.host.textContent).not.toContain("Tu perfil está listo");
    await page.saved();
    expect(document.querySelector('[data-testid="side-drawer"]') === null).toBe(true);
    expect(page.host.querySelector("#profile-next-title")?.textContent).toBe("Tu perfil está listo");
    expect(page.host.textContent).toContain("Revisa los datos guardados de tu negocio.");
    const announcement = [...page.host.querySelectorAll('[role="status"]')].find(node => node.textContent === "Tu perfil está listo");
    expect(announcement).toBeDefined();
    await page.click(page.button("Presencia del negocio"));
    await page.click(document.querySelector<HTMLButtonElement>('[aria-label="Cerrar"]')!);
    expect([...page.host.querySelectorAll('[role="status"]')].find(node => node.textContent === "Tu perfil está listo") === announcement).toBe(true);
    for (const address of ["", "Calle Sol 10"]) {
      await page.click(page.button("Ubicación y contacto"));
      await page.type("profile-address", address);
      await page.click(document.querySelector<HTMLButtonElement>('button[type="submit"]')!);
      await page.saved();
      expect(announcement?.textContent).toBe("Tu perfil está listo");
    }
  } finally {await page.close();}
  const reload = await savedProfilePage({address:"Calle Sol 10"});
  try {expect(reload.host.querySelector("#profile-next-title") === null).toBe(true);} finally {await reload.close();}
});

test("the phone's folded checklist counts only the five basics", async () => {
  const previous = window.innerWidth;
  window.happyDOM.setWindowSize({width:390,height:844});
  const page = await savedProfilePage({optional:true});
  try {expect(page.host.textContent).toContain("4 de 5 listos");}
  finally {await page.close();window.happyDOM.setWindowSize({width:previous,height:768});}
});


test.each([false, true])("optional saved=%s uses the saved fact's icon without changing progress", async (optional) => {
  const page = await savedProfilePage({optional});
  try {
    for(const key of ["email", "phone", "website", "description"]) {
      const row = page.host.querySelector(`[data-profile-checklist="${key}"]`)!;
      expect(Boolean(row.querySelector("svg.lucide-check"))).toBe(optional);
      expect(Boolean(row.querySelector("svg.lucide-plus"))).toBe(!optional);
      if(optional) {
        expect(row.querySelector('[aria-hidden="true"]')?.className).toContain("bg-[#2f5a49]");
        expect(row.querySelector("span:last-child")?.className).toContain("text-[#56635e]");
      }
    }
    expect(page.host.querySelector("#profile-next-title")?.textContent).toBe("Completa tu perfil");
  } finally {await page.close();}
});

test.each(["es-419", "en"])("%s checklist help has its own accessible name and the tooltip description", async (locale) => {
  const page = await savedProfilePage({locale});
  try {
    for(const key of ["taxId", "legalName"]) {
      const row = page.host.querySelector<HTMLButtonElement>(`[data-profile-checklist="${key}"]`)!;
      const help = row.parentElement!.querySelector<HTMLButtonElement>('button[aria-label]')!;
      expect(help).not.toBeNull();
      const label = row.querySelector("span:last-child")!.firstChild!.textContent;
      expect(help.getAttribute("aria-label")).toBe(`${locale === "en" ? "More about" : "Más sobre"} ${label}`);
      expect(help.getAttribute("aria-label")).not.toBe(row.textContent);
      await act(async () => help.dispatchEvent(new MouseEvent("mouseover", {bubbles:true})));
      await act(async () => new Promise(resolve => setTimeout(resolve,310)));
      const description = document.getElementById(help.getAttribute("aria-describedby")!);
      expect(description?.getAttribute("role")).toBe("tooltip");
      expect(description?.textContent?.trim()).toBe(key === "taxId"
        ? locale === "en" ? "Used in your 606 and 607 reports." : "Va en tus reportes 606 y 607."
        : locale === "en" ? "The name the DGII has for your RNC." : "El nombre que la DGII tiene para tu RNC.");
      await act(async () => help.dispatchEvent(new MouseEvent("mouseout", {bubbles:true})));
    }
  } finally {await page.close();}
});

test.each(["missing", "listed", "failed"] as const)("registry %s controls whether an unconfirmed legal name can finish the checklist", async (registry) => {
  const page = await savedProfilePage({registry});
  try {
    expect(page.registryRequests).toEqual([{tax_id:{type:"rnc",value:"131245678"}}]);
    expect(page.host.textContent).not.toContain("Tu perfil está listo");
    await page.registrySettled();
    await page.click(page.button("Ubicación y contacto"));
    await page.type("profile-address", "Calle Sol 10");
    await page.click(document.querySelector<HTMLButtonElement>('button[type="submit"]')!);
    await page.saved();
    expect(page.host.querySelector("#profile-next-title")?.textContent).toBe(registry === "missing" ? "Tu perfil está listo" : "Completa tu perfil");
  } finally {await page.close();}
});

test("a fresh complete unlisted profile does not replay completion while its registry read loads", async () => {
  const page = await savedProfilePage({registry:"missing",address:"Calle Sol 10"});
  try {
    expect(page.host.textContent).not.toContain("Tu perfil está listo");
    await page.registrySettled();
    expect(page.host.querySelector("#profile-next-title") === null).toBe(true);
  } finally {await page.close();}
});


test("returning from identity rechecks a failed registry lookup before completing an unlisted profile", async () => {
  const page = await savedProfilePage({registry:"recover",address:"Calle Sol 10"});
  try {
    await page.registrySettled();
    expect(page.host.querySelector("#profile-next-title")?.textContent).toBe("Completa tu perfil");
    await page.click(page.host.querySelector<HTMLButtonElement>('[data-profile-checklist="legalName"]')!);
    expect(page.registryRequests).toHaveLength(2);
    await page.registrySettled();
    expect(document.querySelector('[data-testid="legal-name"]')?.getAttribute("data-legal-name-status")).toBe("unverified");
    await page.click(document.querySelector<HTMLButtonElement>('[aria-label="Cerrar"]')!);
    expect(page.registryRequests).toHaveLength(3);
    await act(async () => new Promise(resolve => requestAnimationFrame(resolve)));
    const opener = page.host.querySelector<HTMLButtonElement>('[data-profile-checklist="legalName"]');
    expect(opener).not.toBeNull();
    expect(document.activeElement === opener).toBe(true);
    await page.registrySettled();
    expect(document.activeElement === opener).toBe(true);
    expect(page.host.querySelector("#profile-next-title")?.textContent).toBe("Tu perfil está listo");
  } finally {await page.close();}
});
