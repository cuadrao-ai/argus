import {afterAll,afterEach,beforeAll,expect,mock,test} from "bun:test";
import {GlobalRegistrator} from "@happy-dom/global-registrator";
import {act,type ReactNode} from "react";
import {createRoot} from "react-dom/client";
import i18next from "i18next";
import {I18nextProvider} from "react-i18next";
import type {GrantedSpace} from "@/lib/business-api";
import type {BusinessContextValue} from "@/components/business-app/BusinessWorkspace";
import english from "@/public/locales/en/common.json";

mock.module("next/navigation",()=>({useSearchParams:()=>new URLSearchParams(),usePathname:()=>"/biz",useRouter:()=>({push:()=>{},replace:()=>{}})}));

const copy=english.workspace_setup_preview;
const OWNER=["read","prepare","approve","manage","download","export","assign_owner"];
const owner={space_id:"77777777-7777-4777-8777-777777777777",name:"La Palma",grant_id:"owner",role:"owner",business_role:"owner",permissions:OWNER,capabilities:["read","prepare","approve"],access_seen:true} as GrantedSpace;
const viewport=(width:number)=>(window as unknown as {happyDOM:{setViewport:(size:{width:number;height:number})=>void}}).happyDOM.setViewport({width,height:900});
const originalFetch=globalThis.fetch,originalAuth=process.env.NEXT_PUBLIC_MOCK_AUTH;

beforeAll(()=>{GlobalRegistrator.register({url:"http://localhost/biz",width:1280,height:900});(globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;});
afterEach(()=>{globalThis.fetch=originalFetch;if(originalAuth===undefined)delete process.env.NEXT_PUBLIC_MOCK_AUTH;else process.env.NEXT_PUBLIC_MOCK_AUTH=originalAuth;viewport(1280);document.body.innerHTML="";window.localStorage.clear();});
afterAll(()=>GlobalRegistrator.unregister());

// Assertions compare booleans, never two elements: the runner prints a failed element in full, and its memory grows without end.
async function render(tree:ReactNode){
 const i18n=i18next.createInstance();await i18n.init({lng:"en",resources:{en:{translation:english}},interpolation:{escapeValue:false}});
 const host=document.createElement("div");document.body.append(host);const root=createRoot(host);
 await act(async()=>root.render(<I18nextProvider i18n={i18n}>{tree}</I18nextProvider>));
 const settle=async(done:()=>boolean)=>{for(let turn=0;turn<200&&!done();turn+=1)await act(async()=>new Promise(resolve=>setTimeout(resolve,5)));expect(done()).toBe(true);};
 const button=(label:string,within:ParentNode=document)=>[...within.querySelectorAll<HTMLButtonElement>("button")].find(item=>item.getAttribute("aria-label")===label||item.textContent?.includes(label));
 const click=(element:Element|null|undefined)=>{expect(element).toBeTruthy();return act(async()=>(element as HTMLElement).click());};
 return {host,settle,button,click,unmount:()=>act(async()=>root.unmount())};
}

/** The Acceso list the server keeps: the owner, two members and two pending invitations. Reads take a moment, as on the network. */
function serveAccess(){
 process.env.NEXT_PUBLIC_MOCK_AUTH="true";
 const grant=(id:string,role:string)=>({id,email:`${id}@example.test`,display_name:null,capabilities:["read"],created_at:"2026-11-20",owner:role==="owner",business_role:role,permissions:role==="owner"?OWNER:["read"]});
 const invite=(id:string)=>({id,email:`${id}@example.test`,requested_role:"viewer",state:"pending",created_at:"2026-11-20",expires_at:"2026-12-20"});
 const access={grants:[grant("owner","owner"),grant("ana","editor"),grant("luis","viewer")],invites:[invite("carla"),invite("pedro")],invitations_available:true};
 const writes:string[]=[];
 globalThis.fetch=(async(url:string,init?:RequestInit)=>{
  if(!String(url).includes("/business/access"))return Response.json({});
  const id=new URL(String(url),location.origin).pathname.split("/").pop()!;
  if(init?.method==="PATCH"){writes.push(`role ${id}`);Object.assign(access.grants.find(item=>item.id===id)!,{business_role:JSON.parse(String(init.body)).role});}
  else if(init?.method==="DELETE"){writes.push(`delete ${id}`);access.grants=access.grants.filter(item=>item.id!==id);access.invites=access.invites.filter(item=>item.id!==id);}
  else await new Promise(resolve=>setTimeout(resolve,20));
  return Response.json(access);
 }) as typeof fetch;
 return writes;
}

test("the Invitar form stays open with its typed email when the workspace reloads the same Business",{timeout:10000},async()=>{
 serveAccess();
 const {BusinessWorkspaceProvider,useBusiness}=await import("@/components/business-app/BusinessWorkspace");
 const {BusinessConsentTestProvider}=await import("@/components/business-app/business-consent-context");
 const {createFixtureBusinessDataSource}=await import("@/components/business-app/fixture-data");
 const {default:Access}=await import("@/app/design-workspace/BusinessAccessPreview");
 const {setChosenGrant}=await import("@/lib/business-grant");
 setChosenGrant(owner.grant_id);
 let answers=0;
 // Every directory answer is a fresh object for the same Business, as parsed from the server.
 const source={...createFixtureBusinessDataSource({chatAvailable:false}),mode:"live",spaces:async()=>[{...owner}],spaceDirectory:async()=>{answers+=1;return {spaces:[{...owner}],closed_spaces:[],invitations_available:true};}};
 let workspace:BusinessContextValue|null=null;
 function Probe(){workspace=useBusiness();return workspace.chosen?<Access key={workspace.chosen.space_id}/>:null;}
 const page=await render(<BusinessConsentTestProvider accepted><BusinessWorkspaceProvider source={source as never} userId="mock-auth-user"><Probe/></BusinessWorkspaceProvider></BusinessConsentTestProvider>);
 try{
  await page.settle(()=>workspace?.directoryStatus==="ready"&&page.button(copy.batch_title,page.host)!==undefined);
  await page.click(page.button(copy.batch_title,page.host));
  await page.settle(()=>document.querySelector("[data-invitation-modal]")!==null);
  const field=document.querySelector<HTMLInputElement>("[data-recipient-email]")!;
  await act(async()=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")?.set?.call(field,"nueva@example.test");field.dispatchEvent(new Event("input",{bubbles:true}));});
  const before=answers;
  await act(async()=>workspace!.reload());
  await page.settle(()=>answers===before+1&&workspace!.directoryStatus==="ready");
  await act(async()=>new Promise(resolve=>setTimeout(resolve,50)));
  expect(document.querySelector("[data-invitation-modal]")).not.toBeNull();
  expect(document.querySelector<HTMLInputElement>("[data-recipient-email]")?.value).toBe("nueva@example.test");
 }finally{await page.unmount();setChosenGrant(null);}
});

type Page=Awaited<ReturnType<typeof render>>;
test.each([
 ["a role change",async(page:Page)=>{
  await page.click([...page.host.querySelectorAll("li")].find(item=>item.textContent?.includes("ana@example.test"))?.querySelector('[role="combobox"]'));
  await page.click([...document.querySelectorAll('[role="option"]')].find(option=>option.textContent?.includes(copy.permission_viewer)));
 }],
 ["a removal",async(page:Page)=>{
  await page.click(page.button(copy.access_remove_for.replace("{{email}}","luis@example.test"),page.host));
  await page.click(document.querySelector('[data-testid="confirm-dialog-confirm"]'));
 }],
 ["a cancelled invitation",async(page:Page)=>{
  await page.click(page.button(copy.access_cancel_for.replace("{{email}}","carla@example.test"),page.host));
  await page.click(document.querySelector('[data-testid="confirm-dialog-confirm"]'));
 }],
] as const)("the open Pendientes fold stays open after %s",async(_action,perform)=>{
 const writes=serveAccess();
 const {BusinessContext}=await import("@/components/business-app/BusinessWorkspace");
 const {createFixtureBusinessDataSource}=await import("@/components/business-app/fixture-data");
 const {default:Access}=await import("@/app/design-workspace/BusinessAccessPreview");
 const context={source:{...createFixtureBusinessDataSource({chatAvailable:false}),mode:"live"},chosen:owner,reload:()=>{}} as never;
 const page=await render(<BusinessContext.Provider value={context}><Access/></BusinessContext.Provider>);
 const fold=()=>page.host.querySelector("details");
 try{
  await page.settle(()=>fold()!==null);
  await page.click(fold()!.querySelector("summary"));
  expect(fold()!.open).toBe(true);
  await perform(page);
  await page.settle(()=>page.host.querySelector("[aria-busy=true]")!==null);
  await page.settle(()=>writes.length===1&&fold()!==null);
  expect(fold()!.open).toBe(true);
 }finally{await page.unmount();}
});

test("on a phone the checklist fold is open again when a section opened from it closes, with focus on its row",async()=>{
 viewport(390);
 const {BusinessContext}=await import("@/components/business-app/BusinessWorkspace");
 const {createFixtureBusinessDataSource}=await import("@/components/business-app/fixture-data");
 const {default:Profile}=await import("@/app/design-workspace/BusinessProfilePreview");
 const context={invoicing:"sample",source:createFixtureBusinessDataSource({chatAvailable:true}),chosen:{space_id:"profile-fold",name:"La Palma",role:"owner",permissions:["read","prepare","approve","manage"],capabilities:["read","prepare","approve"]},records:{workspace:{country:"DO"}},reload:()=>{},actions:{create:[]}} as unknown as BusinessContextValue;
 const page=await render(<BusinessContext.Provider value={context}><Profile/></BusinessContext.Provider>);
 const fold=()=>page.button(english.business.settings.profile_finish,page.host)!;
 const row=()=>page.host.querySelector<HTMLButtonElement>('[data-profile-checklist="name"]')!;
 try{
  expect(fold().getAttribute("aria-expanded")).toBe("false");
  await page.click(fold());
  await page.click(row());
  expect(document.querySelector('[name="business-name"]')).not.toBeNull();
  await page.click(page.button(english.common.close));
  await act(async()=>new Promise(resolve=>requestAnimationFrame(resolve)));
  expect(document.querySelector('[name="business-name"]')===null).toBe(true);
  expect(fold().getAttribute("aria-expanded")).toBe("true");
  expect(row().closest("[hidden]")===null).toBe(true);
  expect(document.activeElement===row()).toBe(true);
 }finally{await page.unmount();}
});
