import { afterAll, afterEach, beforeAll, expect, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import i18next from "i18next";
import { I18nextProvider } from "react-i18next";
import type { BusinessNotice } from "@/lib/business-notifications";
import type { BusinessNotices } from "@/components/business-app/foundation/useBusinessNotices";
import spanish from "@/public/locales/es-419/common.json";

const ACCEPT = spanish.business_access.accept_invitation;
const id = (index: number) => `55555555-5555-4555-8555-${String(index).padStart(12, "0")}`;
const invitation = (index: number, name: string): BusinessNotice => ({ id: id(index), kind: "invitation_received", business_id: id(50 + index), business_name: name, requested_role: "admin", unread: true });

const originalFetch = globalThis.fetch;
const originalMockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
const cleanups: (() => Promise<void>)[] = [];
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
});
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
  globalThis.fetch = originalFetch;
  document.body.innerHTML = "";
});
afterAll(async () => {
  if (originalMockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMockAuth;
  await GlobalRegistrator.unregister();
});

/** The bell's invitation rows over a server whose accept answers only when the test says so. */
async function bell(items: BusinessNotice[], linked: string | null = null) {
  const { default: BusinessInvitationNotices } = await import("@/components/business-app/foundation/BusinessInvitationNotices");
  const { compactPrimaryButtonClass, compactSecondaryButtonClass } = await import("@/components/business-app/business-ui");
  const accepts: string[] = [];
  const answers: ((response: Response) => void)[] = [];
  globalThis.fetch = async (input) => {
    if (!String(input).endsWith("/accept")) throw new Error(`unexpected request ${String(input)}`);
    accepts.push(String(input));
    return new Promise<Response>((resolve) => answers.push(resolve));
  };
  const notices: BusinessNotices = { load: "ready", items, arrivals: 0, refresh: () => {}, retry: () => {}, markRead: () => {}, remove: () => {} };
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const listRef = createRef<HTMLDivElement>();
  await act(async () => root.render(<I18nextProvider i18n={i18n}><div ref={listRef}><BusinessInvitationNotices notices={notices} fresh={[]} linked={linked} gone={false} listRef={listRef} onAccepted={() => {}} /></div></I18nextProvider>));
  cleanups.push(async () => {
    for (const answer of answers) answer(Response.json({ code: "business_invite_not_live" }, { status: 409 }));
    await act(async () => root.unmount());
  });
  const wears = (button: HTMLElement, look: string) => look.split(/\s+/).filter(Boolean).every((token) => button.classList.contains(token));
  return {
    accepts,
    answer: async (response: Response) => { await act(async () => { answers.shift()!(response); await new Promise((resolve) => setTimeout(resolve, 0)); }); },
    button: (name: string) => [...host.querySelectorAll("li")].find((row) => row.textContent?.includes(name))!.querySelector("button")!,
    level: (button: HTMLElement) => (wears(button, compactPrimaryButtonClass) ? "Principal" : wears(button, compactSecondaryButtonClass) ? "Secundario" : "other"),
    press: async (button: HTMLButtonElement) => { await act(async () => button.click()); },
  };
}

test("one invitation: its button is the shared compact Principal pill", async () => {
  const page = await bell([invitation(1, "Panadería La Espiga")]);
  const button = page.button("Panadería La Espiga");
  expect(button.textContent).toBe(ACCEPT);
  expect(page.level(button)).toBe("Principal");
});

test("two invitations with no email link: both buttons are compact Secundario, so no green competes", async () => {
  const page = await bell([invitation(1, "Panadería La Espiga"), invitation(2, "Ferretería El Progreso")]);
  expect(page.level(page.button("Panadería La Espiga"))).toBe("Secundario");
  expect(page.level(page.button("Ferretería El Progreso"))).toBe("Secundario");
});

test("two invitations from the email link: only the linked one is Principal, and it has the focus", async () => {
  const linked = invitation(2, "Ferretería El Progreso");
  const page = await bell([invitation(1, "Panadería La Espiga"), linked], linked.id);
  expect(page.level(page.button("Ferretería El Progreso"))).toBe("Principal");
  expect(page.level(page.button("Panadería La Espiga"))).toBe("Secundario");
  expect(document.activeElement === page.button("Ferretería El Progreso")).toBe(true);
});

test("accepting keeps the button focused and at full strength: busy and aria-disabled, never disabled, and a second press sends nothing", async () => {
  const page = await bell([invitation(1, "Panadería La Espiga"), invitation(2, "Ferretería El Progreso")]);
  const button = page.button("Panadería La Espiga");
  button.focus();
  await page.press(button);

  expect(button.getAttribute("aria-busy")).toBe("true");
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(button.disabled).toBe(false);
  expect(document.activeElement === button).toBe(true);
  expect(button.querySelector("svg.animate-spin")).toBeTruthy();
  expect(button.textContent).toBe(ACCEPT);
  expect(page.level(button)).toBe("Secundario");
  expect(page.button("Ferretería El Progreso").disabled).toBe(true);

  await page.press(button);
  expect(page.accepts).toHaveLength(1);
});

test("a refused accept says why above the button and turns that button off", async () => {
  const page = await bell([invitation(1, "Panadería La Espiga")]);
  const button = page.button("Panadería La Espiga");
  await page.press(button);
  await page.answer(Response.json({ code: "business_invite_not_live" }, { status: 409 }));

  const alert = button.parentElement!.querySelector('[role="alert"]')!;
  expect(alert.textContent).toBe(spanish.business_access.invitation_accept_failed);
  expect(alert.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(button.disabled).toBe(true);
  expect(button.getAttribute("aria-busy")).toBe("false");
  expect(button.hasAttribute("aria-disabled")).toBe(false);
});
