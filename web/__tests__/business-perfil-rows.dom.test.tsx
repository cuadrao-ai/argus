import {afterAll,afterEach,beforeAll,expect,test} from "bun:test";
import {GlobalRegistrator} from "@happy-dom/global-registrator";
import {act} from "react";
import {createRoot} from "react-dom/client";
import i18next from "i18next";
import {I18nextProvider} from "react-i18next";
import spanish from "../public/locales/es-419/common.json";
import english from "../public/locales/en/common.json";
import type {BusinessContextValue} from "../components/business-app/BusinessWorkspace";
import type {FiscalProfile} from "../lib/business-dgii";
import type {LocationDirectory} from "../lib/business-profile-api";
import {createReadCache,NO_READ_CACHE,type ReadCache} from "../lib/read-cache";
import {assertDialogSheetFit} from "./helpers/assert-dialog-sheet-fit";

// Negocio › Perfil: one fact to a row. A row opens in place and saves that one fact, the RNC has its own step,
// and what a person may change comes from the server: `can_edit` for the name and the RNC, `manage` for the rest.
const SPACE="55555555-5555-4555-8555-555555555555";
const OWNER=["read","prepare","approve","manage","assign_owner","download","export"];
const ROLES={owner:OWNER,admin:OWNER.filter(item=>item!=="assign_owner"),editor:["read","prepare","download","export"],viewer:["read"]} as const;
type Details=Record<"address"|"province"|"municipality"|"email"|"phone"|"website"|"description",string>;
type Call={method:string;path:string;body:Record<string,unknown>|null};

let previousFetch:typeof fetch,previousAuth:string|undefined;
beforeAll(()=>{GlobalRegistrator.register({url:"http://localhost/biz",settings:{navigation:{disableChildFrameNavigation:true}}});(globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;previousFetch=globalThis.fetch;previousAuth=process.env.NEXT_PUBLIC_MOCK_AUTH;process.env.NEXT_PUBLIC_MOCK_AUTH="true";});
afterEach(async()=>{(await import("../components/business-app/foundation/toasts")).clearToasts();document.body.innerHTML="";window.localStorage.clear();globalThis.fetch=previousFetch;});
afterAll(async()=>{if(previousAuth===undefined)delete process.env.NEXT_PUBLIC_MOCK_AUTH;else process.env.NEXT_PUBLIC_MOCK_AUTH=previousAuth;await GlobalRegistrator.unregister();});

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

const flush=async()=>{for(let index=0;index<6;index+=1)await act(async()=>{await new Promise(resolve=>setTimeout(resolve,0));});};
const DIRECTORY:LocationDirectory={version:"2020-01",provinces:[
  {code:"DO-01",name:"Provincia sintética",municipalities:[{code:"0101",name:"Municipio sintético"}]},
  {code:"DO-02",name:"Otra provincia",municipalities:[{code:"0201",name:"Otro municipio"}]},
]};
type Reply=(call:Call)=>Response|null;

/** A live server for one Business: its profile, its fiscal profile, the detail check, and every call in order. */
function server({fiscal={},details={},directory=DIRECTORY,country="DO",detailsReply,fiscalReply,check,retyped=0,hold,holdFiscalRead}:{fiscal?:Partial<FiscalProfile>;details?:Partial<Details>;directory?:LocationDirectory|null;country?:string;detailsReply?:Reply;fiscalReply?:Reply;check?:(typed:Record<string,string>)=>Response;retyped?:number;/** A save waits for this before the server answers. */hold?:()=>Promise<void>;/** A fiscal read waits for this, then answers with what the server held when it was asked. */holdFiscalRead?:()=>Promise<void>}={}){
  const calls:Call[]=[];
  let revision=1;
  let appearance:unknown={kind:"default"};
  let saved:Details={address:"",province:"",municipality:"",email:"",phone:"",website:"",description:"",...details};
  let profile:FiscalProfile={name:"La Palma",tax_id:null,legal_name:null,can_edit:true,...fiscal};
  globalThis.fetch=(async(url:string|URL|Request,init?:RequestInit)=>{
    const path=new URL(String(url),"http://localhost").pathname.replace(/^.*\/api\/v1/,"");
    const method=init?.method??"GET";
    const body=init?.body?JSON.parse(String(init.body)):null;
    const call={method,path,body};
    calls.push(call);
    if(path==="/business/profile-details/check")return check?check(body):Response.json(body);
    if(path.endsWith("/profile")){
      if(method==="PATCH"){
        await hold?.();
        const refusal=detailsReply?.(call);
        if(refusal)return refusal;
        // As the server does: a save names the revision it read, and an older one is a conflict.
        if(body.expected_revision!==revision)return Response.json({code:"business_profile_conflict"},{status:409});
        saved={...saved,...body.details};appearance=body.appearance??appearance;revision+=1;
      }
      return Response.json({space_id:SPACE,name:profile.name,country,currency:"DOP",revision,details:saved,appearance,image:null,location_directory:directory});
    }
    if(path==="/business/fiscal-profile"&&method==="PATCH"){
      await hold?.();
      const refusal=fiscalReply?.(call);
      if(refusal)return refusal;
      const digits=body.tax_id?String(body.tax_id.value).replace(/\D/g,""):"";
      // The Business's revision counts its name too.
      if(body.name!==profile.name)revision+=1;
      profile={...profile,name:body.name,tax_id:digits?{type:digits.length===11?"cedula":"rnc",value:digits}:null};
      return Response.json({...profile,retyped_drafts:retyped});
    }
    if(path==="/business/fiscal-profile"){const asked=profile;await holdFiscalRead?.();return Response.json(asked);}
    throw new Error(`Unexpected request: ${method} ${path}`);
  }) as typeof fetch;
  const writes=()=>calls.filter(call=>call.method!=="GET"&&call.path!=="/business/profile-details/check");
  return {calls,writes};
}

async function mount({role="owner",locale="es-419",live=true,cache=NO_READ_CACHE}:{role?:keyof typeof ROLES;locale?:"es-419"|"en";live?:boolean;/** What an earlier visit kept. */cache?:ReadCache}={}){
  const {default:Profile}=await import("../app/design-workspace/BusinessProfilePreview");
  const {BusinessContext}=await import("../components/business-app/BusinessWorkspace");
  const {ReadCacheContext}=await import("../components/business-app/read-cache-context");
  const {createFixtureBusinessDataSource}=await import("../components/business-app/fixture-data");
  const i18n=i18next.createInstance();await i18n.init({lng:locale,resources:{[locale]:{translation:locale==="en"?english:spanish}},interpolation:{escapeValue:false}});
  const fixture=createFixtureBusinessDataSource({chatAvailable:true});
  const dirty:boolean[]=[];
  const reloads:number[]=[];
  const context={invoicing:"sample" as const,source:live?{...fixture,mode:"live"}:fixture,chosen:{space_id:live?SPACE:"profile-test",name:"La Palma",role:role==="owner"?"owner":"accountant",business_role:role,permissions:[...ROLES[role]]},records:{workspace:{country:"DO"}},reload:()=>{reloads.push(1);},chooseBusiness:()=>{},openPanel:()=>{},actions:{create:[]}} as unknown as BusinessContextValue;
  const host=document.createElement("div");document.body.append(host);const root=createRoot(host);
  const onDirtyChange=(value:boolean)=>{dirty.push(value);};
  await act(async()=>root.render(<I18nextProvider i18n={i18n}><ReadCacheContext.Provider value={cache}><BusinessContext.Provider value={context}><Profile onDirtyChange={onDirtyChange}/></BusinessContext.Provider></ReadCacheContext.Provider></I18nextProvider>));
  await flush();
  const row=(fact:string)=>host.querySelector<HTMLElement>(`[data-fact="${fact}"]`)!;
  const label=(fact:string)=>row(fact).querySelector("[data-row-label]")?.firstChild?.textContent;
  const value=(fact:string)=>row(fact).querySelector("[data-row-value]")?.textContent;
  const control=(fact:string,start:string)=>[...row(fact).querySelectorAll<HTMLButtonElement>("button[aria-label]")].find(item=>item.getAttribute("aria-label")?.startsWith(start));
  const click=async(element:HTMLElement|null|undefined)=>{expect(element).toBeTruthy();await act(async()=>element!.click());await flush();};
  const field=(name:string)=>document.querySelector<HTMLInputElement|HTMLTextAreaElement>(`[name="${name}"]`)!;
  const type=async(name:string,text:string)=>{await act(async()=>{const target=field(name);Object.getOwnPropertyDescriptor(target instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:HTMLInputElement.prototype,"value")?.set?.call(target,text);target.dispatchEvent(new Event("input",{bubbles:true}));});await flush();};
  const words=locale==="en"?{edit:"Edit",save:"Save",cancel:"Cancel"}:{edit:"Editar",save:"Guardar",cancel:"Cancelar"};
  return {host,row,label,value,click,field,type,dirty,reloads,
    open:(fact:string)=>click(control(fact,words.edit)),save:(fact:string)=>click(control(fact,words.save)),cancel:(fact:string)=>click(control(fact,words.cancel)),
    pencil:(fact:string)=>control(fact,words.edit)??null,saveButton:(fact:string)=>control(fact,words.save)??null,
    leave:async(name:string)=>{await act(async()=>{field(name).focus();field(name).blur();});await flush();},
    close:()=>act(async()=>root.unmount())};
}

const FILLED={fiscal:{tax_id:{type:"rnc" as const,value:"131245678"},legal_name:{value:"Taller Palma de Ejemplo SRL",confirmed_at:"2026-11-09T12:00:00Z"}},details:{address:"Calle Sol 8",province:"DO-01",municipality:"0101",email:"hola@example.test",phone:"+1 809 555 0142",website:"https://example.test",description:"Taller de ejemplo"}};
const FACTS=["name","tax_id","legal_name","country","address","province","municipality","email","phone","website","description"];

test("the Dueño reads every fact as a row under its group, with nothing open and no checklist",async()=>{
  server(FILLED);
  const page=await mount();
  try{
    expect([...page.host.querySelectorAll("h3")].map(title=>title.textContent)).toEqual(["Identidad y datos fiscales","Ubicación y contacto","Presencia del negocio"]);
    expect([...page.host.querySelectorAll<HTMLElement>("[data-fact]")].map(item=>item.dataset.fact)).toEqual(FACTS);
    expect(FACTS.map(page.label)).toEqual(["Nombre del negocio","RNC","Razón social","País de operación","Dirección del negocio","Provincia","Municipio","Correo del negocio","Teléfono o WhatsApp","Sitio web","Descripción breve"]);
    expect(page.value("tax_id")).toBe("131245678");
    expect(page.value("legal_name")).toBe("Taller Palma de Ejemplo SRL Verificado");
    expect(page.value("country")).toBe("República Dominicana");
    expect(page.value("province")).toBe("Provincia sintética");
    expect(page.row("tax_id").querySelector("[data-row-help]")?.textContent).toBe("Va en tus reportes fiscales.");
    expect(page.row("legal_name").querySelector("[data-row-help]")?.textContent).toBe("El nombre registrado en la DGII.");
    expect(page.host.querySelectorAll("input, textarea").length).toBe(0);
    expect(page.host.textContent).not.toContain("Completa tu perfil");
    expect(page.host.querySelector('[data-testid="business-read-only"]')===null).toBe(true);
    expect(page.pencil("legal_name")===null).toBe(true);expect(page.pencil("country")===null).toBe(true);
    expect(page.dirty.includes(true)).toBe(false);
  }finally{await page.close();}
});

test("an empty Business says what each row lacks: the RNC row asks for it, the rest read Sin agregar",async()=>{
  server();
  const page=await mount();
  try{
    expect(page.label("tax_id")).toBe("RNC o cédula");
    expect(page.value("tax_id")).toBe("Agrega el RNC o la cédula del negocio.");
    expect(page.value("legal_name")).toBe("Sin agregar");
    expect(["address","email","phone","website","description"].map(page.value)).toEqual(Array(5).fill("Sin agregar"));
    expect(page.value("province")).toBe("Elige una provincia");expect(page.value("municipality")).toBe("Elige primero la provincia");
    expect(page.row("tax_id").querySelector('[data-testid="business-tax-id-edit"]')?.textContent).toBe("Editar");
  }finally{await page.close();}
});

test("a saved cédula names its row Cédula, and a number with no confirmed name reads Sin verificar",async()=>{
  server({fiscal:{tax_id:{type:"cedula",value:"00112345678"}}});
  const page=await mount();
  try{
    expect(page.label("tax_id")).toBe("Cédula");expect(page.value("tax_id")).toBe("00112345678");
    expect(page.value("legal_name")).toBe("Sin verificar");
  }finally{await page.close();}
});

test.each([["editor",false],["viewer",false],["admin",true],["owner",true]] as const)("%s: the server's permission decides who may change the rows (%s)",async(role,edits)=>{
  const {writes}=server({...FILLED,fiscal:{...FILLED.fiscal,can_edit:edits}});
  const page=await mount({role});
  try{
    const lock=page.host.querySelector('[data-testid="business-read-only"]');
    expect(lock?.textContent??null).toBe(edits?null:"Solo el dueño o un administrador puede cambiar estos datos.");
    expect(FACTS.filter(fact=>page.pencil(fact)!==null)).toEqual(edits?["name","tax_id","address","email","phone","website","description"]:[]);
    expect(page.host.querySelector('[data-testid="business-tax-id-edit"]')!==null).toBe(edits);
    expect(page.host.querySelectorAll('[aria-haspopup="listbox"]').length).toBe(edits?2:0);
    expect([...page.host.querySelectorAll("button")].some(item=>item.textContent==="Cambiar imagen")).toBe(edits);
    expect(page.value("province")).toBe("Provincia sintética");expect(page.value("address")).toBe("Calle Sol 8");
    if(!edits)expect(page.host.querySelectorAll("button").length).toBe(0);
    expect(writes()).toEqual([]);
  }finally{await page.close();}
});

test("someone who manages the Business but may not change its fiscal identity edits the details only",async()=>{
  server({...FILLED,fiscal:{...FILLED.fiscal,can_edit:false}});
  const page=await mount({role:"admin"});
  try{
    expect(page.pencil("name")===null).toBe(true);
    expect(page.host.querySelector('[data-testid="business-tax-id-edit"]')===null).toBe(true);
    expect(page.pencil("address")!==null).toBe(true);
  }finally{await page.close();}
});

test("a reader of a Business with no name and no RNC reads Mi negocio and Sin agregar",async()=>{
  server({fiscal:{name:null,can_edit:false}});
  const page=await mount({role:"viewer"});
  try{
    expect(page.value("name")).toBe("Mi negocio");
    expect(page.label("tax_id")).toBe("RNC o cédula");
    expect(page.value("tax_id")).toBe("Sin agregar");
  }finally{await page.close();}
});

test("a row opens in place, saves its one field, and closes on the saved value without a toast",async()=>{
  const {writes}=server(FILLED);
  const page=await mount();
  try{
    await page.open("address");
    expect(page.field("profile-address").value).toBe("Calle Sol 8");
    expect(document.activeElement===page.field("profile-address")).toBe(true);
    await page.type("profile-address","Calle Luna 20");
    expect(page.dirty.at(-1)).toBe(true);
    await page.save("address");
    expect(writes().map(call=>[call.method,call.path,call.body])).toEqual([["PATCH",`/business/spaces/${SPACE}/profile`,{details:{address:"Calle Luna 20"},expected_revision:1}]]);
    expect(page.host.querySelectorAll("input, textarea").length).toBe(0);
    expect(page.value("address")).toBe("Calle Luna 20");
    expect(page.dirty.at(-1)).toBe(false);
    // No workspace read shows an address, so the workspace is not asked again.
    expect(page.reloads.length).toBe(0);
    expect(await shownToasts()).toEqual([]);
    await page.open("description");
    expect(page.field("profile-description").tagName).toBe("TEXTAREA");
    await page.type("profile-description","Reparamos motores");
    await page.save("description");
    expect(writes().at(-1)?.body).toEqual({details:{description:"Reparamos motores"},expected_revision:2});
  }finally{await page.close();}
});

test("Cancelar and an unchanged save send nothing, and one row is open at a time",async()=>{
  const {writes}=server(FILLED);
  const page=await mount();
  try{
    await page.open("email");await page.type("profile-email","otro@example.test");
    await page.cancel("email");
    expect(page.value("email")).toBe("hola@example.test");expect(page.dirty.at(-1)).toBe(false);
    await page.open("email");await page.save("email");
    expect(page.host.querySelectorAll("input").length).toBe(0);
    await page.open("email");await page.open("website");
    expect([...page.host.querySelectorAll<HTMLInputElement>("input")].map(input=>input.name)).toEqual(["profile-website"]);
    expect(writes()).toEqual([]);
  }finally{await page.close();}
});

test("leaving the phone field asks the server, and the field takes the form the server would save",async()=>{
  const {calls}=server({...FILLED,check:typed=>Response.json(typed.phone?{phone:"+1 829 555 0199"}:typed)});
  const page=await mount();
  try{
    await page.open("phone");await page.type("profile-phone","8295550199");
    await page.leave("profile-phone");
    expect(calls.filter(call=>call.path==="/business/profile-details/check").map(call=>call.body)).toEqual([{phone:"8295550199"}]);
    expect(page.field("profile-phone").value).toBe("+1 829 555 0199");
  }finally{await page.close();}
});

test("a value the server refuses stays open with the server's reason under it, in both languages",async()=>{
  for(const [locale,line] of [["es-419",spanish.business.settings.profile_error_email],["en",english.business.settings.profile_error_email]] as const){
    const refused=()=>Response.json({code:"invalid_business_details",context:{field_errors:{email:"invalid_business_email"}}},{status:422});
    const {writes}=server({...FILLED,check:typed=>typed.email==="no-es-correo"?refused():Response.json(typed),detailsReply:refused});
    const page=await mount({locale});
    try{
      await page.open("email");await page.type("profile-email","no-es-correo");
      await page.leave("profile-email");
      const error=()=>page.host.querySelector('[data-testid="profile-row-error-email"]');
      expect(error()?.textContent).toBe(line);expect(error()?.getAttribute("role")).toBe("alert");
      expect(page.field("profile-email").getAttribute("aria-invalid")).toBe("true");
      expect(error()?.querySelector("button")==null).toBe(true);
      await page.save("email");
      expect(writes().length).toBe(1);
      expect(page.field("profile-email").value).toBe("no-es-correo");
      expect(error()?.textContent).toBe(line);
      await page.type("profile-email","hola@example.test");
      expect(error()===null).toBe(true);
    }finally{await page.close();}
  }
});

test("a save the server could not make offers Reintentar under the value, and the retry saves",async()=>{
  let fail=true;
  const {writes}=server({...FILLED,detailsReply:()=>fail?Response.json({code:"internal_error"},{status:500}):null});
  const page=await mount();
  try{
    await page.open("website");await page.type("profile-website","https://palma.example.test");
    await page.save("website");
    const error=page.host.querySelector('[data-testid="profile-row-error-website"]');
    expect(error?.textContent).toBe("No pudimos guardar estos datos. Intenta de nuevo. Reintentar");
    expect(page.row("website").contains(error)).toBe(true);
    expect(page.field("profile-website").value).toBe("https://palma.example.test");
    fail=false;
    await page.click(error?.querySelector("button"));
    expect(writes().map(call=>call.body?.details)).toEqual([{website:"https://palma.example.test"},{website:"https://palma.example.test"}]);
    expect(page.value("website")).toBe("https://palma.example.test");
    expect(page.host.querySelectorAll("input").length).toBe(0);
  }finally{await page.close();}
});

test("a save over someone else's newer change says so on the row and keeps what was typed",async()=>{
  server({...FILLED,detailsReply:()=>Response.json({code:"business_profile_conflict"},{status:409})});
  const page=await mount();
  try{
    await page.open("address");await page.type("profile-address","Calle Luna 20");
    await page.save("address");
    const error=page.host.querySelector('[data-testid="profile-row-error-address"]');
    expect(error?.textContent).toBe(spanish.identity.business_profile_conflict);
    expect(error?.querySelector("button")==null).toBe(true);
    expect(page.field("profile-address").value).toBe("Calle Luna 20");
  }finally{await page.close();}
});

test.each([["name","business-name","fiscalReply"],["address","profile-address","detailsReply"]] as const)("a %s save refused for lost access takes every fact off the screen and leaves nothing to discard",async(fact,field,reply)=>{
  server({...FILLED,[reply]:()=>Response.json({code:"permission_denied"},{status:403})});
  const page=await mount();
  try{
    await page.open(fact);await page.type(field,"Texto sin guardar");
    expect(page.dirty.at(-1)).toBe(true);
    await page.save(fact);
    expect(page.host.querySelectorAll("[data-fact], input, textarea").length).toBe(0);
    expect(page.host.textContent).toContain(spanish.business.lifecycle.errors.business_unavailable);
    expect(page.dirty.at(-1)).toBe(false);
  }finally{await page.close();}
});

test("Provincia and Municipio are picks from the profile's own directory, and a pick saves at once",async()=>{
  const {calls,writes}=server({...FILLED});
  const page=await mount();
  try{
    const before=calls.length;
    expect(calls.filter(call=>call.path.endsWith("/profile")).length).toBe(1);
    const province=page.row("province").querySelector<HTMLButtonElement>('[aria-haspopup="listbox"]')!;
    await page.click(province);
    expect([...document.querySelectorAll('[role="option"]')].map(option=>option.textContent)).toEqual(["Elige una provincia","Provincia sintética","Otra provincia"]);
    expect(calls.length).toBe(before);
    await page.click([...document.querySelectorAll<HTMLElement>('[role="option"]')].find(option=>option.textContent==="Otra provincia"));
    expect(writes().map(call=>call.body?.details)).toEqual([{province:"DO-02",municipality:""}]);
    expect(page.value("province")).toBe("Otra provincia");
    expect(page.value("municipality")).toBe("Elige un municipio");
    await page.click(page.row("municipality").querySelector<HTMLButtonElement>('[aria-haspopup="listbox"]'));
    await page.click([...document.querySelectorAll<HTMLElement>('[role="option"]')].find(option=>option.textContent==="Otro municipio"));
    expect(writes().at(-1)?.body?.details).toEqual({municipality:"0201"});
  }finally{await page.close();}
});

test("the name row saves through the fiscal profile, and an emptied name cannot be saved",async()=>{
  const {writes}=server(FILLED);
  const page=await mount();
  try{
    await page.open("name");
    expect(page.field("business-name").value).toBe("La Palma");
    await page.type("business-name","");
    expect(page.saveButton("name")?.disabled).toBe(true);
    expect(page.row("name").textContent).toContain("El negocio necesita un nombre");
    expect(page.row("name").querySelector('[role="alert"]')===null).toBe(true);
    await page.type("business-name","La Palma Motors");
    expect(page.saveButton("name")?.disabled).toBe(false);expect(page.dirty.at(-1)).toBe(true);
    await page.save("name");
    expect(writes().map(call=>[call.method,call.path,call.body])).toEqual([["PATCH","/business/fiscal-profile",{name:"La Palma Motors",previous_name:"La Palma",tax_id:FILLED.fiscal.tax_id,previous_tax_id:FILLED.fiscal.tax_id}]]);
    expect(page.value("name")).toBe("La Palma Motors");
    expect(page.host.querySelector("h2")?.textContent).toBe("La Palma Motors");
    expect(page.reloads.length).toBe(1);
  }finally{await page.close();}
});

test.each([["address","profile-address","Calle Luna 20","name","business-name"],["name","business-name","La Palma Motors","address","profile-address"]] as const)("while the %s save is on its way nothing else opens and no pick fires; what was asked for last opens when the save lands",async(fact,field,text,other,otherField)=>{
  let answer=()=>{};
  const {writes}=server({...FILLED,hold:()=>new Promise<void>(resolve=>{answer=resolve;})});
  const page=await mount();
  const province=()=>page.row("province").querySelector<HTMLButtonElement>('button[aria-haspopup="listbox"]');
  const step=()=>document.querySelector('[data-testid="business-tax-id-sheet"]');
  try{
    await page.open(fact);await page.type(field,text);
    await page.save(fact);
    expect(page.saveButton(fact)?.getAttribute("aria-busy")).toBe("true");
    await page.click(page.host.querySelector<HTMLButtonElement>('[data-testid="business-tax-id-edit"]'));
    expect(step()===null).toBe(true);
    for(const [row,name] of [["email","profile-email"],[other,otherField]]){await page.click(page.pencil(row));expect(page.field(name)==null).toBe(true);}
    expect(province()?.disabled).toBe(true);
    expect(page.field(field).value).toBe(text);expect(page.dirty.at(-1)).toBe(true);
    await act(async()=>{answer();});await flush();
    expect(page.value(fact)).toBe(text);
    expect(page.field(field)==null).toBe(true);
    expect(province()?.disabled).toBe(false);
    // The last thing asked for was the other row. The RNC step and the Correo row asked earlier are not opened too.
    expect(page.field(otherField)!=null).toBe(true);
    expect(page.field("profile-email")==null).toBe(true);expect(step()===null).toBe(true);
    expect(page.dirty.at(-1)).toBe(false);
    await page.type(otherField,"Otro texto");
    expect(page.field(otherField).value).toBe("Otro texto");expect(page.dirty.at(-1)).toBe(true);
    expect(writes().length).toBe(1);
  }finally{await page.close();}
});

test("the RNC step asked for while a row saves opens when the save lands",async()=>{
  let answer=()=>{};
  server({...FILLED,hold:()=>new Promise<void>(resolve=>{answer=resolve;})});
  const page=await mount();
  try{
    await page.open("address");await page.type("profile-address","Calle Luna 20");await page.save("address");
    await page.click(page.host.querySelector<HTMLButtonElement>('[data-testid="business-tax-id-edit"]'));
    expect(document.querySelector('[data-testid="business-tax-id-sheet"]')===null).toBe(true);
    await act(async()=>{answer();});await flush();
    expect(document.querySelector('[data-testid="business-tax-id-sheet"]')!==null).toBe(true);
    expect(page.value("address")).toBe("Calle Luna 20");expect(page.host.querySelectorAll("input").length).toBe(0);
  }finally{await page.close();}
});

test("a save that fails keeps its row open with its text, and what was asked for meanwhile does not open",async()=>{
  let answer=()=>{};
  server({...FILLED,hold:()=>new Promise<void>(resolve=>{answer=resolve;}),detailsReply:()=>Response.json({code:"internal_error"},{status:500})});
  const page=await mount();
  try{
    await page.open("address");await page.type("profile-address","Calle Luna 20");await page.save("address");
    await page.click(page.pencil("email"));
    await act(async()=>{answer();});await flush();
    expect(page.host.querySelector('[data-testid="profile-row-error-address"]')!==null).toBe(true);
    expect(page.field("profile-address").value).toBe("Calle Luna 20");expect(page.dirty.at(-1)).toBe(true);
    expect(page.field("profile-email")==null).toBe(true);
    // The wait is gone, not held for the retry.
    await page.cancel("address");
    expect(page.host.querySelectorAll("input").length).toBe(0);
  }finally{await page.close();}
});

test("while a pick's save is on its way an open row keeps its text and waits to save",async()=>{
  let answer=()=>{};
  const {writes}=server({...FILLED,hold:()=>new Promise<void>(resolve=>{answer=resolve;})});
  const page=await mount();
  try{
    await page.open("email");await page.type("profile-email","nuevo@example.test");
    await page.click(page.row("province").querySelector<HTMLButtonElement>('[aria-haspopup="listbox"]'));
    await page.click([...document.querySelectorAll<HTMLElement>('[role="option"]')].find(option=>option.textContent==="Otra provincia"));
    expect(page.saveButton("email")?.disabled).toBe(true);
    await page.click(page.saveButton("email"));
    expect(writes().length).toBe(1);
    await act(async()=>{answer();});await flush();
    expect(page.field("profile-email").value).toBe("nuevo@example.test");expect(page.dirty.at(-1)).toBe(true);
    expect(page.saveButton("email")?.disabled).toBe(false);
    answer=()=>{};await page.save("email");await act(async()=>{answer();});await flush();
    expect(writes().map(call=>[call.body?.details,call.body?.expected_revision])).toEqual([[{province:"DO-02",municipality:""},1],[{email:"nuevo@example.test"},2]]);
    expect(page.value("email")).toBe("nuevo@example.test");
    // Cancelar is not a save: it still closes its row while a pick is on its way.
    await page.open("website");await page.type("profile-website","https://otra.example.test");
    await page.click(page.row("municipality").querySelector<HTMLButtonElement>('[aria-haspopup="listbox"]'));
    await page.click([...document.querySelectorAll<HTMLElement>('[role="option"]')].find(option=>option.textContent==="Otro municipio"));
    await page.cancel("website");
    expect(page.field("profile-website")==null).toBe(true);expect(page.dirty.at(-1)).toBe(false);
    await act(async()=>{answer();});await flush();
    expect(page.value("website")).toBe("https://example.test");
  }finally{await page.close();}
});

test("an image save started while a row save is on its way waits its turn and names the fresh revision",async()=>{
  let answer=()=>{};
  const {writes}=server({...FILLED,hold:()=>new Promise<void>(resolve=>{answer=resolve;})});
  const page=await mount();
  const button=(text:string)=>[...document.querySelectorAll<HTMLButtonElement>("button")].find(item=>item.textContent===text);
  try{
    await page.open("address");await page.type("profile-address","Calle Luna 20");await page.save("address");
    await page.click(button("Cambiar imagen"));
    await page.click(document.querySelector<HTMLInputElement>('[data-testid="identity-editor"] input[type="radio"][aria-label="Menta"]'));
    await page.click(button("Guardar imagen"));
    expect(writes().length).toBe(1);
    await act(async()=>{answer();});await flush();
    expect(writes().length).toBe(2);
    await act(async()=>{answer();});await flush();
    expect(writes().map(call=>[Object.keys(call.body??{}).filter(key=>key!=="expected_revision"),call.body?.expected_revision])).toEqual([[["details"],1],[["appearance"],2]]);
    expect(document.querySelector('[data-testid="identity-editor"] [role="alert"]')===null).toBe(true);
    expect(page.value("address")).toBe("Calle Luna 20");
  }finally{await page.close();}
});

test("a fiscal read that was on its way when a name save started never puts the old name back",async()=>{
  let late:(()=>void)|null=null;let returning=false;
  const cache=createReadCache();
  const {writes}=server({...FILLED,holdFiscalRead:()=>returning?new Promise<void>(resolve=>{late=resolve;}):Promise.resolve()});
  await (await mount({cache})).close();
  returning=true;
  const page=await mount({cache});
  try{
    expect(late!==null).toBe(true);
    await page.open("name");await page.type("business-name","La Palma Motors");await page.save("name");
    expect(page.value("name")).toBe("La Palma Motors");
    await act(async()=>{late?.();});await flush();
    expect(page.value("name")).toBe("La Palma Motors");
    returning=false;
    await page.open("name");await page.type("business-name","La Palma Taller");await page.save("name");
    expect(writes().map(call=>[call.body?.name,call.body?.previous_name])).toEqual([["La Palma Motors","La Palma"],["La Palma Taller","La Palma Motors"]]);
  }finally{await page.close();}
});

test("a name save moves the Business's revision, and the next detail save names the fresh one",async()=>{
  const {writes}=server(FILLED);
  const page=await mount();
  try{
    await page.open("name");await page.type("business-name","La Palma Motors");await page.save("name");
    await page.open("address");await page.type("profile-address","Calle Luna 20");await page.save("address");
    expect(writes().at(-1)?.body).toEqual({details:{address:"Calle Luna 20"},expected_revision:2});
    expect(page.host.querySelector('[data-testid="profile-row-error-address"]')===null).toBe(true);
    expect(page.value("address")).toBe("Calle Luna 20");
  }finally{await page.close();}
});

test("a name save and then an RNC save send the fresh pair, and the row takes the server's answer",async()=>{
  const {writes}=server();
  const page=await mount();
  try{
    await page.open("name");await page.type("business-name","Taller Norte");await page.save("name");
    await page.click(page.host.querySelector<HTMLButtonElement>('[data-testid="business-tax-id-edit"]'));
    expect(document.querySelector('[data-testid="business-tax-id-sheet"]')!==null).toBe(true);
    expect(page.field("tax-id-value").maxLength).toBe(13);
    await page.type("tax-id-value","001-0000000-1");
    await page.click(document.querySelector<HTMLButtonElement>('[data-testid="business-tax-id-sheet"] button[type="submit"]'));
    expect(writes().map(call=>call.body)).toEqual([
      {name:"Taller Norte",previous_name:"La Palma",tax_id:null,previous_tax_id:null},
      {name:"Taller Norte",previous_name:"Taller Norte",tax_id:{value:"001-0000000-1"},previous_tax_id:null},
    ]);
    expect(document.querySelector('[data-testid="business-tax-id-sheet"]')===null).toBe(true);
    expect(page.label("tax_id")).toBe("Cédula");
    expect(page.value("tax_id")).toBe("00100000001");
    expect(page.dirty.at(-1)).toBe(false);
  }finally{await page.close();}
});

for(const [moved,es,en] of [
  [0,"Datos guardados.","Details saved."],
  [1,"Datos guardados. 1 borrador pasó a Ventas: lo emitió tu negocio","Details saved. 1 draft moved to Sales: your business issued it"],
  [2,"Datos guardados. 2 borradores pasaron a Ventas: los emitió tu negocio","Details saved. 2 drafts moved to Sales: your business issued them"],
] as const){
  test(`saving the Business RNC says the server moved ${moved} drafts to Ventas`,async()=>{
    for(const [locale,words] of [["es-419",es],["en",en]] as const){
      server({retyped:moved});
      const page=await mount({locale});
      try{
        await page.click(page.host.querySelector<HTMLButtonElement>('[data-testid="business-tax-id-edit"]'));
        await page.type("tax-id-value","199990013");
        await page.click(document.querySelector<HTMLButtonElement>('[data-testid="business-tax-id-sheet"] button[type="submit"]'));
        expect(await shownToasts()).toEqual([words]);
        expect(page.value("tax_id")).toBe("199990013");
      }finally{await page.close();(await import("../components/business-app/foundation/toasts")).clearToasts();}
    }
  });
}

test("the confirmed legal name is the server's alone: browser storage never supplies one",async()=>{
  const {invitationStorageKeys}=await import("../app/design-workspace/businessAccessPreviewState");
  window.localStorage.setItem(invitationStorageKeys(SPACE).guide,JSON.stringify({registryResult:{status:"match",confirmedAt:"2026-10-24",queriedRnc:"131245678",record:{rnc:"131245678",legalName:"Nombre del navegador"}}}));
  server({fiscal:{tax_id:FILLED.fiscal.tax_id}});
  const page=await mount();
  try{
    expect(page.host.textContent).not.toContain("Nombre del navegador");
    expect(page.value("legal_name")).toBe("Sin verificar");
  }finally{await page.close();}
});

test("outside the Dominican Republic the province and the municipality are typed",async()=>{
  server({directory:null,country:"US",details:{province:"Florida"}});
  const page=await mount();
  try{
    expect(page.host.querySelectorAll('[aria-haspopup="listbox"]').length).toBe(0);
    expect(page.value("province")).toBe("Florida");
    expect(page.pencil("province")!==null).toBe(true);expect(page.pencil("municipality")!==null).toBe(true);
  }finally{await page.close();}
});

test("a Business saved in another country shows that country as text, with no pencil",async()=>{
  server({directory:null,country:"US"});
  const page=await mount();
  try{
    expect(page.value("country")).toBe("Estados Unidos");
    expect(page.pencil("country")===null).toBe(true);
    expect(page.host.querySelectorAll('[data-fact="country"] :is(button,input,select,[role="combobox"])').length).toBe(0);
  }finally{await page.close();}
});

test("a failed read says so with Reintentar, and the retry shows the rows",async()=>{
  const {calls}=server(FILLED);
  const real=globalThis.fetch;
  let fail=true;
  globalThis.fetch=(async(url:string|URL|Request,init?:RequestInit)=>fail&&String(url).endsWith("/business/fiscal-profile")?Response.json({code:"unavailable",request_id:"ref-perfil-0001"},{status:503}):real(url as string,init)) as typeof fetch;
  const page=await mount();
  try{
    expect(page.host.querySelector('[role="alert"]')?.textContent).toContain("No pudimos cargar tu negocio");
    expect(page.host.querySelectorAll("[data-fact]").length).toBe(0);
    fail=false;
    await page.click([...page.host.querySelectorAll("button")].find(item=>item.textContent==="Reintentar"));
    expect(page.host.querySelectorAll("[data-fact]").length).toBe(FACTS.length);
    expect(calls.filter(call=>call.path==="/business/fiscal-profile").length).toBe(1);
  }finally{await page.close();}
});

test("the sample keeps its profile in the browser: rows save there and no request leaves",async()=>{
  const requests:string[]=[];
  globalThis.fetch=(async(url:string|URL|Request)=>{requests.push(String(url));return Response.json({});}) as typeof fetch;
  const page=await mount({live:false});
  try{
    expect(page.value("name")).toBe("La Palma");
    await page.open("address");await page.type("profile-address","Calle Sol 10");await page.save("address");
    expect(page.value("address")).toBe("Calle Sol 10");
    await page.click(page.host.querySelector<HTMLButtonElement>('[data-testid="business-tax-id-edit"]'));
    await page.type("tax-id-value","131-24567-8");
    await page.click(document.querySelector<HTMLButtonElement>('[data-testid="business-tax-id-sheet"] button[type="submit"]'));
    expect(page.label("tax_id")).toBe("RNC");expect(page.value("tax_id")).toBe("131245678");
    expect(requests).toEqual([]);
  }finally{await page.close();}
});

test("a saved image must finish loading before editing and its read stops on unmount",async()=>{
  const signals:AbortSignal[]=[];
  globalThis.fetch=(async(url:string|URL|Request,init?:RequestInit)=>{
    if(String(url).includes("/assets/"))return new Promise((_resolve,reject)=>{const signal=init?.signal;if(!signal)throw new Error("Asset read needs an abort signal");signals.push(signal);signal.addEventListener("abort",()=>reject(new DOMException("Aborted","AbortError")),{once:true});});
    if(String(url).endsWith("/profile"))return Response.json({space_id:SPACE,name:"La Palma",country:"DO",currency:"DOP",revision:1,details:{},appearance:{kind:"image",asset_id:"profile-image",crop:{mode:"fit",zoom:1,x:0,y:0}},image:{asset_id:"profile-image",width:64,height:32,source_url:"http://127.0.0.1:4412/assets/source",rendered_url:"http://127.0.0.1:4412/assets/rendered"}});
    return Response.json({name:"La Palma",tax_id:null,can_edit:true});
  }) as typeof fetch;
  const page=await mount({locale:"en"});
  try{expect(signals.length).toBeGreaterThan(0);expect([...page.host.querySelectorAll<HTMLButtonElement>("button")].find(item=>item.textContent==="Change image")?.disabled).toBe(true);}
  finally{await page.close();expect(signals.every(signal=>signal.aborted)).toBe(true);}
});

for(const width of [1280,390])test(`«Cambiar imagen» opens the shared centered dialog at ${width}px, closes by Escape and the X back onto its button, and saves`,async()=>{
  (window as unknown as {happyDOM:{setViewport:(size:{width:number;height:number})=>void}}).happyDOM.setViewport({width,height:900});
  const {writes}=server(FILLED);
  const page=await mount();
  const opener=()=>[...page.host.querySelectorAll<HTMLButtonElement>("button")].find(item=>item.textContent==="Cambiar imagen");
  const dialogs=()=>document.querySelectorAll('[role="dialog"]');
  const open=async()=>{opener()?.focus();await page.click(opener());expect(dialogs().length).toBe(1);};
  try{
    await open();
    expect(document.querySelector('[data-testid="side-drawer"]')===null).toBe(true);
    expect(document.querySelector('[data-testid="business-image-dialog"]')!==null).toBe(width===1280);
    if(width===390)assertDialogSheetFit();
    expect(dialogs()[0]?.contains(document.querySelector('[data-testid="identity-editor"]'))).toBe(true);
    await act(async()=>{document.activeElement?.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));});await flush();
    expect(dialogs().length).toBe(0);
    expect(document.activeElement===opener()).toBe(true);
    await open();
    await page.click(dialogs()[0]?.querySelector<HTMLButtonElement>('button[aria-label="Cerrar"]'));
    expect(dialogs().length).toBe(0);
    expect(document.activeElement===opener()).toBe(true);
    await open();
    await page.click(document.querySelector<HTMLInputElement>('[data-testid="identity-editor"] input[type="radio"][aria-label="Menta"]'));
    await page.click([...dialogs()[0]!.querySelectorAll<HTMLButtonElement>("button")].find(item=>item.textContent==="Guardar imagen"));
    expect(writes().map(call=>(call.body?.appearance as {kind?:string}|undefined)?.kind)).toEqual(["avatar"]);
  }finally{await page.close();(window as unknown as {happyDOM:{setViewport:(size:{width:number;height:number})=>void}}).happyDOM.setViewport({width:1024,height:768});}
});
