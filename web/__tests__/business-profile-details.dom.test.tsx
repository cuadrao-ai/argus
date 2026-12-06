import {afterAll,afterEach,beforeAll,expect,test} from "bun:test";
import {GlobalRegistrator} from "@happy-dom/global-registrator";
import {act,useState} from "react";
import {createRoot} from "react-dom/client";
import i18next from "i18next";
import {I18nextProvider} from "react-i18next";
import {normalizeBusinessProvidedDetails,type BusinessProvidedDetails} from "../app/design-workspace/businessProfilePreviewState";
import type {LocationDirectory} from "../lib/business-profile-api";
import spanish from "../public/locales/es-419/common.json";
import english from "../public/locales/en/common.json";

// The detail rows of Perfil by themselves: what a row asks the server, and what it does with each answer.
beforeAll(()=>{GlobalRegistrator.register({url:"http://localhost/biz"});(globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;});
afterEach(()=>{document.body.innerHTML="";});
afterAll(async()=>{await GlobalRegistrator.unregister();});

type Typed=Partial<BusinessProvidedDetails>;
const settle=(ms=5)=>act(async()=>{await new Promise(resolve=>setTimeout(resolve,ms));});
const DIRECTORY:LocationDirectory={version:"2020-01-01",provinces:[
 {code:"DO-01",name:"Provincia A",municipalities:[{code:"0101",name:"Municipio A"}]},
 {code:"DO-02",name:"Provincia B",municipalities:[{code:"0201",name:"Municipio B"}]},
]};

/** The rows over a stand-in server: `refusals` names the values it refuses and why, `forms` the saved form of the ones it accepts. */
async function mount({locale="es-419",refusals,forms={},saved={},held=false,location,country,group="contact"}:{locale?:"es-419"|"en";refusals?:Record<string,string>;forms?:Record<string,string>;saved?:Typed;held?:boolean;location?:LocationDirectory;country?:string;group?:"contact"|"presence"}={}){
 const {default:BusinessProfileDetails}=await import("../app/design-workspace/BusinessProfileDetails");
 const i18n=i18next.createInstance();await i18n.init({lng:locale,resources:{[locale]:{translation:locale==="en"?english:spanish}}});
 const host=document.createElement("div");document.body.append(host);const root=createRoot(host);
 const asked:Typed[]=[];const writes:Typed[]=[];const waiting:(()=>void)[]=[];
 const refusedOf=(typed:Typed)=>Object.fromEntries(Object.entries(typed).filter(([,value])=>refusals?.[value]).map(([field,value])=>[field,refusals![value]]));
 const check=refusals?async(typed:Typed)=>{
  asked.push(typed);
  if(held)await new Promise<void>(resolve=>{waiting.push(resolve);});
  const refused=refusedOf(typed);
  return {refused,savedForm:Object.keys(refused).length?{}:Object.fromEntries(Object.entries(typed).map(([field,value])=>[field,forms[value]??value]))};
 }:undefined;
 let setSaved:(next:BusinessProvidedDetails)=>void=()=>{};
 function Rows(){
  const [open,setOpen]=useState<string|null>(null);
  const [details,setDetails]=useState(()=>normalizeBusinessProvidedDetails(saved));
  setSaved=setDetails;
  return <ul><BusinessProfileDetails group={group} saved={details} canEdit country={country} location={location} onCheck={check}
   row={{key:open,busy:false,open:setOpen,close:key=>setOpen(current=>current===key?null:current),onDirtyChange:()=>{}}}
   onSave={async changed=>{writes.push(changed);const next={...details,...changed};setDetails(next);return next;}}/></ul>;
 }
 await act(async()=>root.render(<I18nextProvider i18n={i18n}><Rows/></I18nextProvider>));
 const words=locale==="en"?{edit:"Edit",save:"Save"}:{edit:"Editar",save:"Guardar"};
 const row=(fact:string)=>host.querySelector<HTMLElement>(`[data-fact="${fact}"]`)!;
 const field=(name:string)=>host.querySelector<HTMLInputElement>(`[name="profile-${name}"]`)!;
 const press=(fact:string,word:string)=>act(async()=>row(fact).querySelector<HTMLButtonElement>(`button[aria-label^="${word}"]`)!.click());
 return {host,asked,writes,row,field,
  open:(fact:string)=>press(fact,words.edit),save:(fact:string)=>press(fact,words.save),
  label:(fact:string)=>row(fact).querySelector("[data-row-label]")?.firstChild?.textContent,
  value:(fact:string)=>row(fact).querySelector("[data-row-value]")?.textContent,
  error:(fact:string)=>host.querySelector(`[data-testid="profile-row-error-${fact}"]`)?.textContent,
  type:(name:string,value:string)=>act(async()=>{Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field(name)),"value")?.set?.call(field(name),value);field(name).dispatchEvent(new Event("input",{bubbles:true}));}),
  leave:async(name:string)=>{await act(async()=>{field(name).focus();field(name).blur();});await settle();},
  answer:()=>act(async()=>{for(const release of waiting.splice(0))release();}),
  receive:(next:Typed)=>act(async()=>setSaved(normalizeBusinessProvidedDetails(next))),
  pick:(fact:string)=>row(fact).querySelector<HTMLButtonElement>('button[aria-haspopup="listbox"]')!,
  options:()=>[...document.querySelectorAll<HTMLElement>('[role="option"]')],
  close:()=>act(async()=>root.unmount())};
}

test("a row holds no email, website or phone rule: with no server to ask it sends what was typed",async()=>{
 const rows=await mount();try{
  for(const [fact,typed] of [["email","invalid"],["phone","abc 12"]] as const){
   await rows.open(fact);await rows.type(fact,typed);await rows.leave(fact);
   expect(rows.field(fact).getAttribute("aria-invalid")).toBeNull();
   await rows.save(fact);
  }
  expect(rows.writes).toEqual([{email:"invalid"},{phone:"abc 12"}]);
 }finally{await rows.close();}
});

test("a field that is left shows the server's answer; typing clears it, and leaving again asks again",async()=>{
 const rows=await mount({refusals:{"abc 12":"invalid_business_phone_length"}});try{
  await rows.open("phone");await rows.type("phone","abc 12");
  expect(rows.asked).toEqual([]);
  await rows.leave("phone");
  expect(rows.asked).toEqual([{phone:"abc 12"}]);
  expect(rows.field("phone").getAttribute("aria-invalid")).toBe("true");
  expect(rows.error("phone")).toBe("Escribe los 10 dígitos de tu número, incluido el código de área.");
  await rows.type("phone","809-555-0142");
  expect(rows.error("phone")).toBeUndefined();expect(rows.field("phone").getAttribute("aria-invalid")).toBeNull();
  await rows.leave("phone");
  expect(rows.asked.at(-1)).toEqual({phone:"809-555-0142"});expect(rows.error("phone")).toBeUndefined();
 }finally{await rows.close();}
});

const SERVER_FORMS={"8095550142":"+1 809 555 0142","(809) 555-0142":"+1 809 555 0142"};
test("a phone typed in another shape than the saved one goes back to the saved form when left, with nothing to save",async()=>{
 const rows=await mount({refusals:{},forms:SERVER_FORMS,saved:{phone:"+1 809 555 0142"}});try{
  await rows.open("phone");await rows.type("phone","(809) 555-0142");await rows.leave("phone");
  expect(rows.field("phone").value).toBe("+1 809 555 0142");
  await rows.save("phone");
  expect(rows.writes).toEqual([]);expect(rows.value("phone")).toBe("+1 809 555 0142");
 }finally{await rows.close();}
});

test.each([["abc 12","invalid_business_phone_length"],["8095550142",null]] as const)("an answer about %p that comes back after the person typed on changes nothing",async(first,refusal)=>{
 const rows=await mount({refusals:refusal?{[first]:refusal}:{},forms:SERVER_FORMS,held:true});try{
  await rows.open("phone");await rows.type("phone",first);
  await act(async()=>{rows.field("phone").focus();rows.field("phone").blur();});
  await rows.type("phone","80955501");
  await rows.answer();await settle();
  expect(rows.field("phone").value).toBe("80955501");
  expect(rows.error("phone")).toBeUndefined();expect(rows.field("phone").getAttribute("aria-invalid")).toBeNull();
 }finally{await rows.close();}
});

test("the saved value typed back is not asked about",async()=>{
 const rows=await mount({refusals:{"abc 12":"invalid_business_phone_length"},saved:{phone:"12345"}});try{
  await rows.open("phone");await rows.type("phone","abc 12");await rows.leave("phone");
  expect(rows.error("phone")).toBeDefined();
  await rows.type("phone","12345");await rows.leave("phone");
  expect(rows.error("phone")).toBeUndefined();expect(rows.asked).toEqual([{phone:"abc 12"}]);
 }finally{await rows.close();}
});

test.each([
 ["es-419","abc","empty","Escribe tu número de teléfono."],
 ["es-419","809-555-014","length","Escribe los 10 dígitos de tu número, incluido el código de área."],
 ["es-419","809-155-0142","format","Revisa el código de área y los demás dígitos de tu número."],
 ["es-419","+44 20 7946 0958","region","Usa un número de República Dominicana o Estados Unidos."],
 ["en","abc","empty","Enter your phone number."],
 ["en","809-555-014","length","Enter all 10 digits of your number, including the area code."],
 ["en","809-155-0142","format","Check the area code and the remaining digits of your number."],
 ["en","+44 20 7946 0958","region","Use a number from the Dominican Republic or the United States."],
] as const)("%s phone %s refused for %s shows that reason's message",async(locale,typed,reason,message)=>{
 const rows=await mount({locale,refusals:{[typed]:`invalid_business_phone_${reason}`}});try{
  await rows.open("phone");await rows.type("phone",typed);await rows.leave("phone");
  expect(rows.field("phone").getAttribute("aria-invalid")).toBe("true");expect(rows.error("phone")).toBe(message);
 }finally{await rows.close();}
});

test("a saved change to another row does not discard the text in the open one",async()=>{
 const rows=await mount();try{
  await rows.open("address");await rows.type("address","Dirección sin terminar");
  await rows.receive({phone:"809 555 0100"});
  expect(rows.field("address").value).toBe("Dirección sin terminar");expect(rows.value("phone")).toBe("809 555 0100");
 }finally{await rows.close();}
});

test.each([["es-419"],["en"]] as const)("%s: every typed row opens with an example and requires nothing",async locale=>{
 for(const [group,facts] of [["contact",["address","email","phone"]],["presence",["website","description"]]] as const){
  const rows=await mount({locale,group});try{
   for(const fact of facts){
    await rows.open(fact);
    expect(rows.field(fact).placeholder.length).toBeGreaterThan(0);expect(rows.field(fact).required).toBe(false);
   }
  }finally{await rows.close();}
 }
});

test("the Dominican lists keep a text saved before them until it is picked again, and offer only the chosen province's municipalities",async()=>{
 const rows=await mount({saved:{province:"Provincia anterior",municipality:"Municipio anterior"},location:DIRECTORY});try{
  const choose=(label:string)=>act(async()=>rows.options().find(option=>option.textContent===label)?.click());
  expect(rows.value("province")).toContain("Provincia anterior");
  expect(rows.row("province").textContent).toContain("Revisa la provincia");
  expect(rows.row("municipality").textContent).not.toContain("Revisa");
  expect(rows.pick("municipality").disabled).toBe(true);
  await act(async()=>rows.pick("province").click());
  await choose("Provincia A");
  expect(rows.writes).toEqual([{province:"DO-01",municipality:""}]);
  await act(async()=>rows.pick("municipality").click());
  expect(rows.options().map(option=>option.textContent)).toEqual(["Elige un municipio","Municipio A"]);
  await choose("Municipio A");
  await act(async()=>rows.pick("province").click());
  await choose("Provincia B");
  expect(rows.writes.slice(1)).toEqual([{municipality:"0101"},{province:"DO-02",municipality:""}]);
  expect(rows.pick("municipality").textContent).toContain("Elige un municipio");
 }finally{await rows.close();}
});

test("a municipality typed before the lists stays as typed under its province",async()=>{
 const rows=await mount({saved:{province:"DO-01",municipality:"Municipio anterior"},location:{...DIRECTORY,provinces:DIRECTORY.provinces.slice(0,1)}});try{
  expect(rows.value("province")).toContain("Provincia A");expect(rows.value("municipality")).toContain("Municipio anterior");
  expect(rows.host.textContent).not.toContain("Revisa");
  await rows.open("address");await rows.type("address","Calle de prueba");await rows.save("address");
  expect(rows.writes).toEqual([{address:"Calle de prueba"}]);
 }finally{await rows.close();}
});

test.each([
 ["es-419","Provincia o estado","Municipio o ciudad"],
 ["en","Province or state","Municipality or city"],
] as const)("other countries type the province and the municipality under their own labels in %s",async(locale,province,municipality)=>{
 const rows=await mount({locale,country:"US"});try{
  expect(rows.label("province")).toBe(province);expect(rows.label("municipality")).toBe(municipality);
  await rows.open("province");await rows.type("province","Text province");await rows.save("province");
  await rows.open("municipality");await rows.type("municipality","Text city");await rows.save("municipality");
  expect(rows.writes).toEqual([{province:"Text province"},{municipality:"Text city"}]);
 }finally{await rows.close();}
});
