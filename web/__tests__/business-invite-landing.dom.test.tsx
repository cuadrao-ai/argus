import { afterAll, afterEach, beforeAll, expect, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { I18nextProvider } from "react-i18next";
import i18next from "i18next";
import { InviteLandingHero } from "../components/auth/InviteLandingHero";
import { capturePendingInvite, inviteLandingDoorHref, pendingInviteId } from "../lib/business-pending-invite";
import { loadInviteLanding } from "../lib/business-invite-landing";
import en from "../public/locales/en/common.json";
import es from "../public/locales/es-419/common.json";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });
afterEach(() => { window.history.replaceState(null, "", "/"); window.localStorage.clear(); });

const id = "0586f5ef-c65c-4d7f-9aec-d453124e3ff3";
const code = "a".repeat(64);
const returnPath = "/?auth=signup&return_to=" + encodeURIComponent(`/biz?invite=${id}`);

test("the signed-out door preserves only the private fragment across redirect, and the signed-in door discards it", () => {
  window.history.replaceState(null, "", `/biz?invite=${id}#invite_preview=${code}&unrelated=1`);
  expect(inviteLandingDoorHref(returnPath)).toBe(returnPath + "#invite_preview=" + code);
  capturePendingInvite();
  expect(pendingInviteId()).toBe(id);
  expect(window.location.href).toEndWith("/biz#unrelated=1");
  expect(window.localStorage.getItem("cuadrao:pending_invite:v1")).not.toContain(code);
});

test("the legacy link does not call the signed-out read", async () => {
  window.history.replaceState(null, "", returnPath);
  expect(await loadInviteLanding()).toBeNull();
});

test("the code is stripped from the browser before the only anonymous read starts", async () => {
  window.history.replaceState(null, "", returnPath + "#invite_preview=" + code);
  const original = globalThis.fetch;
  try {
    globalThis.fetch = (async (url, options) => {
      expect(String(url)).toEndWith("/business/invitations/landing");
      expect(String(url)).not.toContain(code);
      expect(window.location.hash).toBe("");
      expect(window.location.search).toBe(returnPath.slice(1));
      expect(options?.credentials).toBe("omit");
      expect(options?.referrerPolicy).toBe("no-referrer");
      expect(options?.cache).toBe("no-store");
      expect(JSON.parse(String(options?.body))).toEqual({ invite_id: id, code });
      return Response.json({ state: "unavailable" }, { status: 429 });
    }) as typeof fetch;
    expect(await loadInviteLanding()).toEqual({ state: "unavailable" });
    expect(await loadInviteLanding()).toBeNull();
    expect(window.sessionStorage.length).toBe(0);
  } finally {
    globalThis.fetch = original;
  }
});

const locales = [
  ["es-419", "Ana Pérez te invitó a Taller Rivera como Editor", "Crea tu cuenta para entrar.", "Inicia sesión para entrar.", "Esta invitación venció. Pídele una nueva a Ana Pérez."],
  ["en", "Ana Pérez invited you to Taller Rivera as Editor", "Create your account to join.", "Sign in to join.", "This invitation has expired. Ask Ana Pérez for a new one."],
] as const;

test.each(locales)("%s keeps the live invite across modes and names only its previously shown inviter after expiry", async (lng, heading, signup, login, expired) => {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const i18n = i18next.createInstance();
  await i18n.init({ lng, fallbackLng: false, resources: { en: { translation: en }, "es-419": { translation: es } } });
  const landing = { state: "pending", inviter_name: "Ana Pérez", business_name: "Taller Rivera", role: "editor", expires_at: new Date(Date.now() + 60_000).toISOString() } as const;
  let tick: (() => void) | undefined;
  const originalTimeout = window.setTimeout;
  try {
    window.setTimeout = ((callback: () => void) => { tick = callback; return 0; }) as typeof window.setTimeout;
    const render = (mode: "login" | "signup") => createElement(I18nextProvider, { i18n }, <InviteLandingHero mode={mode} landing={landing} />);
    await act(async () => root.render(render("signup")));
    expect(host.querySelector("h2")?.textContent).toBe(heading);
    expect(host.querySelector("p")?.textContent).toBe(signup);
    await act(async () => root.render(render("login")));
    expect(host.querySelector("h2")?.textContent).toBe(heading);
    expect(host.querySelector("p")?.textContent).toBe(login);
    await act(async () => tick?.());
    expect(host.querySelector("h2")?.textContent).toBe(expired);
    expect(host.textContent).not.toContain("Taller Rivera");
  } finally {
    window.setTimeout = originalTimeout;
    await act(async () => root.unmount());
    host.remove();
  }
});

test("a fresh unavailable link never names a person or Business", async () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", fallbackLng: false, resources: { "es-419": { translation: es } } });
  await act(async () => root.render(createElement(I18nextProvider, { i18n }, <InviteLandingHero mode="login" landing={{ state: "unavailable" }} />)));
  expect(host.textContent).toBe(es.business.notifications.invitation_gone_title);
  await act(async () => root.unmount());
});
