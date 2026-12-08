import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import type { GrantedSpace } from "@/lib/business-api";

mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

const previous = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
});
afterAll(async () => {
  for (const [key, value] of Object.entries(previous)) {
    if (value === undefined) delete process.env[key];
    else Object.assign(process.env, { [key]: value });
  }
  await GlobalRegistrator.unregister();
});

const OWN: GrantedSpace = { space_id: "s-own", name: "Ferretería Luna", grant_id: "g-own", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve", "manage"], capabilities: ["read", "prepare", "approve"], access_seen: true };

test("the reading row shows its title and the one sentence the owner agrees to", async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const english = (await import("@/public/locales/en/common.json")).default;
  const { InlineReading } = await import("@/components/business-app/ReceiptReadingControl");
  for (const [language, words, title, sentence] of [
    ["es-419", spanish, "Leer mis documentos automáticamente", "Leemos con inteligencia artificial los documentos que llegan por correo, por WhatsApp o que subes en Cuadrao (facturas, recibos y PDF), y preparamos un borrador de cada uno. Tú lo revisas y lo aceptas. Si lo apagas, se guardan sin leer; si lo vuelves a activar, también se leen los que quedaron sin leer. Detalles en el aviso de privacidad."],
    ["en", english, "Read my documents automatically", "We use artificial intelligence to read the documents that come in by email or WhatsApp, or that you upload to Cuadrao (invoices, receipts and PDFs), and prepare a draft of each one. You review it and accept it. If you turn it off, they are saved unread; if you turn it back on, the ones left unread are read too. Details in the privacy notice."],
  ] as const) {
    const reading = { enabled: false, can_change: true, available: true, disclosure: sentence };
    const i18n = i18next.createInstance();
    await i18n.init({ lng: language, resources: { [language]: { translation: words } }, interpolation: { escapeValue: false } });
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => { root.render(<I18nextProvider i18n={i18n}><InlineReading reading={reading} onChange={async () => undefined} /></I18nextProvider>); });
    try {
      assert.equal(host.querySelector("[data-row-label]")?.firstChild?.textContent, title);
      assert.equal(host.querySelector("[role='switch']")?.getAttribute("aria-label"), title);
      assert.equal(host.querySelector("[data-row-help]")?.textContent, sentence);
      assert.equal(host.querySelectorAll("p").length, 0, "nothing is said under the row while reading can be turned on");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  }
});

test("Recepción opens on Correo then Remitentes and names no channel it cannot open", async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { useVisibleBusinessSettings } = await import("@/components/business-app/useVisibleBusinessSettings");
  const { default: BusinessReception } = await import("@/components/business-app/BusinessReception");
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const source = createFixtureBusinessDataSource({ chatAvailable: false });
  const workspace = await source.workspace();
  const receivingChannels = { email: { available: true }, whatsapp: { available: true } };
  function Reception({ chosen }: { chosen: GrantedSpace | null }) {
    const visibleSettings = useVisibleBusinessSettings(chosen, { live: false, invitations: false, emailAvailable: receivingChannels.email.available });
    const context = { source, chosen, visibleSettings, records: { workspace }, receivingChannels, revision: 0, reload: () => undefined } as unknown as BusinessContextValue;
    return <BusinessContext.Provider value={context}><BusinessReception /></BusinessContext.Provider>;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const render = (chosen: GrantedSpace | null) => act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <Reception chosen={chosen} />
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    );
  });
  const settle = async () => { for (let turn = 0; turn < 5; turn += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); };
  const headings = () => [...host.querySelectorAll("h2")].map((heading) => heading.textContent);
  try {
    await render(null);
    await settle();
    assert.ok(host.querySelector("[data-testid='business-reception']"));
    await render(OWN);
    await settle();
    assert.equal(host.textContent?.includes("WhatsApp"), false);
    assert.equal(host.textContent?.includes("Carga web"), false, "Recepción holds the Business's own facts, never a person's way in");
    assert.deepEqual(headings().slice(0, 2), [spanish.business.reception.email_title, spanish.business.reception.senders.list_title]);
    for (const [business_role, permissions] of [["editor", ["read", "prepare", "download", "export"]], ["viewer", ["read"]]] as const) {
      await render({ ...OWN, role: "accountant", business_role, permissions: [...permissions] });
      await settle();
      assert.deepEqual(headings().slice(0, 1), [spanish.business.reception.email_title]);
      assert.ok(host.querySelector("[data-testid='email-senders']") === null, `${business_role} sees no senders section`);
      assert.equal(host.textContent?.includes(spanish.business.reception.senders.block), false);
    }
    await render({ ...OWN, role: "accountant", business_role: "admin", permissions: ["read", "prepare", "approve", "manage", "download", "export"] });
    await settle();
    assert.ok(host.querySelector("[data-testid='email-senders']"), "an admin manages senders");
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
