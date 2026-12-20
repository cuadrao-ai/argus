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
const params = new URLSearchParams();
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

let signOuts = 0;
mock.module("@/lib/supabase-client", () => ({
  getSupabaseClient: () => ({auth: {
    signOut: async () => { signOuts++; return { error: new Error("offline") }; },
    getSession: async () => ({data:{session:{user:{id}}},error:null}),
    onAuthStateChange: () => ({data:{subscription:{unsubscribe() {}}}}),
  }}),
}));

test("a failed sign-out tells the returning Business owner what happened", async () => {
  const { createSessionRecovery } = await import("@/lib/session-recovery");
  const { SessionRecoveryContext } = await import("@/components/status/session-recovery-context");
  const { leaveSession, resetLeavingSession } = await import("@/lib/logout-flow");
  const { BusinessWorkspaceProvider } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { default: BusinessNamingProvider } = await import("@/components/business-app/BusinessNamingProvider");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { default: Workspace } = await import("@/components/business-app/BusinessWorkspaceView");
  const { ToastBoundary } = await import("@/components/business-app/foundation/ToastViewport");
  const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
  const recovery = createSessionRecovery({initialOwner:id});
  const stop = recovery.start();
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const source = createFixtureBusinessDataSource();
  const render = (business: boolean) => <I18nextProvider i18n={i18n}>
    <BusinessConsentTestProvider accepted><SessionRecoveryContext.Provider value={recovery}>
      <ToastBoundary>{business
        ? <BusinessWorkspaceProvider userId={id} source={source}>
            <BusinessNamingProvider><Workspace /></BusinessNamingProvider>
          </BusinessWorkspaceProvider>
        : <main>Recovery</main>}</ToastBoundary>
    </SessionRecoveryContext.Provider></BusinessConsentTestProvider>
  </I18nextProvider>;
  try {
    globalThis.fetch = async input => String(input).endsWith("/me") ? Response.json({
      user: {id, kind:"registered", language:"es"}, account_kind:"registered"
    }) : Response.json({}, {status:404});
    await act(async () => root.render(render(true)));
    await act(async () => { showToast({kind: "success", text: "Old owner amount: RD$100", scope: "old-visit", action: {label: "Deshacer", run() {}}}); });
    assert.ok(host.textContent?.includes("Old owner amount"), "previous Business toast is visible");
    await act(async () => root.render(render(false)));
    assert.ok(host.textContent === "Recovery", host.textContent);
    const result = await leaveSession({boundary:recovery,currentUserId:id,
      signOut:async () => ({revocation:"failed"}), clearLocalState:() => assert.fail("cleared"),
      navigate:() => assert.fail("navigated"),businessBuild:true});
    assert.equal(result,"failed");
    assert.equal(recovery.getSnapshot().kind,"same-owner");
    await act(async () => root.render(render(true)));
    const home = Boolean(host.querySelector('[data-testid="home-overview"]'));
    assert.ok(home, "Inicio returned");
    const count = host.querySelectorAll('[data-testid="toast-viewport"]').length;
    assert.ok(count === 1, "Business uses only one viewport");
    const alert = host.querySelector('[data-testid="toast"][role="alert"]');
    const words = alert?.querySelector("[data-toast-message]")?.textContent;
    const retry = [...(alert?.querySelectorAll<HTMLButtonElement>("button") ?? [])].find(button => button.textContent === es.common.retry);
    assert.ok(words === es.settings.logout_toast_error && Boolean(retry), words);
    await act(async () => retry?.click());
    assert.ok(signOuts === 1, "Reintentar calls the same sign-out");
  } finally {
    stop(); await act(async () => { clearToasts(); root.unmount(); }); host.remove();
    resetLeavingSession(); globalThis.fetch=originalFetch;
  }
});
