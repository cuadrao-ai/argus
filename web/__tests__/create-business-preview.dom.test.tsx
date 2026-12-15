import assert from "node:assert/strict";
import { beforeAll, afterAll, test } from "bun:test";
import businessName from "@cuadrao/shared/business-name.json";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (
    globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(() => GlobalRegistrator.unregister());
async function mount(accountKey="preview",live=false) {
  const { act } = await import("react"),
    { createRoot } = await import("react-dom/client"),
    { I18nextProvider } = await import("react-i18next"),
    i18next = (await import("i18next")).default,
    copy = (await import("@/public/locales/es-419/common.json")).default,
    Create = (await import("@/app/design-workspace/CreateBusinessPreview"))
      .default;
  const i18n = i18next.createInstance();
  await i18n.init({
    lng: "es-419",
    resources: { "es-419": { translation: copy } },
  });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host),
    created: unknown[] = [];
  await act(async () =>
    root.render(
      <I18nextProvider i18n={i18n}>
        <Create
          countries={["DO", "US", "CA"]}
          accountKey={accountKey}
          live={live}
          onClose={() => undefined}
          onCreated={(value) => created.push(value)}
        />
      </I18nextProvider>,
    ),
  );
  return {
    act,
    root,
    host,
    created,
    change: async (input: HTMLInputElement, value: string) =>
      act(async () => {
        Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          "value",
        )!.set!.call(input, value);
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }),
  };
}
test("creation validates required fields, restores drafts, and creates only after explicit submit", async () => {
  localStorage.clear();
  let page = await mount();
  try {
    await page.act(async () =>
      document
        .querySelector("form")!
        .dispatchEvent(
          new Event("submit", { bubbles: true, cancelable: true }),
        ),
    );
    const name = document.querySelector<HTMLInputElement>(
      'input[autocomplete="organization"]',
    )!;
    assert.equal(name.maxLength, businessName.max_length);
    assert.equal(name.getAttribute("aria-invalid"), "true");
    assert.equal(page.created.length, 0);
    await page.change(name, "Nuevo Taller");
    await page.act(async () => page.root.unmount());
    page.host.remove();
    page = await mount();
    assert.equal(
      document.querySelector<HTMLInputElement>(
        'input[autocomplete="organization"]',
      )!.value,
      "Nuevo Taller",
    );
    assert.match(
      document.querySelector('[role="combobox"]')?.textContent ?? "",
      /Selecciona/,
    );
    await page.act(async () =>
      (
        document.querySelector('[role="combobox"]') as HTMLButtonElement
      ).click(),
    );
    const canada = [
      ...document.querySelectorAll<HTMLButtonElement>('[role="option"]'),
    ].find((option) => option.textContent?.includes("Canadá"))!;
    await page.act(async () => canada.click());
    const form = document.querySelector("form")!;
    await page.act(async () => {
      form.dispatchEvent(
        new Event("submit", { bubbles: true, cancelable: true }),
      );
      form.dispatchEvent(
        new Event("submit", { bubbles: true, cancelable: true }),
      );
    });
    assert.equal(page.created.length, 1);
    assert.equal((page.created[0] as { country: string }).country, "CA");
    assert.equal(localStorage.getItem("cuadrao-new-business-draft-v1"), null);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
    localStorage.clear();
  }
});

test("another account cannot display or overwrite an unresolved creation envelope",async()=>{
 const {writeStored,readStored}=await import("@/lib/browser-storage");
 localStorage.clear();
 const command={key:"stable-create",upload:"stable-upload",save:"stable-save",created:{id:"created-business"}};
 writeStored("cuadrao:business_creation:v1",JSON.stringify({"11111111-aaaa-4aaa-8aaa-111111111111":{account:"11111111-aaaa-4aaa-8aaa-111111111111",name:"Taller Sol",country:"DO",appearancePending:true,operation:command}}));
 let page=await mount("22222222-bbbb-4bbb-8bbb-222222222222",true);
 try{
  assert.equal(document.querySelector<HTMLInputElement>('input[autocomplete="organization"]')!.value,"");
  const saved=JSON.parse(readStored("cuadrao:business_creation:v1")!);
  assert.deepEqual(saved["11111111-aaaa-4aaa-8aaa-111111111111"].operation,command);
  await page.act(async()=>page.root.unmount());page.host.remove();
  page=await mount("11111111-aaaa-4aaa-8aaa-111111111111",true);
  assert.equal(document.querySelector<HTMLInputElement>('input[autocomplete="organization"]')!.value,"Taller Sol");
  assert.equal(document.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled,true,"the optional image must be reselected before its upload was confirmed");
  assert.match(document.body.textContent??"",/El negocio se creó/);
  const envelope=JSON.parse(readStored("cuadrao:business_creation:v1")!)["11111111-aaaa-4aaa-8aaa-111111111111"];
  assert.deepEqual(Object.keys(envelope).sort(),["account","appearancePending","country","name","operation"]);
  assert.equal(JSON.stringify(envelope).includes("data:image"),false);
 }finally{await page.act(async()=>page.root.unmount());page.host.remove();localStorage.clear();}
});
test("live creation cannot submit before the canonical account ID is known",async()=>{
 localStorage.clear();const page=await mount("",true);
 try{
  assert.equal(document.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled,true);
  await page.act(async()=>document.querySelector("form")!.dispatchEvent(new Event("submit",{bubbles:true,cancelable:true})));
  assert.equal(page.created.length,0);
 }finally{await page.act(async()=>page.root.unmount());page.host.remove();localStorage.clear();}
});
test("reopening after a lost picture reply keeps the picture the server saved",async()=>{
 const {writeStored}=await import("@/lib/browser-storage");
 const account="11111111-aaaa-4aaa-8aaa-111111111111";
 const crop={mode:"fill",zoom:2,x:0.25,y:-0.5};
 const command={key:"stable-create",upload:"stable-upload",save:"stable-save",crop,revision:1,created:{id:"created-business"}};
 const previousAuth=process.env.NEXT_PUBLIC_MOCK_AUTH,previousFetch=globalThis.fetch;
 process.env.NEXT_PUBLIC_MOCK_AUTH="true";
 let held:Record<string,unknown>={kind:"default"};
 const patches:{key:string|null;body:unknown}[]=[];
 globalThis.fetch=(async(url:string,init?:RequestInit)=>{
  if(String(url).endsWith("/business/spaces"))return Response.json({spaces:[{space_id:"created-business",grant_id:"grant-1"}]});
  if(init?.method==="PATCH")patches.push({key:new Headers(init.headers).get("Idempotency-Key"),body:JSON.parse(String(init.body))});
  return Response.json({space_id:"created-business",name:"Taller Sol",country:"DO",currency:"DOP",revision:2,details:{},appearance:held,image:null});
 }) as typeof fetch;
 const settle=(page:Awaited<ReturnType<typeof mount>>)=>page.act(async()=>{await new Promise(resolve=>setTimeout(resolve,30));});
 const submit=()=>document.querySelector<HTMLButtonElement>('button[type="submit"]')!;
 const reopen=async()=>{
  localStorage.clear();
  writeStored("cuadrao:business_creation:v1",JSON.stringify({[account]:{account,name:"Taller Sol",country:"DO",appearancePending:true,operation:command}}));
  const page=await mount(account,true);
  await settle(page);
  return page;
 };
 let page=await reopen();
 try{
  assert.equal(submit().disabled,true,"a picture the server never saved is chosen again");
  await page.act(async()=>page.root.unmount());page.host.remove();
  held={kind:"image",asset_id:"asset-one",crop};
  page=await reopen();
  assert.equal(submit().disabled,false);
  await page.act(async()=>submit().click());
  await settle(page);
  assert.deepEqual(patches,[{key:"stable-save",body:{expected_revision:1,appearance:{kind:"image",asset_id:"asset-one",crop}}}]);
  assert.equal(page.created.length,1);
 }finally{
  await page.act(async()=>page.root.unmount());page.host.remove();localStorage.clear();
  globalThis.fetch=previousFetch;
  if(previousAuth===undefined)delete process.env.NEXT_PUBLIC_MOCK_AUTH;else process.env.NEXT_PUBLIC_MOCK_AUTH=previousAuth;
 }
});
