import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import type { BusinessActivityItem } from "@/lib/business-activity-api";
import { translate, type TestLanguage } from "./support/i18n-instance";

const upload = (id: string, channel: BusinessActivityItem["channel"]): BusinessActivityItem => ({
  id, occurred_at: "2026-11-25T10:00:00Z", action: "receipt_upload",
  actor: { kind: "member", shown_as: "name", display_name: "Yokasta Almonte" },
  object: null, area: "documents", group: "uploads", restricted: false, channel,
});
// The same member and action: only the server's channel field tells the rows apart.
const items = [upload("1", "whatsapp"), upload("2", null), { ...upload("3", null), channel: undefined }];
mock.module("@/lib/business-activity-api", () => ({
  getBusinessActivity: async () => ({ items, next_cursor: null }),
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz?view=activity", width: 1440 });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
});
let cleanup = async () => {};
afterEach(async () => { await cleanup(); cleanup = async () => {}; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

async function rows(language: TestLanguage): Promise<string[]> {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: ActivityDraft } = await import("@/components/business-app/actividad/ActivityDraft");
  const context = { source: { mode: "live" }, chosen: { space_id: "sample" }, openPanel: () => {} } as unknown as BusinessContextValue;
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const i18n = await translate(language);
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  await act(async () => root.render(
    <I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><ActivityDraft /></BusinessContext.Provider></I18nextProvider>,
  ));
  return [...host.querySelectorAll('[data-surface-block="history"] li')].map(row => row.textContent ?? "");
}

const WORDS: Record<TestLanguage, { uploaded: string; area: string }> = {
  "es-419": { uploaded: "Subió un documento", area: "Documentos" },
  en: { uploaded: "Uploaded a document", area: "Documents" },
};

for (const language of ["es-419", "en"] as const) {
  test(`a WhatsApp upload shows its channel after the dot in ${language}`, async () => {
    const [whatsapp, web, unsaid] = await rows(language);
    const { uploaded, area } = WORDS[language];
    assert.ok(whatsapp.includes(`${uploaded} · WhatsApp`), `the table row says its channel after the action: ${whatsapp}`);
    assert.ok(whatsapp.includes(`${area} · WhatsApp · `), `the phone row says its channel after the area: ${whatsapp}`);
    assert.ok(web.includes(uploaded) && unsaid.includes(uploaded), "a web upload keeps its words");
    assert.ok(!web.includes("WhatsApp") && !unsaid.includes("WhatsApp"), "a web upload names no channel");
  });
}
