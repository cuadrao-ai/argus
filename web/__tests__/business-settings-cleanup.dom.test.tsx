import { whatsappDisclosure } from "./fixtures/whatsapp-disclosure";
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
  delete process.env.NEXT_PUBLIC_CUADRAO_TERMS_URL;
  delete process.env.NEXT_PUBLIC_CUADRAO_PRIVACY_URL;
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

async function mount(content: ReactNode, business = true) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18n = createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const workspace = business ? { conversationSurface: "business" } as ChatWorkspace : null;
  await act(async () => root.render(<I18nextProvider i18n={i18n}><ChatWorkspaceProvider value={workspace}>{content}</ChatWorkspaceProvider></I18nextProvider>));
  cleanups.push(() => act(async () => root.unmount()));
  return { act, host };
}
const button = (text: string) => [...document.body.querySelectorAll("button")].find((item) => item.textContent?.trim() === text);

for (const business of [true, false]) {
  test(`${business ? "Business hides" : "Personal preserves"} country settings; neither offers retired chat or Usage controls`, async () => {
    const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
    const anchor = document.createElement("button");
    document.body.appendChild(anchor);
    const { act } = await mount(<ProfileMenu isOpen onClose={() => {}} onLogout={() => {}} anchorRef={{ current: anchor }} />, business);
    const published = 'a[href="https://cuadrao.ai/app/terminos"],a[href="https://cuadrao.ai/app/privacidad"]';
    assert.equal(document.querySelectorAll('a[href="/terms"],a[href="/privacy"]').length, 0);
    assert.equal(document.querySelectorAll(published).length, 2, "the footer links the published pages on both surfaces");
    await act(async () => button("Ayuda y legal")!.click());
    assert.equal(document.querySelectorAll('a[href="/terms"],a[href="/privacy"]').length, 0);
    const links = [...document.querySelectorAll<HTMLAnchorElement>(published)];
    assert.equal(links.length, 4);
    for (const link of links) {
      assert.equal(link.getAttribute("target"), "_blank");
      assert.equal(link.getAttribute("rel"), "noreferrer");
    }
    await act(async () => button("Ajustes")!.click());
    assert.equal(Boolean(button("País y moneda")), !business);
    assert.equal(Boolean(button("Chats archivados")), false);
    assert.ok(button("Uso") === undefined);
    assert.equal(Boolean(button("Borrados recientemente")), false);
    assert.ok(button("Eliminar todas las conversaciones") === undefined);
    // Seguridad and Eliminar cuenta live in Cuenta, the last section (#1495).
    assert.ok(button("Cuenta"));
    assert.ok(button("Seguridad") === undefined);
    assert.ok(button("Eliminar cuenta") === undefined);
    assert.equal(document.querySelectorAll(published).length, 2, "Ajustes keeps Términos and Privacidad at its foot");
  });
}

test("Ayuda y legal links the published Cuadrao pages, and a setting overrides them", async () => {
  const terms = process.env.NEXT_PUBLIC_CUADRAO_TERMS_URL;
  const privacy = process.env.NEXT_PUBLIC_CUADRAO_PRIVACY_URL;
  delete process.env.NEXT_PUBLIC_CUADRAO_TERMS_URL;
  delete process.env.NEXT_PUBLIC_CUADRAO_PRIVACY_URL;
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const open = async () => {
    const anchor = document.createElement("button");
    document.body.appendChild(anchor);
    const view = await mount(<ProfileMenu isOpen onClose={() => {}} onLogout={() => {}} anchorRef={{ current: anchor }} />);
    await view.act(async () => button("Ayuda y legal")!.click());
    return view;
  };
  const expectLinks = (termsHref: string, privacyHref: string) => {
    const termsLink = document.querySelector(`a[href="${termsHref}"]`);
    const privacyLink = document.querySelector(`a[href="${privacyHref}"]`);
    assert.equal(termsLink?.textContent?.trim(), "Términos");
    assert.equal(privacyLink?.textContent?.trim(), "Privacidad");
    assert.equal(termsLink?.getAttribute("target"), "_blank");
    assert.equal(privacyLink?.getAttribute("rel"), "noreferrer");
    assert.ok(document.querySelector('a[href^="mailto:"]') === null);
  };
  await open();
  expectLinks("https://cuadrao.ai/app/terminos", "https://cuadrao.ai/app/privacidad");
  for (const cleanup of cleanups.splice(0)) await cleanup();
  document.body.innerHTML = "";
  process.env.NEXT_PUBLIC_CUADRAO_TERMS_URL = "https://cuadrao.example/terminos";
  process.env.NEXT_PUBLIC_CUADRAO_PRIVACY_URL = "https://cuadrao.example/privacidad";
  await open();
  expectLinks("https://cuadrao.example/terminos", "https://cuadrao.example/privacidad");
  if (terms === undefined) delete process.env.NEXT_PUBLIC_CUADRAO_TERMS_URL;
  else process.env.NEXT_PUBLIC_CUADRAO_TERMS_URL = terms;
  if (privacy === undefined) delete process.env.NEXT_PUBLIC_CUADRAO_PRIVACY_URL;
  else process.env.NEXT_PUBLIC_CUADRAO_PRIVACY_URL = privacy;
});

test("on a phone, Ajustes is a full screen whose sections replace the list and come back", async () => {
  const originalMatchMedia = window.matchMedia.bind(window);
  window.matchMedia = (query: string) => ({
    matches: query.includes("max-width"),
    media: query,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() { return false; },
  }) as MediaQueryList;
  try {
    const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
    const anchor = document.createElement("button");
    document.body.appendChild(anchor);
    const { act } = await mount(<ProfileMenu isOpen onClose={() => {}} onLogout={() => {}} anchorRef={{ current: anchor }} />);
    await act(async () => { await Promise.resolve(); });
    const headings = () => [...document.querySelectorAll("h1, h2")].map((node) => node.textContent?.trim());
    assert.equal(headings().includes("Test owner"), true, "the account sheet is named for the person, not Ajustes");
    await act(async () => button("Ajustes")!.click());
    assert.deepEqual(headings(), ["Ajustes"]);
    assert.ok(document.body.textContent?.includes("Preferencias"));
    await act(async () => button("Apariencia")!.click());
    assert.equal(headings().includes("Apariencia"), true);
    await act(async () => document.querySelector<HTMLButtonElement>('[data-testid="settings-pane-appearance"] [data-testid="settings-window-back"]')!.click());
    assert.ok(document.querySelector('[data-testid="settings-pane-appearance"]') === null);
    assert.ok(button("Apariencia"), "back returns to the list");
  } finally {
    window.matchMedia = originalMatchMedia;
  }
});

async function openWhatsAppPreferences(business: boolean, canPrepare: boolean) {
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const { BusinessContext } = await import("@/components/business-app/business-context");
  const { useState } = await import("react");
  const profileFetch = globalThis.fetch;
  globalThis.fetch = (async (input, init) => {
    const path = new URL(String(input), "http://localhost").pathname;
    if (path.endsWith("/me")) return Response.json({ ...await (await profileFetch(input, init)).json(), whatsapp_settings: canPrepare });
    if (!path.endsWith("/whatsapp/link")) return profileFetch(input, init);
    return canPrepare
      ? Response.json({ ...whatsappDisclosure["es-419"], linked: false, last4: null, linked_at: null, reply_language: null, receiving_businesses: [{ space_id: "eligible", name: "Taller" }], held_count: 0 })
      : Response.json({ code: "whatsapp_unavailable" }, { status: 404 });
  }) as typeof fetch;
  cleanups.push(async () => { globalThis.fetch = profileFetch; });
  const anchor = document.createElement("button");
  document.body.appendChild(anchor);
  let select: (id: string) => void;
  function Harness() {
    const [selected, setSelected] = useState("other");
    select = setSelected;
    const context = {
      chosen: { space_id: selected },
      receivingChannels: { email: { available: false }, whatsapp: { available: selected === "eligible" } },
    } as unknown as import("@/components/business-app/BusinessWorkspace").BusinessContextValue;
    return <BusinessContext.Provider value={business ? context : null}>
      <ProfileMenu isOpen onClose={() => {}} onLogout={() => {}} anchorRef={{ current: anchor }} />
    </BusinessContext.Provider>;
  }
  const { act } = await mount(<Harness />, business);
  await act(async () => button("Ajustes")!.click());
  return {
    open: () => act(async () => button("WhatsApp")!.click()),
    select: (id: string) => act(async () => select(id)),
    revoke: () => { canPrepare = false; },
  };
}

for (const business of [true, false]) {
  test(`WhatsApp in ${business ? "Business" : "Personal"} is available across Businesses when one is eligible`, async () => {
    const page = await openWhatsAppPreferences(business, true);
    assert.ok(button("WhatsApp"), "a different Business is selected");
    await page.open();
    const pane = document.querySelector('[data-testid="settings-pane-whatsapp"]');
    assert.ok(pane);
    await page.select("eligible");
    assert.ok(document.querySelector('[data-testid="settings-pane-whatsapp"]') === pane);
  });

  test(`WhatsApp in ${business ? "Business" : "Personal"} stays hidden when the account cannot prepare`, async () => {
    const page = await openWhatsAppPreferences(business, false);
    assert.ok(button("WhatsApp") === undefined);
    await page.select("eligible");
    assert.ok(button("WhatsApp") === undefined);
  });
}

test("an open WhatsApp pane closes when refreshed account permissions remove access", async () => {
  const page = await openWhatsAppPreferences(true, true);
  await page.select("eligible");
  await page.open();
  assert.ok(document.querySelector('[data-testid="settings-pane-whatsapp"]'));
  page.revoke();
  await page.select("other");
  assert.ok(document.querySelector('[data-testid="settings-pane-whatsapp"]') === null);
  assert.ok(button("WhatsApp") === undefined);
});

test("Business feedback uses the requested copy without an inactive learn-more action", async () => {
  const { default: FeedbackDialog } = await import("@/components/feedback/FeedbackDialog");
  await mount(<FeedbackDialog isOpen onClose={() => {}} type="general" />);
  assert.ok(document.body.textContent?.includes("Cuéntanos cómo te va con Cuadrao. Leemos cada comentario."));
  assert.ok(button("Más información") === undefined);
  assert.equal(document.body.textContent?.includes("No se adjunta la conversación ni información de contacto."), false, "Business has no conversation to attach");
});

test("the language picker shows English once", async () => {
  const { default: LanguageModal } = await import("@/components/settings/LanguageModal");
  await mount(<LanguageModal onClose={() => {}} />);
  assert.ok(button("English"));
  assert.ok(button("EnglishEnglish") === undefined);
});

for (const succeeds of [true, false]) {
  test(`copy address shows ${succeeds ? "confirmation" : "failure"} only after the clipboard answers`, async () => {
    const { EmailReceivingAddress } = await import("@/components/business-app/BusinessEmailDeliveries");
    const address = "receipts@example.test";
    const writes: string[] = [];
    const originalClipboard = navigator.clipboard;
    let release: () => void = () => {};
    const pending = new Promise<void>((resolve) => { release = resolve; });
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (value: string) => { writes.push(value); await pending; if (!succeeds) throw new Error("Clipboard refused"); } } });
    cleanups.push(async () => { Object.defineProperty(navigator, "clipboard", { configurable: true, value: originalClipboard }); });
    const { act } = await mount(<EmailReceivingAddress intake={{ enabled: true, receiving_address: address }} onActivate={async () => {}} />);
    const copy = document.querySelector('[data-testid="email-copy-address"]') as HTMLButtonElement;
    const said = () => document.querySelector('[role="status"]')?.textContent;
    await act(async () => copy.click());
    assert.equal(said(), "", "nothing is announced before the clipboard answers");
    await act(async () => release());
    assert.deepEqual(writes, [address]);
    assert.equal(said(), succeeds ? spanish.business.email.copied : spanish.business.overview.copy_forward_failed.replace("{{address}}", address));
  });
}
