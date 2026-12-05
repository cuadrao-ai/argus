import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import type { ReactNode } from "react";
import { ChatWorkspaceProvider, type ChatWorkspace } from "@/components/chat/ChatWorkspace";
import spanish from "@/public/locales/es-419/common.json";

const originalFetch = globalThis.fetch;
const originalMockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
const cleanups: (() => Promise<void>)[] = [];
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  globalThis.fetch = (async () => Response.json({ user: { id: "settings-owner", display_name: "Test owner", email: "owner@example.test", language: "es-419" }, account_kind: "registered", available: false })) as typeof fetch;
});
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
  (await import("@/components/layout/overlayStack")).resetOverlayStack();
  document.body.innerHTML = "";
});
afterAll(async () => {
  globalThis.fetch = originalFetch;
  if (originalMockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMockAuth;
  await GlobalRegistrator.unregister();
});

async function mount(content: (anchor: HTMLButtonElement) => ReactNode) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18n = createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  const anchor = document.createElement("button");
  anchor.setAttribute("data-testid", "account-button");
  document.body.appendChild(anchor);
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const workspace = { conversationSurface: "business" } as ChatWorkspace;
  await act(async () => root.render(<I18nextProvider i18n={i18n}><ChatWorkspaceProvider value={workspace}>{content(anchor)}</ChatWorkspaceProvider></I18nextProvider>));
  cleanups.push(() => act(async () => root.unmount()));
  return { act, anchor };
}
const profileAnswer = (whatsapp_settings: boolean) => Response.json({ user: { id: "settings-owner", display_name: "Test owner", email: "owner@example.test", language: "es-419" }, account_kind: "registered", whatsapp_settings });
const button = (text: string) => [...document.body.querySelectorAll("button")].find((item) => item.textContent?.trim() === text);
const dialogs = () => document.body.querySelectorAll('[role="dialog"][aria-modal="true"]');

test("Ajustes is one window: sections change in place, Escape closes it, and focus returns to the account button", async () => {
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const { act, anchor } = await mount((opener) => <ProfileMenu isOpen onClose={() => {}} onLogout={() => {}} anchorRef={{ current: opener }} />);
  await act(async () => { await Promise.resolve(); });
  await act(async () => button("Ajustes")!.click());
  assert.equal(dialogs().length, 1);
  assert.equal(button("Apariencia")!.getAttribute("aria-current"), "page", "it opens on the first section");
  assert.ok(document.querySelector('[data-testid="settings-pane-appearance"]'));

  await act(async () => button("Idioma de la app")!.click());
  assert.equal(dialogs().length, 1, "a section never stacks a second surface");
  assert.equal(button("Idioma de la app")!.getAttribute("aria-current"), "page");
  assert.equal(button("Apariencia")!.getAttribute("aria-current"), null);
  assert.ok(document.querySelector('[data-testid="settings-pane-appearance"]') === null);
  assert.ok(document.querySelector('[data-testid="settings-pane-language"]'));
  assert.equal(document.body.querySelectorAll("h3")[0]?.textContent, "Idioma de la app", "the pane is titled for its section");

  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  assert.ok(document.querySelector('[data-testid="settings-window"]') === null);
  assert.ok(document.activeElement === anchor);
});

test("Comentarios opens the form straight away, its type picked inside it", async () => {
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const opened: string[] = [];
  const { act } = await mount((opener) => <ProfileMenu isOpen onClose={() => {}} onLogout={() => {}} onFeedback={(type) => opened.push(type)} anchorRef={{ current: opener }} />);
  assert.ok(button("Reportar un error") === undefined, "the menu has no feedback submenu");
  await act(async () => button("Comentarios")!.click());
  assert.deepEqual(opened, ["general"]);
});

test("the feedback form is a centered dialog on desktop", async () => {
  const { default: FeedbackDialog } = await import("@/components/feedback/FeedbackDialog");
  await mount(() => <FeedbackDialog isOpen onClose={() => {}} type="general" />);
  const dialog = document.querySelector('[data-testid="feedback-dialog"]');
  assert.ok(dialog, "it draws the centered dialog, not the side drawer");
  assert.equal(dialog.getAttribute("aria-modal"), "true");
  assert.ok(dialog.querySelector("h2")?.textContent);
});

for (const available of [true, false]) {
  test(`Ajustes ${available ? "lists WhatsApp on its first render" : "lists no WhatsApp"} when the profile says ${available}, with no link request`, async () => {
    const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
    const answerProfile = globalThis.fetch;
    const asked: string[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      asked.push(path);
      return path.endsWith("/me") ? profileAnswer(available) : answerProfile(input, init);
    }) as typeof fetch;
    cleanups.push(async () => { globalThis.fetch = answerProfile; });
    const { act } = await mount((opener) => <ProfileMenu isOpen onClose={() => {}} onLogout={() => {}} anchorRef={{ current: opener }} />);
    await act(async () => { await Promise.resolve(); });
    const settings = button("Ajustes")!;
    const { flushSync } = await import("react-dom");
    flushSync(() => settings.click());
    assert.equal(dialogs().length, 1);
    assert.equal(button("WhatsApp") !== undefined, available, "the first render of Ajustes already has the answer");
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    assert.equal(button("WhatsApp") !== undefined, available);
    assert.deepEqual(asked.filter((path) => path.includes("/whatsapp/")), []);
  });
}

test("the bell's held files open Ajustes on WhatsApp, straight on Archivos sin negocio, and back leads to WhatsApp", async () => {
  const { useState } = await import("react");
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const { whatsappDisclosure } = await import("./fixtures/whatsapp-disclosure");
  const answerProfile = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    const held = (id: string) => ({ id, reason: "no_buyer_rnc", reading: false, media_type: "image/jpeg", held_at: new Date().toISOString(), expires_at: new Date(Date.now() + 7 * 86400000).toISOString(), preview_url: `/api/v1/whatsapp/held-files/${id}/preview` });
    if (path.endsWith("/whatsapp/held-files")) return Response.json({ files: [held("first"), held("second")], receiving_businesses: [] });
    if (path.endsWith("/me")) return profileAnswer(true);
    if (path.endsWith("/whatsapp/link")) return Response.json({ ...whatsappDisclosure["es-419"], linked: true, last4: "4821", linked_at: null, reply_language: null, receiving_businesses: [], held_count: 2 });
    return answerProfile(input, init);
  }) as typeof fetch;
  cleanups.push(async () => { globalThis.fetch = answerProfile; });
  let ask = () => {};
  function FromTheBell({ opener }: { opener: HTMLButtonElement }) {
    const [request, setRequest] = useState(0);
    ask = () => setRequest((value) => value + 1);
    return <ProfileMenu isOpen={false} heldFilesRequest={request} onClose={() => {}} onLogout={() => {}} anchorRef={{ current: opener }} />;
  }
  const { act } = await mount((opener) => <FromTheBell opener={opener} />);
  assert.ok(document.querySelector('[data-testid="settings-window"]') === null, "nothing opens before the bell asks");

  await act(async () => ask());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  assert.equal(dialogs().length, 1);
  assert.equal(button("WhatsApp")!.getAttribute("aria-current"), "page", "it opens on WhatsApp");
  const pane = document.querySelector('[data-testid="settings-pane-whatsapp"]')!;
  assert.ok(pane);
  assert.equal(document.body.querySelector("section h3")?.textContent, "Archivos sin negocio2", "the step is titled with the server's count");
  assert.equal(pane.querySelectorAll("li").length, 2, "the held list is on screen");

  await act(async () => document.querySelector<HTMLButtonElement>('[data-testid="settings-window-back"]')!.click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  assert.equal(document.body.querySelector("section h3")?.textContent, "WhatsApp");
  assert.ok(document.querySelector('button[aria-label="Archivos sin negocio"]'), "back leads to WhatsApp, with its held row");

  await act(async () => button("Apariencia")!.click());
  await act(async () => button("WhatsApp")!.click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  assert.equal(document.body.querySelector("section h3")?.textContent, "WhatsApp", "coming back to WhatsApp shows the number, not the list again");
});

test("on a phone the bell's held files open over the Ajustes list, and back returns to WhatsApp", async () => {
  const { useState } = await import("react");
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const { whatsappDisclosure } = await import("./fixtures/whatsapp-disclosure");
  const viewport = (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM;
  viewport.setViewport({ width: 390, height: 844 });
  const answerProfile = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    if (path.endsWith("/whatsapp/held-files")) return Response.json({ files: [{ id: "only", reason: "no_match", reading: false, media_type: "application/pdf", held_at: new Date().toISOString(), expires_at: new Date(Date.now() + 86400000).toISOString(), preview_url: "/api/v1/whatsapp/held-files/only/preview" }], receiving_businesses: [] });
    if (path.endsWith("/me")) return profileAnswer(true);
    if (path.endsWith("/whatsapp/link")) return Response.json({ ...whatsappDisclosure["es-419"], linked: true, last4: "4821", linked_at: null, reply_language: null, receiving_businesses: [], held_count: 1 });
    return answerProfile(input, init);
  }) as typeof fetch;
  cleanups.push(async () => { globalThis.fetch = answerProfile; viewport.setViewport({ width: 1024, height: 768 }); });
  let ask = () => {};
  function FromTheBell({ opener }: { opener: HTMLButtonElement }) {
    const [request, setRequest] = useState(0);
    ask = () => setRequest((value) => value + 1);
    return <ProfileMenu isOpen={false} heldFilesRequest={request} onClose={() => {}} onLogout={() => {}} anchorRef={{ current: opener }} />;
  }
  const { act } = await mount((opener) => <FromTheBell opener={opener} />);
  await act(async () => ask());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  const section = document.querySelector('[data-testid="settings-pane-whatsapp"]')!;
  assert.ok(section, "the WhatsApp section is pushed over the list");
  assert.equal(section.querySelector("header h2")?.textContent, "Archivos sin negocio1");
  await act(async () => section.querySelector<HTMLButtonElement>("header button")!.click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  assert.equal(document.querySelector('[data-testid="settings-pane-whatsapp"] header h2')?.textContent, "WhatsApp");
});

test("opened from the bell, Ajustes stops listing WhatsApp once the profile says it is not available", async () => {
  const { useState } = await import("react");
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const answerProfile = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    if (path.endsWith("/whatsapp/held-files")) return new Promise<Response>(() => {});
    if (path.endsWith("/whatsapp/link")) return new Promise<Response>(() => {});
    if (path.endsWith("/me")) return profileAnswer(false);
    return answerProfile(input, init);
  }) as typeof fetch;
  cleanups.push(async () => { globalThis.fetch = answerProfile; });
  let ask = () => {};
  function FromTheBell({ opener }: { opener: HTMLButtonElement }) {
    const [request, setRequest] = useState(0);
    ask = () => setRequest((value) => value + 1);
    return <ProfileMenu isOpen={false} heldFilesRequest={request} onClose={() => {}} onLogout={() => {}} anchorRef={{ current: opener }} />;
  }
  const { act } = await mount((opener) => <FromTheBell opener={opener} />);
  await act(async () => ask());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  assert.equal(dialogs().length, 1);
  assert.ok(button("WhatsApp") === undefined, "the profile answered, and it lists no WhatsApp");
  assert.equal(button("Apariencia")!.getAttribute("aria-current"), "page");
});

test("opened from the bell, Ajustes keeps WhatsApp listed while the profile cannot be read", async () => {
  const { useState } = await import("react");
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const answerProfile = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    if (path.includes("/whatsapp/")) return new Promise<Response>(() => {});
    if (path.endsWith("/me")) return Response.json({ code: "internal_error" }, { status: 500 });
    return answerProfile(input, init);
  }) as typeof fetch;
  cleanups.push(async () => { globalThis.fetch = answerProfile; });
  let ask = () => {};
  function FromTheBell({ opener }: { opener: HTMLButtonElement }) {
    const [request, setRequest] = useState(0);
    ask = () => setRequest((value) => value + 1);
    return <ProfileMenu isOpen={false} heldFilesRequest={request} onClose={() => {}} onLogout={() => {}} anchorRef={{ current: opener }} />;
  }
  const { act } = await mount((opener) => <FromTheBell opener={opener} />);
  await act(async () => ask());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  assert.equal(button("WhatsApp")!.getAttribute("aria-current"), "page");
});

test("opened from the bell, back before the list loads keeps the server's held count", async () => {
  const { useState } = await import("react");
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const { whatsappDisclosure } = await import("./fixtures/whatsapp-disclosure");
  let linkAnswers = true;
  const answerProfile = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    if (path.endsWith("/whatsapp/held-files")) return new Promise<Response>(() => {});
    if (path.endsWith("/me")) return profileAnswer(true);
    if (path.endsWith("/whatsapp/link")) return linkAnswers ? Response.json({ ...whatsappDisclosure["es-419"], linked: true, last4: "4821", linked_at: null, reply_language: null, receiving_businesses: [], held_count: 2 }) : new Promise<Response>(() => {});
    return answerProfile(input, init);
  }) as typeof fetch;
  cleanups.push(async () => { globalThis.fetch = answerProfile; });
  let ask = () => {};
  function FromTheBell({ opener }: { opener: HTMLButtonElement }) {
    const [request, setRequest] = useState(0);
    ask = () => setRequest((value) => value + 1);
    return <ProfileMenu isOpen={false} heldFilesRequest={request} onClose={() => {}} onLogout={() => {}} anchorRef={{ current: opener }} />;
  }
  const { act } = await mount((opener) => <FromTheBell opener={opener} />);
  await act(async () => ask());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  assert.equal(document.body.querySelector("section h3")?.textContent, "Archivos sin negocio", "no count before the list or the server gives one");

  linkAnswers = false;
  await act(async () => document.querySelector<HTMLButtonElement>('[data-testid="settings-window-back"]')!.click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  const row = document.querySelector('button[aria-label="Archivos sin negocio"]');
  assert.ok(row, "back shows the held row while the status reloads");
  assert.match(row.textContent ?? "", /2/, "with the server's count");
});
