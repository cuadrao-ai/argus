import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, spyOn, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ClosedGrantedSpace, GrantedSpace } from "@/lib/business-api";
import type { ChatShellBridge, ChatWorkspace } from "@/components/chat/ChatWorkspace";
import spanish from "@/public/locales/es-419/common.json";

// A closed Business is a state inside the normal shell: the real workspace provider, its bar, rail and panel.
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

const original = { fetch: globalThis.fetch, auth: process.env.NEXT_PUBLIC_MOCK_AUTH };
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
});
afterEach(() => { document.body.innerHTML = ""; globalThis.fetch = original.fetch; });
afterAll(async () => {
  if (original.auth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = original.auth;
  await GlobalRegistrator.unregister();
});

const DAY = 86_400_000;
const lifecycle = spanish.business.lifecycle;
const OPEN: GrantedSpace = { space_id: "9b0c3d2e-5a41-4f6e-8d7c-1a2b3c4d5e6f", name: "Colmado Peña", grant_id: "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve", "manage", "assign_owner", "download", "export"], capabilities: ["read", "prepare", "approve"], access_seen: true };
const held = (overrides: Partial<ClosedGrantedSpace> = {}): ClosedGrantedSpace => ({
  space_id: "39d12d09-bebe-4992-b6dc-cb1a84d52438", grant_id: "af2d018e-6e6c-4fc7-9602-9b0b31ff9bc0", name: "Ferretería Rosa", role: "owner",
  closed_at: new Date(Date.now() - 10 * DAY).toISOString(), reopen_until: new Date(Date.now() + 20 * DAY).toISOString(), ...overrides,
});

type Mounted = Awaited<ReturnType<typeof mount>>;

async function mount({ spaces = [], closed, remembered = null, width = 1440, reopen, consented = true }: { spaces?: GrantedSpace[]; closed: ClosedGrantedSpace[]; remembered?: string | null; width?: number; reopen?: () => Promise<Response>; consented?: boolean }) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });
  const { act, useEffect } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessWorkspaceProvider } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(remembered);
  const posts: string[] = [];
  globalThis.fetch = async (url, init) => {
    const path = new URL(String(url)).pathname;
    if (init?.method === "POST") { posts.push(path); return reopen ? reopen() : Response.json({ space_id: closed[0].space_id, name: closed[0].name, closed_at: null, reopen_until: null }); }
    return Response.json({ items: [], spaces: [] });
  };
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const source = { ...createFixtureBusinessDataSource({ chatAvailable: true }), mode: "live" as const, spaceDirectory: async () => ({ spaces, closed_spaces: closed, invitations_available: false, notifications_available: true }) };
  const phone = width < 720;
  const shell = { currentView: "workspace", conversationId: null, isBelowTablet: phone, sidebarCollapsed: false, memberEmail: "dueno@example.test", greetingName: "Rosa", openSearch: () => undefined, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined } as unknown as ChatShellBridge;
  let workspace: ChatWorkspace | null = null;
  function Shell() {
    workspace = useChatWorkspace();
    const connect = workspace?.onShellChange;
    useEffect(() => { connect?.(shell); }, [connect]);
    if (!workspace) return null;
    return <>
      <header data-testid="bar">{workspace.headerLeading?.(shell)}{workspace.headerSearch?.(shell)}{workspace.headerActions(shell)}</header>
      <aside data-testid="rail">{workspace.sidebarHeader?.(shell)}{workspace.sidebarNav(shell)}</aside>
      <main data-testid="panel">{workspace.panel(shell)}</main>
    </>;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(<I18nextProvider i18n={i18n}><BusinessConsentTestProvider accepted={consented}><BusinessWorkspaceProvider source={source as never}><Shell /></BusinessWorkspaceProvider></BusinessConsentTestProvider></I18nextProvider>);
  });
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 80 && !done(); i += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
  };
  const view = () => host.querySelector<HTMLElement>('[data-testid="business-closed"]');
  await settle(() => view() !== null || host.querySelector('[data-testid="business-switcher"]') !== null);
  const reopenButton = () => [...host.querySelectorAll<HTMLButtonElement>('[data-testid="business-closed"] button')].find((button) => !button.closest('[role="alert"]')) ?? null;
  return {
    host, act, settle, view, posts, shell, reopenButton,
    workspace: () => workspace!,
    text: (selector: string) => host.querySelector(selector)?.textContent ?? null,
    click: (element: Element) => act(async () => { (element as HTMLElement).click(); }),
    close: () => act(async () => root.unmount()),
  };
}

function deadline(space: ClosedGrantedSpace) {
  const purgeDate = new Date(space.reopen_until).toLocaleDateString("es-419", { timeZone: "America/Santo_Domingo", day: "numeric", month: "long", year: "numeric" });
  return lifecycle.close_preview.reopen_until.replace("{{purgeDate}}", purgeDate);
}

function assertShellChrome(page: Mounted) {
  const workspace = page.workspace();
  assert.equal(workspace.sidebarNav(page.shell), null, "no Inicio, Bandeja, Registros or Actividad in the rail");
  assert.equal(workspace.bottomNavigation?.(page.shell) ?? null, null, "no phone tabs");
  assert.deepEqual(workspace.keyboardShortcuts, [], "no shortcut opens Buscar or a screen");
  assert.ok(page.host.querySelector('[data-testid="stable-search"]') === null, "no Buscar in the bar");
  assert.equal([...page.host.querySelectorAll('[data-testid="bar"] button')].some((button) => button.getAttribute("aria-label") === spanish.common.search), false, "no phone search");
  assert.ok(page.host.querySelector('[data-testid="amounts-toggle"]'), "the eye stays");
  assert.ok(page.host.querySelector('[data-testid="business-notifications-trigger"]'), "the bell stays");
  assert.ok(page.host.querySelector('[data-testid="business-switcher"]'), "the switcher stays");
}

test("an owner in the window sees the deadline, what happens after it, and Reabrir, inside the shell", async () => {
  const space = held();
  const page = await mount({ closed: [space] });
  try {
    const view = page.view();
    assert.ok(view, "the only Business, closed, opens in the shell");
    assert.equal(page.text('[data-testid="business-closed-status"]'), lifecycle.closed_status);
    assert.equal(page.text('[data-testid="business-closed-lead"]'), deadline(space));
    assert.equal(page.text('[data-testid="business-closed-sub"]'), lifecycle.purge_consequence);
    assert.equal(page.reopenButton()?.textContent, lifecycle.reopen.action);
    assert.equal(page.reopenButton()?.className.split(" ").includes("w-full"), false, "the button keeps its own width on a desktop");
    assert.equal(page.host.querySelector('[data-testid="bar"] h1')?.textContent, space.name, "the bar's heading is the Business name");
    assert.ok(view.querySelector("h1") === null, "the desktop panel adds no second heading");
    assert.equal(page.host.textContent?.includes(spanish.business.overview.title), false, "no Mi negocio heading");
    assert.equal(page.host.querySelector('[data-testid="business-current-name"]')?.textContent, space.name, "the switcher names the closed Business");
    assert.ok(view.querySelector("article") === null, "no card");
    assertShellChrome(page);
  } finally { await page.close(); }
});

test("on a phone the Business name heads the panel and Reabrir spans the width", async () => {
  const space = held();
  const page = await mount({ closed: [space], width: 390 });
  try {
    assert.equal(page.view()?.querySelector("h1")?.textContent, space.name);
    assert.ok(page.reopenButton()?.className.split(" ").includes("w-full"));
    assertShellChrome(page);
  } finally { await page.close(); }
});

test("reopening shows the loading word on a disabled button and sends one command", async () => {
  let answer: (response: Response) => void = () => undefined;
  const page = await mount({ closed: [held()], reopen: () => new Promise((resolve) => { answer = resolve; }) });
  const navigate = spyOn(window.location, "assign").mockImplementation(() => undefined);
  try {
    const button = page.reopenButton()!;
    await page.act(async () => { button.click(); button.click(); });
    assert.equal(button.textContent, spanish.common.loading);
    assert.equal(button.disabled, true);
    assert.equal(page.posts.length, 1);
    assert.ok(page.posts[0].endsWith(`/business/spaces/${held().space_id}/reopen`));
    await page.act(async () => { answer(Response.json({ space_id: held().space_id, name: held().name, closed_at: null, reopen_until: null })); await new Promise((resolve) => setTimeout(resolve, 0)); });
    assert.equal(navigate.mock.calls[0]?.[0], "/biz");
  } finally { navigate.mockRestore(); await page.close(); }
});

test.each([
  ["business_rnc_registered", 409, spanish.business.dgii.error.business_rnc_registered, false],
  ["unavailable", 503, lifecycle.errors.reopen_uncertain, true],
] as const)("a refused reopen (%s) shows its line directly under the button, with a Ref. only for a fault", async (code, status, words, referenced) => {
  const reference = "4ea79978-ce17-4853-b232-b2a72f4c9ce7";
  const page = await mount({ closed: [held()], reopen: async () => Response.json({ code, request_id: reference }, { status }) });
  try {
    await page.click(page.reopenButton()!);
    await page.settle(() => page.host.querySelector('[data-testid="business-closed"] [role="alert"]') !== null);
    const alert = page.host.querySelector<HTMLElement>('[data-testid="business-closed"] [role="alert"]')!;
    assert.equal(alert.querySelector("span")?.textContent, words);
    assert.equal(alert.previousElementSibling?.contains(page.reopenButton()), true, "the line sits right under the button");
    assert.equal(alert.querySelector('[data-testid="error-reference"]')?.getAttribute("title") ?? null, referenced ? reference : null);
    assert.equal(page.reopenButton()?.disabled, false);
    assert.equal(page.text('[data-testid="business-closed-status"]'), lifecycle.closed_status);
  } finally { await page.close(); }
});

test("past its deadline the owner reads that the window ended, with no button", async () => {
  const page = await mount({ closed: [held({ reopen_until: new Date(Date.now() - DAY).toISOString() })] });
  try {
    assert.equal(page.text('[data-testid="business-closed-lead"]'), lifecycle.errors.reopen_expired);
    assert.ok(page.host.querySelector('[data-testid="business-closed-sub"]') === null);
    assert.ok(page.reopenButton() === null);
  } finally { await page.close(); }
});

test("a reopen the server refuses as expired turns into the expired state", async () => {
  const page = await mount({ closed: [held()], reopen: async () => Response.json({ code: "business_reopen_expired" }, { status: 409 }) });
  try {
    await page.click(page.reopenButton()!);
    await page.settle(() => page.reopenButton() === null);
    assert.equal(page.text('[data-testid="business-closed-lead"]'), lifecycle.errors.reopen_expired);
    assert.ok(page.host.querySelector('[data-testid="business-closed"] [role="alert"]') === null);
  } finally { await page.close(); }
});

test("a member reads who to ask, with no button; the switcher is the way out", async () => {
  const space = held({ role: "accountant" });
  const page = await mount({ spaces: [OPEN], closed: [space], remembered: space.grant_id });
  try {
    assert.ok(page.view());
    assert.equal(page.text('[data-testid="business-closed-lead"]'), lifecycle.member_closed.replace("{{businessName}}", space.name!));
    assert.ok(page.reopenButton() === null);
    assert.equal(page.host.querySelector('[data-testid="business-switcher"]')?.getAttribute("data-switchable"), "true");
    assertShellChrome(page);
  } finally { await page.close(); }
});

test("an open Business shows no closed notice, and choosing a Cerrados row opens that Business in the shell", async () => {
  const space = held();
  const page = await mount({ spaces: [OPEN], closed: [space] });
  try {
    await page.settle(() => page.host.querySelector('[data-testid="business-current-name"]')?.textContent === OPEN.name);
    assert.ok(page.view() === null);
    assert.ok(page.host.querySelector('[data-testid="business-closed-owner-banner"]') === null);
    await page.click(page.host.querySelector('[data-testid="business-switcher"] button[aria-haspopup="menu"]')!);
    assert.ok(document.querySelector('a[href*="lifecycle=manage"]') === null, "no link leaves the shell");
    const row = [...document.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')].find((item) => item.textContent?.includes(space.name!));
    assert.ok(row);
    assert.ok(row.textContent?.includes(deadline(space)));
    await page.click(row);
    await page.settle(() => page.view() !== null);
    assert.equal(page.text('[data-testid="business-closed-lead"]'), deadline(space));
    assert.equal(page.host.querySelector('[data-testid="business-current-name"]')?.textContent, space.name);
  } finally { await page.close(); }
});

test("before consent, a closed Business still lets the person choose another; the consent gate asks at an open one", async () => {
  const first = held();
  const second = held({ space_id: "7d8e9f0a-1b2c-4d3e-8f4a-5b6c7d8e9f0a", grant_id: "8e9f0a1b-2c3d-4e4f-9a5b-6c7d8e9f0a1b", name: "Panadería Sol" });
  const page = await mount({ spaces: [OPEN], closed: [first, second], remembered: first.grant_id, consented: false });
  const { getChosenGrant } = await import("@/lib/business-grant");
  const menuItem = (text: string) => [...document.querySelectorAll<HTMLElement>('[role="menuitem"], [role="option"]')].find((item) => item.textContent?.startsWith(text));
  try {
    assert.ok(page.view());
    await page.click(page.host.querySelector('[data-testid="business-switcher"] button[aria-haspopup="menu"]')!);
    await page.click(menuItem(second.name!)!);
    assert.equal(getChosenGrant(), second.grant_id, "a Cerrados row opens with no consent asked");
    await page.click(page.host.querySelector('[data-testid="business-switcher"] button[aria-haspopup="menu"]')!);
    await page.click(menuItem(spanish.business.switcher.change)!);
    await page.click(menuItem(OPEN.name!)!);
    assert.equal(getChosenGrant(), OPEN.grant_id, "the open Business is chosen, so the gate asks for consent before it shows");
  } finally { await page.close(); }
});
