import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReceiptActivityCounts, ReceiptPage, ReceiptSummary } from "@/lib/business-api";

mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams("view=inbox"),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

let registeredFetch: typeof globalThis.fetch;
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz?view=inbox", width: 1440, height: 900 });
  registeredFetch = globalThis.fetch;
  globalThis.fetch = async () => { throw new Error("Unavailable"); };
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  globalThis.fetch = registeredFetch;
  await GlobalRegistrator.unregister();
});

async function bandeja(changeBeforeTheInboxAnswers: boolean) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const Reception = (await import("@/components/business-app/recepcion/ReceptionPreview")).default;
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(null);
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });

  const fixture = createFixtureBusinessDataSource({ chatAvailable: false });
  const seed = (await fixture.receipts("all"))[0];
  const activity: ReceiptActivityCounts = { reading_count: 0, unread_count: 0, presentation: "none", pending_review_count: 0, ready_to_review_count: 0 };
  const accepted = (title: string): ReceiptSummary => ({ ...seed, id: "accepted-receipt", title, merchant: title, bandeja_group: { group: null, reason: null, label: "accepted", draft_id: null, version: null } });
  let all = [accepted("Recibo aceptado")];
  let version = '"v1"';
  let allReads = 0;
  const later = () => new Promise((resolve) => setTimeout(resolve, 20));
  const source = {
    ...fixture,
    mode: "live" as const,
    spaces: async () => [{ space_id: "s-own", name: "Ferretería Luna", grant_id: "g-own", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve"], capabilities: ["read", "prepare", "approve"] }],
    emailDeliveries: async () => [],
    receiptPage: async (view: "inbox" | "all"): Promise<ReceiptPage> => {
      if (view === "all") { allReads += 1; return { items: all, activity, version }; }
      // The Todos read asked in the same turn answers first; then a record changes; then the inbox answers.
      await later();
      if (changeBeforeTheInboxAnswers) { all = [accepted("Recibo corregido")]; version = '"v2"'; }
      return { items: [], activity, version, due_at: null };
    },
    receiptChanges: async () => null,
  };
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => root.render(
    <I18nextProvider i18n={i18n}>
      <BusinessConsentTestProvider accepted>
        <BusinessWorkspaceProvider source={source as never}><Reception /></BusinessWorkspaceProvider>
      </BusinessConsentTestProvider>
    </I18nextProvider>,
  ));
  for (let turn = 0; turn < 20; turn += 1) await act(async () => { await later(); });
  return {
    allReads: () => allReads,
    titles: () => [...host.querySelectorAll('[data-testid="reception-row"]')].map((row) => row.textContent ?? "").join("|"),
    close: async () => { await act(async () => root.unmount()); host.remove(); },
  };
}

test("Todos read before a change catches up when the workspace's own read brings the newer version, with no check reporting it", async () => {
  const page = await bandeja(true);
  try {
    assert.match(page.titles(), /Recibo corregido/, "Todos shows the rows the workspace's version stands for");
    assert.doesNotMatch(page.titles(), /Recibo aceptado/);
  } finally { await page.close(); }
});

test("Todos whose answer named the version the workspace took reads nothing more", async () => {
  const unchanged = await bandeja(false);
  const reads = unchanged.allReads();
  await unchanged.close();
  const changed = await bandeja(true);
  try {
    assert.equal(changed.allReads(), reads + 1, "one more read, only for the version Todos had not seen");
  } finally { await changed.close(); }
});
