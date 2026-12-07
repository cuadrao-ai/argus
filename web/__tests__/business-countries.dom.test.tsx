import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { GrantedSpace } from "@/lib/business-api";
import type { ChatShellBridge } from "@/components/chat/ChatWorkspace";

mock.module("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(), usePathname: () => "/biz", useRouter: () => ({ push: () => {}, replace: () => {} }) }));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(() => { document.body.innerHTML = ""; localStorage.clear(); });
afterAll(() => GlobalRegistrator.unregister());

const DRAFTS = "cuadrao:business_creation:v1";

async function spanish() {
  const i18next = (await import("i18next")).default;
  const copy = (await import("@/public/locales/es-419/common.json")).default;
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: copy } }, interpolation: { escapeValue: false } });
  return { i18n, copy };
}

async function mountDialog(countries: string[], account?: string) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const Create = (await import("@/app/design-workspace/CreateBusinessPreview")).default;
  const { i18n, copy } = await spanish();
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const created: { country: string }[] = [];
  await act(async () => root.render(<I18nextProvider i18n={i18n}><Create countries={countries} accountKey={account} live={Boolean(account)} onClose={() => undefined} onCreated={(value) => created.push(value)} /></I18nextProvider>));
  const name = () => document.querySelector<HTMLInputElement>('input[autocomplete="organization"]')!;
  return {
    copy, created, act,
    picker: () => document.querySelector<HTMLButtonElement>('[role="combobox"]'),
    row: () => document.querySelector<HTMLElement>('[data-fact="country"]'),
    options: async () => {
      await act(async () => document.querySelector<HTMLButtonElement>('[role="combobox"]')!.click());
      return [...document.querySelectorAll<HTMLButtonElement>('[role="option"]')];
    },
    create: async (text: string) => {
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(name(), text);
        name().dispatchEvent(new Event("input", { bubbles: true }));
      });
      await act(async () => { document.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    },
    unmount: async () => { await act(async () => root.unmount()); host.remove(); },
  };
}

test("one offered country shows as text, with no picker, and the new Business takes it", async () => {
  const page = await mountDialog(["DO"]);
  try {
    assert.ok(page.picker() === null, "a single country offers no picker");
    const text = page.row()?.textContent ?? "";
    assert.ok(text.includes(page.copy.workspace_setup_preview.operating_country), `the row is labelled: ${text}`);
    assert.ok(text.includes(page.copy.workspace_setup_preview.country_do), `the row names the country: ${text}`);
    assert.equal(page.row()!.querySelectorAll("button, input, select").length, 0);
    await page.create("Taller Sol");
    assert.deepEqual(page.created.map((business) => business.country), ["DO"]);
  } finally { await page.unmount(); }
});

test("a draft that chose a country the server no longer offers starts in the one offered", async () => {
  localStorage.setItem(DRAFTS, JSON.stringify({ preview: { account: "preview", name: "Taller Sol", country: "US", appearancePending: false } }));
  const page = await mountDialog(["DO"]);
  try {
    assert.ok((page.row()?.textContent ?? "").includes(page.copy.workspace_setup_preview.country_do), "the row names the offered country");
    await page.create("Taller Sol");
    assert.deepEqual(page.created.map((business) => business.country), ["DO"]);
  } finally { await page.unmount(); }
});

test("several offered countries show the picker with the server's list, in its order", async () => {
  const names = (await spanish()).copy.workspace_setup_preview;
  const page = await mountDialog(["US", "DO"]);
  try {
    assert.ok(page.row() === null, "several countries show no text row");
    const options = await page.options();
    assert.deepEqual(options.map((option) => option.textContent?.trim()), [page.copy.identity.country_choose, names.country_us, names.country_do]);
    await page.act(async () => options[1].click());
    await page.create("Taller Sol");
    assert.deepEqual(page.created.map((business) => business.country), ["US"]);
  } finally { await page.unmount(); }
});

test("with several offered, a country outside the server's list cannot be submitted", async () => {
  localStorage.setItem(DRAFTS, JSON.stringify({ preview: { account: "preview", name: "Taller Sol", country: "CA", appearancePending: false } }));
  const page = await mountDialog(["DO", "US"]);
  try {
    await page.create("Taller Sol");
    assert.equal(page.created.length, 0);
    assert.equal(page.picker()?.getAttribute("aria-invalid"), "true");
  } finally { await page.unmount(); }
});

const ACCOUNT = "11111111-aaaa-4aaa-8aaa-111111111111";

/** A live server that records each creation request, and refuses them while `down`. */
function creationServer() {
  const previousAuth = process.env.NEXT_PUBLIC_MOCK_AUTH, previousFetch = globalThis.fetch;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  const server = { down: false, sent: [] as string[], restore: () => {
    globalThis.fetch = previousFetch;
    if (previousAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousAuth;
  } };
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    const path = String(url);
    if (path.endsWith("/business/spaces") && init?.method === "POST") {
      const country = JSON.parse(String(init.body)).country;
      server.sent.push(country);
      if (server.down) return Response.json({ error: { code: "internal_error" } }, { status: 500 });
      return Response.json({ id: "created-business", name: "Taller Sol", country, currency: "DOP", logo_url: null });
    }
    if (path.endsWith("/business/spaces")) return Response.json({ spaces: [{ space_id: "created-business", grant_id: "grant-1" }] });
    return Response.json({ space_id: "created-business", name: "Taller Sol", country: server.sent.at(-1), currency: "DOP", revision: 1, details: {}, appearance: { kind: "default" }, image: null });
  }) as typeof fetch;
  return server;
}
const settle = (page: Awaited<ReturnType<typeof mountDialog>>) => page.act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)); });
const storedCountry = () => JSON.parse(localStorage.getItem(DRAFTS) ?? "{}")[ACCOUNT]?.country;

test("a creation that started with the one offered country retries in it after the server offers more", async () => {
  const server = creationServer();
  server.down = true;
  let page = await mountDialog(["DO"], ACCOUNT);
  try {
    await page.create("Taller Sol");
    await settle(page);
    assert.deepEqual(server.sent, ["DO"]);
    assert.equal(storedCountry(), "DO", "the pending creation records the country it was sent with");
    await page.unmount();
    server.down = false;
    page = await mountDialog(["DO", "US", "CA"], ACCOUNT);
    await page.act(async () => { document.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    await settle(page);
    assert.deepEqual(server.sent, ["DO", "DO"]);
    assert.deepEqual(page.created.map((business) => business.country), ["DO"]);
  } finally { await page.unmount(); server.restore(); }
});

test("a creation that started in a country no longer offered retries in the country it was sent with", async () => {
  const server = creationServer();
  localStorage.setItem(DRAFTS, JSON.stringify({ [ACCOUNT]: { account: ACCOUNT, name: "Taller Sol", country: "US", appearancePending: false, operation: { key: "stable-create", upload: "stable-upload", save: "stable-save" } } }));
  const page = await mountDialog(["DO"], ACCOUNT);
  try {
    assert.ok((page.row()?.textContent ?? "").includes(page.copy.workspace_setup_preview.country_us), "the row names the country the creation was sent with");
    await page.act(async () => { document.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    await settle(page);
    assert.deepEqual(server.sent, ["US"]);
  } finally { await page.unmount(); server.restore(); }
});

const shell = { currentView: "workspace", conversationId: null, isBelowTablet: false, sidebarCollapsed: false, memberEmail: "owner@example.test", showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined } as unknown as ChatShellBridge;
const own = { space_id: "66666666-6666-4666-8666-000000000002", name: "Colmado Sol", grant_id: "77777777-7777-4777-8777-000000000002", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve", "manage", "assign_owner", "download", "export"], capabilities: ["read", "prepare", "approve"], access_seen: true } as GrantedSpace;

/** The live shell, its switcher menu open, over a server that offers `countries`. */
async function openSwitcher(countries: string[] | undefined) {
  const { act, useEffect } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessWorkspaceProvider } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  const { getChosenGrant, setChosenGrant, synchronizeBusinessAccount } = await import("@/lib/business-grant");
  synchronizeBusinessAccount("owner");
  setChosenGrant(null);
  const source = {
    ...createFixtureBusinessDataSource({ chatAvailable: false }),
    mode: "live",
    spaces: async () => [own],
    spaceDirectory: async () => ({ spaces: [own], closed_spaces: [], invitations_available: false, can_start_business: true, countries }),
  };
  function Probe() {
    const workspace = useChatWorkspace();
    useEffect(() => { workspace?.onShellChange?.(shell); }, [workspace]);
    return <header>{workspace?.sidebarHeader?.(shell)}</header>;
  }
  const { i18n, copy } = await spanish();
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessConsentTestProvider accepted><BusinessWorkspaceProvider source={source as never} userId="owner"><Probe /></BusinessWorkspaceProvider></BusinessConsentTestProvider></I18nextProvider>));
  for (let turn = 0; turn < 200 && getChosenGrant() !== own.grant_id; turn += 1) await act(async () => new Promise((resolve) => setTimeout(resolve, 5)));
  await act(async () => new Promise((resolve) => setTimeout(resolve, 50)));
  await act(async () => document.querySelector<HTMLButtonElement>("button[aria-haspopup=menu]")!.click());
  const add = () => [...document.querySelectorAll<HTMLButtonElement>("[role=menuitem]")].find((found) => found.textContent?.includes(copy.business.switcher.add));
  return { copy, act, add, unmount: async () => { await act(async () => root.unmount()); synchronizeBusinessAccount(null); } };
}

test("Añadir negocio shows the one country the server's directory offers", { timeout: 10000 }, async () => {
  const page = await openSwitcher(["DO"]);
  try {
    await page.act(async () => page.add()!.click());
    const text = document.querySelector<HTMLElement>('[role="dialog"] [data-fact="country"]')?.textContent ?? "";
    assert.ok(text.includes(page.copy.workspace_setup_preview.country_do), `the dialog names the server's country: ${text}`);
    assert.ok(document.querySelector('[role="dialog"] [role="combobox"]') === null, "one country offers no picker");
  } finally { await page.unmount(); }
});

test("Añadir negocio shows the picker when the server's directory offers several", { timeout: 10000 }, async () => {
  const page = await openSwitcher(["DO", "US", "CA"]);
  try {
    await page.act(async () => page.add()!.click());
    assert.ok(document.querySelector('[role="dialog"] [role="combobox"]') !== null, "several countries offer the picker");
    assert.ok(document.querySelector('[role="dialog"] [data-fact="country"]') === null, "several countries show no text row");
  } finally { await page.unmount(); }
});

test("a server that offers no country offers no new Business", { timeout: 10000 }, async () => {
  const page = await openSwitcher(undefined);
  try {
    assert.ok(page.add() === undefined, "no country means no Añadir negocio");
  } finally { await page.unmount(); }
});

test("the web keeps no country list of its own", () => {
  const root = join(import.meta.dir, "..");
  const files = (folder: string): string[] => readdirSync(join(root, folder), { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory() ? (entry.name === "node_modules" ? [] : files(join(folder, entry.name))) : /\.tsx?$/.test(entry.name) ? [join(folder, entry.name)] : []);
  // Two Business country codes side by side are a list: an array, a union or an enum.
  const list = /["'](?:DO|US|CA)["']\s*[,|]\s*["'](?:DO|US|CA)["']/;
  const holders = ["app", "components", "lib"].flatMap(files).filter((file) => list.test(readFileSync(join(root, file), "utf-8")));
  assert.deepEqual(holders, []);
});
