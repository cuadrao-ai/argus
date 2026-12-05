import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import es from "@/public/locales/es-419/common.json";

const id = "00000000-0000-4000-8000-000000002701";
const router = { replace() {}, push() {}, prefetch() {} };
let params = new URLSearchParams();
mock.module("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/biz",
  useSearchParams: () => params,
}));

const originalFetch = globalThis.fetch;
const originalMockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
const i18n = createInstance();
beforeAll(async () => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: es } } });
});
afterAll(async () => {
  globalThis.fetch = originalFetch;
  if (originalMockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMockAuth;
  await GlobalRegistrator.unregister();
});

for (const chatAvailable of [false, true]) for (const query of ["", `?conversation=${id}`]) {
  test(`/biz${query} opens Inicio without conversation requests (legacy flag ${chatAvailable})`, async () => {
    const { default: BusinessApp } = await import("@/components/business-app/BusinessApp");
    const requested: string[] = [];
    globalThis.fetch = async input => {
      const path = new URL(String(input), "http://localhost").pathname;
      requested.push(path);
      if (path.endsWith("/me")) return Response.json({ user: { id, kind: "registered", language: "es" } });
      if (path.endsWith("/messages")) return Response.json({ surface: "business", items: [], next_cursor: null });
      return Response.json({}, { status: 404 });
    };
    window.history.replaceState(null, "", `/biz${query}`);
    params = new URLSearchParams(query);
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    try {
      await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessApp sample={{ chatAvailable }} /></I18nextProvider>));
      await act(async () => { window.dispatchEvent(new Event("focus")); });
      for (let attempt = 0; attempt < 40 && !host.querySelector('[data-testid="home-overview"]'); attempt++) {
        await act(async () => { await new Promise(resolve => setTimeout(resolve, 25)); });
      }
      assert.ok(host.querySelector('[data-testid="home-overview"]') !== null, "Inicio is mounted");
      assert.equal(document.title, "Cuadrao");
      assert.deepEqual(requested.filter(path => /^\/api\/v1\/(?:conversations|history)(?:\/|$)/.test(path)), []);
    } finally {
      await act(async () => root.unmount());
      host.remove();
      globalThis.fetch = originalFetch;
    }
  });
}
