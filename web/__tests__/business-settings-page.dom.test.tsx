import { withReceiptReading } from "./support/receipt-reading";
import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, mock, spyOn, test } from "bun:test";
import { act } from "react";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { GrantedSpace, ReceiptReading } from "@/lib/business-api";
import type { BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import type { ChatShellBridge, WorkspaceSearch } from "@/components/chat/ChatWorkspace";
import { BUSINESS_SETTING_ROWS, type BusinessSetting } from "@/components/business-app/business-settings-navigation";
import type { BusinessDataSource } from "@/components/business-app/business-data";

// The Negocio page on the real workspace provider over the sample data: the
// address bar picks the tab, the tabs write it back, and only the owner sees
// who has access.
let search = "";
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(() => {
  document.body.innerHTML = "";
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

const OWN: GrantedSpace = { space_id: "s-own", name: "Ferretería Luna", grant_id: "g-own", role: "owner", business_role:"owner",permissions:["read","prepare","approve","manage","assign_owner","download","export"],capabilities: ["read", "prepare", "approve"], access_seen: true };
const CLIENT: GrantedSpace = { space_id: "s-client", name: "Colmado Peña", grant_id: "g-client", role: "accountant", business_role:"editor",permissions:["read","prepare","download","export"],capabilities: ["read", "prepare"], access_seen: true };

async function mount(query: string, space: GrantedSpace, overrides: Partial<BusinessDataSource> = {}, rememberedGrant?: string) {
  search = query;
  window.history.replaceState(null, "", `/biz${query ? `?${query}` : ""}`);
  const { act, useEffect, useState } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  const { default: BusinessSearchPalette } = await import("@/components/sidebar/BusinessSearchPalette");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(rememberedGrant ?? (space.role === "owner" ? null : space.grant_id));
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const source = { ...createFixtureBusinessDataSource({ chatAvailable: true }), spaces: async () => [space], ...overrides };
  const shell = { currentView: "workspace", conversationId: null, isBelowTablet: false, sidebarCollapsed: false, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined } as unknown as ChatShellBridge;
  let panel: BusinessPanelState = { kind: "overview" };
  let chosenReady = false;
  let selected:GrantedSpace|null=null;
  let reload=()=>{};
  let workspaceSearch: WorkspaceSearch | undefined;
  let openPanel:(next:BusinessPanelState)=>void=()=>{};
  function Shell() {
    const [searchOpen, setSearchOpen] = useState(false);
    const workspace = useChatWorkspace();
    workspaceSearch = workspace?.search;
    const context = useBusiness();
    panel = context.panel;
    chosenReady = context.chosen?.grant_id === space.grant_id;
    selected=context.chosen;reload=context.reload;openPanel=context.openPanel;
    const connect = workspace?.onShellChange;
    useEffect(() => { connect?.(shell); }, [connect]);
    useEffect(() => {
      const openSearch = (event: KeyboardEvent) => {
        if (event.metaKey && event.key === "k") setSearchOpen(true);
      };
      window.addEventListener("keydown", openSearch);
      return () => window.removeEventListener("keydown", openSearch);
    }, []);
    return <main>{workspace?.panel(shell)}
      <button type="button" data-testid="settings-search-opener" onClick={() => setSearchOpen(true)}>Buscar</button>
      {searchOpen && workspace?.search ? <BusinessSearchPalette search={workspace.search} initialQuery="" onClose={() => setSearchOpen(false)} /> : null}
    </main>;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <BusinessWorkspaceProvider source={source as never}>
            <Shell />
          </BusinessWorkspaceProvider>
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    );
  });
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 80 && !done(); i += 1) {
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
    }
  };
  const tabs = () => [...host.querySelectorAll<HTMLButtonElement>('[data-testid="business-settings-tabs"] [role="radio"]')];
  const chosenTab = () => tabs().find((tab) => tab.getAttribute("aria-checked") === "true")?.textContent?.trim();
  const choose = async (label: string) => {
    const tab = tabs().find((item) => item.textContent?.trim() === label);
    assert.ok(tab, `the ${label} tab`);
    await act(async () => tab.click());
  };
  await settle(() => chosenReady && host.querySelector('[data-testid="business-settings"]') !== null);
  const click = (element: Element) => act(async () => { (element as HTMLElement).click(); });
  return { host, settle, tabs, chosenTab, choose, click, workspaceSearch: () => workspaceSearch!, open: (next: BusinessPanelState) => act(async () => openPanel(next)), panel: () => panel,chosen:()=>selected,reload:()=>act(async()=>reload()), close: () => act(async () => root.unmount()) };
}

const params = () => new URLSearchParams(window.location.search);

test("directory reload preserves the selected second Owner grant",async()=>{
 const second={...OWN,space_id:"second-owned",grant_id:"second-owner-grant",name:"Taller Sol"};
 const page=await mount("view=business",second,{spaces:async()=>[OWN,second]},second.grant_id);
 try{
  assert.equal(page.chosen()?.space_id,second.space_id);
  await page.reload();await page.settle(()=>page.chosen()?.space_id===second.space_id);
  const {getChosenGrant}=await import("@/lib/business-grant");
  assert.equal(getChosenGrant(),second.grant_id);assert.equal(page.chosen()?.grant_id,second.grant_id);
 }finally{await page.close();}
});

test("server Viewer permissions keep the approved live profile read only",async()=>{
 const previousFetch=globalThis.fetch,previousAuth=process.env.NEXT_PUBLIC_MOCK_AUTH;
 process.env.NEXT_PUBLIC_MOCK_AUTH="true";
 const writes:string[]=[];
 const viewer:GrantedSpace={...CLIENT,business_role:"viewer",permissions:["read"],capabilities:["read"]};
 globalThis.fetch=async(url,init)=>{
  if(init?.method&&init.method!=="GET")writes.push(init.method);
  if(String(url).includes("fiscal-profile"))return Response.json({name:viewer.name,tax_id:null,can_edit:false});
  return Response.json({space_id:viewer.space_id,name:viewer.name,country:"DO",currency:"DOP",revision:7,details:{address:"Calle Sol 8"},appearance:{kind:"default"},image:null});
 };
 const page=await mount("view=business",viewer,{mode:"live",spaceDirectory:async()=>({spaces:[viewer],closed_spaces:[]})});
 try{
  await page.settle(()=>page.host.querySelector('[data-testid="business-profile-preview"]')!==null);
  assert.deepEqual(page.tabs().map(tab=>tab.textContent?.trim()),["Perfil","Recepción"]);
  const profile=page.host.querySelector('[data-testid="business-profile-preview"]')!;
  assert.equal(profile.querySelector('[data-testid="business-read-only"]')?.textContent,"Solo el dueño o un administrador puede cambiar estos datos.");
  assert.equal(profile.querySelector('[data-fact="address"] [data-row-value]')?.textContent,"Calle Sol 8");
  assert.equal(profile.querySelectorAll("button, input, select, textarea").length,0,"a reader's Perfil has nothing to press or type in");
  assert.ok(document.querySelector('iframe[src*="invoicing"]') === null);
  assert.deepEqual(writes,[]);
 }finally{await page.close();globalThis.fetch=previousFetch;if(previousAuth===undefined)delete process.env.NEXT_PUBLIC_MOCK_AUTH;else process.env.NEXT_PUBLIC_MOCK_AUTH=previousAuth;}
});

describe("the Negocio page", () => {
  test("the owner sees Perfil, Recepción and Acceso, and each tab writes the address bar", async () => {
    const page = await mount("view=business", OWN);
    try {
      // The top bar carries the title on desktop, as on every main screen; Negocio has no Agregar of its own.
      assert.equal([...page.host.querySelectorAll('[data-testid="business-settings"] button')].some((button) => button.textContent?.includes("Agregar")), false);
      assert.deepEqual(page.tabs().map((tab) => tab.textContent?.trim()), ["Perfil", "Recepción", "Acceso"], "Propiedad waits for its switch");
      assert.equal(page.chosenTab(), "Perfil");
      assert.ok(page.host.querySelector('[data-testid="business-profile-preview"]'), "Perfil is the first tab");
      assert.equal(page.host.querySelector('[data-fact="name"] [data-row-value]')?.textContent, OWN.name, "the name row is the chosen Business");
      assert.ok(page.host.querySelector('[data-testid="settings-columns"]') === null, "one column, no side card");

      await page.choose("Acceso");
      assert.deepEqual(page.panel(), { kind: "business", tab: "equipo" });
      assert.equal(params().get("view"), "business");
      assert.equal(params().get("tab"), "equipo");
      assert.equal(page.chosenTab(), "Acceso");
      await page.settle(() => [...page.host.querySelectorAll("button")].some((button) => button.textContent?.trim() === "Invita a colaboradores"));
      assert.ok([...page.host.querySelectorAll("button")].some((button) => button.textContent?.trim() === "Invita a colaboradores"), "the team tab holds the approved invitation control");

      await page.choose("Recepción");
      assert.equal(params().get("tab"), "correo");
      assert.equal(page.chosenTab(), "Recepción");

      await page.choose("Perfil");
      assert.equal(params().get("view"), "business");
      assert.equal(params().get("tab"), "datos");
    } finally {
      await page.close();
    }
  });

  test("an accountant sees Perfil and Recepción only, and a team link shows Perfil", async () => {
    const page = await mount("view=business&tab=equipo", CLIENT);
    try {
      await page.settle(() => page.tabs().length === 2);
      assert.deepEqual(page.tabs().map((tab) => tab.textContent?.trim()), ["Perfil", "Recepción"]);
      assert.equal(page.chosenTab(), "Perfil");
      assert.equal([...page.host.querySelectorAll("button")].some((button) => button.textContent?.trim() === "Dar acceso"), false);
    } finally {
      await page.close();
    }
  });

  test("an old ?view=access link lands on Acceso under the new address", async () => {
    const page = await mount("view=access", OWN);
    try {
      assert.deepEqual(page.panel(), { kind: "business", tab: "equipo" });
      assert.equal(page.chosenTab(), "Acceso");
      assert.equal(params().get("view"), "business");
      assert.equal(params().get("tab"), "equipo");
    } finally {
      await page.close();
    }
  });

  test("a failed read of the name and RNC says so, and Reintentar reads again", async () => {
    const previousFetch=globalThis.fetch,previousAuth=process.env.NEXT_PUBLIC_MOCK_AUTH;
    process.env.NEXT_PUBLIC_MOCK_AUTH="true";
    let reads = 0;
    globalThis.fetch=async url=>{
      if(String(url).includes("fiscal-profile")){
        reads++;
        if(reads===1)return Response.json({code:"unavailable"},{status:503});
        return Response.json({name:OWN.name,tax_id:{type:"rnc",value:"131245678"},can_edit:true});
      }
      if(String(url).includes("/profile"))return Response.json({space_id:OWN.space_id,name:OWN.name,country:"DO",currency:"DOP",revision:0,details:{},appearance:{kind:"default"},image:null});
      return Response.json({spaces:[]});
    };
    const page = await mount("view=business", OWN, { mode:"live",spaceDirectory:async()=>({spaces:[OWN],closed_spaces:[]}) });
    try {
      await page.settle(() => page.host.querySelector('[role="alert"]') != null);
      const alert = page.host.querySelector('[role="alert"]');
      assert.ok(alert?.textContent?.includes("No pudimos cargar tu negocio"));
      const retry = [...page.host.querySelectorAll("button")].find((button) => button.textContent?.trim() === "Reintentar");
      assert.ok(retry, "a Reintentar button");
      await page.click(retry);
      await page.settle(() => page.host.querySelector('[data-testid="business-profile-preview"]') != null);
      assert.equal(reads, 2);
      assert.ok(page.host.querySelector('[role="alert"]') === null);
      assert.equal(page.host.querySelector('[data-fact="tax_id"] [data-row-value]')?.textContent, "131245678", "the RNC row shows the server's number");
      assert.ok(page.host.querySelector("input") === null);
    } finally {
      await page.close();globalThis.fetch=previousFetch;if(previousAuth===undefined)delete process.env.NEXT_PUBLIC_MOCK_AUTH;else process.env.NEXT_PUBLIC_MOCK_AUTH=previousAuth;
    }
  });

  describe("Lectura de documentos", () => {
    const reading = (over: Partial<ReceiptReading> = {}): Partial<ReceiptReading> => ({ disclosure: "Texto del servidor", ...over });
    const row = (page: Awaited<ReturnType<typeof mount>>) => page.host.querySelector('[data-testid="receipt-reading-inline"]');
    const toggle = (page: Awaited<ReturnType<typeof mount>>) => row(page)?.querySelector<HTMLButtonElement>('[role="switch"]');

    test("Reception has the inline switch and disclosure, while Profile has neither", async () => {
      const page = await mount("view=business", OWN, withReceiptReading(reading({ enabled: true })));
      try {
        assert.ok(row(page) === null);
        await page.choose("Recepción");
        await page.settle(() => toggle(page)?.getAttribute("aria-checked") === "true");
        assert.equal(toggle(page)?.getAttribute("aria-checked"),"true");
        assert.ok(row(page)?.textContent?.includes("Texto del servidor"));
        await page.click(toggle(page)!);
        await page.settle(() => toggle(page)?.getAttribute("aria-checked") === "false");
        assert.equal(toggle(page)?.getAttribute("aria-checked"),"false");
      } finally { await page.close(); }
    });
    test("an off setting stays off when an update fails and offers inline retry", async () => {
      const page = await mount("view=business&tab=correo", OWN, { ...withReceiptReading(reading()), setReceiptReading: async () => {throw new Error("offline");} });
      try {
        await page.settle(() => toggle(page) != null);
        await page.click(toggle(page)!);
        await page.settle(() => row(page)?.querySelector('[role="alert"]') != null);
        assert.equal(toggle(page)?.getAttribute("aria-checked"),"false");
        assert.ok(row(page)?.querySelector('[role="alert"]')?.textContent?.includes("Reintentar"));
      } finally { await page.close(); }
    });
    test("a failed load shows unavailable and no switch rather than guessing off", async () => {
      const page = await mount("view=business&tab=correo", OWN, withReceiptReading(null));
      try {
        await page.settle(() => row(page) != null);
        assert.equal(row(page)?.getAttribute("data-enabled"), "unknown");
        assert.ok(row(page)?.textContent?.includes("No disponible"));
        assert.ok(toggle(page) === null);
      } finally { await page.close(); }
    });
    test("a member who cannot change reading reads its state and who can change it, with no switch and no disclosure", async () => {
      for (const [enabled, words] of [[false, "Tus documentos se guardan sin leer. El dueño del negocio puede activar la lectura."], [true, "Lectura de documentos activada."]] as const) {
        const page = await mount("view=business&tab=correo", CLIENT, withReceiptReading(reading({ can_change: false, enabled })));
        try {
          await page.settle(() => row(page)?.getAttribute("data-enabled") === String(enabled));
          assert.equal(row(page)?.getAttribute("data-enabled"), String(enabled));
          assert.ok(toggle(page) == null, "nothing to press");
          assert.equal(row(page)?.querySelector("[data-row-help]")?.textContent, words);
          assert.equal(row(page)?.textContent?.includes("Texto del servidor"), false, "the consent sentence is for the person who agrees to it");
          assert.equal(page.host.querySelector('[data-testid="business-read-only"]')?.textContent, "Solo el dueño o un administrador puede cambiar estos datos.");
        } finally { await page.close(); }
      }
    });
    test("reception shows the sender list and leaves received-mail history closed", async () => {
      const errors=spyOn(console,"error");
      const page=await mount("view=business&tab=correo",OWN);
      try {
        await page.settle(() => page.host.querySelector('[data-testid="email-senders"]') !== null);
        assert.ok(page.host.querySelector('[data-testid="email-senders"]'));
        assert.equal(errors.mock.calls.some((call:unknown[])=>String(call[0]).includes("same key")),false);
        assert.equal(page.host.textContent?.includes("Ver correos recibidos"), false);
        assert.ok(page.host.querySelector('[data-testid="email-history"]') === null);
      }finally{errors.mockRestore();await page.close();}
    });
  });});


test("a remembered closed membership shows closure rather than removed access", async () => {
  const held = { space_id: CLIENT.space_id, grant_id: CLIENT.grant_id, name: CLIENT.name, role: "accountant" as const, closed_at: "2026-10-21T17:45:00Z", reopen_until: "2026-11-20T17:45:00Z" };
  let creates = 0;
  const page = await mount("view=business", CLIENT, {
    mode: "live", spaceDirectory: async () => ({ spaces: [OWN], closed_spaces: [held] }),
    ensureSpace: async () => { creates += 1; throw new Error("closed membership must not create a workspace"); },
  });
  try {
    assert.ok(page.host.querySelector('[data-testid="business-closed"]'));
    assert.ok(page.host.textContent?.includes("Colmado Peña está cerrado."));
    assert.equal(page.host.textContent?.includes("Ya no tienes acceso"), false);
    assert.ok(page.host.querySelector('[data-testid="business-settings"]') === null);
    assert.equal(creates, 0);
  } finally { await page.close(); }
});

test("an absent remembered membership still shows removed access", async () => {
  const page = await mount("view=business", CLIENT, { mode: "live", spaceDirectory: async () => ({ spaces: [OWN], closed_spaces: [] }) });
  try {
    const status = page.host.querySelector('[data-testid="removed-member-screen"]');
    assert.equal(status?.querySelector("h1")?.textContent, "Este negocio no está disponible con tu acceso actual.");
    assert.equal(status?.querySelector("button")?.textContent, "Ir a mis negocios");
    assert.ok(page.host.querySelector('[data-testid="business-closed"]') === null);
  } finally { await page.close(); }
});


const LIFECYCLE_SWITCH = "NEXT_PUBLIC_CUADRAO_BUSINESS_LIFECYCLE_CONTROLS_ENABLED";

test("the pilot hides Transferir and Cerrar until their switch is on", async () => {
  const previousFetch = globalThis.fetch; const previousAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  delete process.env[LIFECYCLE_SWITCH];
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  const reads: string[] = [];
  globalThis.fetch = async url => { reads.push(String(url)); return Response.json({ spaces: [] }); };
  const owner = { ...OWN, space_id: "39d12d09-bebe-4992-b6dc-cb1a84d52438" };
  const page = await mount("view=business", owner, { mode: "live", spaceDirectory: async () => ({ spaces: [owner], closed_spaces: [] }) });
  try {
    await page.settle(() => page.host.querySelector('[data-testid="business-settings"]') !== null);
    assert.ok(page.host.querySelector('[data-testid="business-lifecycle-controls"]') === null);
    assert.ok(page.host.querySelector('a[href*="lifecycle=close"]') === null);
    assert.ok(page.host.querySelector('a[href*="lifecycle=transfer"]') === null);
    assert.equal(reads.some(url => url.includes("owned-spaces")), false);
  } finally { await page.close(); globalThis.fetch = previousFetch; if (previousAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousAuth; }
});

/** A live owner whose owned-spaces read answers with this Business. */
async function withLifecycle<T>(space: GrantedSpace, query: string, run: (page: Awaited<ReturnType<typeof mount>>, reads: string[]) => Promise<T>) {
  const previousFetch = globalThis.fetch; const previousAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  process.env[LIFECYCLE_SWITCH] = "true";
  const reads: string[] = [];
  globalThis.fetch = async url => { reads.push(String(url)); return Response.json({ spaces: String(url).includes("owned-spaces") ? [{ space_id: space.space_id, name: space.name, grant_id: "af2d018e-6e6c-4fc7-9602-9b0b31ff9bc0", has_other_owner: false, member_count: 0, reopen_until: "2026-11-20T17:45:00Z", export_windows: [], members: [] }] : [] }); };
  const page = await mount(query, space, { mode: "live", spaceDirectory: async () => ({ spaces: [space], closed_spaces: [] }) });
  try { return await run(page, reads); }
  finally { await page.close(); delete process.env[LIFECYCLE_SWITCH]; globalThis.fetch = previousFetch; if (previousAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousAuth; }
}
const OWNED = { ...OWN, space_id: "39d12d09-bebe-4992-b6dc-cb1a84d52438" };

test("with the switch on, the Dueño has Propiedad as the fourth tab, and Traspasar and Cerrar live only there", async () => {
  await withLifecycle(OWNED, "view=business", async (page, reads) => {
    assert.deepEqual(page.tabs().map((tab) => tab.textContent?.trim()), ["Perfil", "Recepción", "Acceso", "Propiedad"]);
    assert.ok(page.host.querySelector('[data-testid="business-lifecycle-controls"]') === null, "Perfil holds no ownership action");
    assert.equal(reads.some(url => url.includes("owned-spaces")), false, "the tab's read waits for the tab");
    await page.choose("Propiedad");
    assert.deepEqual(page.panel(), { kind: "business", tab: "propiedad" });
    assert.equal(params().get("tab"), "propiedad");
    await page.settle(() => page.host.querySelector('a[href*="lifecycle=close"]') !== null);
    assert.ok(page.host.querySelector('[data-testid="business-transfer-block"] a[href*="lifecycle=transfer"]'));
    assert.ok(page.host.querySelector('[data-testid="business-close-block"] a[href*="lifecycle=close"]'));
    await page.choose("Acceso");
    assert.ok(page.host.querySelector('[data-testid="business-lifecycle-controls"]') === null);
  });
});

test("a Propiedad link opens Propiedad for the Dueño", async () => {
  await withLifecycle(OWNED, "view=business&tab=propiedad", async (page) => {
    assert.equal(page.chosenTab(), "Propiedad");
    await page.settle(() => page.host.querySelector('[data-testid="business-lifecycle-controls"]') !== null);
    assert.ok(page.host.querySelector('[data-testid="business-lifecycle-controls"]'));
  });
});

test("Propiedad follows the server's assign_owner permission, never the role's name", async () => {
  const named: GrantedSpace = { ...OWNED, permissions: OWN.permissions.filter((permission) => permission !== "assign_owner") };
  await withLifecycle(named, "view=business&tab=propiedad", async (page, reads) => {
    assert.equal(named.role, "owner");
    assert.deepEqual(page.tabs().map((tab) => tab.textContent?.trim()), ["Perfil", "Recepción", "Acceso"]);
    assert.equal(page.chosenTab(), "Perfil", "a link to a tab this person lacks shows Perfil");
    assert.ok(page.host.querySelector('[data-testid="business-lifecycle-controls"]') === null);
    assert.equal(reads.some(url => url.includes("owned-spaces")), false);
  });
});

test("an Administrador has Perfil, Recepción and Acceso, and never Propiedad", async () => {
  const admin: GrantedSpace = { ...CLIENT, business_role: "admin", permissions: ["read", "prepare", "approve", "manage", "download", "export"] };
  await withLifecycle(admin, "view=business", async (page) => {
    await page.settle(() => page.tabs().length === 3);
    assert.deepEqual(page.tabs().map((tab) => tab.textContent?.trim()), ["Perfil", "Recepción", "Acceso"]);
  });
});

test("unsaved text in a Perfil row holds the way to another tab until the person discards it", async () => {
  const page = await mount("view=business", OWN);
  try {
    const row = () => page.host.querySelector<HTMLElement>('[data-fact="address"]')!;
    await page.settle(() => row() != null);
    await page.click(row().querySelector<HTMLButtonElement>('button[aria-label^="Editar"]')!);
    const type = (value: string) => act(async () => {
      const field = page.host.querySelector<HTMLInputElement>('[name="profile-address"]')!;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field, value);
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await type("Calle Sin Guardar 1");
    const dialog = () => document.querySelector('[role="alertdialog"]');
    await page.choose("Recepción");
    assert.equal(dialog()?.textContent?.includes("¿Descartar los cambios?"), true);
    assert.equal(page.chosenTab(), "Perfil", "the tab does not change under the question");
    await page.click([...dialog()!.querySelectorAll("button")].find((button) => button.textContent === "Seguir editando")!);
    assert.ok(dialog() === null);
    assert.equal(page.host.querySelector<HTMLInputElement>('[name="profile-address"]')?.value, "Calle Sin Guardar 1", "the draft is still there");
    await page.choose("Recepción");
    await page.click([...dialog()!.querySelectorAll("button")].find((button) => button.textContent === "Descartar cambios")!);
    assert.equal(page.chosenTab(), "Recepción");
    await page.choose("Perfil");
    assert.ok(dialog() === null, "nothing is left to discard");
    assert.ok(page.host.querySelector('[name="profile-address"]') === null);
    assert.equal(page.host.querySelector('[data-fact="address"] [data-row-value]')?.textContent?.includes("Calle Sin Guardar 1"), false);
  } finally { await page.close(); }
});

test("an RNC that is on another Business of this person opens that Business, with nothing left to discard", async () => {
  const OTHER = { ...OWN, space_id: "5f0c2f6e-3f6a-4f58-9f0e-6f1c7d2b9a11", grant_id: "g-other", name: "Taller Sol" };
  const previousFetch = globalThis.fetch; const previousAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  globalThis.fetch = async (url, init) => {
    const path = new URL(String(url), "http://localhost").pathname.replace(/^.*\/api\/v1/, "");
    if (path.endsWith("/profile")) { const own = path.includes(OWNED.space_id); return Response.json({ space_id: own ? OWNED.space_id : OTHER.space_id, name: own ? OWNED.name : OTHER.name, country: "DO", currency: "DOP", revision: 1, details: {}, appearance: { kind: "default" }, image: null, location_directory: { version: "2020-01", provinces: [] } }); }
    if (path === "/business/fiscal-profile" && init?.method === "PATCH") return Response.json({ code: "business_rnc_registered", context: { existing_grant_id: OTHER.grant_id } }, { status: 409 });
    if (path === "/business/fiscal-profile") return Response.json({ name: OWNED.name, tax_id: null, legal_name: null, can_edit: true });
    return Response.json({});
  };
  const page = await mount("view=business", OWNED, { mode: "live", spaceDirectory: async () => ({ spaces: [OWNED, OTHER], closed_spaces: [] }) }, OWNED.grant_id);
  try {
    await page.settle(() => page.host.querySelector('[data-testid="business-tax-id-edit"]') !== null);
    await page.click(page.host.querySelector('[data-testid="business-tax-id-edit"]')!);
    await act(async () => {
      const field = document.querySelector<HTMLInputElement>('[name="tax-id-value"]')!;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field, "131245678");
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await page.click(document.querySelector('[data-testid="business-tax-id-sheet"] button[type="submit"]')!);
    await page.settle(() => page.chosen()?.grant_id === OTHER.grant_id);
    assert.ok(document.querySelector('[role="alertdialog"]') === null, "nothing asks to discard: the step already closed");
    assert.equal(page.chosen()?.grant_id, OTHER.grant_id, "the Business that holds the number is the one open");
    assert.deepEqual(page.panel(), { kind: "business", tab: "datos", focus: "rnc" });
  } finally { await page.close(); globalThis.fetch = previousFetch; if (previousAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousAuth; }
});

test("returning from an owner lifecycle action does not report removed access", async () => {
  const page = await mount("view=business", OWN, { spaces: async () => [OWN] }, OWN.grant_id);
  try {
    assert.equal(page.host.querySelector('[data-testid="removed-member-screen"]') !== null, false, "owner return must not show removed access");
    assert.ok(page.host.querySelector('[data-testid="business-settings"]'));
  } finally { await page.close(); }
});

/** How many times the workspace read the person's Businesses: once at the start, and once more for each `reload`. */
let workspaceReads = 0;
/** The page over a counting fake server, with a real wait on every answer. */
async function counted<T>(query: string, run: (page: Awaited<ReturnType<typeof mount>>, requests: string[]) => Promise<T>, sourceOverrides: Partial<BusinessDataSource> = {}, { space = OWNED, invitations = true, hasOtherOwner = false, stillOwned = true } = {}) {
  const previousFetch = globalThis.fetch; const previousAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  process.env[LIFECYCLE_SWITCH] = "true";
  const requests: string[] = [];
  globalThis.fetch = async (url, init) => {
    const path = new URL(String(url), "http://localhost").pathname.replace(/^.*\/api\/v1/, "");
    requests.push(`${init?.method ?? "GET"} ${path}`);
    await new Promise((resolve) => setTimeout(resolve, 15));
    if (path.endsWith("/profile")) return Response.json({ space_id: space.space_id, name: space.name, country: "DO", currency: "DOP", revision: 3, details: { address: "Calle Sol 8" }, appearance: { kind: "default" }, image: null, location_directory: { version: "2020-01", provinces: [] } });
    if (path === "/business/fiscal-profile") return Response.json({ name: space.name, tax_id: { type: "rnc", value: "131245678" }, legal_name: null, can_edit: true });
    if (path === "/business/access") return Response.json({ grants: [{ id: "g-own", email: "duena@example.test", display_name: null, capabilities: ["read"], created_at: "2026-11-20", owner: true, business_role: "owner", permissions: space.permissions }], invites: [], invitations_available: invitations });
    if (path.includes("owned-spaces")) return Response.json({ spaces: stillOwned ? [{ space_id: space.space_id, name: space.name, grant_id: "af2d018e-6e6c-4fc7-9602-9b0b31ff9bc0", has_other_owner: hasOtherOwner, member_count: 0, reopen_until: "2026-11-20T17:45:00Z", export_windows: [], members: [] }] : [] });
    return Response.json({});
  };
  const page = await mount(query, space, { mode: "live", spaceDirectory: async () => { workspaceReads += 1; return { spaces: [space], closed_spaces: [], invitations_available: invitations }; }, ...sourceOverrides });
  try { return await run(page, requests); }
  finally { await page.close(); delete process.env[LIFECYCLE_SWITCH]; globalThis.fetch = previousFetch; if (previousAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousAuth; }
}

describe("a jump from the setup guide lands on the control that finishes the step", () => {
  const washed = (page: Awaited<ReturnType<typeof mount>>) => [...page.host.querySelectorAll<HTMLElement>("[data-flash]")].map((item) => item.dataset.fact ?? item.dataset.testid);

  test("the RNC step washes the RNC row and focuses Editar, and the reading step the switch", async () => {
    const page = await mount("view=business", OWN, withReceiptReading({ disclosure: "Texto del servidor" }));
    try {
      await page.settle(() => page.host.querySelector('[data-fact="tax_id"]') !== null);
      assert.deepEqual(washed(page), [], "opening Negocio by itself washes nothing");
      await page.open({ kind: "business", tab: "datos", focus: "rnc" });
      assert.deepEqual(washed(page), ["tax_id"]);
      assert.ok(document.activeElement === page.host.querySelector('[data-testid="business-tax-id-edit"]'), "Editar of the RNC row has the focus");
      assert.equal(params().get("tab"), "datos");
      assert.equal(window.location.search.includes("focus"), false, "the jump is not part of the address");

      await page.open({ kind: "business", tab: "correo", focus: "reading" });
      await page.settle(() => page.host.querySelector('[data-testid="receipt-reading-switch"]') !== null);
      assert.equal(page.chosenTab(), "Recepción");
      assert.equal(page.host.querySelector('[data-testid="receipt-reading-inline"]')?.hasAttribute("data-flash"), true);
      assert.ok(document.activeElement === page.host.querySelector('[data-testid="receipt-reading-switch"]'), "the switch has the focus");

      await page.choose("Perfil");
      assert.deepEqual(washed(page), [], "coming back by the tab washes nothing again");
      await page.open({ kind: "business", tab: "datos", focus: "rnc" });
      assert.deepEqual(washed(page), ["tax_id"], "the same jump washes the row again");
    } finally { await page.close(); }
  });

  test("the team step opens Acceso with the focus on the invite button, once the people have loaded", async () => {
    await counted("view=business", async (page) => {
      await page.settle(() => page.host.querySelector('[data-fact="tax_id"]') !== null);
      await page.open({ kind: "business", tab: "equipo", focus: "invite" });
      await page.settle(() => document.activeElement === page.host.querySelector('[data-testid="business-access-invite"]'));
      assert.equal(page.chosenTab(), "Acceso");
      assert.ok(document.activeElement === page.host.querySelector('[data-testid="business-access-invite"]'), "Invita a colaboradores has the focus");
    });
  });

  test("a jump to a tab this person does not have shows Perfil with nothing washed", async () => {
    const page = await mount("view=business", CLIENT);
    try {
      await page.settle(() => page.host.querySelector('[data-fact="tax_id"]') !== null);
      await page.open({ kind: "business", tab: "equipo", focus: "invite" });
      assert.equal(page.chosenTab(), "Perfil");
      assert.deepEqual(washed(page), []);
    } finally { await page.close(); }
  });
});

describe("Negocio is never slower than its facts need", () => {
  /** A live Business over a counted network: every request the page makes, in order. */
  const PROFILE = `GET /business/spaces/${OWNED.space_id}/profile`;
  const rows = (page: Awaited<ReturnType<typeof mount>>) => page.host.querySelectorAll("[data-fact]").length;
  const waiting = (page: Awaited<ReturnType<typeof mount>>) => page.host.querySelector('[data-testid="business-settings"] [aria-busy="true"]') !== null;

  test("each tab asks only for its own facts, when it opens, and Perfil's two reads go out together", async () => {
    await counted("view=business", async (page, requests) => {
      const sentTogether = requests.length;
      await page.settle(() => rows(page) > 0);
      assert.equal(sentTogether, 3, "every read left in the first turn, before any answer came back");
      // The shell reads the profile once for the Business image, on every screen; Perfil adds its own two reads.
      assert.deepEqual([...requests].sort(), [PROFILE, PROFILE, "GET /business/fiscal-profile"].sort(), "Perfil: the profile and the fiscal profile, nothing else");
      requests.length = 0;
      await page.choose("Recepción");
      await page.settle(() => page.host.querySelector('[data-testid="receipt-reading-inline"]') !== null);
      assert.deepEqual(requests, [], "Recepción: the reading setting came with the workspace");
      await page.choose("Acceso");
      await page.settle(() => page.host.textContent?.includes("duena@example.test") === true);
      assert.deepEqual(requests, ["GET /business/access"], "Acceso: members and invitations in one read");
      requests.length = 0;
      await page.choose("Propiedad");
      await page.settle(() => page.host.querySelector('a[href*="lifecycle=close"]') !== null);
      assert.deepEqual(requests, ["GET /business/owned-spaces"], "Propiedad: the owned Businesses");
    });
  });

  test("a tab opened before shows its kept answer at once and refreshes behind it", async () => {
    await counted("view=business", async (page, requests) => {
      await page.settle(() => rows(page) > 0);
      await page.choose("Acceso");
      await page.settle(() => page.host.textContent?.includes("duena@example.test") === true);
      requests.length = 0;
      await page.choose("Perfil");
      assert.ok(rows(page) > 0, "the rows are there in the same turn, before any answer");
      assert.equal(waiting(page), false, "no placeholder while the refresh runs");
      assert.equal(page.host.querySelector('[data-fact="tax_id"] [data-row-value]')?.textContent, "131245678");
      await page.settle(() => requests.length === 2);
      assert.deepEqual([...requests].sort(), [PROFILE, "GET /business/fiscal-profile"].sort(), "the refresh is the same two reads, behind the rows");
      requests.length = 0;
      await page.choose("Acceso");
      assert.equal(page.host.textContent?.includes("duena@example.test"), true, "Acceso lists its people in the same turn");
      assert.equal(waiting(page), false);
    });
  });

  test("a row save sends one request and reads nothing again, the workspace included", async () => {
    await counted("view=business", async (page, requests) => {
      await page.settle(() => rows(page) > 0);
      requests.length = 0;
      const before = workspaceReads;
      await page.click(page.host.querySelector<HTMLButtonElement>('[data-fact="address"] button[aria-label^="Editar"]')!);
      await act(async () => {
        const field = page.host.querySelector<HTMLInputElement>('[name="profile-address"]')!;
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field, "Calle Luna 20");
        field.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await page.click(page.host.querySelector<HTMLButtonElement>('[data-fact="address"] button[aria-label^="Guardar"]')!);
      await page.settle(() => page.host.querySelector('[name="profile-address"]') === null);
      assert.deepEqual(requests, [`PATCH /business/spaces/${OWNED.space_id}/profile`]);
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 100)); });
      assert.equal(workspaceReads, before, "no workspace read shows an address, so none is asked again");
    });
  });
});

describe("search jumps to the Negocio row without opening its editor", () => {
  const targets = [
    ["rnc", "RNC", "Perfil", '[data-testid="business-tax-id-edit"]'],
    ["automáticamente", "Leer mis documentos automáticamente", "Recepción", '[data-testid="receipt-reading-switch"]'],
    ["colaboradores", "Invita a colaboradores", "Acceso", '[data-testid="business-access-invite"]'],
    ["cerrar negocio", "Cerrar negocio", "Propiedad", '[data-setting-row="close"] a'],
  ] as const;

  async function jump([query, title, tab, selector]: typeof targets[number], openerKind: "shortcut" | "click", choose: "enter" | "click") {
    const startTab = { Perfil: "datos", Recepción: "correo", Acceso: "equipo", Propiedad: "propiedad" }[tab];
    await counted(`view=business&tab=${startTab}`, async page => {
      // Let the fixture answer each tab before testing focus order. The local
      // browser walk also enters unloaded tabs and waits for their controls.
      await page.settle(() => page.host.querySelector(selector) !== null);
      assert.ok(page.host.querySelector(selector) !== null);
      const opener = page.host.querySelector<HTMLButtonElement>('[data-testid="settings-search-opener"]')!;
      await act(async () => {
        if (openerKind === "shortcut") window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", metaKey: true }));
        else { opener.focus(); opener.click(); }
      });
      const selectorOfPalette = '[data-testid="workspace-search-panel"]';
      const input = document.querySelector<HTMLInputElement>(`${selectorOfPalette} input[type="search"]`)!;
      assert.ok(document.activeElement === input);
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, query);
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
      const hit = () => [...document.querySelectorAll<HTMLButtonElement>(`${selectorOfPalette} [data-search-key^="screens:business-setting-"]`)]
        .find(button => button.textContent?.includes(title));
      await page.settle(() => Boolean(hit()));
      const match = hit();
      assert.ok(match);
      assert.equal(match.textContent?.includes(`Negocio › ${tab}`), true);
      if (choose === "click") await page.click(match);
      else {
        assert.equal(match.getAttribute("aria-pressed"), "true", "Enter chooses the setting, not a keyword-only tab match");
        await act(async () => input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })));
      }
      assert.equal(document.querySelector(selectorOfPalette) === null, true);
      await page.settle(() => document.activeElement === page.host.querySelector(selector));
      assert.equal(page.chosenTab(), tab);
      assert.ok(document.activeElement === page.host.querySelector(selector), `focus lands on ${tab}: active=${(document.activeElement as HTMLElement | null)?.dataset.testid ?? document.activeElement?.tagName}, expected=${page.host.querySelector(selector)?.outerHTML}, state=${page.host.querySelector('[data-fact="reading"]')?.getAttribute("data-setting-pending")}`);
      assert.equal(page.host.querySelector('[role="dialog"]') !== null, false);
    }, withReceiptReading({ can_change: true, available: true }));
  }

  for (const target of targets) test(`Cmd+K, type and Enter focuses ${target[1]}`, () => jump(target, "shortcut", "enter"));
  test("clicking Buscar, then typing and pressing Enter leaves focus on the setting", () => jump(targets[2], "click", "enter"));
  test("clicking the result still focuses the setting without opening an editor", () => jump(targets[1], "click", "click"));

  for (const [role, emailAvailable] of [[OWN, false], [OWN, true], [CLIENT, true], [CLIENT, false]] as const) {
    test(`setting search follows ${role.business_role} access and email availability (${emailAvailable})`, async () => {
      const fixture = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource();
      const page = await mount("view=business", role, {
        workspace: async () => ({ ...await fixture.workspace(), receiving_channels: { email: { available: emailAvailable } } }) as Awaited<ReturnType<BusinessDataSource["workspace"]>>,
        spaceDirectory: async () => ({ spaces: [role], closed_spaces: [], invitations_available: true }),
      });
      try {
        const { matchShortcuts } = await import("@/components/sidebar/command-palette/WorkspaceSearchResults");
        const ids = () => page.workspaceSearch().shortcuts.flatMap(group => group.hits.map(hit => hit.id));
        if (emailAvailable) await page.settle(() => ids().includes("correo"));
        const manager = role === OWN;
        assert.equal(ids().includes("team"), manager);
        assert.equal(ids().includes("business-setting-invite"), manager);
        assert.equal(ids().includes("correo"), emailAvailable);
        assert.equal(ids().includes("business-setting-reception_email"), emailAvailable);
        assert.equal(ids().includes("business-setting-senders"), emailAvailable && manager);
        assert.equal(matchShortcuts(page.workspaceSearch().shortcuts, "automáticamente").flatMap(group => group.hits).some(hit => hit.id === "business-setting-reading"), true);
        assert.equal(ids().includes("business-setting-close"), false);
      } finally { await page.close(); }
    });
  }
});

describe("Negocio search and actual settings share visibility", () => {
  test("Close and Propiedad use the grant without reading ownership details early", async () => {
    await counted("view=business", async (page, requests) => {
      const offers = (id: string) => page.workspaceSearch().shortcuts.flatMap(group => group.hits).some(hit => hit.id === `business-setting-${id}`);
      assert.equal(offers("close"), true);
      assert.equal(offers("transfer"), false);
      assert.equal(page.tabs().some(tab => tab.textContent?.trim() === "Propiedad"), true);
      await act(async () => { await page.workspaceSearch().find("cerrar negocio"); });
      assert.equal(requests.includes("GET /business/owned-spaces"), false);
      await page.choose("Propiedad");
      await page.settle(() => page.tabs().every(tab => tab.textContent?.trim() !== "Propiedad"));
      assert.equal(requests.filter(request => request === "GET /business/owned-spaces").length, 1);
      assert.equal(offers("close"), false);
      assert.equal(offers("transfer"), false);
      assert.equal(page.host.querySelector('[data-setting-row="close"]') === null, true);
      assert.equal(page.chosenTab(), "Perfil");
    }, {}, { stillOwned: false });
  });

  const admin: GrantedSpace = { ...OWNED, business_role: "admin", permissions: OWN.permissions!.filter(permission => permission !== "assign_owner") };
  const editor: GrantedSpace = { ...OWNED, business_role: "editor", permissions: CLIENT.permissions };
  const cases = [
    { role: OWNED, email: true, invitations: true, hasOtherOwner: false, expected: ["image", "reception_email", "senders", "invite", "transfer", "close"], tabs: ["Perfil", "Recepción", "Acceso", "Propiedad"] },
    { role: OWNED, email: false, invitations: false, hasOtherOwner: true, expected: ["image", "close"], tabs: ["Perfil", "Recepción", "Acceso", "Propiedad"] },
    { role: admin, email: true, invitations: true, hasOtherOwner: false, expected: ["image", "reception_email", "senders", "invite"], tabs: ["Perfil", "Recepción", "Acceso"] },
    { role: editor, email: true, invitations: true, hasOtherOwner: false, expected: ["reception_email"], tabs: ["Perfil", "Recepción"] },
  ] as const;

  for (const item of cases) test(`parity for ${item.role.business_role} (email ${item.email}, invites ${item.invitations})`, async () => {
    const fixture = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource();
    await counted("view=business", async page => {
      assert.deepEqual(page.tabs().map(tab => tab.textContent?.trim()), item.tabs);
      const actual = new Set<string>();
      for (const [key, title] of [["datos", "Perfil"], ["correo", "Recepción"], ["equipo", "Acceso"], ["propiedad", "Propiedad"]] as const) {
        const enabled = item.tabs.some(tab => tab === title);
        if (enabled) await page.choose(title);
        else await page.open({ kind: "business", tab: key });
        const baseline: Record<typeof key, string> = { datos: "tax_id", correo: "reading", equipo: "members", propiedad: "close" };
        const row = (id: string) => page.host.querySelector(`[data-setting-row="${id}"], [data-fact="${id}"]`) !== null;
        if (enabled) await page.settle(() => row(baseline[key])
          && item.expected.every(id => BUSINESS_SETTING_ROWS[id].tab !== key || row(id)));
        for (const [id, setting] of Object.entries(BUSINESS_SETTING_ROWS)) {
          if (setting.tab !== key) continue;
          assert.equal(row(id), enabled && (!("show" in setting) || id === "members" || item.expected.some(offered => offered === id)), `${title}: ${id}`);
          if (row(id) && id !== "members") actual.add(id);
        }
      }
      const prefix = "business-setting-";
      const offered = page.workspaceSearch().shortcuts.flatMap(group => group.hits
        .filter(hit => hit.id.startsWith(prefix)).map(hit => hit.id.slice(prefix.length) as BusinessSetting));
      assert.deepEqual(offered.slice().sort(), [...actual].sort());
    }, {
      workspace: async () => ({ ...await fixture.workspace(), receiving_channels: { email: { available: item.email } } }) as Awaited<ReturnType<BusinessDataSource["workspace"]>>,
    }, { space: item.role, invitations: item.invitations, hasOtherOwner: item.hasOtherOwner });
  });
});
