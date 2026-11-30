import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, setSystemTime, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReceiptActivityCounts, ReceiptPage } from "@/lib/business-api";

mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

let registeredFetch: typeof globalThis.fetch;
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 });
  registeredFetch = globalThis.fetch;
  globalThis.fetch = async () => { throw new Error("Unavailable"); };
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  globalThis.fetch = registeredFetch;
  await GlobalRegistrator.unregister();
});

test("the workspace checks the lists at the clock moment its first answer named, then keeps its interval", async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(null);
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });

  const activity: ReceiptActivityCounts = { reading_count: 0, unread_count: 0, presentation: "none", pending_review_count: 0, ready_to_review_count: 0 };
  const dueAt = "2026-12-01T03:59:58.700Z";
  setSystemTime(new Date("2026-12-01T03:59:59.000Z"));
  const pastTheMoment = () => setSystemTime(new Date(Date.parse(dueAt) + 5000));
  const checks: (string | null)[] = [];
  const fixture = createFixtureBusinessDataSource({ chatAvailable: false });
  const source = {
    ...fixture,
    mode: "live" as const,
    spaces: async () => [{ space_id: "s-own", name: "Ferretería Luna", grant_id: "g-own", role: "owner", business_role: "owner", permissions: ["read"], capabilities: ["read"] }],
    emailDeliveries: async () => [],
    receiptPage: async (): Promise<ReceiptPage> => ({ items: [], activity, version: '"v1"', due_at: dueAt }),
    receiptChanges: async (known: string | null) => { checks.push(known); pastTheMoment(); return null; },
  };
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const wait = async (ms: number) => { await act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); }); };
  try {
    await act(async () => root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <BusinessWorkspaceProvider source={source as never}><div /></BusinessWorkspaceProvider>
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    ));
    for (let turn = 0; turn < 40 && checks.length === 0; turn += 1) await wait(50);
    assert.deepEqual(checks, ['"v1"'], "the check went at the named moment, long before its 15 s interval, naming the version held");
    await wait(600);
    assert.equal(checks.length, 1, "once the moment passed, the interval sets the pace again");
  } finally {
    setSystemTime();
    await act(async () => root.unmount());
    host.remove();
  }
});
